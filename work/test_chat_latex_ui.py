"""Verify offline LaTeX replies in the actual Win32 chat viewport."""
import ctypes as C
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / 'work/sources/chat-latex-20261201'
OUTPUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT / 'src'))
sys.argv += ['--qa-seconds', '120', '--qa-assets', str(ROOT / 'work/repaired-assets')]

from citlali_pet import app
from citlali_pet.ui import chat_transcript, deepseek


MIXED = (
    r'中文开头，行内公式 $x^2+\alpha$ 后面继续中文和 ABC。'
    '\n'
    r'也可以用 \(\sqrt{x}\) 表示平方根。'
    '\n'
    r'\[\frac{\sum_{i=1}^n i}{n}=\frac{n+1}{2}\]'
    '\n公式之后的中文在下一行。'
)
WIDE = '$$' + '+'.join(f'x_{{{i}}}^{{2}}' for i in range(12)) + '$$'
CODE = '代码 `$x^2$` 和价格 $5、$10 保留原文。\n```tex\n$$x^2$$\n```'
BAD = r'缺少右括号的公式 $\frac{1}{$，后面的中文仍然可读。'


def configure_capture():
    app.signature(app.user, 'ClientToScreen', app.W.BOOL, app.W.HWND, C.POINTER(app.W.POINT))
    app.signature(app.gdi, 'BitBlt', app.W.BOOL, app.W.HDC, app.C.c_int,
                  app.C.c_int, app.C.c_int, app.C.c_int, app.W.HDC,
                  app.C.c_int, app.C.c_int, app.W.DWORD)
    app.signature(app.gdi, 'CreateCompatibleBitmap', app.W.HBITMAP, app.W.HDC,
                  app.C.c_int, app.C.c_int)
    app.signature(app.gdi, 'GetDIBits', app.C.c_int, app.W.HDC, app.W.HBITMAP,
                  app.W.UINT, app.W.UINT, app.C.c_void_p,
                  app.C.POINTER(app.BITMAPINFO), app.W.UINT)


def capture(hwnd):
    """Read this test window's pixels, including its otherwise native text children."""
    rect = app.W.RECT()
    assert app.user.GetClientRect(hwnd, C.byref(rect))
    window_dc = app.user.GetDC(hwnd)
    memory_dc = app.gdi.CreateCompatibleDC(window_dc)
    bitmap = app.gdi.CreateCompatibleBitmap(window_dc, rect.right, rect.bottom)
    old_bitmap = app.gdi.SelectObject(memory_dc, bitmap)
    try:
        assert app.gdi.BitBlt(memory_dc, 0, 0, rect.right, rect.bottom,
                              window_dc, 0, 0, 0x00CC0020)
        app.gdi.SelectObject(memory_dc, old_bitmap)
        info = app.BITMAPINFO()
        info.bmiHeader.biSize = C.sizeof(app.BITMAPINFOHEADER)
        info.bmiHeader.biWidth, info.bmiHeader.biHeight = rect.right, -rect.bottom
        info.bmiHeader.biPlanes, info.bmiHeader.biBitCount = 1, 32
        pixels = C.create_string_buffer(rect.right * rect.bottom * 4)
        assert app.gdi.GetDIBits(memory_dc, bitmap, 0, rect.bottom, pixels,
                               C.byref(info), 0) == rect.bottom
        return Image.frombytes('RGB', (rect.right, rect.bottom), pixels.raw, 'raw', 'BGRX')
    finally:
        app.gdi.SelectObject(memory_dc, old_bitmap)
        app.gdi.DeleteObject(bitmap)
        app.gdi.DeleteDC(memory_dc)
        app.user.ReleaseDC(hwnd, window_dc)


def pump(pet, seconds=.04):
    deadline = time.monotonic() + seconds
    message = app.W.MSG()
    while time.monotonic() < deadline:
        while app.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            assert message.message != 0x0012, 'Chat unexpectedly closed the pet'
            if pet.chat and pet.chat.dialog_key(message):
                continue
            app.user.TranslateMessage(C.byref(message))
            app.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(.001)


def select_message(view, item):
    view.scroll_to(item['y'] - round(6 * view.chat.dpi))
    x = item['x'] + item['px'] + 2
    y = item['y'] - view.offset + item['py'] + 2
    app.user.SendMessageW(view.hwnd, 0x0201, 1, x | (y << 16))
    app.user.SendMessageW(view.hwnd, 0x0202, 0, x | (y << 16))
    return app.W.POINT(x, y)


