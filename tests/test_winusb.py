"""WinUSB switching (winusb.py). Windows' device APIs are replaced by fakes: no real device is changed."""
import ctypes
import types

import pytest

from chatpad360 import winusb
from conftest import fast_time

PAD = r"USB\VID_045E&PID_028E\04334BE"
VIRTUAL = r"USB\VID_045E&PID_028E\01"


def _set(ref, value):
    """Write through a ctypes byref() argument, as a real DLL would."""
    ref._obj.value = value


class FakeSetupApi:
    def __init__(self, ok=True, drivers=("WinUsb Device",), props=None):
        self.ok, self.drivers, self.props = ok, list(drivers), props or {}
        self.calls = []

    def __getattr__(self, name):
        impl = getattr(type(self), "_" + name, None)

        def call(*a):
            self.calls.append(name)
            return impl(self, *a) if impl else (1 if self.ok else 0)
        return call

    def _SetupDiCreateDeviceInfoList(self, *a):
        return 5 if self.ok else winusb.INVALID_HANDLE

    def _SetupDiEnumDriverInfoW(self, h, dev, kind, i, dref):
        if i >= len(self.drivers):
            return 0
        dref._obj.Description = self.drivers[i]
        return 1

    def _SetupDiGetDeviceRegistryPropertyW(self, h, dev, prop, tref, buf, size, n):
        if prop not in self.props:
            return 0
        v = self.props[prop]
        if isinstance(v, int):
            _set(tref, 4)
            ctypes.memmove(buf, v.to_bytes(4, "little"), 4)
        else:
            _set(tref, 1)
            data = ctypes.create_unicode_buffer(v)
            ctypes.memmove(buf, data, ctypes.sizeof(data))
        return 1


class FakeCfgMgr:
    def __init__(self, parent="USB\\VID_2109&PID_2813\\8&1", ok=True, problem=0):
        self.parent, self.ok, self.problem = parent, ok, problem

    def CM_Get_Parent(self, pref, devinst, flags):
        _set(pref, 7)
        return 0 if self.ok else 13

    def CM_Get_Device_IDW(self, parent, buf, size, flags):
        buf.value = self.parent
        return 0

    def CM_Get_DevNode_Status(self, st, prob, devinst, flags):
        _set(prob, self.problem)
        return 0


def test_real_device_enumeration_is_read_only():
    """The real SetupAPI enumeration runs (read-only) and never reports ViGEm's virtual pad."""
    for iid in winusb.find_controllers():
        assert not iid.upper().endswith("\\01")
    assert isinstance(winusb.status(), list)


def test_devices_handles_an_invalid_set(monkeypatch):
    monkeypatch.setattr(winusb, "setupapi", types.SimpleNamespace(SetupDiGetClassDevsW=lambda *a: winusb.INVALID_HANDLE))
    assert list(winusb._devices()) == []


def test_devices_enumerates_and_cleans_up(monkeypatch):
    destroyed = []

    def enum(h, i, dref):
        return 1 if i < 2 else 0

    def get_id(h, dref, buf, size, n):
        if buf is None:
            return 0
        buf.value = f"USB\\DEV{len(destroyed)}"
        return 1
    api = types.SimpleNamespace(SetupDiGetClassDevsW=lambda *a: 9, SetupDiEnumDeviceInfo=enum,
                                SetupDiGetDeviceInstanceIdW=get_id, SetupDiDestroyDeviceInfoList=destroyed.append)
    monkeypatch.setattr(winusb, "setupapi", api)
    assert [i for i, d, h in winusb._devices()] == ["USB\\DEV0", "USB\\DEV0"] and destroyed == [9]


def test_find_controllers_skips_the_virtual_pad(monkeypatch):
    """ViGEm's virtual X360 pad has the same USB ID. Switching *it* to WinUSB would break the virtual gamepad."""
    parents = {PAD: "USB\\VID_2109&PID_2813\\8&1", VIRTUAL: "ROOT\\SYSTEM\\0003", r"USB\VID_1234&PID_5678\X": "USB\\HUB"}
    devs = [(iid, types.SimpleNamespace(iid=iid), None) for iid in [*parents, r"USB\VID_045E&PID_028E&IG_00\Y"]]
    monkeypatch.setattr(winusb, "_devices", lambda: iter(devs))
    monkeypatch.setattr(winusb, "_parent_id", lambda d: parents.get(d.iid))
    assert winusb.find_controllers() == [PAD]


