"""Exercise long drafts through actual Win32 EDIT controls without API calls."""

import ctypes as C
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.argv += ['--qa-seconds', '120', '--qa-assets', str(ROOT / 'work/repaired-assets')]
from citlali_pet import app
from citlali_pet.ui import win32

win32.user.SetProcessDPIAware()
for name, result, arguments in (
    (
        'RedrawWindow',
        win32.W.BOOL,
        (win32.W.HWND, C.POINTER(win32.W.RECT), win32.W.HRGN, win32.W.UINT),
    ),
    ('HideCaret', win32.W.BOOL, (win32.W.HWND,)),
    ('ShowCaret', win32.W.BOOL, (win32.W.HWND,)),
):
    win32.signature(win32.user, name, result, *arguments)
for name, result, arguments in (
    (
        'BitBlt',
        win32.W.BOOL,
        (
            win32.W.HDC,
            C.c_int,
            C.c_int,
            C.c_int,
            C.c_int,
            win32.W.HDC,
            C.c_int,
            C.c_int,
            win32.W.DWORD,
        ),
    ),
    ('CreateCompatibleBitmap', win32.W.HBITMAP, (win32.W.HDC, C.c_int, C.c_int)),
    (
        'GetDIBits',
        C.c_int,
        (
            win32.W.HDC,
            win32.W.HBITMAP,
            win32.W.UINT,
            win32.W.UINT,
            C.c_void_p,
            C.POINTER(win32.BITMAPINFO),
            win32.W.UINT,
        ),
    ),
):
    win32.signature(win32.gdi, name, result, *arguments)
dwm = C.WinDLL('dwmapi')
errors = []
old_hook = sys.unraisablehook
sys.unraisablehook = lambda error: errors.append(repr(error.exc_value))
pet = app.DesktopPet()
win32.user.ShowWindow(pet.hwnd, 0)
pet.qa.report_path = ROOT / 'work/sources/chat-input-scroll-20261030/playback.json'


def pump(seconds=0.025):
    deadline = time.monotonic() + seconds
    message = win32.W.MSG()
    while time.monotonic() < deadline:
        while win32.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            if pet.chat and pet.chat.dialog_key(message):
                continue
            win32.user.TranslateMessage(C.byref(message))
            win32.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(0.001)
    dwm.DwmFlush()


