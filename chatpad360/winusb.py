"""Switch the wired Xbox 360 controller between Microsoft's xusb22 driver and WinUSB.

Uses only Windows' own, Microsoft-signed winusb.inf - no self-signed certificates, no Zadig.
All changing functions need administrator rights.

Why: xusb22 owns the whole USB device but only exposes the gamepad (interface 0). The chatpad
talks on interface 2, which only becomes reachable once the device is on WinUSB.
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import time

from .log import log

HWID_PREFIX = r"USB\VID_045E&PID_028E"
WINUSB_INF = r"C:\Windows\INF\winusb.inf"
USBDEVICE_CLASS = "{88BAE032-5A81-49F0-BC3D-A4FF138216D6}"

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
newdev = ctypes.WinDLL("newdev", use_last_error=True)
cfgmgr = ctypes.WinDLL("cfgmgr32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", GUID), ("DevInst", wt.DWORD), ("Reserved", ctypes.c_void_p)]


class SP_DEVINSTALL_PARAMS_W(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("Flags", wt.DWORD), ("FlagsEx", wt.DWORD), ("hwndParent", wt.HWND),
        ("InstallMsgHandler", ctypes.c_void_p), ("InstallMsgHandlerContext", ctypes.c_void_p),
        ("FileQueue", ctypes.c_void_p), ("ClassInstallReserved", ctypes.c_void_p),
        ("Reserved", wt.DWORD), ("DriverPath", wt.WCHAR * 260),
    ]


class SP_DRVINFO_DATA_V2_W(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("DriverType", wt.DWORD), ("Reserved", ctypes.c_void_p),
        ("Description", wt.WCHAR * 256), ("MfgName", wt.WCHAR * 256), ("ProviderName", wt.WCHAR * 256),
        ("DriverDate", wt.FILETIME), ("DriverVersion", ctypes.c_ulonglong),
    ]


class USB_CYCLE_PORT_PARAMS(ctypes.Structure):
    _fields_ = [("ConnectionIndex", wt.ULONG), ("StatusReturned", wt.ULONG)]


DI_ENUMSINGLEINF = 0x00010000
DI_FLAGSEX_ALLOWEXCLUDEDDRVS = 0x00000800
SPDIT_CLASSDRIVER = 1
SPDRP_CLASSGUID = 0x08
INVALID_HANDLE = ctypes.c_void_p(-1).value
IOCTL_USB_HUB_CYCLE_PORT = 0x220444
GUID_DEVINTERFACE_USB_HUB = "{f18a0e88-c30c-11d0-8815-00a0c906bed8}"

setupapi.SetupDiCreateDeviceInfoList.restype = ctypes.c_void_p
setupapi.SetupDiCreateDeviceInfoList.argtypes = [ctypes.POINTER(GUID), wt.HWND]
setupapi.SetupDiOpenDeviceInfoW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, wt.HWND, wt.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
setupapi.SetupDiGetDeviceInstallParamsW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), ctypes.POINTER(SP_DEVINSTALL_PARAMS_W)]
setupapi.SetupDiSetDeviceInstallParamsW.argtypes = setupapi.SetupDiGetDeviceInstallParamsW.argtypes
setupapi.SetupDiBuildDriverInfoList.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.DWORD]
setupapi.SetupDiEnumDriverInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.DWORD, wt.DWORD, ctypes.POINTER(SP_DRVINFO_DATA_V2_W)]
setupapi.SetupDiSetSelectedDriverW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), ctypes.POINTER(SP_DRVINFO_DATA_V2_W)]
setupapi.SetupDiSetDeviceRegistryPropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.DWORD, ctypes.c_void_p, wt.DWORD]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
setupapi.SetupDiClassGuidsFromNameW.argtypes = [wt.LPCWSTR, ctypes.POINTER(GUID), wt.DWORD, ctypes.POINTER(wt.DWORD)]
newdev.DiInstallDevice.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), ctypes.POINTER(SP_DRVINFO_DATA_V2_W), wt.DWORD, ctypes.POINTER(wt.BOOL)]
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
k32.CloseHandle.argtypes = [wt.HANDLE]


class SwapError(Exception):
    pass


def _check(ok, what):
    if not ok:
        err = ctypes.get_last_error()
        raise SwapError(f"{what} failed: {ctypes.FormatError(err)} ({err})")


DIGCF_PRESENT, DIGCF_ALLCLASSES = 0x2, 0x4
SPDRP_SERVICE, SPDRP_ADDRESS = 0x04, 0x1C
CR_SUCCESS = 0
setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, wt.HWND, wt.DWORD]
setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.LPWSTR, wt.DWORD, ctypes.POINTER(wt.DWORD)]
setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
cfgmgr.CM_Get_Parent.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, wt.ULONG]
cfgmgr.CM_Get_Device_IDW.argtypes = [wt.DWORD, wt.LPWSTR, wt.ULONG, wt.ULONG]
cfgmgr.CM_Get_DevNode_Status.argtypes = [ctypes.POINTER(wt.ULONG), ctypes.POINTER(wt.ULONG), wt.DWORD, wt.ULONG]


def _devices():
    """Yield (instance_id, SP_DEVINFO_DATA, set_handle) for present USB devices; caller must not keep them."""
    h = setupapi.SetupDiGetClassDevsW(None, "USB", None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if h in (None, INVALID_HANDLE):
        return
    try:
        i = 0
        while True:
            dev = SP_DEVINFO_DATA(cbSize=ctypes.sizeof(SP_DEVINFO_DATA))
            if not setupapi.SetupDiEnumDeviceInfo(h, i, ctypes.byref(dev)):
                break
            i += 1
            buf = ctypes.create_unicode_buffer(512)
            if setupapi.SetupDiGetDeviceInstanceIdW(h, ctypes.byref(dev), buf, 512, None):
                yield buf.value, dev, h
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(h)


def _reg_prop(h, dev, prop):
    buf = ctypes.create_string_buffer(1024)
    t = wt.DWORD()
    if not setupapi.SetupDiGetDeviceRegistryPropertyW(h, ctypes.byref(dev), prop, ctypes.byref(t), buf, 1024, None):
        return None
    if t.value == 4:  # REG_DWORD
        return int.from_bytes(buf.raw[:4], "little")
    return ctypes.wstring_at(ctypes.addressof(buf))


def _parent_id(dev):
    parent = wt.DWORD()
    if cfgmgr.CM_Get_Parent(ctypes.byref(parent), dev.DevInst, 0) != CR_SUCCESS:
        return None
    b = ctypes.create_unicode_buffer(512)
    return b.value if cfgmgr.CM_Get_Device_IDW(parent.value, b, 512, 0) == CR_SUCCESS else None


def find_controllers():
    """Instance ids of connected *physical* wired Xbox 360 controllers (the composite parent, not IG_xx children).

    ViGEm's virtual Xbox 360 controller uses the same USB ID, but hangs off ROOT\\SYSTEM\\... instead of a
    USB hub. It must never be touched (switching it to WinUSB would break the virtual gamepad).
    """
    pre = HWID_PREFIX.upper() + "\\"
    return [iid for iid, dev, _ in _devices()
            if iid.upper().startswith(pre) and (_parent_id(dev) or "").upper().startswith("USB\\")]


def _info(iid):
    for i, dev, h in _devices():
        if i.upper() == iid.upper():
            pid = _parent_id(dev)
            st, prob = wt.ULONG(), wt.ULONG()
            ok = cfgmgr.CM_Get_DevNode_Status(ctypes.byref(st), ctypes.byref(prob), dev.DevInst, 0) == CR_SUCCESS
            return {"service": _reg_prop(h, dev, SPDRP_SERVICE) or "", "address": _reg_prop(h, dev, SPDRP_ADDRESS),
                    "parent": pid, "problem": prob.value if ok else None}
    return None


def driver_of(iid):
    info = _info(iid)
    return info["service"] if info else ""


def status():
    """[(instance_id, driver_service)] for every connected controller."""
    return [(iid, driver_of(iid)) for iid in find_controllers()]


def _open_device(iid, set_usbdevice_class=False):
    h = setupapi.SetupDiCreateDeviceInfoList(None, None)
    if h in (None, INVALID_HANDLE):
        _check(False, "SetupDiCreateDeviceInfoList")
    dev = SP_DEVINFO_DATA(cbSize=ctypes.sizeof(SP_DEVINFO_DATA))
    _check(setupapi.SetupDiOpenDeviceInfoW(h, iid, None, 0, ctypes.byref(dev)), "SetupDiOpenDeviceInfo")
    if set_usbdevice_class:
        # Driver lists are built per device class and winusb.inf is class USBDevice.
        g, n = GUID(), wt.DWORD()
        _check(setupapi.SetupDiClassGuidsFromNameW("USBDevice", ctypes.byref(g), 1, ctypes.byref(n)), "ClassGuidsFromName")
        s = ctypes.create_unicode_buffer(USBDEVICE_CLASS)
        _check(setupapi.SetupDiSetDeviceRegistryPropertyW(h, ctypes.byref(dev), SPDRP_CLASSGUID, s, ctypes.sizeof(s)), "SetClassGuid")
        dev.ClassGuid = g
    return h, dev


def _winusb_nodes(h, dev):
    params = SP_DEVINSTALL_PARAMS_W(cbSize=ctypes.sizeof(SP_DEVINSTALL_PARAMS_W))
    _check(setupapi.SetupDiGetDeviceInstallParamsW(h, ctypes.byref(dev), ctypes.byref(params)), "GetDeviceInstallParams")
    params.Flags |= DI_ENUMSINGLEINF
    params.FlagsEx |= DI_FLAGSEX_ALLOWEXCLUDEDDRVS
    params.DriverPath = WINUSB_INF
    _check(setupapi.SetupDiSetDeviceInstallParamsW(h, ctypes.byref(dev), ctypes.byref(params)), "SetDeviceInstallParams")
    _check(setupapi.SetupDiBuildDriverInfoList(h, ctypes.byref(dev), SPDIT_CLASSDRIVER), "BuildDriverInfoList")
    nodes, i = [], 0
    while True:
        d = SP_DRVINFO_DATA_V2_W(cbSize=ctypes.sizeof(SP_DRVINFO_DATA_V2_W))
        if not setupapi.SetupDiEnumDriverInfoW(h, ctypes.byref(dev), SPDIT_CLASSDRIVER, i, ctypes.byref(d)):
            break
        nodes.append(d)
        i += 1
    return nodes


def cycle_port(iid):
    """Software unplug/replug of the USB port the device is on (so a new driver loads without a reboot)."""
    info = _info(iid)
    if not info or not info["parent"] or not info["address"]:
        raise SwapError("cannot find the controller's USB hub/port")
    parent, port = info["parent"], info["address"]
    hub_path = "\\\\?\\" + parent.replace("\\", "#") + "#" + GUID_DEVINTERFACE_USB_HUB
    h = k32.CreateFileW(hub_path, 0x40000000, 0x2, None, 3, 0, None)  # GENERIC_WRITE, FILE_SHARE_WRITE, OPEN_EXISTING
    if h == wt.HANDLE(-1).value or not h:
        raise SwapError(f"cannot open USB hub {hub_path}: {ctypes.FormatError(ctypes.get_last_error())}")
    try:
        p, n = USB_CYCLE_PORT_PARAMS(port, 0), wt.DWORD()
        _check(k32.DeviceIoControl(h, IOCTL_USB_HUB_CYCLE_PORT, ctypes.byref(p), ctypes.sizeof(p),
                                   ctypes.byref(p), ctypes.sizeof(p), ctypes.byref(n), None), "cycle USB port")
    finally:
        k32.CloseHandle(h)


def install_winusb(iid):
    """Put one controller on WinUSB. Returns a short description of what happened."""
    if driver_of(iid).lower() == "winusb":
        return "already on WinUSB"
    for set_class in (False, True):
        h, dev = _open_device(iid, set_class)
        try:
            nodes = [d for d in _winusb_nodes(h, dev) if d.Description.lower().startswith("winusb device")]
            if not nodes:
                continue
            d = nodes[0]
            _check(setupapi.SetupDiSetSelectedDriverW(h, ctypes.byref(dev), ctypes.byref(d)), "SetSelectedDriver")
            reboot = wt.BOOL()
            _check(newdev.DiInstallDevice(None, h, ctypes.byref(dev), ctypes.byref(d), 0, ctypes.byref(reboot)), "DiInstallDevice")
            break
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(h)
    else:
        raise SwapError("could not find the 'WinUsb Device' driver in winusb.inf")
    if reboot.value:
        log("Windows wants a restart to load the driver; power-cycling the USB port instead")
        try:
            cycle_port(iid)
        except SwapError as e:
            return f"installed; unplug and replug the controller to finish ({e})"
        for _ in range(20):
            time.sleep(0.5)
            info = _info(iid)
            if info and info["service"].lower() == "winusb" and info["problem"] == 0:
                break
    return "switched to WinUSB"


def revert(iid):
    """Back to Microsoft's xusb22: remove the device and let Windows pick its normal driver again."""
    subprocess.run(["pnputil", "/remove-device", iid], capture_output=True, creationflags=0x08000000)
    subprocess.run(["pnputil", "/scan-devices"], capture_output=True, creationflags=0x08000000)
    for _ in range(20):
        time.sleep(0.5)
        if driver_of(iid).lower() == "xusb22":
            return "back on xusb22 (Microsoft's driver)"
    return f"driver is now {driver_of(iid) or 'unknown'} - unplug and replug the controller if it doesn't work"
