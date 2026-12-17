"""Power-cycle the USB port the Xbox 360 controller is plugged into (a software unplug/replug).

Run elevated:  python cycle_port.py
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys

HWID = r"USB\VID_045E&PID_028E"
IOCTL_USB_HUB_CYCLE_PORT = 0x220444


def ps(cmd):
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.strip()


iid = ps("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like '" + HWID + "\\*' -and $_.InstanceId -notlike '*IG_*' } | Select-Object -First 1 -ExpandProperty InstanceId")
if not iid:
    sys.exit("Controller not found")
parent = ps(f"(Get-PnpDeviceProperty -InstanceId '{iid}' -KeyName DEVPKEY_Device_Parent).Data")
port = int(ps(f"(Get-PnpDeviceProperty -InstanceId '{iid}' -KeyName DEVPKEY_Device_Address).Data"))
# Device interface path of the hub: \\?\<instance id with \ -> #>#{f18a0e88-c30c-11d0-8815-00a0c906bed8}
hub_path = "\\\\?\\" + parent.replace("\\", "#") + "#{f18a0e88-c30c-11d0-8815-00a0c906bed8}"
print(f"controller {iid}\nhub {hub_path}\nport {port}")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
GENERIC_WRITE, FILE_SHARE_WRITE, OPEN_EXISTING = 0x40000000, 0x2, 3
h = k32.CreateFileW(hub_path, GENERIC_WRITE, FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
if h == wt.HANDLE(-1).value:
    sys.exit(f"open hub failed: {ctypes.FormatError(ctypes.get_last_error())}")


class USB_CYCLE_PORT_PARAMS(ctypes.Structure):
    _fields_ = [("ConnectionIndex", wt.ULONG), ("StatusReturned", wt.ULONG)]


p = USB_CYCLE_PORT_PARAMS(port, 0)
n = wt.DWORD()
ok = k32.DeviceIoControl(h, IOCTL_USB_HUB_CYCLE_PORT, ctypes.byref(p), ctypes.sizeof(p), ctypes.byref(p), ctypes.sizeof(p), ctypes.byref(n), None)
k32.CloseHandle(h)
print("cycled" if ok else f"cycle failed: {ctypes.FormatError(ctypes.get_last_error())}")
