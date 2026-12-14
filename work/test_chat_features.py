"""Exercise image chat and persistent floating-window behaviour."""

import ctypes as C
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.argv += ['--qa-seconds', '120', '--qa-assets', str(ROOT / 'work/repaired-assets')]
from citlali_pet import app
from citlali_pet.ui import chat_window, deepseek, win32
from citlali_pet.ui.chat_images import ImageMessage

fixture = ROOT / 'work/sources/chat-vision-fixture.png'
image = Image.new('RGB', (480, 240), 'white')
draw = ImageDraw.Draw(image)
draw.ellipse((30, 45, 170, 185), fill='#2277dd')
draw.rectangle((270, 55, 410, 175), fill='#f07020')
draw.text((195, 210), 'PET 6248', fill='black')
image.save(fixture)
win32.user.SetProcessDPIAware()
win32.signature(win32.user, 'SetActiveWindow', win32.W.HWND, win32.W.HWND)
win32.signature(win32.user, 'GetActiveWindow', win32.W.HWND)
win32.signature(win32.user, 'IsWindowVisible', win32.W.BOOL, win32.W.HWND)
pet = app.DesktopPet()
win32.user.ShowWindow(pet.hwnd, 0)
pet.qa.report_path = ROOT / 'work/sources/chat-features-playback.json'


def pump(seconds=0.06):
    deadline = time.monotonic() + seconds
    message = win32.W.MSG()
    while time.monotonic() < deadline:
        while win32.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            if pet.chat and pet.chat.dialog_key(message):
                continue
            win32.user.TranslateMessage(C.byref(message))
            win32.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(0.002)


def await_image():
    deadline = time.monotonic() + 8
    while pet.chat.preparing_image and time.monotonic() < deadline:
        pump()
    assert pet.chat.attachment and not pet.chat.preparing_image


try:
    pet.open_chat()
    chat = pet.chat
    pump()
    assert chat.text('status') == ''
    # All child controls, including image selection, remain inside the popup.
    win32.user.SendMessageW(chat.controls['input'], 0x0201, 0, 0)
    win32.user.SendMessageW(chat.controls['input'], 0x0202, 0, 0)
    pump()
    assert chat.hwnd

    def chooser(hwnd):
        chat.window_proc(hwnd, 0x0006, 0, 0)
        pump()
        assert chat.hwnd, 'The owned file chooser dismissed the chat'
        return str(fixture)

    with (
        patch.object(chat_window, 'choose_image', side_effect=chooser),
        patch.object(deepseek, 'ask') as network,
    ):
        chat.invoke(chat.IMAGE)
        await_image()
        network.assert_not_called()
    assert chat.attachment_preview and chat.attachment.name == fixture.name
    chat.invoke(chat.REMOVE_IMAGE)
    assert chat.attachment is None
    chat.attach_image(fixture)
    await_image()
    calls = []

    def answer(question, history):
        assert isinstance(question, ImageMessage)
        calls.append(question)
        return '左边是蓝色圆形，右边是橙色方框。'

    with (
        patch.object(deepseek, 'load_api_key', return_value='sk-test-only-12345678'),
        patch.object(deepseek, 'ask', side_effect=answer),
    ):
        chat.set_text('input', '请描述这张图片')
        chat.send()
        deadline = time.monotonic() + 5
        while chat.busy and time.monotonic() < deadline:
            pump()
    assert len(calls) == 1 and chat.history[-1][1].startswith('左边')
    assert chat.transcript.bubbles[0]['preview'], 'Sent image did not appear in its bubble'
    assert chat.attachment is None and chat.text('status') == ''
    chat.set_text('input', '未发送的草稿')
    chat_handle = chat.hwnd
    outside = win32.user.CreateWindowExW(
        0,
        'STATIC',
        'Floating chat verification',
        0x00CF0000,
        20,
        20,
        180,
        80,
        None,
        None,
        pet.instance,
        None,
    )
    assert outside
    try:
        # Activate only windows in this test's thread. This delivers the same
        # WM_ACTIVATE transition without taking the user's foreground window.
        win32.user.ShowWindow(outside, 4)
        win32.user.SetActiveWindow(chat_handle)
        assert win32.user.GetActiveWindow() == chat_handle
        win32.user.SetActiveWindow(outside)
        pump(0.15)
        assert win32.user.GetActiveWindow() == outside
        assert chat.hwnd == chat_handle and win32.user.IsWindowVisible(chat_handle)
        assert chat.text('input') == '未发送的草稿' and chat.history
        win32.user.SendMessageW(chat_handle, 0x0111, chat.CLOSE, chat.controls['close'])
        assert not chat.hwnd and pet.bits, 'The chat close button should close only the chat'
    finally:
        win32.user.DestroyWindow(outside)
    chat.open()
    pump()
    assert chat.text('input') == '未发送的草稿' and chat.history, (
        'Reopening lost the draft or conversation'
    )
    result = {
        'shortcut_hint_removed': True,
        'inside_click_keeps_chat': True,
        'outside_activation_keeps_chat_visible': True,
        'explicit_close_preserves_draft_and_history': True,
        'owned_image_picker_does_not_dismiss': True,
        'selected_image_preview_and_remove': True,
        'no_upload_until_send': True,
        'image_only_added_capability': True,
        'image_in_sent_bubble': True,
        'computer_tools': False,
    }
    (ROOT / 'work/chat-features-validation.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
finally:
    if pet.chat:
        pet.chat.close()
    win32.user.DestroyWindow(pet.hwnd)
