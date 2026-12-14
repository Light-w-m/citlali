"""Compare live scroll pixels to a clean repaint, without PrintWindow masking bugs."""

import ctypes as C
import json
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
baseline = '--record-baseline' in sys.argv
sys.argv += ['--qa-seconds', '120', '--qa-assets', str(ROOT / 'work/repaired-assets')]
from citlali_pet import app
from citlali_pet.ui.chat_images import load_image

a = app
a.user.SetProcessDPIAware()
a.signature(a.user, 'RedrawWindow', a.W.BOOL, a.W.HWND, C.POINTER(a.W.RECT), a.W.HRGN, a.W.UINT)
a.signature(
    a.gdi,
    'BitBlt',
    a.W.BOOL,
    a.W.HDC,
    C.c_int,
    C.c_int,
    C.c_int,
    C.c_int,
    a.W.HDC,
    C.c_int,
    C.c_int,
    a.W.DWORD,
)
a.signature(a.gdi, 'CreateCompatibleBitmap', a.W.HBITMAP, a.W.HDC, C.c_int, C.c_int)
a.signature(
    a.gdi,
    'GetDIBits',
    C.c_int,
    a.W.HDC,
    a.W.HBITMAP,
    a.W.UINT,
    a.W.UINT,
    C.c_void_p,
    C.POINTER(a.BITMAPINFO),
    a.W.UINT,
)
dwm = C.WinDLL('dwmapi')
pet = a.DesktopPet()
a.user.ShowWindow(pet.hwnd, 0)
pet.qa.report_path = ROOT / 'work/sources/chat-scroll-playback.json'


def pump(seconds=0.03):
    deadline = time.monotonic() + seconds
    message = a.W.MSG()
    while time.monotonic() < deadline:
        while a.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            if pet.chat and pet.chat.dialog_key(message):
                continue
            a.user.TranslateMessage(C.byref(message))
            a.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(0.001)
    dwm.DwmFlush()


def capture(hwnd):
    rect = a.W.RECT()
    a.user.GetClientRect(hwnd, C.byref(rect))
    screen = a.user.GetDC(hwnd)
    dc = a.gdi.CreateCompatibleDC(screen)
    bitmap = a.gdi.CreateCompatibleBitmap(screen, rect.right, rect.bottom)
    previous = a.gdi.SelectObject(dc, bitmap)
    try:
        assert a.gdi.BitBlt(dc, 0, 0, rect.right, rect.bottom, screen, 0, 0, 0x00CC0020)
        a.gdi.SelectObject(dc, previous)
        info = a.BITMAPINFO()
        info.bmiHeader.biSize = C.sizeof(a.BITMAPINFOHEADER)
        info.bmiHeader.biWidth, info.bmiHeader.biHeight = rect.right, -rect.bottom
        info.bmiHeader.biPlanes, info.bmiHeader.biBitCount = 1, 32
        pixels = C.create_string_buffer(rect.right * rect.bottom * 4)
        assert a.gdi.GetDIBits(dc, bitmap, 0, rect.bottom, pixels, C.byref(info), 0)
        return Image.frombytes('RGB', (rect.right, rect.bottom), pixels.raw, 'raw', 'BGRX')
    finally:
        a.gdi.SelectObject(dc, previous)
        a.gdi.DeleteObject(bitmap)
        a.gdi.DeleteDC(dc)
        a.user.ReleaseDC(hwnd, screen)


try:
    pet.open_chat()
    chat = pet.chat
    a.user.ShowWindow(chat.hwnd, 5)
    a.user.SetForegroundWindow(chat.hwnd)
    a.user.SetFocus(chat.hwnd)
    records = []
    for index in range(7):
        records.extend(
            [
                (
                    'user',
                    f'第 {index + 1} 个问题：上下滚动时，完整显示这几行中文文字。\n这一行包含 ABC 123 和标点。',
                ),
                (
                    'assistant',
                    '滚动时，每个气泡中的文字都应该保持完整。长段落自动换行，向上或向下移动后，不应该出现横向空白条。'
                    * 2,
                ),
            ]
        )
    fixture = ROOT / 'work/sources/chat-scroll-fixture.png'
    fixture.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (480, 240), '#b9d9f6').save(fixture)
    records.insert(4, ('user', '这是一条带图片的消息。', load_image(fixture)))
    chat.records = records
    chat.render_transcript()
    view = chat.transcript
    pump(0.1)
    assert chat.hwnd and view.maximum > 500
    offsets = [
        0,
        54,
        108,
        162,
        216,
        270,
        324,
        378,
        432,
        486,
        540,
        700,
        1000,
        680,
        420,
        190,
        0,
        view.maximum,
        view.maximum - 110,
        view.maximum - 330,
        450,
        150,
        600,
        250,
    ]
    differences = []
    for index, offset in enumerate(offsets):
        if index in (4, 9, 14, 19):
            # Let successive wheel moves accumulate before the clean repaint
            # comparison, just as when repeatedly scrolling a real conversation.
            for delta in [-120] * 8 + [120] * 6 + [-120] * 4:
                a.user.SendMessageW(view.hwnd, 0x020A, (delta & 0xFFFF) << 16, 0)
            pump()
        view.scroll_to(offset)
        pump()
        actual = capture(view.hwnd)
        assert a.user.RedrawWindow(view.hwnd, None, None, 0x0185)
        pump()
        clean = capture(view.hwnd)
        delta = ImageChops.difference(actual, clean)
        red, green, blue = delta.split()
        mask = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        count = actual.width * actual.height - mask.histogram()[0]
        if count:
            differences.append({'step': index, 'offset': view.offset, 'different_pixels': count})
            if len(differences) == 1:
                actual.save(
                    ROOT
                    / (
                        'work/sources/chat-scroll-before.png'
                        if baseline
                        else 'work/sources/chat-scroll-failure.png'
                    )
                )
                clean.save(ROOT / 'work/sources/chat-scroll-clean.png')
        if index == 7:
            actual.save(ROOT / 'work/chat-scroll-preview.png')
    report = {
        'live_capture_without_printwindow': True,
        'scroll_positions_tested': len(offsets),
        'consecutive_wheel_moves': 72,
        'positions_needing_extra_repaint': differences,
        'pixel_identical_to_clean_repaint': not differences,
        'text_and_image_bubbles': fixture.exists(),
    }
    path = ROOT / (
        'work/sources/chat-scroll-baseline.json' if baseline else 'work/chat-scroll-validation.json'
    )
    path.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    if not baseline:
        assert not differences, 'Scrolling left stale pixels; see the live capture report'
finally:
    if pet.chat:
        pet.chat.close()
    a.user.DestroyWindow(pet.hwnd)
