"""Chatpad key state machine (chatpad.py): fake packets in, recorded keystrokes out."""
import time

import pytest

from chatpad360.chatpad import Chatpad
from conftest import FakeKB

Q, A, S, M, ONE, ZERO, LEFT, RIGHT, SPACE, BKSP, ENTER = 0x27, 0x37, 0x36, 0x52, 0x17, 0x65, 0x55, 0x51, 0x54, 0x71, 0x63
SHIFT, GREEN, ORANGE, PEOPLE = 0x01, 0x02, 0x04, 0x08


@pytest.fixture
def pad(cfg):
    kb, leds = FakeKB(), []
    cp = Chatpad(cfg, kb, lambda n, on: leds.append((n, on)))
    cp.leds_log = leds
    return cp, kb


def tap(cp, key, mods=0):
    """Press and release a key while holding mods, then let go of the mods."""
    cp.packet(mods, key, 0)
    cp.packet(mods, 0, 0)
    if mods:
        cp.packet(0, 0, 0)


def tap_mod(cp, mod):
    cp.packet(mod, 0, 0)
    cp.packet(0, 0, 0)


def test_plain_key(pad):
    cp, kb = pad
    tap(cp, Q)
    assert kb.out == ["+q", "-q"]


def test_held_shift_and_led(pad):
    cp, kb = pad
    cp.packet(SHIFT, 0, 0)
    tap(cp, Q, SHIFT)
    cp.packet(0, 0, 0)
    assert kb.out == ["+shift", "+q", "-q", "-shift"]
    assert cp.leds_log[0] == ("shift", True) and cp.leds_log[-1] == ("shift", False)


def test_shift_tap_is_one_shot(pad):
    cp, kb = pad
    tap_mod(cp, SHIFT)
    tap(cp, Q)
    tap(cp, Q)
    assert kb.out == ["+shift", "+q", "-q", "-shift", "+q", "-q"]


def test_double_tap_shift_is_caps_lock_for_letters_only(pad):
    cp, kb = pad
    tap_mod(cp, SHIFT)
    tap_mod(cp, SHIFT)
    tap(cp, Q)
    tap(cp, ONE)
    assert kb.out == ["+shift", "+q", "-q", "-shift", "+1", "-1"]
    assert cp.leds["shift"] is True
    tap_mod(cp, SHIFT)                      # third tap turns caps lock off
    kb.out.clear()
    tap(cp, Q)
    assert kb.out == ["+q", "-q"] and cp.leds["shift"] is False


def test_caps_lock_can_be_disabled(cfg):
    cfg["options"]["double_tap_shift_caps_lock"] = False
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None)
    tap_mod(cp, SHIFT)
    tap_mod(cp, SHIFT)
    tap(cp, Q)
    assert kb.out == ["+q", "-q"]


def test_tap_latching_can_be_disabled(cfg):
    cfg["options"]["tap_modifier_latches"] = False
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None)
    tap_mod(cp, SHIFT)
    tap_mod(cp, GREEN)
    tap(cp, Q)
    assert kb.out == ["+q", "-q"]


def test_green_and_orange_layers(pad):
    cp, kb = pad
    tap(cp, Q, GREEN)
    tap(cp, Q, ORANGE)
    tap(cp, LEFT, GREEN)
    tap(cp, RIGHT, ORANGE)
    tap(cp, BKSP, GREEN)
    assert kb.out == ["'!", "'¡", "+home", "-home", "+down", "-down", "+delete", "-delete"]


def test_green_numbers_are_function_keys(pad):
    cp, kb = pad
    cp.packet(GREEN, 0, 0)
    tap(cp, ONE, GREEN)
    tap(cp, ZERO, GREEN)
    cp.packet(0, 0, 0)
    assert kb.out == ["+f1", "-f1", "+f10", "-f10"]


def test_green_tap_latches_and_switches_off_orange(pad):
    cp, kb = pad
    tap_mod(cp, ORANGE)
    tap_mod(cp, GREEN)                      # green replaces the orange latch
    assert cp.leds["green"] is True and cp.leds["orange"] is False
    tap(cp, Q)
    tap(cp, Q)
    assert kb.out == ["'!", "+q", "-q"]
    tap_mod(cp, GREEN)
    tap_mod(cp, GREEN)                      # tapping again un-latches
    tap(cp, Q)
    assert kb.out[-2:] == ["+q", "-q"]


