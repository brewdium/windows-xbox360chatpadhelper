"""Open the controller over WinUSB, run the xboxdrv chatpad init, and dump raw packets."""
import sys, time, threading
import usb.core, usb.util, libusb_package as lp

d = lp.find(idVendor=0x045e, idProduct=0x028e)
if d is None: sys.exit("controller not found")
d.set_configuration()
for i in (0, 2):
    usb.util.claim_interface(d, i)
print("bcdDevice", hex(d.bcdDevice))

def ctrl(rt, req, val, idx, data_or_len=None, ok_fail=False):
    try:
        r = d.ctrl_transfer(rt, req, val, idx, data_or_len, timeout=1000)
        print(f"ctrl {rt:02x} {req:02x} {val:04x} {idx:04x} ->", bytes(r).hex() if hasattr(r, '__iter__') else r)
        return r
    except usb.core.USBError as e:
        print(f"ctrl {rt:02x} {req:02x} {val:04x} {idx:04x} -> ERR {e}")
        if not ok_fail: raise

# Player-1 LED on the gamepad ring
d.write(0x01, bytes([0x01, 0x03, 0x06]))
ctrl(0x40, 0xa9, 0xa30c, 0x4423, None, True)
ctrl(0x40, 0xa9, 0x2344, 0x7f03, None, True)
ctrl(0x40, 0xa9, 0x5839, 0x6832, None, True)
ctrl(0xc0, 0xa1, 0x0000, 0xe416, 2)
ctrl(0x40, 0xa1, 0x0000, 0xe416, bytes([0x09, 0x00]) if d.bcdDevice == 0x114 else bytes([0x01, 0x02]))
ctrl(0xc0, 0xa1, 0x0000, 0xe416, 2)
time.sleep(1); ctrl(0x41, 0x00, 0x001f, 0x0002)
time.sleep(1); ctrl(0x41, 0x00, 0x001e, 0x0002)
ctrl(0x41, 0x00, 0x001b, 0x0002)

stop = False
def keepalive():
    v = 0x1f
    while not stop:
        time.sleep(1)
        try: d.ctrl_transfer(0x41, 0x00, v, 0x0002, None, timeout=1000)
        except usb.core.USBError as e: print("keepalive err", e)
        v ^= 0x01
threading.Thread(target=keepalive, daemon=True).start()

dur = float(sys.argv[1]) if len(sys.argv) > 1 else 10
end = time.time() + dur
last_pad = None
while time.time() < end:
    for ep, name in ((0x84, "CHAT"), (0x81, "PAD ")):
        try:
            b = bytes(d.read(ep, 32, 20))
        except usb.core.USBTimeoutError:
            continue
        if ep == 0x81 and b == last_pad: continue
        if ep == 0x81: last_pad = b
        print(f"{time.time():.2f} {name} {b.hex(' ')}", flush=True)
stop = True
