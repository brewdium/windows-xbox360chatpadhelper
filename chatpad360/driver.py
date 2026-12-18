"""The driver loop: talks to the controller over WinUSB and wires everything together.

- Gamepad reports  -> virtual Xbox 360 controller (ViGEmBus), or the mouse in mouse mode
- Chatpad packets  -> keystrokes (chatpad.py)
- Rumble / player LED requests from games -> back to the real controller
"""
import json
import struct
import threading
import time
import types

import libusb_package
import usb.core
import usb.util

from . import inject
from .chatpad import Chatpad
from .log import log
from .mouse import MouseMode
from .paths import DEFAULT_KEYMAP, keymap_path

VID, PID = 0x045E, 0x028E
EP_PAD_IN, EP_PAD_OUT, EP_CHAT_IN = 0x81, 0x01, 0x84

# Chatpad LED control values (bmRequestType 0x41, bRequest 0x00, wIndex 0x0002): (on, off)
LED = {"shift": (0x08, 0x00), "green": (0x09, 0x01), "orange": (0x0A, 0x02), "people": (0x0B, 0x03)}
RING_ROTATING = 0x0A   # ring-of-light animation used to show mouse mode


class State:
    """Shared between the driver loop and whatever controls it (console, tray, control server)."""

    def __init__(self):
        self.stop = threading.Event()
        self.reload = threading.Event()
        self.status = "starting"
        self.paused = False          # chatpad typing paused (gamepad keeps working)
        self.mode = "gamepad"        # or "mouse"
        self.on_status = None
        self.on_mode = None          # set by run(): applies a mode change to the live device

    def set_status(self, s):
        self.status = s
        if self.on_status:
            self.on_status(s)

    def set_mode(self, mode):
        if mode not in ("gamepad", "mouse"):
            raise ValueError(mode)
        self.mode = mode
        if self.on_mode:
            self.on_mode(mode)
        if self.on_status:
            self.on_status(self.status)

    def toggle_mode(self):
        self.set_mode("gamepad" if self.mode == "mouse" else "mouse")

    def snapshot(self):
        return {"status": self.status, "paused": self.paused, "mode": self.mode}


def _closable_pad_class():
    """vgamepad only removes its virtual controller in __del__, which may run late (or never, if anything
    still holds a reference). A stale virtual pad then blocks creating a new one after a reconnect
    (VIGEM_ERROR_TARGET_NOT_PLUGGED_IN) and games see a dead controller. So remove it explicitly."""
    import vgamepad
    import vgamepad.win.vigem_client as vcli

    class ClosablePad(vgamepad.VX360Gamepad):
        _closed = False

        def __init__(self):
            try:
                super().__init__()
            except Exception:
                self.close()  # the target may already be plugged in; don't leave a ghost pad behind
                raise

        def close(self):
            if self._closed:
                return
            self._closed = True
            if getattr(self, "cmp_func", None) is not None:
                try:
                    self.unregister_notification()
                except Exception:
                    pass
                self.cmp_func = None
            if getattr(self, "_devicep", None):
                vcli.vigem_target_remove(self._busp, self._devicep)
                vcli.vigem_target_free(self._devicep)

        def __del__(self):
            self.close()

    return ClosablePad


class VirtualPad:
    def __init__(self, controller):
        self.ctrl = controller
        self.pad = _closable_pad_class()()
        # Right after plug-in ViGEm often refuses the rumble callback with VIGEM_ERROR_TARGET_NOT_PLUGGED_IN
        # for a moment. Retry briefly; if it still fails, unplug the pad so a later retry doesn't add a second one.
        for attempt in range(20):
            try:
                self.pad.register_notification(callback_function=self._notify)
                break
            except Exception:
                self.pad.cmp_func = None
                if attempt == 19:
                    self.pad.close()
                    raise
                time.sleep(0.25)
        self.last = None
        self.player = 0

    def _notify(self, client, target, large_motor, small_motor, led_number, user_data):
        self.ctrl.rumble(large_motor, small_motor)
        if 0 <= led_number <= 3 and led_number != self.player:
            self.player = led_number
            if self.ctrl.ring_follows_player:
                self.ctrl.player_led(led_number)

    def report(self, b):
        if b == self.last:
            return
        self.last = b
        r = self.pad.report
        r.wButtons = b[2] | (b[3] << 8)
        r.bLeftTrigger, r.bRightTrigger = b[4], b[5]
        r.sThumbLX, r.sThumbLY, r.sThumbRX, r.sThumbRY = struct.unpack_from("<hhhh", b, 6)
        self.pad.update()

    def neutral(self):
        """Release everything (used when switching to mouse mode)."""
        self.last = None
        self.pad.reset()
        self.pad.update()

    def close(self):
        pad, self.pad = self.pad, None
        if pad is not None:
            pad.close()


