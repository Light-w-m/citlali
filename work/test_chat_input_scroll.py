"""Exercise long drafts through actual Win32 EDIT controls without API calls."""
import ctypes as C
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT/'src'))
sys.argv += ['--qa-seconds','120','--qa-assets',str(ROOT/'work/repaired-assets')]
from citlali_pet import app

app.user.SetProcessDPIAware()
for name, result, arguments in (
    ('RedrawWindow', app.W.BOOL, (app.W.HWND,C.POINTER(app.W.RECT),app.W.HRGN,app.W.UINT)),
    ('HideCaret', app.W.BOOL, (app.W.HWND,)),
    ('ShowCaret', app.W.BOOL, (app.W.HWND,)),
):
    app.signature(app.user,name,result,*arguments)
for name, result, arguments in (
    ('BitBlt', app.W.BOOL, (app.W.HDC,C.c_int,C.c_int,C.c_int,C.c_int,app.W.HDC,C.c_int,C.c_int,app.W.DWORD)),
    ('CreateCompatibleBitmap',app.W.HBITMAP,(app.W.HDC,C.c_int,C.c_int)),
    ('GetDIBits',C.c_int,(app.W.HDC,app.W.HBITMAP,app.W.UINT,app.W.UINT,C.c_void_p,C.POINTER(app.BITMAPINFO),app.W.UINT)),
):
    app.signature(app.gdi,name,result,*arguments)
dwm = C.WinDLL('dwmapi')
errors = []
old_hook = sys.unraisablehook
sys.unraisablehook = lambda error: errors.append(repr(error.exc_value))
pet = app.DesktopPet()
app.user.ShowWindow(pet.hwnd,0)
pet.qa_report = ROOT/'work/sources/chat-input-scroll-20261030/playback.json'


def pump(seconds=.025):
    deadline = time.monotonic()+seconds
    message = app.W.MSG()
    while time.monotonic() < deadline:
        while app.user.PeekMessageW(C.byref(message),None,0,0,1):
            if pet.chat and pet.chat.dialog_key(message):continue
            app.user.TranslateMessage(C.byref(message))
            app.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(.001)
    dwm.DwmFlush()


