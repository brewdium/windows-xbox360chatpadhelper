"""Swap the wired Xbox 360 controller between Microsoft's xusb22 driver and WinUSB.

Uses only Windows' own, Microsoft-signed winusb.inf - no self-signed certificates.
Must run from an elevated (administrator) prompt.

    python driver_swap.py status     show which driver the controller uses
    python driver_swap.py probe      list the WinUSB driver nodes that would be used (no changes)
    python driver_swap.py winusb     install WinUSB on the controller (needed by chatpad driver)
    python driver_swap.py revert     go back to Microsoft's xusb22 driver
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys

HWID = "VID_045E&PID_028E"
WINUSB_INF = r"C:\Windows\INF\winusb.inf"

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
newdev = ctypes.WinDLL("newdev", use_last_error=True)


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


DI_ENUMSINGLEINF = 0x00010000
DI_FLAGSEX_ALLOWEXCLUDEDDRVS = 0x00000800
SPDIT_CLASSDRIVER = 1
INVALID_HANDLE = ctypes.c_void_p(-1).value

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


def check(ok, what):
    if not ok:
        raise OSError(ctypes.get_last_error(), f"{what} failed: {ctypes.FormatError(ctypes.get_last_error())}")


def ps(cmd):
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.strip()


def find_instance_id():
    """Instance id of the composite parent device (not the IG_00 child)."""
    out = ps(
        "Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^USB\\\\" + HWID.replace("&", "&")
        + "\\\\' } | ForEach-Object { $_.InstanceId }"
    )
    ids = [l for l in out.splitlines() if l.strip()]
    if not ids:
        sys.exit("Controller not found - is it plugged in?")
    if len(ids) > 1:
        print("Several controllers found, using the first:", ids)
    return ids[0]


def status():
    iid = find_instance_id()
    svc = ps(f"(Get-PnpDeviceProperty -InstanceId '{iid}' -KeyName DEVPKEY_Device_Service).Data")
    print(f"{iid}\n  driver service: {svc}")
    return iid, svc


def winusb_nodes(h, dev):
    params = SP_DEVINSTALL_PARAMS_W(cbSize=ctypes.sizeof(SP_DEVINSTALL_PARAMS_W))
    check(setupapi.SetupDiGetDeviceInstallParamsW(h, ctypes.byref(dev), ctypes.byref(params)), "GetDeviceInstallParams")
    params.Flags |= DI_ENUMSINGLEINF
    params.FlagsEx |= DI_FLAGSEX_ALLOWEXCLUDEDDRVS
    params.DriverPath = WINUSB_INF
    check(setupapi.SetupDiSetDeviceInstallParamsW(h, ctypes.byref(dev), ctypes.byref(params)), "SetDeviceInstallParams")
    check(setupapi.SetupDiBuildDriverInfoList(h, ctypes.byref(dev), SPDIT_CLASSDRIVER), "BuildDriverInfoList")
    nodes, i = [], 0
    while True:
        d = SP_DRVINFO_DATA_V2_W(cbSize=ctypes.sizeof(SP_DRVINFO_DATA_V2_W))
        if not setupapi.SetupDiEnumDriverInfoW(h, ctypes.byref(dev), SPDIT_CLASSDRIVER, i, ctypes.byref(d)):
            break
        nodes.append(d)
        i += 1
    return nodes


def open_device(iid, set_usbdevice_class=False):
    h = setupapi.SetupDiCreateDeviceInfoList(None, None)
    if h in (None, INVALID_HANDLE):
        check(False, "CreateDeviceInfoList")
    dev = SP_DEVINFO_DATA(cbSize=ctypes.sizeof(SP_DEVINFO_DATA))
    check(setupapi.SetupDiOpenDeviceInfoW(h, iid, None, 0, ctypes.byref(dev)), "OpenDeviceInfo")
    if set_usbdevice_class:
        # The driver list is built per device class; winusb.inf is class USBDevice.
        g, n = GUID(), wt.DWORD()
        check(setupapi.SetupDiClassGuidsFromNameW("USBDevice", ctypes.byref(g), 1, ctypes.byref(n)), "ClassGuidsFromName")
        SPDRP_CLASSGUID = 0x08
        s = ctypes.create_unicode_buffer("{88BAE032-5A81-49F0-BC3D-A4FF138216D6}")
        check(setupapi.SetupDiSetDeviceRegistryPropertyW(h, ctypes.byref(dev), SPDRP_CLASSGUID, s, ctypes.sizeof(s)), "SetClassGuid")
        dev.ClassGuid = g
    return h, dev


def probe(set_class=False):
    iid, _ = status()
    h, dev = open_device(iid, set_class)
    try:
        nodes = winusb_nodes(h, dev)
        for d in nodes:
            print(f"  candidate: {d.Description!r} by {d.ProviderName!r}")
        return nodes
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(h)


def install_winusb():
    iid, svc = status()
    if svc.lower() == "winusb":
        print("Already on WinUSB.")
        return
    for set_class in (False, True):
        h, dev = open_device(iid, set_class)
        try:
            nodes = [d for d in winusb_nodes(h, dev) if d.Description.lower().startswith("winusb device")]
            if not nodes:
                continue
            d = nodes[0]
            check(setupapi.SetupDiSetSelectedDriverW(h, ctypes.byref(dev), ctypes.byref(d)), "SetSelectedDriver")
            reboot = wt.BOOL()
            check(newdev.DiInstallDevice(None, h, ctypes.byref(dev), ctypes.byref(d), 0, ctypes.byref(reboot)), "DiInstallDevice")
            print("Installed", d.Description)
            if reboot.value:
                # Windows wants a reboot to load the new driver; a software unplug/replug is enough.
                import os, time
                print("Power-cycling the controller's USB port so the new driver loads...")
                subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "cycle_port.py")])
                time.sleep(4)
            status()
            return
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(h)
    sys.exit("Could not find the WinUsb Device driver node in winusb.inf")


def revert():
    iid, _ = status()
    print(subprocess.run(["pnputil", "/remove-device", iid], capture_output=True, text=True).stdout.strip())
    print(subprocess.run(["pnputil", "/scan-devices"], capture_output=True, text=True).stdout.strip())
    import time
    time.sleep(3)
    status()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"status": status, "probe": probe, "probe-class": lambda: probe(True),
     "winusb": install_winusb, "revert": revert}[cmd]()
