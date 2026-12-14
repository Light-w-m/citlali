"""Sleep to a media deadline while allowing the Win32 UI to handle input."""

import ctypes as C
import math
import time
from ctypes import wintypes as W


class FrameWait:
    def __init__(self, kernel, user):
        self.kernel, self.user = kernel, user
        self.timer = None
        create = getattr(kernel, 'CreateWaitableTimerExW', None)
        if create:
            create.argtypes = [C.c_void_p, W.LPCWSTR, W.DWORD, W.DWORD]
            create.restype = W.HANDLE
            # Windows 10 1803+. Fall back to message timeouts on older hosts.
            self.timer = create(None, None, 2, 0x00100002)  # HIGH_RESOLUTION, sync + modify
        if self.timer:
            arm = kernel.SetWaitableTimer
            arm.argtypes = [
                W.HANDLE,
                C.POINTER(C.c_longlong),
                W.LONG,
                C.c_void_p,
                C.c_void_p,
                W.BOOL,
            ]
            arm.restype = W.BOOL
            self.handles = (W.HANDLE * 1)(self.timer)

    def wait(self, deadline):
        delay = deadline - time.perf_counter()
        if delay <= 0:
            return
        count, handles, timeout = 0, None, math.ceil(delay * 1000)
        if self.timer:
            relative = C.c_longlong(-max(1, round(delay * 10_000_000)))
            if self.kernel.SetWaitableTimer(self.timer, C.byref(relative), 0, None, None, False):
                count, handles, timeout = 1, self.handles, 0xFFFFFFFF
        result = self.user.MsgWaitForMultipleObjectsEx(count, handles, timeout, 0x04FF, 0x0004)
        if result == 0xFFFFFFFF:
            raise C.WinError(C.get_last_error())

    def close(self):
        if self.timer:
            self.kernel.CloseHandle(self.timer)
            self.timer = None