def point(hwnd):
    rect = app.W.RECT()
    app.user.GetWindowRect(hwnd,C.byref(rect))
    return (((rect.left+rect.right)//2)&0xffff) | ((((rect.top+rect.bottom)//2)&0xffff)<<16)


def capture(hwnd):
    rect = app.W.RECT()
    app.user.GetClientRect(hwnd,C.byref(rect))
    screen = app.user.GetDC(hwnd)
    dc = app.gdi.CreateCompatibleDC(screen)
    bitmap = app.gdi.CreateCompatibleBitmap(screen,rect.right,rect.bottom)
    previous = app.gdi.SelectObject(dc,bitmap)
    try:
        assert app.gdi.BitBlt(dc,0,0,rect.right,rect.bottom,screen,0,0,0x00CC0020)
        app.gdi.SelectObject(dc,previous)
        info = app.BITMAPINFO()
        info.bmiHeader.biSize = C.sizeof(app.BITMAPINFOHEADER)
        info.bmiHeader.biWidth, info.bmiHeader.biHeight = rect.right, -rect.bottom
        info.bmiHeader.biPlanes, info.bmiHeader.biBitCount = 1, 32
        pixels = C.create_string_buffer(rect.right*rect.bottom*4)
        assert app.gdi.GetDIBits(dc,bitmap,0,rect.bottom,pixels,C.byref(info),0)
        return Image.frombytes('RGB',(rect.right,rect.bottom),pixels.raw,'raw','BGRX')
    finally:
        app.gdi.SelectObject(dc,previous)
        app.gdi.DeleteObject(bitmap)
        app.gdi.DeleteDC(dc)
        app.user.ReleaseDC(hwnd,screen)


def system_lines(number):
    def read(action,unused,pointer,flags):
        assert action == 0x0068
        C.cast(pointer,C.POINTER(app.W.UINT)).contents.value = number
        return True
    return patch.object(app.user,'SystemParametersInfoW',side_effect=read)


try:
    pet.open_chat()
    chat = pet.chat
    chat.records = [('assistant',f'历史记录 {i}：这些内容不应被输入框滚动影响。'*4) for i in range(16)]
    chat.render_transcript()
    view, editor = chat.transcript, chat.controls['input']
    view.scroll_to(view.maximum//2)
    over_input, over_history = point(editor), point(view.hwnd)
    first = lambda: app.user.SendMessageW(editor,0x00CE,0,0)
    def wheel(recipient,delta=120,position=over_input,queued=False):
        function = app.user.PostMessageW if queued else app.user.SendMessageW
        function(recipient,0x020A,(delta&0xffff)<<16,position)
        pump(.006)

    profiles = []
    for body in ('\r\n'.join(f'{i:03d} 未发送的多行草稿，保留文字和选区。' for i in range(76))[:1990],
                 ('自动换行的长草稿，浏览时不移动光标。'*110)[:1990]):
        chat.set_text('input',body)
        expected = chat.text('input')
        app.user.SetFocus(editor)
        app.user.SendMessageW(editor,0x00B1,15,35)
        app.user.SendMessageW(editor,0x0115,7,0)
        pump()
        assert first() > 10 and app.user.SendMessageW(editor,0x00BA,0,0)>20
        expected_selection = app.user.SendMessageW(editor,0x00B0,0,0)
        history_position = view.offset
        bubble = next(item['hwnd'] for item in view.visible_bubbles() if item['hwnd'])
        recipients = {'input':editor,'history_bubble':bubble,'history':view.hwnd,
                      'button':chat.controls['send'],'chat':chat.hwnd}
        with system_lines(3):
            for queued in (False,True):
                for name,recipient in recipients.items():
                    app.user.SetFocus(recipient)
                    if name == 'input':app.user.HideCaret(editor)
                    start = first()
                    wheel(recipient,120,queued=queued)
                    assert first() < start, (name,queued,'draft did not scroll up')
                    wheel(recipient,-120,queued=queued)
                    assert first() == start, (name,queued,'draft did not scroll down')
                    assert app.user.GetFocus() == recipient, 'Wheel stole focus'
                    assert view.offset == history_position, 'Input wheel moved history'
                    assert app.user.SendMessageW(editor,0x00B0,0,0) == expected_selection
                    assert chat.text('input') == expected
            app.user.SetFocus(editor)
            app.user.HideCaret(editor)
            start = first()
            for _ in range(3):
                wheel(editor,30)
                assert first() == start
            wheel(editor,30)
            assert first() == start-3
            # Many messages pass through the actual application's message loop.
            started = time.perf_counter()
            for delta in [120]*100+[-120]*100:
                app.user.PostMessageW(editor,0x020A,(delta&0xffff)<<16,over_input)
            pump(.08)
            assert time.perf_counter()-started < 2, 'Input scrolling blocked the UI'
            # Compare the live result against an explicit complete redraw.
            app.user.HideCaret(editor)
            pump()
            actual = capture(editor)
            assert app.user.RedrawWindow(editor,None,None,0x0185)
            pump()
            assert ImageChops.difference(actual,capture(editor)).getbbox() is None, 'Stale input pixels'
            actual.save(ROOT/'work/chat-input-scroll-preview.png')
            wheel(editor,120,position=over_history)
            assert view.offset < history_position and first() > 0
            view.scroll_to(history_position)
        app.user.SendMessageW(editor,0x0115,7,0)
        start = first()
        with system_lines(0):wheel(editor,120)
        assert first() == start, 'System-disabled wheel scrolled anyway'
        with system_lines(0xffffffff):
            wheel(editor,120)
            assert first() < start, 'Page scrolling preference was ignored'
        # The native scrollbar can reach both ends as an alternative to wheel.
        app.user.SendMessageW(editor,0x0115,6,0)
        assert first() == 0
        app.user.SendMessageW(editor,0x0115,7,0)
        assert first() > 10
        assert chat.text('input') == expected
        profiles.append({'chars':len(expected),'wrapped_lines':app.user.SendMessageW(editor,0x00BA,0,0)})
    # A close/reopen keeps the draft; no network request or transcript entry.
    chat.close()
    chat.open()
    pump()
    assert chat.text('input') == expected
    assert len(chat.records) == 16 and not chat.history and not chat.busy
    chat.set_text('input','短草稿')
    editor = chat.controls['input']
    over_input = point(editor)
    for delta in (120,-120)*10:
        app.user.SendMessageW(editor,0x020A,(delta&0xffff)<<16,over_input)
    assert chat.text('input') == '短草稿'
    assert not errors, errors
    result = {'long_draft_profiles':profiles,'direct_and_queued_focus_targets':list(recipients),
              'bidirectional_scroll':True,'fine_wheel_accumulation':True,'system_line_page_and_disabled_settings':True,
              'text_selection_focus_and_history_preserved':True,'rapid_queued_wheel_messages':400,
              'input_pixels_match_clean_repaint':True,'native_scrollbar_reaches_both_ends':True,
              'close_reopen_keeps_draft':True,'short_input_no_parent_child_recursion':True,
              'api_requests':0,'native_callback_errors':errors}
    (ROOT/'work/chat-input-scroll-validation.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
finally:
    if pet.chat:pet.chat.close()
    app.user.DestroyWindow(pet.hwnd)
    sys.unraisablehook = old_hook
