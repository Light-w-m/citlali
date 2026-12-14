"""Scrollable native text bubbles; message contents never become actions."""

import ctypes as C
from bisect import bisect_left, bisect_right
from ctypes import wintypes as W

from .chat_images import paint_image
from .chat_reply import ReplyLayouter, parse_reply
from .win32 import PAINTSTRUCT, rgb


class SCROLLINFO(C.Structure):
    _fields_ = [
        ('cbSize', W.UINT),
        ('fMask', W.UINT),
        ('nMin', C.c_int),
        ('nMax', C.c_int),
        ('nPage', W.UINT),
        ('nPos', C.c_int),
        ('nTrackPos', C.c_int),
    ]


class TEXTMETRIC(C.Structure):
    _fields_ = (
        [
            (name, W.LONG)
            for name in (
                'height',
                'ascent',
                'descent',
                'internal',
                'external',
                'average',
                'maximum',
                'weight',
                'overhang',
                'aspect_x',
                'aspect_y',
            )
        ]
        + [(name, W.WCHAR) for name in ('first', 'last', 'default', 'break_char')]
        + [(name, W.BYTE) for name in ('italic', 'underline', 'strikeout', 'family', 'charset')]
    )


def copy_text(api, hwnd, text):
    """Copy Unicode text to the Windows clipboard."""
    for library, name, result, args in (
        (api.kernel, 'GlobalAlloc', W.HGLOBAL, (W.UINT, C.c_size_t)),
        (api.kernel, 'GlobalLock', C.c_void_p, (W.HGLOBAL,)),
        (api.kernel, 'GlobalUnlock', W.BOOL, (W.HGLOBAL,)),
        (api.kernel, 'GlobalFree', W.HGLOBAL, (W.HGLOBAL,)),
        (api.user, 'OpenClipboard', W.BOOL, (W.HWND,)),
        (api.user, 'EmptyClipboard', W.BOOL, ()),
        (api.user, 'CloseClipboard', W.BOOL, ()),
        (api.user, 'SetClipboardData', W.HANDLE, (W.UINT, W.HANDLE)),
    ):
        api.signature(library, name, result, *args)
    data = text.encode('utf-16-le', errors='surrogatepass') + b'\0\0'
    memory = api.kernel.GlobalAlloc(2, len(data))
    if not memory:
        return
    try:
        target = api.kernel.GlobalLock(memory)
        if not target:
            return
        C.memmove(target, data, len(data))
        api.kernel.GlobalUnlock(memory)
        if api.user.OpenClipboard(hwnd):
            try:
                if api.user.EmptyClipboard() and api.user.SetClipboardData(13, memory):
                    memory = None
            finally:
                api.user.CloseClipboard()
    finally:
        if memory:
            api.kernel.GlobalFree(memory)