def point(hwnd):
    rect = win32.W.RECT()
    win32.user.GetWindowRect(hwnd, C.byref(rect))
    return (((rect.left + rect.right) // 2) & 0xFFFF) | (
        (((rect.top + rect.bottom) // 2) & 0xFFFF) << 16
    )


def capture(hwnd):
    rect = win32.W.RECT()
    win32.user.GetClientRect(hwnd, C.byref(rect))
    screen = win32.user.GetDC(hwnd)
    dc = win32.gdi.CreateCompatibleDC(screen)
    bitmap = win32.gdi.CreateCompatibleBitmap(screen, rect.right, rect.bottom)
    previous = win32.gdi.SelectObject(dc, bitmap)
    try:
        assert win32.gdi.BitBlt(dc, 0, 0, rect.right, rect.bottom, screen, 0, 0, 0x00CC0020)
        win32.gdi.SelectObject(dc, previous)
        info = win32.BITMAPINFO()
        info.bmiHeader.biSize = C.sizeof(win32.BITMAPINFOHEADER)
        info.bmiHeader.biWidth, info.bmiHeader.biHeight = rect.right, -rect.bottom
        info.bmiHeader.biPlanes, info.bmiHeader.biBitCount = 1, 32
        pixels = C.create_string_buffer(rect.right * rect.bottom * 4)
        assert win32.gdi.GetDIBits(dc, bitmap, 0, rect.bottom, pixels, C.byref(info), 0)
        return Image.frombytes('RGB', (rect.right, rect.bottom), pixels.raw, 'raw', 'BGRX')
    finally:
        win32.gdi.SelectObject(dc, previous)
        win32.gdi.DeleteObject(bitmap)
        win32.gdi.DeleteDC(dc)
        win32.user.ReleaseDC(hwnd, screen)


def system_lines(number):
    def read(action, unused, pointer, flags):
        assert action == 0x0068
        C.cast(pointer, C.POINTER(win32.W.UINT)).contents.value = number
        return True

    return patch.object(win32.user, 'SystemParametersInfoW', side_effect=read)


try:
    pet.open_chat()
    chat = pet.chat
    chat.records = [
        ('assistant', f'历史记录 {i}：这些内容不应被输入框滚动影响。' * 4) for i in range(16)
    ]
    chat.render_transcript()
    view, editor = chat.transcript, chat.controls['input']
    view.scroll_to(view.maximum // 2)
    over_input, over_history = point(editor), point(view.hwnd)

    def first():
        return win32.user.SendMessageW(editor, 0x00CE, 0, 0)

    def wheel(recipient, delta=120, position=over_input, queued=False):
        function = win32.user.PostMessageW if queued else win32.user.SendMessageW
        function(recipient, 0x020A, (delta & 0xFFFF) << 16, position)
        pump(0.006)

    profiles = []
    for body in (
        '\r\n'.join(f'{i:03d} 未发送的多行草稿，保留文字和选区。' for i in range(76))[:1990],
        ('自动换行的长草稿，浏览时不移动光标。' * 110)[:1990],
    ):
        chat.set_text('input', body)
        expected = chat.text('input')
        win32.user.SetFocus(editor)
        win32.user.SendMessageW(editor, 0x00B1, 15, 35)
        win32.user.SendMessageW(editor, 0x0115, 7, 0)
        pump()
        assert first() > 10 and win32.user.SendMessageW(editor, 0x00BA, 0, 0) > 20
        expected_selection = win32.user.SendMessageW(editor, 0x00B0, 0, 0)
        history_position = view.offset
        bubble = next(item['hwnd'] for item in view.visible_bubbles() if item['hwnd'])
        recipients = {
            'input': editor,
            'history_bubble': bubble,
            'history': view.hwnd,
            'button': chat.controls['send'],
            'chat': chat.hwnd,
        }
        with system_lines(3):
            for queued in (False, True):
                for name, recipient in recipients.items():
                    win32.user.SetFocus(recipient)
                    if name == 'input':
                        win32.user.HideCaret(editor)
                    start = first()
                    wheel(recipient, 120, queued=queued)
                    assert first() < start, (name, queued, 'draft did not scroll up')
                    wheel(recipient, -120, queued=queued)
                    assert first() == start, (name, queued, 'draft did not scroll down')
                    assert win32.user.GetFocus() == recipient, 'Wheel stole focus'
                    assert view.offset == history_position, 'Input wheel moved history'
                    assert win32.user.SendMessageW(editor, 0x00B0, 0, 0) == expected_selection
                    assert chat.text('input') == expected
            win32.user.SetFocus(editor)
            win32.user.HideCaret(editor)
            start = first()
            for _ in range(3):
                wheel(editor, 30)
                assert first() == start
            wheel(editor, 30)
            assert first() == start - 3
            # Many messages pass through the actual application's message loop.
            started = time.perf_counter()
            for delta in [120] * 100 + [-120] * 100:
                win32.user.PostMessageW(editor, 0x020A, (delta & 0xFFFF) << 16, over_input)
            pump(0.08)
            assert time.perf_counter() - started < 2, 'Input scrolling blocked the UI'
            # Compare the live result against an explicit complete redraw.
            win32.user.HideCaret(editor)
            pump()
            actual = capture(editor)
            assert win32.user.RedrawWindow(editor, None, None, 0x0185)
            pump()
            assert ImageChops.difference(actual, capture(editor)).getbbox() is None, (
                'Stale input pixels'
            )
            actual.save(ROOT / 'work/chat-input-scroll-preview.png')
            wheel(editor, 120, position=over_history)
            assert view.offset < history_position and first() > 0
            view.scroll_to(history_position)
        win32.user.SendMessageW(editor, 0x0115, 7, 0)
        start = first()
        with system_lines(0):
            wheel(editor, 120)
        assert first() == start, 'System-disabled wheel scrolled anyway'
        with system_lines(0xFFFFFFFF):
            wheel(editor, 120)
            assert first() < start, 'Page scrolling preference was ignored'
        # The native scrollbar can reach both ends as an alternative to wheel.
        win32.user.SendMessageW(editor, 0x0115, 6, 0)
        assert first() == 0
        win32.user.SendMessageW(editor, 0x0115, 7, 0)
        assert first() > 10
        assert chat.text('input') == expected
        profiles.append(
            {'chars': len(expected), 'wrapped_lines': win32.user.SendMessageW(editor, 0x00BA, 0, 0)}
        )
    # A close/reopen keeps the draft; no network request or transcript entry.
    chat.close()
    chat.open()
    pump()
    assert chat.text('input') == expected
    assert len(chat.records) == 16 and not chat.history and not chat.busy
    chat.set_text('input', '短草稿')
    editor = chat.controls['input']
    over_input = point(editor)
    for delta in (120, -120) * 10:
        win32.user.SendMessageW(editor, 0x020A, (delta & 0xFFFF) << 16, over_input)
    assert chat.text('input') == '短草稿'
    assert not errors, errors
    result = {
        'long_draft_profiles': profiles,
        'direct_and_queued_focus_targets': list(recipients),
        'bidirectional_scroll': True,
        'fine_wheel_accumulation': True,
        'system_line_page_and_disabled_settings': True,
        'text_selection_focus_and_history_preserved': True,
        'rapid_queued_wheel_messages': 400,
        'input_pixels_match_clean_repaint': True,
        'native_scrollbar_reaches_both_ends': True,
        'close_reopen_keeps_draft': True,
        'short_input_no_parent_child_recursion': True,
        'api_requests': 0,
        'native_callback_errors': errors,
    }
    (ROOT / 'work/chat-input-scroll-validation.json').write_text(
        json.dumps(result, indent=2) + '\n'
    )
    print(json.dumps(result, indent=2))
finally:
    if pet.chat:
        pet.chat.close()
    win32.user.DestroyWindow(pet.hwnd)
    sys.unraisablehook = old_hook
