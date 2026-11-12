"""Scrollable native text bubbles; message contents never become actions."""
import ctypes as C
from bisect import bisect_left, bisect_right
from ctypes import wintypes as W
from .chat_images import paint_image


class SCROLLINFO(C.Structure):
    _fields_ = [('cbSize', W.UINT), ('fMask', W.UINT), ('nMin', C.c_int),
                ('nMax', C.c_int), ('nPage', W.UINT), ('nPos', C.c_int), ('nTrackPos', C.c_int)]


class PAINTSTRUCT(C.Structure):
    _fields_ = [('hdc', W.HDC), ('erase', W.BOOL), ('rect', W.RECT),
                ('restore', W.BOOL), ('update', W.BOOL), ('reserved', W.BYTE*32)]


def rgb(value):
    r, g, b = bytes.fromhex(value.lstrip('#'))
    return r | g << 8 | b << 16


class BubbleTranscript:
    COLOURS = {'user': '#f3dbe8', 'assistant': '#ffffff', 'notice': '#eee8ed'}

    def __init__(self, chat, hwnd):
        self.chat, self.api, self.hwnd = chat, chat.api, hwnd
        self.bubbles = []
        self.starts = []
        self.text_controls = {}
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
        ):
            a.signature(a.user, name, result, *arguments)
        a.signature(a.gdi, 'GetTextExtentPoint32W', W.BOOL, W.HDC, W.LPCWSTR, C.c_int, C.POINTER(W.SIZE))
        a.signature(a.gdi, 'FillRgn', W.BOOL, W.HDC, W.HRGN, W.HBRUSH)
        a.signature(a.user, 'SetCursor', W.HANDLE, W.HANDLE)
        a.signature(a.user, 'ScreenToClient', W.BOOL, W.HWND, C.POINTER(W.POINT))
        self.brushes = {role: a.gdi.CreateSolidBrush(rgb(value)) for role, value in self.COLOURS.items()}
        self.callback = a.WNDPROC(self.window_proc)
        self.original = a.user.SetWindowLongPtrW(hwnd, -4, C.cast(self.callback, C.c_void_p).value)
        self.bubble_callback = a.WNDPROC(self.bubble_proc)
        # One hidden EDIT measures native wrapping; only visible messages need
        # actual text windows, regardless of the total conversation length.
        self.measurer = a.user.CreateWindowExW(0,'EDIT','',0x44000844,0,0,1,1,
            self.hwnd,None,chat.owner.instance,None)
        if not self.measurer:raise C.WinError(C.get_last_error())
        a.user.SendMessageW(self.measurer,0x0030,chat.font,0)

    def contains(self, hwnd):
        return hwnd == self.hwnd or hwnd in self.text_controls

    def destroy_text(self, item):
        hwnd = item.get('hwnd')
        if hwnd:
            self.api.user.DestroyWindow(hwnd)
            self.text_controls.pop(hwnd,None)
            item['hwnd'] = None

    def set_records(self, records):
        bottom = self.offset >= self.maximum - round(2*self.chat.dpi)
        self.geometry_ready = False
        previous = self.bubbles
        messages = list(records) or [('assistant', '我在这里。想聊点什么？')]
        # Answer WM_GETTEXT ourselves: STATIC's backing caption cannot hold a
        # long conversation. Expose all plain bodies to accessibility readers.
        text = '\r\n\r\n'.join(('[图片]\r\n' if len(record)>2 and record[2] else '')+record[1] for record in messages)
        self.plain_text = text.encode('utf-16-le',errors='surrogatepass')+b'\0\0'
        self.bubbles = []
        for index,record in enumerate(messages):
            if index<len(previous) and previous[index]['record']==record:
                self.bubbles.append(previous[index])
                continue
            if index<len(previous):self.destroy_text(previous[index])
            role,text = record[:2]
            image = record[2] if len(record)>2 else None
            role = role if role in self.COLOURS else 'notice'
            text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\r\n')
            self.bubbles.append({'hwnd':None,'role':role,'text':text,'image':image,
                                 'record':record,'measurements':{}})
        for item in previous[len(messages):]:self.destroy_text(item)
        self.layout(bottom or messages[-1][0] == 'user')

    def measure(self, width):
        """Use the EDIT's own wrapped line count, including long URLs and CJK."""
        a, dpi = self.api, self.chat.dpi
        margin, px, py, gap = [max(1, round(v*dpi)) for v in (10, 11, 9, 12)]
        max_width = max(1, round((width-2*margin)*.82))
        dc = a.user.GetDC(self.hwnd)
        previous = a.gdi.SelectObject(dc, self.chat.font)
        size = W.SIZE()
        a.gdi.GetTextExtentPoint32W(dc, '国Ag', 3, C.byref(size))
        line_height = size.cy
        y = margin
        try:
            for item in self.bubbles:
                measured = item['measurements'].get(max_width)
                if measured is None:
                    if 'natural' not in item:
                        natural = 0
                        for line in item['text'].splitlines() or ['']:
                            units = len(line.encode('utf-16-le', errors='surrogatepass'))//2
                            a.gdi.GetTextExtentPoint32W(dc,line,units,C.byref(size))
                            natural = max(natural,size.cx)
                        item['natural'] = natural
                    bubble_width = min(max_width,max(round(40*dpi),item['natural']+2*px))
                    preview = item['image'].preview((max(1,max_width-2*px),round(122*dpi))) if item.get('image') else None
                    if preview:bubble_width = max(bubble_width,preview[0][0]+2*px)
                    image_space = preview[0][1]+(round(8*dpi) if item['text'] else 0) if preview else 0
                    a.user.SetWindowPos(self.measurer,None,0,0,max(1,bubble_width-2*px),round(48*dpi),0x001c)
                    a.user.SetWindowTextW(self.measurer,item['text'])
                    rect = W.RECT(0,0,max(1,bubble_width-2*px),1000000)
                    a.user.SendMessageW(self.measurer,0x00B4,0,C.addressof(rect))
                    lines = max(1,a.user.SendMessageW(self.measurer,0x00BA,0,0))
                    text_height = lines*line_height+2 if item['text'] else 0
                    measured = (bubble_width,preview,image_space,lines,text_height)
                    item['measurements'][max_width] = measured
                bubble_width,preview,image_space,lines,text_height = measured
                x = width-margin-bubble_width if item['role'] == 'user' else margin
                if item['role'] == 'notice':x = (width-bubble_width)//2
                height = text_height+2*py+image_space
                item.update(x=x, y=y, width=bubble_width, height=height, lines=lines, px=px, py=py,
                            preview=preview,image_space=image_space,text_height=text_height)
                y += height+gap
        finally:
            a.gdi.SelectObject(dc, previous)
            a.user.ReleaseDC(self.hwnd, dc)
        return y-gap+margin

    def layout(self, bottom=False):
        if self.laying_out:return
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
                a.user.ShowScrollBar(self.hwnd,1,needed)
                a.user.GetClientRect(self.hwnd, C.byref(rect))
                self.content_height = self.measure(rect.right)
            self.starts = [item['y'] for item in self.bubbles]
            self.maximum = max(0, self.content_height-rect.bottom)
            self.offset = self.maximum if bottom else min(self.maximum, self.offset)
            self.geometry_ready = True
            info = SCROLLINFO(C.sizeof(SCROLLINFO), 0x07, 0, max(0, self.content_height-1), rect.bottom, self.offset, 0)
            a.user.SetScrollInfo(self.hwnd, 1, C.byref(info), True)
            self.place_bubbles()
        finally:self.laying_out = False

    def place_bubbles(self):
        # A clipped EDIT's saved pixels can include another bubble's old
        # background. Discard them and suppress intermediate move paints, then
        # repaint the viewport AND its child text controls at their final places.
        a = self.api
        visible = self.visible_bubbles()
        active = {id(item) for item in visible}
        focus = a.user.GetFocus()
        for hwnd,item in list(self.text_controls.items()):
            if id(item) not in active:
                if hwnd == focus:
                    # Preserve a focused text selection for Ctrl+C without
                    # assigning the offscreen conversation's global coordinates.
                    a.user.SetWindowPos(hwnd,None,0,-item['text_height']-8,0,0,0x011d)
                else:self.destroy_text(item)
        for item in visible:
            if not item['text']:continue
            if not item['hwnd']:
                style = 0x44000844 | (1 if item['role']=='notice' else 0)
                hwnd = a.user.CreateWindowExW(0,'EDIT',item['text'],style,0,0,1,1,
                    self.hwnd,None,self.chat.owner.instance,None)
                if not hwnd:raise C.WinError(C.get_last_error())
                item['hwnd'] = hwnd
                a.user.SendMessageW(hwnd,0x0030,self.chat.font,0)
                item['original'] = a.user.SetWindowLongPtrW(hwnd,-4,C.cast(self.bubble_callback,C.c_void_p).value)
                self.text_controls[hwnd] = item
            a.user.SetWindowPos(item['hwnd'],None,item['x']+item['px'],item['y']+item['py']+item['image_space']-self.offset,
                item['width']-2*item['px'],max(1,item['text_height']),0x011c)
            rect = W.RECT(0,0,item['width']-2*item['px'],max(1,item['text_height']))
            a.user.SendMessageW(item['hwnd'],0x00B4,0,C.addressof(rect))
            a.user.ShowWindow(item['hwnd'],5)
        a.user.RedrawWindow(self.hwnd,None,None,0x0185)

    def visible_bubbles(self):
        if not self.geometry_ready:return []
        rect = W.RECT()
        self.api.user.GetClientRect(self.hwnd,C.byref(rect))
        start = max(0,bisect_right(self.starts,self.offset)-1)
        end = bisect_left(self.starts,self.offset+rect.bottom)
        return [item for item in self.bubbles[start:end] if item['y']+item['height']>self.offset]

    def scroll_to(self, offset):
        offset = max(0, min(self.maximum, round(offset)))
        if offset == self.offset:return
        self.offset = offset
        info = SCROLLINFO(C.sizeof(SCROLLINFO), 0x04, 0, 0, 0, offset, 0)
        self.api.user.SetScrollInfo(self.hwnd, 1, C.byref(info), True)
        self.place_bubbles()

    def mouse_wheel(self, wparam):
        self.wheel_remainder += C.c_short((wparam>>16)&0xffff).value
        steps = int(self.wheel_remainder/120)
        self.wheel_remainder -= steps*120
        self.scroll_to(self.offset-steps*round(54*self.chat.dpi))

    def image_at(self, x, y):
        # Coordinates belong to the viewport, while bubble positions include
        # the scrolled-away content. Only the actual image is clickable.
        for item in self.visible_bubbles():
            preview = item.get('preview')
            if preview:
                left, top = item['x']+item['px'], item['y']+item['py']-self.offset
                width, height = preview[0]
                if left <= x < left+width and top <= y < top+height:return item['image']
        return None

    def paint(self, dc):
        a = self.api
        rect = W.RECT()
        a.user.GetClientRect(self.hwnd, C.byref(rect))
        a.user.FillRect(dc, C.byref(rect), self.chat.brush)
        for item in self.visible_bubbles():
            top = item.get('y', 0)-self.offset
            if 'width' not in item or top+item['height'] <= 0 or top >= rect.bottom:continue
            region = a.gdi.CreateRoundRectRgn(item['x'], top, item['x']+item['width']+1,
                top+item['height']+1, round(14*self.chat.dpi), round(14*self.chat.dpi))
            a.gdi.FillRgn(dc, region, self.brushes[item['role']])
            a.gdi.DeleteObject(region)
            if item.get('preview'):paint_image(a,dc,item['preview'],item['x']+item['px'],top+item['py'])

    def window_proc(self, hwnd, message, wparam, lparam):
        a = self.api
        if message == 0x0201:
            image = self.image_at(C.c_short(lparam&0xffff).value,C.c_short(lparam>>16&0xffff).value)
            if image:
                self.chat.show_image(image)
                return 0
        if message == 0x0020 and lparam&0xffff == 1:
            point = W.POINT()
            a.user.GetCursorPos(C.byref(point))
            a.user.ScreenToClient(hwnd,C.byref(point))
            if self.image_at(point.x,point.y):
                a.user.SetCursor(a.user.LoadCursorW(None,C.c_void_p(32649)))
                return 1
        if message == 0x000E:return len(self.plain_text)//2-1
        if message == 0x000D:
            if not wparam or not lparam:return 0
            count = min(wparam-1,len(self.plain_text)//2-1)
            C.memmove(lparam,self.plain_text,count*2)
            C.memset(lparam+count*2,0,2)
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
        if message == 0x0317:return a.user.DefWindowProcW(hwnd, message, wparam, lparam)
        if message == 0x0111:return 0
        if message == 0x0138:
            item = self.text_controls.get(lparam)
            if item:
                a.gdi.SetBkColor(wparam, rgb(self.COLOURS[item['role']]))
                a.gdi.SetTextColor(wparam, rgb('#827582' if item['role'] == 'notice' else '#594451'))
                return self.brushes[item['role']]
        if message == 0x0005 and self.bubbles:self.layout()
        if message == 0x020A:
            if self.chat.route_wheel(wparam,lparam):return 0
            self.mouse_wheel(wparam)
            return 0
        if message == 0x0115:
            command = wparam&0xffff
            rect = W.RECT()
            a.user.GetClientRect(hwnd, C.byref(rect))
            line, page = round(20*self.chat.dpi), max(1, rect.bottom-round(20*self.chat.dpi))
            position = {0:self.offset-line, 1:self.offset+line, 2:self.offset-page,
                        3:self.offset+page, 6:0, 7:self.maximum}.get(command, self.offset)
            if command in (4, 5):
                info = SCROLLINFO(C.sizeof(SCROLLINFO), 0x10)
                a.user.GetScrollInfo(hwnd, 1, C.byref(info))
                position = info.nTrackPos
            self.scroll_to(position)
            return 0
        return a.user.CallWindowProcW(self.original, hwnd, message, wparam, lparam)

    def bubble_proc(self, hwnd, message, wparam, lparam):
        item = self.text_controls.get(hwnd)
        if message == 0x020A:
            if self.chat.route_wheel(wparam,lparam):return 0
            self.mouse_wheel(wparam)
            return 0
        if item:return self.api.user.CallWindowProcW(item['original'], hwnd, message, wparam, lparam)
        return self.api.user.DefWindowProcW(hwnd, message, wparam, lparam)

    def dispose(self):
        # The owning chat has already destroyed all the child windows.
        self.bubbles.clear()
        self.starts.clear()
        self.geometry_ready = False
        self.text_controls.clear()
        self.plain_text = b'\0\0'
        self.measurer = None
        for brush in self.brushes.values():self.api.gdi.DeleteObject(brush)
        self.brushes.clear()
