"""Mouse mode (mouse.py): sticks -> pointer/scroll, buttons -> clicks and keys."""
import time

import pytest

from chatpad360.inject import VK
from chatpad360.mouse import MouseMode
from conftest import FakeKB, FakeMouse, pad_report, wait_for

UP, DOWN, LEFT, RIGHT, START, BACK, LSTICK, RSTICK = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80
LB, RB, GUIDE, A, B, X, Y = 0x01, 0x02, 0x04, 0x10, 0x20, 0x40, 0x80


@pytest.fixture
def mm():
    kb, mouse, sas = FakeKB(), FakeMouse(), []
    m = MouseMode(mouse, {"repeat_delay_ms": 60, "repeat_interval_ms": 20}, keyboard=kb, vk_table=VK,
                  on_sas=lambda: sas.append(1))
    m.kb_rec, m.mouse_rec, m.sas = kb, mouse, sas
    m.set_enabled(True)
    yield m
    m.close()


def press(m, **kw):
    m.report(pad_report(**kw))
    m.report(pad_report())


def test_ignored_while_disabled(mm):
    mm.set_enabled(False)
    mm.kb_rec.out.clear()
    mm.report(pad_report(b3=X | RB))
    assert mm.kb_rec.out == [] and ("left", True) not in mm.mouse_rec.btn


def test_sticks_move_and_scroll(mm):
    mm.report(pad_report(lx=32767, ly=32767, ry=32767, rx=-32767))
    time.sleep(0.25)
    mm.report(pad_report())
    assert mm.mouse_rec.moves[0] > 200 and mm.mouse_rec.moves[1] < -200     # right and up
    assert mm.mouse_rec.wheels >= 240 and mm.mouse_rec.wheels % 120 == 0    # whole notches
    assert mm.mouse_rec.hwheels <= -240


def test_smooth_scroll_sends_partial_steps():
    mouse = FakeMouse()
    m = MouseMode(mouse, {"smooth_scroll": True, "scroll_speed": 100})
    m.set_enabled(True)
    m.report(pad_report(ry=32767))
    time.sleep(0.15)
    m.close()
    assert 0 < mouse.wheels and mouse.wheels % 120 != 0


def test_deadzone_and_curve():
    m = MouseMode(FakeMouse())
    try:
        assert m._shape(5000) == 0.0
        assert 0 < m._shape(20000) < 1
        assert m._shape(-32767) == -1.0
    finally:
        m.close()


def test_shoulder_buttons_click(mm):
    press(mm, b3=RB)
    press(mm, b3=LB)
    btn = [e for e in mm.mouse_rec.btn if e[1] or e in (("left", False), ("right", False))]
    assert ("left", True) in btn and ("right", True) in btn


def test_x_and_y_are_ctrl_and_alt_and_do_not_repeat(mm):
    mm.report(pad_report(b3=X))
    time.sleep(0.15)
    mm.report(pad_report())
    mm.report(pad_report(b3=Y))
    time.sleep(0.15)
    mm.report(pad_report())
    assert mm.kb_rec.out == ["+ctrl", "-ctrl", "+alt", "-alt"]


def test_a_b_back_and_dpad(mm):
    for b2, b3 in ((0, A), (0, B), (BACK, 0), (UP, 0), (DOWN, 0), (LEFT, 0), (RIGHT, 0)):
        press(mm, b2=b2, b3=b3)
    assert mm.kb_rec.out == ["+enter", "-enter", "+escape", "-escape", "+tab", "-tab",
                             "+up", "-up", "+down", "-down", "+left", "-left", "+right", "-right"]


def test_held_key_repeats_until_released(mm):
    mm.report(pad_report(b2=DOWN))
    assert wait_for(lambda: mm.kb_rec.out.count("+down") >= 3)
    mm.report(pad_report())
    n = len(mm.kb_rec.out)
    time.sleep(0.1)
    assert mm.kb_rec.out[-1] == "-down" and len(mm.kb_rec.out) == n


def test_start_is_ctrl_alt_delete(mm):
    press(mm, b2=START)
    assert wait_for(lambda: mm.sas == [1])
    assert mm.kb_rec.out == []


def test_stick_clicks(mm):
    press(mm, b2=RSTICK)
    assert [e for e in mm.mouse_rec.btn if e[0] == "middle"] == [("middle", True), ("middle", False)]
    press(mm, b2=LSTICK)
    assert mm.kb_rec.out == ["+lwin", "+tab", "-tab", "-lwin"]     # combo: in order, released in reverse


def test_left_trigger_show_desktop_with_hysteresis(mm):
    for v in (0, 100, 140, 100, 70, 140, 30, 0):
        mm.report(pad_report(lt=v))
    assert mm.kb_rec.out == ["+lwin", "+d", "-d", "-lwin"]


def test_custom_buttons_and_bad_entries(capsys):
    kb, mouse = FakeKB(), FakeMouse()
    m = MouseMode(mouse, {"buttons": {"guide": "left_click", "right_trigger": "ctrl+c", "a": "nosuchkey",
                                      "nosuchbutton": "enter", "b": ""}}, keyboard=kb, vk_table=VK)
    m.set_enabled(True)
    press(m, b3=GUIDE)
    press(m, rt=255)
    press(m, b3=A | B)
    m.close()
    assert ("left", True) in mouse.btn and kb.out == ["+ctrl", "+c", "-c", "-ctrl"]
    out = capsys.readouterr().out
    assert "unknown controller button 'nosuchbutton'" in out and "unknown key 'nosuchkey'" in out


def test_without_keyboard_buttons_only_click():
    mouse = FakeMouse()
    m = MouseMode(mouse)
    m.set_enabled(True)
    press(m, b3=X)
    press(m, b2=RSTICK)
    m.close()
    assert ("middle", True) in mouse.btn


def test_leaving_mouse_mode_releases_everything(mm):
    mm.report(pad_report(b3=X | RB, b2=DOWN))
    mm.set_enabled(False)
    assert mm.held == set() and mm.repeat is None
    assert mm.kb_rec.released_all >= 1 and mm.mouse_rec.released >= 1