def test_shift_with_text_layer_uppercases(pad):
    cp, kb = pad
    cp.packet(SHIFT | ORANGE, 0, 0)
    tap(cp, 0x24, SHIFT | ORANGE)           # orange + R = $ (no case)
    tap(cp, 0x26, SHIFT | ORANGE)           # orange + W = å -> Å
    assert kb.out == ["'$", "'Å"]


def test_shift_never_turns_one_symbol_into_two_or_another_script(pad):
    """'ß'.upper() is 'SS' and 'µ'.upper() is Greek capital Mu: neither is what the key shows."""
    cp, kb = pad
    cp.packet(SHIFT | ORANGE, 0, 0)
    tap(cp, S, SHIFT | ORANGE)
    tap(cp, M, SHIFT | ORANGE)
    assert kb.out == ["'ß", "'µ"]


def test_people_tap_is_windows_key(pad):
    cp, kb = pad
    tap_mod(cp, PEOPLE)
    assert kb.out == ["+lwin", "-lwin"]


def test_people_hold_plus_key_is_windows_shortcut(pad):
    cp, kb = pad
    cp.packet(PEOPLE, 0, 0)
    tap(cp, 0x72, PEOPLE)                   # L
    cp.packet(0, 0, 0)
    assert kb.out == ["+lwin", "+l", "-l", "-lwin"]
    assert ("people", True) in cp.leds_log


def test_people_key_can_be_unbound(cfg):
    cfg["people_key"] = "nonexistent"
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None)
    tap_mod(cp, PEOPLE)
    assert kb.out == []


def test_two_keys_rollover(pad):
    cp, kb = pad
    cp.packet(0, Q, 0)
    cp.packet(0, Q, A)
    cp.packet(0, A, 0)
    cp.packet(0, 0, 0)
    assert kb.out == ["+q", "+a", "-q", "-a"]


def test_held_key_repeats(cfg):
    cfg["options"].update(repeat_delay_ms=30, repeat_interval_ms=10)
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None)
    cp.packet(0, Q, 0)
    deadline = time.monotonic() + 0.2
    while time.monotonic() < deadline:
        cp.tick()
        time.sleep(0.002)
    cp.packet(0, 0, 0)
    assert kb.out.count("+q") >= 4 and kb.out[-1] == "-q"


def test_repeat_of_shifted_key_does_not_resend_shift(cfg):
    cfg["options"].update(repeat_delay_ms=1, repeat_interval_ms=1)
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None)
    cp.packet(SHIFT, Q, 0)
    time.sleep(0.05)                        # Windows' monotonic clock ticks every ~15 ms
    cp.tick()
    assert kb.out == ["+shift", "+q", "+q"]


def test_green_orange_combo_calls_back_and_does_not_latch(cfg):
    calls = []
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None, on_combo=lambda: calls.append(1))
    cp.packet(GREEN, 0, 0)
    cp.packet(GREEN | ORANGE, 0, 0)
    cp.packet(0, 0, 0)
    tap(cp, Q)
    assert calls == [1] and kb.out == ["+q", "-q"]


def test_unknown_scancode_is_ignored(pad):
    cp, kb = pad
    tap(cp, 0x7E)
    assert kb.out == []


def test_bad_keymap_entry_does_not_crash(cfg):
    """A typo in the keymap must not kill the chatpad: that key is skipped and the rest keep working."""
    cfg["base"]["q"] = "nosuchkey"
    cfg["green"]["w"] = "vk:nosuchkey"
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None)
    tap(cp, Q)
    tap(cp, 0x26, GREEN)
    tap(cp, A)
    assert kb.out == ["+a", "-a"]


def test_learn_mode_prints_instead_of_typing(cfg, capsys):
    kb = FakeKB()
    cp = Chatpad(cfg, kb, lambda *a: None, learn=True)
    tap(cp, Q)
    cp.packet(GREEN | ORANGE, 0, 0)
    cp.packet(0, 0, 0)
    tap_mod(cp, PEOPLE)
    out = capsys.readouterr().out
    assert kb.out == [] and "key 'q'" in out and "combo" in out and "modifier people" in out


def test_reset_releases_everything(pad):
    cp, kb = pad
    cp.packet(PEOPLE, Q, 0)
    cp.reset()
    assert kb.out == ["+lwin", "+q", "-q", "-lwin"] and kb.released_all == 1
    assert cp.prev_keys == set() and not cp.mods["people"].held