def test_reg_prop_and_parent_id(monkeypatch):
    monkeypatch.setattr(winusb, "setupapi", FakeSetupApi(props={winusb.SPDRP_SERVICE: "WINUSB", winusb.SPDRP_ADDRESS: 4}))
    dev = winusb.SP_DEVINFO_DATA()
    assert winusb._reg_prop(1, dev, winusb.SPDRP_SERVICE) == "WINUSB"
    assert winusb._reg_prop(1, dev, winusb.SPDRP_ADDRESS) == 4
    assert winusb._reg_prop(1, dev, 0x99) is None
    monkeypatch.setattr(winusb, "cfgmgr", FakeCfgMgr())
    assert winusb._parent_id(dev) == "USB\\VID_2109&PID_2813\\8&1"
    monkeypatch.setattr(winusb, "cfgmgr", FakeCfgMgr(ok=False))
    assert winusb._parent_id(dev) is None


def test_info_and_driver_of(monkeypatch):
    monkeypatch.setattr(winusb, "_devices", lambda: iter([(PAD, winusb.SP_DEVINFO_DATA(), 1)]))
    monkeypatch.setattr(winusb, "setupapi", FakeSetupApi(props={winusb.SPDRP_SERVICE: "WINUSB", winusb.SPDRP_ADDRESS: 4}))
    monkeypatch.setattr(winusb, "cfgmgr", FakeCfgMgr(problem=0))
    info = winusb._info(PAD.lower())
    assert info == {"service": "WINUSB", "address": 4, "parent": "USB\\VID_2109&PID_2813\\8&1", "problem": 0}
    assert winusb.driver_of(PAD) == "WINUSB" and winusb.driver_of("USB\\OTHER") == ""
    monkeypatch.setattr(winusb, "find_controllers", lambda: [PAD])
    assert winusb.status() == [(PAD, "WINUSB")]


def test_open_device_sets_class_when_asked(monkeypatch):
    api = FakeSetupApi()
    monkeypatch.setattr(winusb, "setupapi", api)
    h, dev = winusb._open_device(PAD, set_usbdevice_class=True)
    assert h == 5 and "SetupDiSetDeviceRegistryPropertyW" in api.calls
    api.ok = False
    with pytest.raises(winusb.SwapError):
        winusb._open_device(PAD)


def test_winusb_nodes(monkeypatch):
    monkeypatch.setattr(winusb, "setupapi", FakeSetupApi(drivers=("WinUsb Device", "Other")))
    nodes = winusb._winusb_nodes(5, winusb.SP_DEVINFO_DATA())
    assert [n.Description for n in nodes] == ["WinUsb Device", "Other"]


@pytest.fixture
def swap(monkeypatch):
    s = types.SimpleNamespace(cycled=[], installed=[], reboot=0, infos=[], drivers=["xusb22"], nodes=[["WinUsb Device"]])
    monkeypatch.setattr(winusb, "time", fast_time())
    monkeypatch.setattr(winusb, "driver_of", lambda iid: s.drivers.pop(0) if len(s.drivers) > 1 else s.drivers[0])
    monkeypatch.setattr(winusb, "_open_device", lambda iid, cls=False: (5, winusb.SP_DEVINFO_DATA()))

    def nodes(h, dev):
        names = s.nodes.pop(0) if len(s.nodes) > 1 else s.nodes[0]
        out = []
        for n in names:
            d = winusb.SP_DRVINFO_DATA_V2_W()
            d.Description = n
            out.append(d)
        return out
    monkeypatch.setattr(winusb, "_winusb_nodes", nodes)
    monkeypatch.setattr(winusb, "setupapi", FakeSetupApi())

    def di_install(hwnd, h, dev, drv, flags, rref):
        s.installed.append(drv._obj.Description)
        _set(rref, s.reboot)
        return 1
    monkeypatch.setattr(winusb, "newdev", types.SimpleNamespace(DiInstallDevice=di_install))
    monkeypatch.setattr(winusb, "cycle_port", lambda iid: s.cycled.append(iid))
    monkeypatch.setattr(winusb, "_info", lambda iid: s.infos.pop(0) if s.infos else None)
    return s