class Controller:
    def __init__(self, dev, raw=False):
        self.dev, self.raw = dev, raw
        self.alive = True
        self.chatpad_attached = None
        self.ring_follows_player = True
        self.need_init = threading.Event()
        self.io_lock = threading.Lock()
        dev.set_configuration()
        for i in (0, 2):
            usb.util.claim_interface(dev, i)

    def ctrl(self, rt, req, val, idx, data_or_len=None, fail_ok=False):
        try:
            with self.io_lock:
                return self.dev.ctrl_transfer(rt, req, val, idx, data_or_len, timeout=1000)
        except usb.core.USBError as e:
            if not fail_ok:
                raise
            if self.raw:
                log(f"ctrl {rt:02x} {req:02x} {val:04x} {idx:04x} failed (ok): {e}")

    def write_pad(self, data):
        try:
            self.dev.write(EP_PAD_OUT, bytes(data), timeout=500)
        except usb.core.USBError as e:
            if self.alive:  # after a disconnect these are expected
                log("gamepad write failed:", e)

    def rumble(self, large, small):
        self.write_pad([0x00, 0x08, 0x00, large, small, 0x00, 0x00, 0x00])

    def ring(self, pattern):
        self.write_pad([0x01, 0x03, pattern])

    def player_led(self, n):
        self.ring(0x06 + n)

    def init_chatpad(self):
        """Wake the chatpad (sequence from xboxdrv's chatpad.cpp). The three 0xA9 requests fail on
        some controllers; that is expected and harmless."""
        log("initialising chatpad")
        self.ctrl(0x40, 0xA9, 0xA30C, 0x4423, None, fail_ok=True)
        self.ctrl(0x40, 0xA9, 0x2344, 0x7F03, None, fail_ok=True)
        self.ctrl(0x40, 0xA9, 0x5839, 0x6832, None, fail_ok=True)
        self.ctrl(0xC0, 0xA1, 0x0000, 0xE416, 2)
        self.ctrl(0x40, 0xA1, 0x0000, 0xE416, bytes([0x09, 0x00]) if self.dev.bcdDevice == 0x114 else bytes([0x01, 0x02]))
        self.ctrl(0xC0, 0xA1, 0x0000, 0xE416, 2)
        time.sleep(1)
        self.ctrl(0x41, 0x00, 0x001F, 0x0002)
        time.sleep(1)
        self.ctrl(0x41, 0x00, 0x001E, 0x0002)
        self.ctrl(0x41, 0x00, 0x001B, 0x0002)  # backlight lights up on keypress

    def set_led(self, name, on):
        try:
            self.ctrl(0x41, 0x00, LED[name][0 if on else 1], 0x0002)
        except usb.core.USBError as e:
            if self.alive:
                log("led write failed:", e)

    def keepalive_loop(self):
        """The chatpad goes quiet unless it gets 0x1F / 0x1E alternately about once a second."""
        v = 0x1F
        while self.alive:
            if self.need_init.is_set():
                self.need_init.clear()
                try:
                    self.init_chatpad()
                except usb.core.USBError as e:
                    log("chatpad init failed:", e)
            time.sleep(1)
            try:
                self.ctrl(0x41, 0x00, v, 0x0002)
            except usb.core.USBError as e:
                if e.errno == 19 or "No such device" in str(e):
                    self.alive = False
            v ^= 0x01

    def read(self, ep):
        try:
            return bytes(self.dev.read(ep, 32, timeout=100))
        except usb.core.USBTimeoutError:
            return None
        except usb.core.USBError as e:
            if self.alive:  # errors after close() are expected
                log(f"read 0x{ep:02x} failed: {e}")
            self.alive = False
            return None

    def close(self):
        self.alive = False
        try:
            for name in LED:
                self.set_led(name, False)
            self.rumble(0, 0)
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass


def pad_loop(c, slot, mousemode, state):
    while c.alive:
        b = c.read(EP_PAD_IN)
        if not b:
            continue
        if c.raw:
            log("PAD ", b.hex(" "))
        if b[0] == 0x00 and len(b) >= 14:
            try:
                if state.mode == "mouse":
                    mousemode.report(b)
                elif slot.vpad:
                    slot.vpad.report(b)
            except Exception as e:        # never let one bad report stop the gamepad for good
                log("gamepad report failed:", repr(e))
        elif b[0] == 0x08 and len(b) >= 3:
            attached = bool(b[2] & 0x01)
            if attached != c.chatpad_attached:
                log("chatpad", "attached" if attached else "detached", f"(status 0x{b[2]:02x})")
                if attached and c.chatpad_attached is False:
                    c.need_init.set()
                c.chatpad_attached = attached


def chat_loop(c, chatpad):
    while c.alive:
        chatpad.tick()
        b = c.read(EP_CHAT_IN)
        if not b:
            continue
        if c.raw:
            log("CHAT", b.hex(" "))
        if len(b) >= 4 and b[0] == 0x00:
            try:
                chatpad.packet(b[1], b[2], b[3])
            except Exception as e:        # never let one bad packet stop the chatpad for good
                log("chatpad packet failed:", repr(e))


def find_device():
    return libusb_package.find(idVendor=VID, idProduct=PID)