class BubbleTranscript:
    COLOURS = {'user': '#f3dbe8', 'assistant': '#ffffff', 'notice': '#eee8ed'}
    SELECT_SCROLL_TIMER = 1

    def __init__(self, chat, hwnd):
        self.chat, self.api, self.hwnd = chat, chat.api, hwnd
        self.bubbles = []
        self.starts = []
        self.text_controls = {}
        self.copy_item = None
        self.selection = (0, 0)
        self.selecting = False
        self.plain_text = b'\0\0'
        self.bar_visible = True
        self.geometry_ready = False
        self.offset = self.maximum = self.content_height = 0
        self.laying_out = False
        self.wheel_remainder = 0
        a = self.api
        for name, result, arguments in (
            ('InvalidateRect', W.BOOL, (W.HWND, C.POINTER(W.RECT), W.BOOL)),
            ('BeginPaint', W.HDC, (W.HWND, C.POINTER(PAINTSTRUCT))),
            ('EndPaint', W.BOOL, (W.HWND, C.POINTER(PAINTSTRUCT))),
            ('ShowScrollBar', W.BOOL, (W.HWND, C.c_int, W.BOOL)),
            ('SetScrollInfo', C.c_int, (W.HWND, C.c_int, C.POINTER(SCROLLINFO), W.BOOL)),
            ('GetScrollInfo', W.BOOL, (W.HWND, C.c_int, C.POINTER(SCROLLINFO))),
            ('RedrawWindow', W.BOOL, (W.HWND, C.POINTER(W.RECT), W.HRGN, W.UINT)),
            ('FrameRect', C.c_int, (W.HDC, C.POINTER(W.RECT), W.HBRUSH)),
        ):
            a.signature(a.user, name, result, *arguments)
        a.signature(
            a.gdi, 'GetTextExtentPoint32W', W.BOOL, W.HDC, W.LPCWSTR, C.c_int, C.POINTER(W.SIZE)
        )
        a.signature(
            a.gdi,
            'GetTextExtentExPointW',
            W.BOOL,
            W.HDC,
            W.LPCWSTR,
            C.c_int,
            C.c_int,
            C.POINTER(C.c_int),
            C.POINTER(C.c_int),
            C.POINTER(W.SIZE),
        )
        a.signature(a.gdi, 'GetTextMetricsW', W.BOOL, W.HDC, C.POINTER(TEXTMETRIC))
        a.signature(a.gdi, 'SetTextAlign', W.UINT, W.HDC, W.UINT)
        a.signature(a.gdi, 'TextOutW', W.BOOL, W.HDC, C.c_int, C.c_int, W.LPCWSTR, C.c_int)
        a.signature(a.gdi, 'FillRgn', W.BOOL, W.HDC, W.HRGN, W.HBRUSH)
        a.signature(a.user, 'SetCursor', W.HANDLE, W.HANDLE)
        a.signature(a.user, 'ScreenToClient', W.BOOL, W.HWND, C.POINTER(W.POINT))
        a.signature(a.user, 'GetCapture', W.HWND)
        self.brushes = {
            role: a.gdi.CreateSolidBrush(rgb(value)) for role, value in self.COLOURS.items()
        }
        self.selection_brush = a.gdi.CreateSolidBrush(rgb('#bddcff'))
        self.reply_brushes = {}
        self.fonts = {'body': chat.font, 'heading': chat.bold_font, 'link': chat.font}
        for style, face, pixels, weight, italic in (
            ('strong', 'Microsoft YaHei UI', 13, 700, 0),
            ('emphasis', 'Microsoft YaHei UI', 13, 400, 1),
            ('code', 'Consolas', 13, 400, 0),
        ):
            self.fonts[style] = a.gdi.CreateFontW(
                -max(1, round(pixels * chat.dpi)),
                0,
                0,
                0,
                weight,
                italic,
                0,
                0,
                1,
                0,
                0,
                5,
                0,
                face,
            )
        self.callback = a.WNDPROC(self.window_proc)
        self.original = a.user.SetWindowLongPtrW(hwnd, -4, C.cast(self.callback, C.c_void_p).value)
        self.bubble_callback = a.WNDPROC(self.bubble_proc)
        # One hidden EDIT measures native wrapping; only visible messages need
        # actual text windows, regardless of the total conversation length.
        self.measurer = a.user.CreateWindowExW(
            0, 'EDIT', '', 0x44000844, 0, 0, 1, 1, self.hwnd, None, chat.owner.instance, None
        )
        if not self.measurer:
            raise C.WinError(C.get_last_error())
        a.user.SendMessageW(self.measurer, 0x0030, chat.font, 0)

    def contains(self, hwnd):
        return hwnd == self.hwnd or hwnd in self.text_controls

    def destroy_text(self, item):
        hwnd = item.get('hwnd')
        if hwnd:
            self.api.user.DestroyWindow(hwnd)
            self.text_controls.pop(hwnd, None)
            item['hwnd'] = None

    def set_records(self, records):
        bottom = self.offset >= self.maximum - round(2 * self.chat.dpi)
        self.geometry_ready = False
        previous = self.bubbles
        messages = list(records) or [('assistant', '我在这里。想聊点什么？')]
        # Answer WM_GETTEXT ourselves: STATIC's backing caption cannot hold a
        # long conversation. Expose all plain bodies to accessibility readers.
        text = '\r\n\r\n'.join(
            ('[图片]\r\n' if len(record) > 2 and record[2] else '') + record[1]
            for record in messages
        )
        self.plain_text = text.encode('utf-16-le', errors='surrogatepass') + b'\0\0'
        self.bubbles = []
        for index, record in enumerate(messages):
            if index < len(previous) and previous[index]['record'] == record:
                self.bubbles.append(previous[index])
                continue
            if index < len(previous):
                self.destroy_text(previous[index])
            role, text = record[:2]
            image = record[2] if len(record) > 2 else None
            role = role if role in self.COLOURS else 'notice'
            text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\r\n')
            self.bubbles.append(
                {
                    'hwnd': None,
                    'role': role,
                    'text': text,
                    'image': image,
                    'reply': parse_reply(text) if role == 'assistant' else None,
                    'record': record,
                    'measurements': {},
                }
            )
        for item in previous[len(messages) :]:
            self.destroy_text(item)
        if self.copy_item is not None and not any(item is self.copy_item for item in self.bubbles):
            self.finish_selection()
            self.copy_item = None
            self.selection = (0, 0)
        self.layout(bottom or messages[-1][0] == 'user')

    def measure(self, width):
        """Use the EDIT's own wrapped line count, including long URLs and CJK."""
        a, dpi = self.api, self.chat.dpi
        margin, px, py, gap = [max(1, round(v * dpi)) for v in (10, 11, 9, 12)]
        max_width = max(1, round((width - 2 * margin) * 0.82))
        dc = a.user.GetDC(self.hwnd)
        previous = a.gdi.SelectObject(dc, self.chat.font)
        size = W.SIZE()
        a.gdi.GetTextExtentPoint32W(dc, '国Ag', 3, C.byref(size))
        line_height = size.cy
        metrics = {}
        for style, font in self.fonts.items():
            a.gdi.SelectObject(dc, font)
            metric = TEXTMETRIC()
            a.gdi.GetTextMetricsW(dc, C.byref(metric))
            metrics[style] = (metric.ascent, metric.descent)

        def text_width(text, style='body'):
            if not text:
                return 0
            a.gdi.SelectObject(dc, self.fonts[style])
            units = len(text.encode('utf-16-le', errors='surrogatepass')) // 2
            a.gdi.GetTextExtentPoint32W(dc, text, units, C.byref(size))
            return size.cx

        y = margin
        try:
            for item in self.bubbles:
                measured = item['measurements'].get(width)
                if measured is None:
                    rich = None
                    if item['reply']:
                        rich = ReplyLayouter(dpi, metrics, text_width).layout(
                            item['reply'], max(1, width - 2 * (margin + px))
                        )
                    if rich:
                        bubble_width = max(round(40 * dpi), rich.width + 2 * px)
                    else:
                        if 'natural' not in item:
                            item['natural'] = max(
                                map(text_width, item['text'].splitlines() or [''])
                            )
                        bubble_width = min(
                            max_width, max(round(40 * dpi), item['natural'] + 2 * px)
                        )
                    preview = (
                        item['image'].preview((max(1, max_width - 2 * px), round(122 * dpi)))
                        if item.get('image')
                        else None
                    )
                    if preview:
                        bubble_width = max(bubble_width, preview[0][0] + 2 * px)
                    image_space = (
                        preview[0][1] + (round(8 * dpi) if item['text'] else 0) if preview else 0
                    )
                    if rich:
                        lines, text_height = 0, rich.height
                    else:
                        a.user.SetWindowPos(
                            self.measurer,
                            None,
                            0,
                            0,
                            max(1, bubble_width - 2 * px),
                            round(48 * dpi),
                            0x001C,
                        )
                        a.user.SetWindowTextW(self.measurer, item['text'])
                        rect = W.RECT(0, 0, max(1, bubble_width - 2 * px), 1000000)
                        a.user.SendMessageW(self.measurer, 0x00B4, 0, C.addressof(rect))
                        lines = max(1, a.user.SendMessageW(self.measurer, 0x00BA, 0, 0))
                        text_height = lines * line_height + 2 if item['text'] else 0
                    measured = (bubble_width, preview, image_space, lines, text_height, rich)
                    item['measurements'][width] = measured
                bubble_width, preview, image_space, lines, text_height, rich = measured
                x = width - margin - bubble_width if item['role'] == 'user' else margin
                if item['role'] == 'notice':
                    x = (width - bubble_width) // 2
                height = text_height + 2 * py + image_space
                item.update(
                    x=x,
                    y=y,
                    width=bubble_width,
                    height=height,
                    lines=lines,
                    px=px,
                    py=py,
                    preview=preview,
                    image_space=image_space,
                    text_height=text_height,
                    rich_layout=rich,
                )
                y += height + gap
        finally:
            a.gdi.SelectObject(dc, previous)
            a.user.ReleaseDC(self.hwnd, dc)
        return y - gap + margin

    def layout(self, bottom=False):
        if self.laying_out:
            return
        self.laying_out = True
        self.geometry_ready = False
        a = self.api
        try:
            rect = W.RECT()
            a.user.GetClientRect(self.hwnd, C.byref(rect))
            self.content_height = self.measure(rect.right)
            needed = self.content_height > rect.bottom
            if needed != self.bar_visible:
                self.bar_visible = needed
                a.user.ShowScrollBar(self.hwnd, 1, needed)
                a.user.GetClientRect(self.hwnd, C.byref(rect))
                self.content_height = self.measure(rect.right)
            self.starts = [item['y'] for item in self.bubbles]
            self.maximum = max(0, self.content_height - rect.bottom)
            self.offset = self.maximum if bottom else min(self.maximum, self.offset)
            self.geometry_ready = True
            info = SCROLLINFO(
                C.sizeof(SCROLLINFO),
                0x07,
                0,
                max(0, self.content_height - 1),
                rect.bottom,
                self.offset,
                0,
            )
            a.user.SetScrollInfo(self.hwnd, 1, C.byref(info), True)
            self.place_bubbles()
        finally:
            self.laying_out = False

    def place_bubbles(self):
        # A clipped EDIT's saved pixels can include another bubble's old
        # background. Discard them and suppress intermediate move paints, then
        # repaint the viewport AND its child text controls at their final places.
        a = self.api
        visible = self.visible_bubbles()
        active = {id(item) for item in visible}
        focus = a.user.GetFocus()
        for hwnd, item in list(self.text_controls.items()):
            if id(item) not in active:
                if hwnd == focus:
                    # Preserve a focused text selection for Ctrl+C without
                    # assigning the offscreen conversation's global coordinates.
                    a.user.SetWindowPos(hwnd, None, 0, -item['text_height'] - 8, 0, 0, 0x011D)
                else:
                    self.destroy_text(item)
        for item in visible:
            if item['rich_layout']:
                if item['hwnd']:
                    self.destroy_text(item)
                continue
            if not item['text']:
                continue
            if not item['hwnd']:
                style = 0x44000844 | (1 if item['role'] == 'notice' else 0)
                hwnd = a.user.CreateWindowExW(
                    0,
                    'EDIT',
                    item['text'],
                    style,
                    0,
                    0,
                    1,
                    1,
                    self.hwnd,
                    None,
                    self.chat.owner.instance,
                    None,
                )
                if not hwnd:
                    raise C.WinError(C.get_last_error())
                item['hwnd'] = hwnd
                a.user.SendMessageW(hwnd, 0x0030, self.chat.font, 0)
                item['original'] = a.user.SetWindowLongPtrW(
                    hwnd, -4, C.cast(self.bubble_callback, C.c_void_p).value
                )
                self.text_controls[hwnd] = item
            a.user.SetWindowPos(
                item['hwnd'],
                None,
                item['x'] + item['px'],
                item['y'] + item['py'] + item['image_space'] - self.offset,
                item['width'] - 2 * item['px'],
                max(1, item['text_height']),
                0x011C,
            )
            rect = W.RECT(0, 0, item['width'] - 2 * item['px'], max(1, item['text_height']))
            a.user.SendMessageW(item['hwnd'], 0x00B4, 0, C.addressof(rect))
            a.user.ShowWindow(item['hwnd'], 5)
        a.user.RedrawWindow(self.hwnd, None, None, 0x0185)

    def visible_bubbles(self):
        if not self.geometry_ready:
            return []
        rect = W.RECT()
        self.api.user.GetClientRect(self.hwnd, C.byref(rect))
        start = max(0, bisect_right(self.starts, self.offset) - 1)
        end = bisect_left(self.starts, self.offset + rect.bottom)
        return [
            item for item in self.bubbles[start:end] if item['y'] + item['height'] > self.offset
        ]

    def scroll_to(self, offset):
        offset = max(0, min(self.maximum, round(offset)))
        if offset == self.offset:
            return
        self.offset = offset
        info = SCROLLINFO(C.sizeof(SCROLLINFO), 0x04, 0, 0, 0, offset, 0)
        self.api.user.SetScrollInfo(self.hwnd, 1, C.byref(info), True)
        self.place_bubbles()

    def mouse_wheel(self, wparam):
        self.wheel_remainder += C.c_short((wparam >> 16) & 0xFFFF).value
        steps = int(self.wheel_remainder / 120)
        self.wheel_remainder -= steps * 120
        self.scroll_to(self.offset - steps * round(54 * self.chat.dpi))

    def image_at(self, x, y):
        # Coordinates belong to the viewport, while bubble positions include
        # the scrolled-away content. Only the actual image is clickable.
        for item in self.visible_bubbles():
            preview = item.get('preview')
            if preview:
                left, top = item['x'] + item['px'], item['y'] + item['py'] - self.offset
                width, height = preview[0]
                if left <= x < left + width and top <= y < top + height:
                    return item['image']
        return None

    def rich_reply_at(self, x, y):
        for item in self.visible_bubbles():
            top = item['y'] - self.offset
            if (
                item['rich_layout']
                and item['x'] <= x < item['x'] + item['width']
                and top <= y < top + item['height']
            ):
                return item
        return None

    def cursor_point(self):
        screen = self.api.POINT()
        self.api.user.GetCursorPos(C.byref(screen))
        point = W.POINT(screen.x, screen.y)
        self.api.user.ScreenToClient(self.hwnd, C.byref(point))
        return point

    def advances(self, dc, layout, span):
        """Get caret positions in Python character indices from GDI's UTF-16 widths."""
        text = layout.copy_text[span.start : span.end]
        units = len(text.encode('utf-16-le', errors='surrogatepass')) // 2
        widths = (C.c_int * units)()
        gdi = self.api.gdi
        previous = gdi.SelectObject(dc, self.fonts[span.style])
        measured = gdi.GetTextExtentExPointW(dc, text, units, 0, None, widths, C.byref(W.SIZE()))
        gdi.SelectObject(dc, previous)
        if not measured:
            return [round(i * span.width / len(text)) for i in range(len(text) + 1)]
        result = [0]
        offset = 0
        for char in text:
            offset += 2 if ord(char) > 0xFFFF else 1
            result.append(max(0, min(span.width, widths[offset - 1])))
        return result

    def selection_position(self, item, x, y):
        layout = item['rich_layout']
        if not layout.spans:
            return 0
        x -= item['x'] + item['px']
        y -= item['y'] + item['py'] + item['image_space'] - self.offset
        if y < 0:
            return 0
        if y >= layout.height:
            return len(layout.copy_text)

        def distance(span):
            dy = max(span.y - y, y - (span.y + span.height - 1), 0)
            dx = max(span.x - x, x - span.x - span.width, 0)
            return 3 * dy + dx, dx

        span = min(layout.spans, key=distance)
        x -= span.x
        if x <= 0:
            return span.start
        if x >= span.width:
            return span.end
        if span.style in (None, 'formula'):
            return span.start if x * 2 < span.width else span.end
        dc = self.api.user.GetDC(self.hwnd)
        try:
            positions = self.advances(dc, layout, span)
        finally:
            self.api.user.ReleaseDC(self.hwnd, dc)
        midpoints = [(left + right) / 2 for left, right in zip(positions, positions[1:])]
        return span.start + bisect_right(midpoints, x)

    def extend_selection(self, x, y):
        anchor, previous = self.selection
        caret = self.selection_position(self.copy_item, x, y)
        if caret != previous:
            self.selection = (anchor, caret)
            self.api.user.InvalidateRect(self.hwnd, None, False)

    def finish_selection(self):
        if not self.selecting:
            return
        self.selecting = False
        self.api.user.KillTimer(self.hwnd, self.SELECT_SCROLL_TIMER)
        if self.api.user.GetCapture() == self.hwnd:
            self.api.user.ReleaseCapture()

    def selected_text(self, item):
        if item is not self.copy_item:
            return ''
        start, end = sorted(self.selection)
        value = item['rich_layout'].copy_text[start:end]
        return value.replace('\n', '\r\n')

    def copy_menu(self, item, point):
        a = self.api
        a.signature(a.user, 'CreatePopupMenu', W.HMENU)
        a.signature(a.user, 'AppendMenuW', W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
        a.signature(
            a.user,
            'TrackPopupMenuEx',
            W.UINT,
            W.HMENU,
            W.UINT,
            C.c_int,
            C.c_int,
            W.HWND,
            C.c_void_p,
        )
        a.signature(a.user, 'DestroyMenu', W.BOOL, W.HMENU)
        menu = a.user.CreatePopupMenu()
        if not menu:
            return
        try:
            selected = self.selected_text(item)
            if selected:
                a.user.AppendMenuW(menu, 0, 2, '复制选中文字')
            a.user.AppendMenuW(menu, 0, 1, '复制原文')
            command = a.user.TrackPopupMenuEx(menu, 0x182, point.x, point.y, self.hwnd, None)
            if command == 2 and selected:
                copy_text(a, self.hwnd, selected)
            elif command == 1:
                copy_text(a, self.hwnd, item['text'])
        finally:
            a.user.DestroyMenu(menu)

    def paint_selection(self, dc, item, left, top, bottom):
        """Paint text backgrounds and return outlines for selected math tiles."""
        if item is not self.copy_item or self.selection[0] == self.selection[1]:
            return ()
        start, end = sorted(self.selection)
        layout = item['rich_layout']
        outlines = []
        for span in layout.spans:
            y = top + span.y
            if span.end <= start or span.start >= end or y + span.height <= 0 or y >= bottom:
                continue
            x1, x2 = 0, span.width
            if span.style not in (None, 'formula') and (span.start < start or span.end > end):
                advances = self.advances(dc, layout, span)
                x1 = advances[max(0, start - span.start)]
                x2 = advances[min(span.end, end) - span.start]
            x = left + span.x
            box = W.RECT(x + x1, y, x + x2, y + span.height)
            if span.style == 'formula':
                outlines.append(box)
            else:
                self.api.user.FillRect(dc, C.byref(box), self.selection_brush)
        return outlines

    def paint(self, dc):
        a = self.api
        rect = W.RECT()
        a.user.GetClientRect(self.hwnd, C.byref(rect))
        a.user.FillRect(dc, C.byref(rect), self.chat.brush)
        for item in self.visible_bubbles():
            top = item.get('y', 0) - self.offset
            if 'width' not in item or top + item['height'] <= 0 or top >= rect.bottom:
                continue
            region = a.gdi.CreateRoundRectRgn(
                item['x'],
                top,
                item['x'] + item['width'] + 1,
                top + item['height'] + 1,
                round(14 * self.chat.dpi),
                round(14 * self.chat.dpi),
            )
            a.gdi.FillRgn(dc, region, self.brushes[item['role']])
            a.gdi.DeleteObject(region)
            if item.get('preview'):
                paint_image(a, dc, item['preview'], item['x'] + item['px'], top + item['py'])
            if rich := item.get('rich_layout'):
                left, content_top = item['x'] + item['px'], top + item['py'] + item['image_space']
                for x, y, width, height, colour in rich.boxes:
                    y += content_top
                    if y + height <= 0 or y >= rect.bottom:
                        continue
                    if colour not in self.reply_brushes:
                        self.reply_brushes[colour] = a.gdi.CreateSolidBrush(rgb(colour))
                    box = W.RECT(left + x, y, left + x + width, y + height)
                    a.user.FillRect(dc, C.byref(box), self.reply_brushes[colour])
                outlines = self.paint_selection(dc, item, left, content_top, rect.bottom)
                font = a.gdi.SelectObject(dc, self.chat.font)
                alignment = a.gdi.SetTextAlign(dc, 24)  # TA_BASELINE
                a.gdi.SetBkMode(dc, 1)
                style_in_dc = None
                for x, y, word, style in rich.text:
                    if (
                        -round(40 * self.chat.dpi)
                        <= content_top + y
                        <= rect.bottom + round(40 * self.chat.dpi)
                    ):
                        if style != style_in_dc:
                            style_in_dc = style
                            a.gdi.SelectObject(dc, self.fonts[style])
                            a.gdi.SetTextColor(
                                dc,
                                rgb(
                                    {
                                        'code': '#783e5e',
                                        'link': '#7d5173',
                                        'heading': '#423144',
                                    }.get(style, '#594451')
                                ),
                            )
                        units = len(word.encode('utf-16-le', errors='surrogatepass')) // 2
                        a.gdi.TextOutW(dc, left + x, content_top + y, word, units)
                for x, y, formula in rich.formulas:
                    if content_top + y + formula.height > 0 and content_top + y < rect.bottom:
                        paint_image(a, dc, formula.preview, left + x, content_top + y)
                for outline in outlines:
                    a.user.FrameRect(dc, C.byref(outline), self.selection_brush)
                a.gdi.SetTextAlign(dc, alignment)
                a.gdi.SelectObject(dc, font)

    def window_proc(self, hwnd, message, wparam, lparam):
        a = self.api
        if message in (0x0200, 0x0201, 0x0202):
            x, y = C.c_short(lparam & 0xFFFF).value, C.c_short(lparam >> 16 & 0xFFFF).value
        if message == 0x0201:
            image = self.image_at(x, y)
            if image:
                self.chat.show_image(image)
                return 0
            self.copy_item = self.rich_reply_at(x, y)
            self.selection = (0, 0)
            a.user.InvalidateRect(hwnd, None, False)
            if self.copy_item:
                anchor = self.selection_position(self.copy_item, x, y)
                self.selection = (anchor, anchor)
                a.user.SetFocus(hwnd)
                a.user.SetCapture(hwnd)
                self.selecting = a.user.GetCapture() == hwnd
                return 0
        if message in (0x0200, 0x0202) and self.selecting:
            self.extend_selection(x, y)
            if message == 0x0202:
                self.finish_selection()
            else:
                rect = W.RECT()
                a.user.GetClientRect(hwnd, C.byref(rect))
                if y < 0 or y >= rect.bottom:
                    a.user.SetTimer(hwnd, self.SELECT_SCROLL_TIMER, 55, None)
                else:
                    a.user.KillTimer(hwnd, self.SELECT_SCROLL_TIMER)
            return 0
        if message == 0x0113 and wparam == self.SELECT_SCROLL_TIMER and self.selecting:
            point = self.cursor_point()
            rect = W.RECT()
            a.user.GetClientRect(hwnd, C.byref(rect))
            if point.y < 0 or point.y >= rect.bottom:
                direction = -1 if point.y < 0 else 1
                self.scroll_to(self.offset + direction * max(1, round(18 * self.chat.dpi)))
                self.extend_selection(point.x, point.y)
            return 0
        if message in (0x001F, 0x0215):  # WM_CANCELMODE / WM_CAPTURECHANGED
            self.finish_selection()
        if message == 0x007B:
            if lparam == -1:
                item = self.copy_item
                point = a.POINT()
                a.user.GetCursorPos(C.byref(point))
            else:
                point = W.POINT(
                    C.c_short(lparam & 0xFFFF).value, C.c_short(lparam >> 16 & 0xFFFF).value
                )
                local = W.POINT(point.x, point.y)
                a.user.ScreenToClient(hwnd, C.byref(local))
                item = self.rich_reply_at(local.x, local.y)
            if item:
                self.copy_menu(item, point)
                return 0
        if self.copy_item and (
            message == 0x0301
            or (message == 0x0100 and wparam == 67 and a.user.GetKeyState(17) & 0x8000)
        ):
            copy_text(a, hwnd, self.selected_text(self.copy_item) or self.copy_item['text'])
            return 0
        if (
            message == 0x0100
            and wparam == 65
            and self.copy_item
            and a.user.GetKeyState(17) & 0x8000
        ):
            self.selection = (0, len(self.copy_item['rich_layout'].copy_text))
            a.user.InvalidateRect(hwnd, None, False)
            return 0
        if message == 0x0020 and lparam & 0xFFFF == 1:
            point = self.cursor_point()
            if self.image_at(point.x, point.y):
                a.user.SetCursor(a.user.LoadCursorW(None, C.c_void_p(32649)))
                return 1
            if self.rich_reply_at(point.x, point.y):
                a.user.SetCursor(a.user.LoadCursorW(None, C.c_void_p(32513)))
                return 1
        if message == 0x000E:
            return len(self.plain_text) // 2 - 1
        if message == 0x000D:
            if not wparam or not lparam:
                return 0
            count = min(wparam - 1, len(self.plain_text) // 2 - 1)
            C.memmove(lparam, self.plain_text, count * 2)
            C.memset(lparam + count * 2, 0, 2)
            return count
        if message == 0x000F:
            paint = PAINTSTRUCT()
            dc = a.user.BeginPaint(hwnd, C.byref(paint))
            self.paint(dc)
            a.user.EndPaint(hwnd, C.byref(paint))
            return 0
        if message in (0x0014, 0x0318):
            self.paint(wparam)
            return 1
        if message == 0x0317:
            return a.user.DefWindowProcW(hwnd, message, wparam, lparam)
        if message == 0x0111:
            return 0
        if message == 0x0138:
            item = self.text_controls.get(lparam)
            if item:
                a.gdi.SetBkColor(wparam, rgb(self.COLOURS[item['role']]))
                a.gdi.SetTextColor(
                    wparam, rgb('#827582' if item['role'] == 'notice' else '#594451')
                )
                return self.brushes[item['role']]
        if message == 0x0005 and self.bubbles:
            self.layout()
        if message == 0x020A:
            if self.chat.route_wheel(wparam, lparam):
                return 0
            self.mouse_wheel(wparam)
            return 0
        if message == 0x0115:
            command = wparam & 0xFFFF
            rect = W.RECT()
            a.user.GetClientRect(hwnd, C.byref(rect))
            line, page = round(20 * self.chat.dpi), max(1, rect.bottom - round(20 * self.chat.dpi))
            position = {
                0: self.offset - line,
                1: self.offset + line,
                2: self.offset - page,
                3: self.offset + page,
                6: 0,
                7: self.maximum,
            }.get(command, self.offset)
            if command in (4, 5):
                info = SCROLLINFO(C.sizeof(SCROLLINFO), 0x10)
                a.user.GetScrollInfo(hwnd, 1, C.byref(info))
                position = info.nTrackPos
            self.scroll_to(position)
            return 0
        return a.user.CallWindowProcW(self.original, hwnd, message, wparam, lparam)

    def bubble_proc(self, hwnd, message, wparam, lparam):
        item = self.text_controls.get(hwnd)
        if message == 0x0201 and self.copy_item:
            self.copy_item = None
            self.selection = (0, 0)
            self.api.user.InvalidateRect(self.hwnd, None, False)
        if message == 0x020A:
            if self.chat.route_wheel(wparam, lparam):
                return 0
            self.mouse_wheel(wparam)
            return 0
        if item:
            return self.api.user.CallWindowProcW(item['original'], hwnd, message, wparam, lparam)
        return self.api.user.DefWindowProcW(hwnd, message, wparam, lparam)

    def dispose(self):
        # The owning chat has already destroyed all the child windows.
        self.bubbles.clear()
        self.starts.clear()
        self.geometry_ready = False
        self.text_controls.clear()
        self.copy_item = None
        self.plain_text = b'\0\0'
        self.measurer = None
        self.api.gdi.DeleteObject(self.selection_brush)
        for brush in self.brushes.values():
            self.api.gdi.DeleteObject(brush)
        self.brushes.clear()
        for brush in self.reply_brushes.values():
            self.api.gdi.DeleteObject(brush)
        self.reply_brushes.clear()
        for style in ('strong', 'emphasis', 'code'):
            if self.fonts[style]:
                self.api.gdi.DeleteObject(self.fonts[style])
        self.fonts.clear()