def verify_scale(pet, dpi):
    with patch.object(app.user, 'GetDpiForWindow', return_value=dpi):
        pet.open_chat()
    chat = pet.chat
    try:
        assert chat.dpi == dpi / 96, (dpi, chat.dpi)
        app.user.ShowWindow(chat.hwnd, 5)
        app.user.SetForegroundWindow(chat.hwnd)
        chat.records.clear()
        chat.history.clear()
        prompt = r'这条是用户输入的原文 $x^2$。'
        with patch.object(deepseek, 'load_api_key', return_value='ui-test-key'), \
             patch.object(deepseek, 'ask', return_value=MIXED) as ask:
            chat.set_text('input', prompt)
            chat.send()
            deadline = time.monotonic() + 5
            while chat.busy and time.monotonic() < deadline:
                pump(pet)
            assert not chat.busy and ask.call_count == 1
        assert [record[:2] for record in chat.records] == [('user', prompt), ('assistant', MIXED)]
        chat.records.extend((('assistant', WIDE), ('assistant', CODE), ('assistant', BAD),
                             ('assistant', '这是一条可以选中文字的普通回复。')))
        chat.records.extend(('assistant', f'后续第 {index} 条普通回复。' * 5) for index in range(10))
        chat.render_transcript()
        view = chat.transcript
        user, mixed, wide, code, invalid, plain = view.bubbles[:6]
        assert mixed['rich_layout'] is not None and len(mixed['rich_layout'].formulas) == 3
        assert wide['rich_layout'] is not None and len(wide['rich_layout'].formulas) == 1
        assert code['rich_layout'] is not None and not code['rich_layout'].formulas
        for item in (user, invalid, plain):
            assert not item.get('rich_layout'), item['text']
            view.scroll_to(item['y'])
            assert item['hwnd'] and item['hwnd'] in view.text_controls
        assert MIXED in chat.text('transcript') and WIDE in chat.text('transcript')
        assert prompt in chat.text('transcript')

        for item in (mixed, wide):
            layout = item['rich_layout']
            assert not item['hwnd']
            assert 0 < layout.height <= item['height'] - 2 * item['py']
            for x, y, formula in layout.formulas:
                assert 0 <= x < x + formula.width <= item['width'] - 2 * item['px']
                assert 0 <= y < y + formula.height <= layout.height
                left = item['x'] + item['px'] + x
                top = item['y'] + item['py'] + y
                view.scroll_to(top - 5)
                pump(pet)
                frame = capture(view.hwnd)
                top -= view.offset
                assert 0 <= top < top + formula.height <= frame.height
                pixels = frame.crop((left, top, left + formula.width, top + formula.height))
                expected = Image.frombytes('RGB', formula.preview[0], formula.preview[1], 'raw', 'BGRX')
                assert expected.convert('L').getextrema()[0] < 160, (dpi, item['text'])
                assert pixels.tobytes() == expected.tobytes(), (dpi, 'formula pixels clipped or stale')

        point = select_message(view, mixed)
        assert app.user.GetFocus() == view.hwnd
        key_state = app.user.GetKeyState
        with patch.object(chat_transcript, 'copy_text') as copy, \
             patch.object(app.user, 'GetKeyState', side_effect=lambda key: -32768 if key == 17 else key_state(key)):
            app.user.SendMessageW(view.hwnd, 0x0100, ord('C'), 0)
            copy.assert_called_once_with(app, view.hwnd, mixed['text'])
        assert app.user.ClientToScreen(view.hwnd, C.byref(point))
        screen_point = (point.x & 0xffff) | ((point.y & 0xffff) << 16)
        with patch.object(chat_transcript, 'copy_text') as copy, \
             patch.object(app.user, 'TrackPopupMenuEx', return_value=1) as open_menu:
            app.user.SendMessageW(view.hwnd, 0x007B, view.hwnd, screen_point)
            open_menu.assert_called_once()
            copy.assert_called_once_with(app, view.hwnd, mixed['text'])

        # Compare the actual scroll paint with an independent forced redraw,
        # including positions that crop the top or bottom of a formula bubble.
        offsets = [
            0, mixed['y'], mixed['y'] + mixed['height'] // 2, wide['y'],
            wide['y'] + wide['height'] // 2, code['y'], view.maximum, mixed['y']
        ]
        for offset in offsets:
            view.scroll_to(offset)
            pump(pet)
            actual = capture(view.hwnd)
            assert app.user.RedrawWindow(view.hwnd, None, None, 0x0185)
            pump(pet)
            clean = capture(view.hwnd)
            assert actual.tobytes() == clean.tobytes(), (dpi, offset)
            if offset == mixed['y']:
                assert len(actual.getcolors(actual.width * actual.height)) > 10
                actual.save(OUTPUT / f'chat-formulas-{dpi}-dpi.png')
        return {'dpi': dpi, 'formula_bounds_and_visible_ink': 4, 'scroll_checks': len(offsets),
                'source_copy_verified': True, 'plain_text_keeps_native_edit': True}
    finally:
        chat.close()


def main():
    app.user.SetProcessDPIAware()
    configure_capture()
    errors = []
    old_hook = sys.unraisablehook
    sys.unraisablehook = lambda error: errors.append(repr(error.exc_value))
    pet = app.DesktopPet()
    app.user.ShowWindow(pet.hwnd, 0)
    pet.qa_report = OUTPUT / 'ui-playback.json'
    try:
        with patch.object(deepseek, 'post_chat', side_effect=AssertionError('Network is forbidden in QA')) as network:
            scales = [verify_scale(pet, dpi) for dpi in (96, 144)]
            network.assert_not_called()
        assert not errors, errors
        report = {'scales': scales, 'network_calls': 0, 'native_callback_errors': errors}
        (OUTPUT / 'ui-validation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, indent=2))
    finally:
        if pet.chat:
            pet.chat.close()
        app.user.DestroyWindow(pet.hwnd)
        sys.unraisablehook = old_hook


if __name__ == '__main__':
    main()
