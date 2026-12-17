"""Shared Win32 types and DLL bindings used by the pet and its child windows."""

import ctypes as C
import os
from ctypes import wintypes as W

WINDOW_CLASS = 'CitlaliDesktopPetWindow_20261014'
WINDOW_TITLE = 'Citlali Desktop Pet — 茜特菈莉'
WM_OPEN_CHAT = 0x8046
VK_MENU = 0x12  # Both Alt keys.
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020

user = C.WinDLL('user32', use_last_error=True)
gdi = C.WinDLL('gdi32', use_last_error=True)
kernel = C.WinDLL('kernel32', use_last_error=True)
winmm = C.WinDLL('winmm', use_last_error=True)
LRESULT = C.c_ssize_t
WPARAM = C.c_size_t
LPARAM = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, WPARAM, LPARAM)


class POINT(C.Structure):
    _fields_ = [('x', W.LONG), ('y', W.LONG)]


class LASTINPUTINFO(C.Structure):
    _fields_ = [('cbSize', W.UINT), ('dwTime', W.DWORD)]


class MONITORINFO(C.Structure):
    _fields_ = [('cbSize', W.DWORD), ('monitor', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]


class SIZE(C.Structure):
    _fields_ = [('cx', W.LONG), ('cy', W.LONG)]


class BLEND(C.Structure):
    _fields_ = [
        ('BlendOp', W.BYTE),
        ('BlendFlags', W.BYTE),
        ('SourceConstantAlpha', W.BYTE),
        ('AlphaFormat', W.BYTE),
    ]


class BITMAPINFOHEADER(C.Structure):
    _fields_ = [
        ('biSize', W.DWORD),
        ('biWidth', W.LONG),
        ('biHeight', W.LONG),
        ('biPlanes', W.WORD),
        ('biBitCount', W.WORD),
        ('biCompression', W.DWORD),
        ('biSizeImage', W.DWORD),
        ('biXPelsPerMeter', W.LONG),
        ('biYPelsPerMeter', W.LONG),
        ('biClrUsed', W.DWORD),
        ('biClrImportant', W.DWORD),
    ]


class BITMAPINFO(C.Structure):
    _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', W.DWORD * 3)]


class WNDCLASS(C.Structure):
    _fields_ = [
        ('style', W.UINT),
        ('lpfnWndProc', WNDPROC),
        ('cbClsExtra', C.c_int),
        ('cbWndExtra', C.c_int),
        ('hInstance', W.HINSTANCE),
        ('hIcon', W.HICON),
        ('hCursor', W.HANDLE),
        ('hbrBackground', W.HANDLE),
        ('lpszMenuName', W.LPCWSTR),
        ('lpszClassName', W.LPCWSTR),
    ]


def signature(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype = result
    fn.argtypes = args
    return fn


signature(kernel, 'GetModuleHandleW', W.HMODULE, W.LPCWSTR)
signature(kernel, 'GetTickCount', W.DWORD)
signature(user, 'GetLastInputInfo', W.BOOL, C.POINTER(LASTINPUTINFO))
signature(kernel, 'CreateMutexW', W.HANDLE, C.c_void_p, W.BOOL, W.LPCWSTR)
signature(kernel, 'CloseHandle', W.BOOL, W.HANDLE)
signature(winmm, 'timeBeginPeriod', W.UINT, W.UINT)
signature(winmm, 'timeEndPeriod', W.UINT, W.UINT)
signature(user, 'RegisterClassW', W.ATOM, C.POINTER(WNDCLASS))
signature(
    user,
    'CreateWindowExW',
    W.HWND,
    W.DWORD,
    W.LPCWSTR,
    W.LPCWSTR,
    W.DWORD,
    C.c_int,
    C.c_int,
    C.c_int,
    C.c_int,
    W.HWND,
    W.HANDLE,
    W.HINSTANCE,
    C.c_void_p,
)
signature(user, 'DefWindowProcW', LRESULT, W.HWND, W.UINT, WPARAM, LPARAM)
signature(user, 'DestroyWindow', W.BOOL, W.HWND)
signature(user, 'ShowWindow', W.BOOL, W.HWND, C.c_int)
signature(user, 'ShowOwnedPopups', W.BOOL, W.HWND, W.BOOL)
signature(user, 'GetForegroundWindow', W.HWND)
signature(user, 'GetWindowThreadProcessId', W.DWORD, W.HWND, C.POINTER(W.DWORD))
signature(user, 'IsWindowVisible', W.BOOL, W.HWND)
signature(user, 'IsIconic', W.BOOL, W.HWND)
signature(user, 'IsZoomed', W.BOOL, W.HWND)
signature(user, 'GetWindowLongW', W.LONG, W.HWND, C.c_int)
signature(user, 'SetWindowLongW', W.LONG, W.HWND, C.c_int, W.LONG)
signature(user, 'GetAsyncKeyState', W.SHORT, C.c_int)
signature(user, 'GetClassNameW', C.c_int, W.HWND, W.LPWSTR, C.c_int)
signature(user, 'GetClientRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
signature(user, 'ClientToScreen', W.BOOL, W.HWND, C.POINTER(W.POINT))
signature(user, 'MonitorFromPoint', W.HANDLE, POINT, W.DWORD)
signature(user, 'GetMonitorInfoW', W.BOOL, W.HANDLE, C.POINTER(MONITORINFO))
signature(user, 'SetTimer', C.c_size_t, W.HWND, C.c_size_t, W.UINT, C.c_void_p)
signature(user, 'KillTimer', W.BOOL, W.HWND, C.c_size_t)
signature(user, 'GetMessageW', W.BOOL, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
signature(user, 'TranslateMessage', W.BOOL, C.POINTER(W.MSG))
signature(user, 'DispatchMessageW', LRESULT, C.POINTER(W.MSG))
signature(user, 'PeekMessageW', W.BOOL, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT)
signature(
    user, 'MsgWaitForMultipleObjectsEx', W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.DWORD
)
signature(user, 'GetDC', W.HDC, W.HWND)
signature(user, 'ReleaseDC', C.c_int, W.HWND, W.HDC)
signature(user, 'GetCursorPos', W.BOOL, C.POINTER(POINT))
signature(user, 'GetWindowRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
signature(user, 'SetCapture', W.HWND, W.HWND)
signature(user, 'ReleaseCapture', W.BOOL)
signature(user, 'SetWindowPos', W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT)
signature(user, 'SystemParametersInfoW', W.BOOL, W.UINT, W.UINT, C.c_void_p, W.UINT)
signature(user, 'GetSystemMetrics', C.c_int, C.c_int)
signature(user, 'SetForegroundWindow', W.BOOL, W.HWND)
signature(user, 'PostQuitMessage', None, C.c_int)
signature(user, 'MessageBoxW', C.c_int, W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT)
signature(user, 'LoadCursorW', W.HANDLE, W.HINSTANCE, C.c_void_p)
signature(user, 'LoadImageW', W.HANDLE, W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT)
signature(
    user,
    'UpdateLayeredWindow',
    W.BOOL,
    W.HWND,
    W.HDC,
    C.POINTER(POINT),
    C.POINTER(SIZE),
    W.HDC,
    C.POINTER(POINT),
    W.DWORD,
    C.POINTER(BLEND),
    W.DWORD,
)
signature(gdi, 'CreateCompatibleDC', W.HDC, W.HDC)
signature(
    gdi,
    'CreateDIBSection',
    W.HANDLE,
    W.HDC,
    C.POINTER(BITMAPINFO),
    W.UINT,
    C.POINTER(C.c_void_p),
    W.HANDLE,
    W.DWORD,
)
signature(gdi, 'SelectObject', W.HANDLE, W.HDC, W.HANDLE)
signature(gdi, 'DeleteObject', W.BOOL, W.HANDLE)
signature(gdi, 'DeleteDC', W.BOOL, W.HDC)


class PAINTSTRUCT(C.Structure):
    _fields_ = [
        ('hdc', W.HDC),
        ('erase', W.BOOL),
        ('rect', W.RECT),
        ('restore', W.BOOL),
        ('update', W.BOOL),
        ('reserved', W.BYTE * 32),
    ]


def rgb(value):
    r, g, b = bytes.fromhex(value.lstrip('#'))
    return r | g << 8 | b << 16


def idle_seconds():
    """Only ask Windows for the last input time in the current session."""
    info = LASTINPUTINFO(C.sizeof(LASTINPUTINFO))
    if not user.GetLastInputInfo(C.byref(info)):
        return None
    # Both tick counts are unsigned milliseconds and wrap after ~49.7 days.
    return ((kernel.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


def monitor_info(x, y):
    info = MONITORINFO()
    info.cbSize = C.sizeof(info)
    if not user.GetMonitorInfoW(user.MonitorFromPoint(POINT(x, y), 2), C.byref(info)):
        raise C.WinError(C.get_last_error())
    return info


def fullscreen_at(x, y):
    """Only hide for a foreground client covering the pet's entire monitor."""
    hwnd = user.GetForegroundWindow()
    if not hwnd or not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
        return False
    # With an auto-hidden taskbar a maximized custom title bar may fill
    # the monitor too. Ordinary maximized windows retain WS_CAPTION.
    if user.IsZoomed(hwnd) and user.GetWindowLongW(hwnd, -16) & 0x00C00000 == 0x00C00000:
        return False
    pid = W.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, C.byref(pid)) or pid.value == os.getpid():
        return False
    name = C.create_unicode_buffer(256)
    if not user.GetClassNameW(hwnd, name, len(name)) or name.value in (
        'Progman',
        'WorkerW',
        'Shell_TrayWnd',
        'Shell_SecondaryTrayWnd',
    ):
        return False
    # Maximized windows can have invisible resize borders extending beyond
    # the screen. Compare the client area in screen coordinates instead.
    rect, origin = W.RECT(), W.POINT()
    if not user.GetClientRect(hwnd, C.byref(rect)) or not user.ClientToScreen(
        hwnd, C.byref(origin)
    ):
        return False
    try:
        screen = monitor_info(x, y).monitor
    except OSError:
        return False  # Display topology may be changing.
    return (
        origin.x <= screen.left
        and origin.y <= screen.top
        and origin.x + rect.right >= screen.right
        and origin.y + rect.bottom >= screen.bottom
    )