def load_keymap(path=None):
    """Load a keymap. Entries an older or partial keymap lacks are filled in from the bundled default, so
    upgrades pick up new shortcuts without overwriting the user's own changes."""
    with open(path or keymap_path(), encoding="utf-8") as f:
        cfg = json.load(f)
    try:
        with open(DEFAULT_KEYMAP, encoding="utf-8") as f:
            default = json.load(f)
    except (OSError, ValueError):
        return cfg
    return _merge(default, cfg)


def _merge(default, user):
    if isinstance(default, dict) and not isinstance(user, dict):
        log(f"keymap: expected a {{...}} section, got {user!r}; using the default")
        return default
    if not isinstance(default, dict):
        return user
    out = dict(default)
    for k, v in user.items():
        out[k] = _merge(default[k], v) if k in default and k != "buttons" else v
    return out


def run(args, state=None):
    """Main loop: connect, run until the controller goes away, reconnect. Returns when state.stop is set."""
    state = state or State()
    waiting_logged = False
    while not state.stop.is_set():
        try:
            cfg = load_keymap(args.keymap)
        except (OSError, ValueError) as e:
            log(f"cannot load keymap {args.keymap or keymap_path()}: {e}")
            state.set_status("keymap error - see log")
            state.stop.wait(5)
            continue
        opts = cfg.get("options", {})
        use_pad = opts.get("virtual_gamepad", True) and not args.no_gamepad
        dev = find_device()
        try:
            if dev is None:
                raise usb.core.USBError("not connected")
            c = Controller(dev, raw=args.raw)
        except (usb.core.USBError, NotImplementedError) as e:
            if not waiting_logged:
                log(f"waiting for controller ({e}) - is it plugged in and on the WinUSB driver?")
                state.set_status("waiting for controller")
                waiting_logged = True
            state.stop.wait(2)
            continue
        waiting_logged = False
        log(f"controller connected (bcdDevice 0x{dev.bcdDevice:04x})")
        slot = types.SimpleNamespace(vpad=None)

        def status_text():
            return "connected" + ("" if slot.vpad or not use_pad else ", no virtual gamepad yet")

        def create_pad():
            """Create the virtual gamepad, retrying every few seconds if ViGEmBus isn't ready."""
            failures = 0
            while c.alive and not state.stop.is_set():
                try:
                    vp = VirtualPad(c)
                except Exception as e:
                    failures += 1
                    if failures in (1, 10) or failures % 60 == 0:
                        log(f"virtual gamepad unavailable (attempt {failures}, retrying): {e}")
                    time.sleep(5)
                    continue
                if not c.alive:
                    vp.close()
                    return
                if state.mode == "mouse":
                    vp.neutral()
                slot.vpad = vp
                log("virtual Xbox 360 gamepad created")
                state.set_status(status_text())
                return

        kb = inject.Keyboard(dry_run=args.learn, state=state)
        def ctrl_alt_delete():
            if args.learn:
                log("ctrl+alt+delete (not sent in learn mode)")
            elif not inject.send_sas():
                log("ctrl+alt+delete is not available on this system")

        mousemode = MouseMode(inject.Mouse(dry_run=args.learn), cfg.get("mouse"),
                              keyboard=inject.Keyboard(dry_run=args.learn, state=state),
                              vk_table=inject.VK, on_sas=ctrl_alt_delete)

        def apply_mode(mode):
            log("mode:", mode)
            mousemode.set_enabled(mode == "mouse")
            c.ring_follows_player = mode == "gamepad"
            if mode == "mouse":
                if slot.vpad:
                    slot.vpad.neutral()
                c.ring(RING_ROTATING)
            else:
                c.player_led(slot.vpad.player if slot.vpad else 0)

        state.on_mode = apply_mode
        chatpad = Chatpad(cfg, kb, c.set_led, learn=args.learn, on_combo=state.toggle_mode)
        c.player_led(0)
        c.init_chatpad()
        apply_mode(state.mode)
        threads = [threading.Thread(target=f, args=a, daemon=True) for f, a in
                   ((c.keepalive_loop, ()), (pad_loop, (c, slot, mousemode, state)), (chat_loop, (c, chatpad)))]
        if use_pad:
            threads.append(threading.Thread(target=create_pad, daemon=True))
        for t in threads:
            t.start()
        log("ready" + (" (learn mode: keys are printed, not typed)" if args.learn else ""))
        state.set_status(status_text())
        state.reload.clear()
        try:
            while c.alive and not state.stop.is_set() and not state.reload.is_set():
                time.sleep(0.2)
        finally:
            c.alive = False
            state.on_mode = None
            for t in threads:
                t.join(timeout=2)
            chatpad.reset()
            mousemode.close()
            c.close()
            if slot.vpad:
                slot.vpad.close()
                slot.vpad = None
        if state.reload.is_set():
            log("reloading keymap")
        elif not state.stop.is_set():
            log("controller disconnected")
            state.set_status("disconnected")
        state.stop.wait(1)
