"""View the exact in-memory image attached to a chat, without opening a file."""

import ctypes as C
import logging
from ctypes import wintypes as W
from io import BytesIO

from PIL import Image

from .chat_images import paint_image
from .pet_menu import monitor_work_area
from .win32 import PAINTSTRUCT, rgb


class ChatImageViewer:
    def __init__(self, chat, image):
        self.chat, self.api, self.image = chat, chat.api, image
        self.hwnd = None
        self.drag = self.cached = None
        self.zoom = 1.0
        self.pan = (0, 0)
        self.fit = True
        with Image.open(BytesIO(image.data)) as source:
            self.pixels = source.convert('RGB')
        self.brush = self.api.gdi.CreateSolidBrush(rgb('#302b33'))
        self.callback = self.api.WNDPROC(self.window_proc)

    def open(self):
        a = self.api
        a.signature(a.user, 'ScreenToClient', W.BOOL, W.HWND, C.POINTER(W.POINT))
        bounds = W.RECT()
        a.user.GetWindowRect(self.chat.hwnd, C.byref(bounds))
        area = monitor_work_area(
            a, (bounds.left + bounds.right) // 2, (bounds.top + bounds.bottom) // 2
        )
        width = min(round(860 * self.chat.dpi), area.right - area.left - 24)
        height = min(round(650 * self.chat.dpi), area.bottom - area.top - 24)
        self.hwnd = a.user.CreateWindowExW(
            0x00000088,
            a.WINDOW_CLASS,
            f'{self.image.name} · 图片预览 · {self.image.width} × {self.image.height}',
            0x80CC0000,
            area.left + (area.right - area.left - width) // 2,
            area.top + (area.bottom - area.top - height) // 2,
            width,
            height,
            self.chat.hwnd,
            None,
            self.chat.owner.instance,
            None,
        )
        if not self.hwnd:
            self.dispose()
            raise C.WinError(C.get_last_error())
        a.user.SetWindowLongPtrW(self.hwnd, -4, C.cast(self.callback, C.c_void_p).value)
        a.user.ShowWindow(self.hwnd, 5)
        a.user.SetForegroundWindow(self.hwnd)
        a.user.SetFocus(self.hwnd)

    def viewport(self):
        rect = W.RECT()
        self.api.user.GetClientRect(self.hwnd, C.byref(rect))
        return max(1, rect.right), max(1, rect.bottom - round(28 * self.chat.dpi))

    def geometry(self):
        width, height = self.viewport()
        if self.fit:
            self.zoom = min(1.0, width / self.pixels.width, height / self.pixels.height)
            self.pan = (0, 0)
        scaled = self.pixels.width * self.zoom, self.pixels.height * self.zoom
        # Keep a zoomed image covering the viewport instead of panning it away.
        self.pan = tuple(
            max(-(scaled[i] - extent) / 2, min((scaled[i] - extent) / 2, self.pan[i]))
            if scaled[i] > extent
            else 0
            for i, extent in enumerate((width, height))
        )
        return (
            (width - scaled[0]) / 2 + self.pan[0],
            (height - scaled[1]) / 2 + self.pan[1],
            *scaled,
        )

    def repaint(self):
        self.cached = None
        self.api.user.InvalidateRect(self.hwnd, None, False)

    def paint(self, dc):
        a = self.api
        rect = W.RECT()
        a.user.GetClientRect(self.hwnd, C.byref(rect))
        a.user.FillRect(dc, C.byref(rect), self.brush)
        width, height = self.viewport()
        x, y, scaled_width, scaled_height = self.geometry()
        left, top = max(0, round(x)), max(0, round(y))
        right, bottom = min(width, round(x + scaled_width)), min(height, round(y + scaled_height))
        if right > left and bottom > top:
            key = (width, height, x, y, self.zoom)
            if self.cached is None or self.cached[0] != key:
                # Resample just the visible part. Zooming never allocates an
                # enormous enlarged bitmap or changes the uploaded bytes.
                box = (
                    max(0, (left - x) / self.zoom),
                    max(0, (top - y) / self.zoom),
                    min(self.pixels.width, (right - x) / self.zoom),
                    min(self.pixels.height, (bottom - y) / self.zoom),
                )
                tile = self.pixels.resize(
                    (right - left, bottom - top), Image.Resampling.LANCZOS, box=box
                )
                self.cached = key, (tile.size, tile.tobytes('raw', 'BGRX'))
            paint_image(a, dc, self.cached[1], left, top)
        footer = W.RECT(0, height, rect.right, rect.bottom)
        old = a.gdi.SelectObject(dc, self.chat.font)
        a.gdi.SetBkMode(dc, 1)
        a.gdi.SetTextColor(dc, rgb('#f3e7ef'))
        a.user.DrawTextW(
            dc, f'{self.zoom:.0%}  ·  滚轮缩放  ·  拖动查看  ·  双击还原', -1, C.byref(footer), 0x25
        )
        a.gdi.SelectObject(dc, old)

    def dialog_key(self, message):
        if message.hWnd != self.hwnd:
            return False
        if message.message == 0x0100 and message.wParam == 27:
            self.close()
            return True
        return False

    def window_proc(self, hwnd, message, wparam, lparam):
        a = self.api
        try:
            if message == 0x0010:
                self.close()
                return 0
            if message == 0x0082:
                result = a.user.DefWindowProcW(hwnd, message, wparam, lparam)
                self.hwnd = None
                self.dispose()
                if self.chat.image_viewer is self:
                    self.chat.image_viewer = None
                return result
            if message == 0x000F:
                paint = PAINTSTRUCT()
                dc = a.user.BeginPaint(hwnd, C.byref(paint))
                try:
                    self.paint(dc)
                finally:
                    a.user.EndPaint(hwnd, C.byref(paint))
                return 0
            if message == 0x0014:
                return 1
            if message == 0x0005:
                self.repaint()
                return 0
            if message == 0x020A:
                point = W.POINT(
                    C.c_short(lparam & 0xFFFF).value, C.c_short(lparam >> 16 & 0xFFFF).value
                )
                a.user.ScreenToClient(hwnd, C.byref(point))
                x, y, _, _ = self.geometry()
                source = (point.x - x) / self.zoom, (point.y - y) / self.zoom
                zoom = max(
                    0.05,
                    min(4.0, self.zoom * 1.2 ** (C.c_short(wparam >> 16 & 0xFFFF).value / 120)),
                )
                width, height = self.viewport()
                self.pan = (
                    point.x - source[0] * zoom - (width - self.pixels.width * zoom) / 2,
                    point.y - source[1] * zoom - (height - self.pixels.height * zoom) / 2,
                )
                self.zoom, self.fit = zoom, False
                self.repaint()
                return 0
            if message == 0x0203:
                self.fit = True
                self.repaint()
                return 0
            if message == 0x0201:
                self.drag = (
                    C.c_short(lparam & 0xFFFF).value,
                    C.c_short(lparam >> 16 & 0xFFFF).value,
                    self.pan,
                )
                a.user.SetCapture(hwnd)
                return 0
            if message == 0x0200 and self.drag:
                x, y, pan = self.drag
                self.fit = False
                self.pan = (
                    pan[0] + C.c_short(lparam & 0xFFFF).value - x,
                    pan[1] + C.c_short(lparam >> 16 & 0xFFFF).value - y,
                )
                self.repaint()
                return 0
            if message in (0x0202, 0x0215):
                if self.drag and message == 0x0202:
                    a.user.ReleaseCapture()
                self.drag = None
                return 0
            if message == 0x0100 and wparam == 27:
                self.close()
                return 0
        except Exception:
            logging.exception('Image preview window failed')
        return a.user.DefWindowProcW(hwnd, message, wparam, lparam)

    def dispose(self):
        self.cached = self.drag = None
        if self.pixels:
            self.pixels.close()
        self.pixels = None
        if self.brush:
            self.api.gdi.DeleteObject(self.brush)
        self.brush = None

    def close(self, restore=True):
        if not self.hwnd:
            return
        if self.drag:
            self.api.user.ReleaseCapture()
        self.api.user.DestroyWindow(self.hwnd)
        if restore and self.chat.hwnd:
            self.api.user.SetForegroundWindow(self.chat.hwnd)
            self.api.user.SetFocus(self.chat.controls['input'])