def test_install_winusb_already(swap):
    swap.drivers = ["WINUSB"]
    assert winusb.install_winusb(PAD) == "already on WinUSB" and swap.installed == []


def test_install_winusb_without_reboot(swap):
    assert winusb.install_winusb(PAD) == "switched to WinUSB"
    assert swap.installed == ["WinUsb Device"] and swap.cycled == []


def test_install_winusb_sets_class_when_no_driver_found_first(swap):
    swap.nodes = [["Other"], ["WinUsb Device"]]
    assert winusb.install_winusb(PAD) == "switched to WinUSB"


def test_install_winusb_no_driver_at_all(swap):
    swap.nodes = [[]]
    with pytest.raises(winusb.SwapError):
        winusb.install_winusb(PAD)


def test_install_winusb_cycles_port_instead_of_reboot(swap):
    swap.reboot = 1
    swap.infos = [{"service": "xusb22", "problem": 0}, {"service": "WinUSB", "problem": 0}]
    assert winusb.install_winusb(PAD) == "switched to WinUSB" and swap.cycled == [PAD] and swap.infos == []


def test_install_winusb_port_cycle_fails(swap, monkeypatch):
    swap.reboot = 1

    def fail(iid):
        raise winusb.SwapError("no hub")
    monkeypatch.setattr(winusb, "cycle_port", fail)
    assert "unplug and replug" in winusb.install_winusb(PAD)


class FakeK32:
    def __init__(self, handle=10, ok=True):
        self.handle, self.ok, self.closed, self.ioctl = handle, ok, [], []

    def CreateFileW(self, path, *a):
        self.path = path
        return self.handle

    def DeviceIoControl(self, h, code, inp, *a):
        self.ioctl.append((h, code, inp._obj.ConnectionIndex))
        return 1 if self.ok else 0

    def CloseHandle(self, h):
        self.closed.append(h)


def test_cycle_port(monkeypatch):
    k = FakeK32()
    monkeypatch.setattr(winusb, "k32", k)
    monkeypatch.setattr(winusb, "_info", lambda iid: {"parent": "USB\\VID_2109&PID_2813\\8&1", "address": 4})
    winusb.cycle_port(PAD)
    assert k.path == "\\\\?\\USB#VID_2109&PID_2813#8&1#" + winusb.GUID_DEVINTERFACE_USB_HUB
    assert k.ioctl == [(10, winusb.IOCTL_USB_HUB_CYCLE_PORT, 4)] and k.closed == [10]
    k.ok = False
    with pytest.raises(winusb.SwapError):
        winusb.cycle_port(PAD)
    assert k.closed == [10, 10]                        # handle closed even on failure


def test_cycle_port_errors(monkeypatch):
    monkeypatch.setattr(winusb, "_info", lambda iid: None)
    with pytest.raises(winusb.SwapError):
        winusb.cycle_port(PAD)
    monkeypatch.setattr(winusb, "_info", lambda iid: {"parent": "USB\\HUB", "address": 4})
    monkeypatch.setattr(winusb, "k32", FakeK32(handle=winusb.wt.HANDLE(-1).value))
    with pytest.raises(winusb.SwapError):
        winusb.cycle_port(PAD)


def test_revert(monkeypatch):
    ran = []
    monkeypatch.setattr(winusb, "subprocess", types.SimpleNamespace(run=lambda cmd, **kw: ran.append(cmd)))
    monkeypatch.setattr(winusb, "time", fast_time())
    drivers = ["WINUSB", "xusb22"]
    monkeypatch.setattr(winusb, "driver_of", lambda iid: drivers.pop(0) if len(drivers) > 1 else drivers[0])
    assert "xusb22" in winusb.revert(PAD)
    assert ran == [["pnputil", "/remove-device", PAD], ["pnputil", "/scan-devices"]]
    drivers[:] = [""]
    assert "unplug and replug" in winusb.revert(PAD)
