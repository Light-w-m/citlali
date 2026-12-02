"""Exercise only our QA Win32 chat/image windows with synthetic local images."""
import ctypes as C
import gc
import hashlib
import json
import logging
from pathlib import Path
import sys
import time
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT/'work/sources/chat-image-viewer-20261112'
OUTPUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT/'src'))
sys.argv += ['--qa-seconds','600' if '--preview' in sys.argv else '180',
             '--qa-assets',str(ROOT/'work/repaired-assets')]
from citlali_pet import app
from citlali_pet.ui import chat_image_viewer, deepseek
from citlali_pet.ui.chat_images import ImageMessage, load_image

app.user.SetProcessDPIAware()
for name, result, arguments in (
    ('ClientToScreen',app.W.BOOL,(app.W.HWND,C.POINTER(app.W.POINT))),
    ('IsWindow',app.W.BOOL,(app.W.HWND,)),
    ('SetActiveWindow',app.W.HWND,(app.W.HWND,)),
    ('GetActiveWindow',app.W.HWND,()),
    ('GetGuiResources',app.W.DWORD,(app.W.HANDLE,app.W.DWORD)),
):
    app.signature(app.user,name,result,*arguments)
app.signature(app.kernel,'GetCurrentProcess',app.W.HANDLE)

errors = []
old_hook = sys.unraisablehook
sys.unraisablehook = lambda error: errors.append(repr(error.exc_value))


class ErrorCapture(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.ERROR:errors.append(record.getMessage())


error_capture = ErrorCapture()
logging.getLogger().addHandler(error_capture)
pet = app.DesktopPet()
app.user.ShowWindow(pet.hwnd,0)
pet.qa_report = OUTPUT/'playback.json'
outside = None
result = {'fixture_only':True,'real_api_keys_read':False,'network_calls':0}


def pump(seconds=.045):
    deadline = time.monotonic()+seconds
    message = app.W.MSG()
    while time.monotonic() < deadline:
        while app.user.PeekMessageW(C.byref(message),None,0,0,1):
            if message.message == 0x0012:
                raise AssertionError('Image window posted WM_QUIT or closed the QA pet')
            if pet.chat and pet.chat.dialog_key(message):continue
            app.user.TranslateMessage(C.byref(message))
            app.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(.001)


def packed(x,y):
    return (round(x)&0xffff)|((round(y)&0xffff)<<16)


def activate(hwnd):
    app.user.ShowWindow(hwnd,4)
    app.user.SetActiveWindow(hwnd)
    app.user.SetFocus(hwnd)
    pump()
    assert app.user.GetActiveWindow() == hwnd,'QA window activation was refused'


def key(hwnd,value):
    app.user.PostMessageW(hwnd,0x0100,value,0)
    app.user.PostMessageW(hwnd,0x0101,value,0)
    pump()


def title(hwnd):
    buffer = C.create_unicode_buffer(app.user.GetWindowTextLengthW(hwnd)+1)
    app.user.GetWindowTextW(hwnd,buffer,len(buffer))
    return buffer.value


def attach(chat,path):
    chat.attach_image(path)
    deadline = time.monotonic()+8
    while chat.preparing_image and time.monotonic()<deadline:pump()
    assert chat.attachment and not chat.preparing_image,chat.status
    return chat.attachment


def viewer_for(chat,image):
    pump()
    viewer = chat.image_viewer
    assert viewer and viewer.hwnd and app.user.IsWindow(viewer.hwnd),chat.status
    assert viewer.image is image and viewer.image.data is image.data
    assert image.name in title(viewer.hwnd)
    assert f'{image.width} × {image.height}' in title(viewer.hwnd)
    assert app.user.GetActiveWindow() == viewer.hwnd
    assert chat.hwnd and pet.bits
    return viewer


def click_image(chat,item,partially_clipped=False):
    view = chat.transcript
    left,top = item['x']+item['px'],item['y']+item['py']-view.offset
    width,height = item['preview'][0]
    rect = app.W.RECT()
    app.user.GetClientRect(view.hwnd,C.byref(rect))
    visible_top,visible_bottom = max(0,top),min(rect.bottom,top+height)
    assert visible_bottom>visible_top
    if partially_clipped:assert top<0<top+height
    x,y = left+width//2,(visible_top+visible_bottom)//2
    assert view.image_at(x,y) is item['image']
    app.user.SendMessageW(view.hwnd,0x0201,1,packed(x,y))
    app.user.SendMessageW(view.hwnd,0x0202,0,packed(x,y))
    return viewer_for(chat,item['image'])


def close_x(chat,viewer):
    handle = viewer.hwnd
    app.user.PostMessageW(handle,0x0112,0xf060,0)  # Native caption close button.
    pump()
    assert not chat.image_viewer and not app.user.IsWindow(handle)
    assert viewer.brush is None and viewer.cached is None
    assert chat.hwnd and pet.bits


try:
    fixture = OUTPUT/'synthetic-viewer-fixture.png'
    source = Image.new('RGB',(1800,1200),'#f5ede5')
    draw = ImageDraw.Draw(source)
    for x in range(0,1800,100):draw.line((x,0,x,1200),fill='#c0b8b0',width=2)
    for y in range(0,1200,100):draw.line((0,y,1800,y),fill='#c0b8b0',width=2)
    draw.ellipse((110,160,760,810),fill='#2277dd')
    draw.rectangle((1040,210,1660,830),fill='#f07020')
    draw.text((750,1070),'SYNTHETIC QA 6248',fill='black',stroke_width=1)
    source.save(fixture)
    second_path = OUTPUT/'synthetic-second-image.png'
    Image.new('RGB',(320,640),'#d870b0').save(second_path)

    with patch.object(deepseek,'load_api_key',return_value='sk-test-only-12345678'), \
         patch.object(deepseek,'post_chat',side_effect=AssertionError('Network is forbidden in UI QA')) as network:
        pet.open_chat()
        chat = pet.chat
        activate(chat.hwnd)
        image = attach(chat,fixture)
        payload_hash = hashlib.sha256(image.data).hexdigest()
        # Removing this QA-only original proves the viewer uses upload bytes.
        fixture.unlink()
        draft = '保留这个草稿，先检查图片是否发错。'
        chat.set_text('input',draft)
        app.user.SendMessageW(chat.controls['attachment_preview'],0x00f5,0,0)  # BM_CLICK
        viewer = viewer_for(chat,image)
        assert chat.attachment is image and chat.text('input') == draft
        assert viewer.pixels.size == (1800,1200)
        fit_geometry = viewer.geometry()
        assert viewer.fit and fit_geometry[0]>=-1 and fit_geometry[1]>=-1
        assert abs(fit_geometry[2]/fit_geometry[3]-1.5)<1e-6

        # The viewer and chat can exchange real activation without dismissal.
        activate(chat.hwnd)
        assert chat.image_viewer is viewer and app.user.IsWindow(viewer.hwnd)
        activate(viewer.hwnd)
        assert chat.hwnd
        point = app.W.POINT(viewer.viewport()[0]//2,viewer.viewport()[1]//2)
        app.user.ClientToScreen(viewer.hwnd,C.byref(point))
        for _ in range(8):
            app.user.SendMessageW(viewer.hwnd,0x020a,120<<16,packed(point.x,point.y))
        pump()
        assert not viewer.fit and viewer.zoom>1 and viewer.zoom<=4
        viewer.geometry()
        old_pan = viewer.pan
        app.user.SendMessageW(viewer.hwnd,0x0201,1,packed(250,200))
        app.user.SendMessageW(viewer.hwnd,0x0200,1,packed(315,245))
        app.user.SendMessageW(viewer.hwnd,0x0202,0,packed(315,245))
        pump()
        assert viewer.pan != old_pan and viewer.drag is None
        assert hashlib.sha256(image.data).hexdigest() == payload_hash
        app.user.SendMessageW(viewer.hwnd,0x0203,1,packed(315,245))
        pump()
        assert viewer.fit and viewer.pan == (0,0)
        assert abs(viewer.zoom-fit_geometry[2]/image.width)<1e-6
        close_x(chat,viewer)
        assert chat.text('input') == draft
        result.update(pending_thumbnail_click_opens=True,original_file_not_needed=True,
                      exact_in_memory_upload_bytes=True,filename_and_dimensions_visible=True,
                      aspect_ratio_fit=True,wheel_zoom=True,drag_pan=True,double_click_restore=True,
                      chat_viewer_focus_family=True,native_close_keeps_chat=True)

        # Send one image-only and one image+text via the real async message path.
        calls = []
        def reply(question,history):
            assert isinstance(question,ImageMessage)
            calls.append((question,list(history)))
            return '这是合成测试图片，可以继续查看已经发送的图片。'
        with patch.object(deepseek,'ask',side_effect=reply):
            chat.set_text('input','')
            chat.send()
            deadline = time.monotonic()+5
            while chat.busy and time.monotonic()<deadline:pump()
            assert not chat.busy and chat.records[0][2] is image
            viewer = click_image(chat,chat.transcript.bubbles[0])
            handle = viewer.hwnd
            key(handle,27)
            assert not chat.image_viewer and not app.user.IsWindow(handle) and chat.hwnd
            second = attach(chat,second_path)
            chat.set_text('input','这张图是粉色的吗？')
            chat.send()
            deadline = time.monotonic()+5
            while chat.busy and time.monotonic()<deadline:pump()
            assert not chat.busy and len(calls)==2
            assert calls[0][0].text == '' and calls[1][0].text == '这张图是粉色的吗？'
            viewer = click_image(chat,chat.transcript.bubbles[2])
            assert viewer.image is second
            close_x(chat,viewer)
        result.update(sent_image_only_opens=True,sent_image_with_text_opens=True,
                      escape_only_closes_viewer=True)

        # Fill a long conversation, scroll back and open a partially clipped old image.
        chat.records.extend(('assistant',f'第 {i} 条合成历史消息。'*6) for i in range(32))
        chat.render_transcript()
        view = chat.transcript
        assert view.maximum>2000
        old_image = view.bubbles[0]
        view.scroll_to(old_image['y']+old_image['py']+35)
        offset = view.offset
        chat.set_text('input',draft)
        viewer = click_image(chat,old_image,partially_clipped=True)
        assert viewer.image is image
        close_x(chat,viewer)
        assert view.offset == offset and chat.text('input') == draft
        # Bubble margin/text must remain inert; image_at uses scrolled coordinates.
        assert view.image_at(old_image['x'],max(0,old_image['y']-offset)) is None
        text_item = next(item for item in view.bubbles if item['text'] and not item['image'])
        view.scroll_to(text_item['y'])
        x,y = text_item['x']+text_item['px'],text_item['y']+text_item['py']-view.offset
        app.user.SendMessageW(view.hwnd,0x0201,1,packed(x,y))
        app.user.SendMessageW(view.hwnd,0x0202,0,packed(x,y))
        pump()
        assert chat.image_viewer is None
        result.update(long_history_old_image_opens=True,partially_clipped_image_hit_test=True,
                      preview_preserves_draft_and_scroll=True,text_and_bubble_margin_inert=True)

        # Clicking away must leave the chat and its occupied viewer open.
        view.scroll_to(old_image['y']+old_image['py']+35)
        viewer = click_image(chat,old_image,partially_clipped=True)
        viewer_handle,chat_handle = viewer.hwnd,chat.hwnd
        records,history = list(chat.records),list(chat.history)
        outside = app.user.CreateWindowExW(0,'STATIC','QA image outside activation',0x10cf0000,
            20,20,210,90,None,None,pet.instance,None)
        assert outside
        activate(outside)
        assert app.user.GetActiveWindow() == outside
        assert chat.hwnd == chat_handle and chat.image_viewer is viewer
        assert chat.text('input') == draft and chat.records == records and chat.history == history
        chat.close()
        assert not app.user.IsWindow(viewer_handle) and not app.user.IsWindow(chat_handle)
        assert pet.bits and app.user.IsWindow(pet.hwnd)
        chat.open()
        activate(chat.hwnd)
        assert chat.text('input') == draft and chat.records == records and chat.history == history
        result.update(outside_activation_keeps_both_open=True,explicit_close_closes_both=True,
                      reopen_preserves_draft_and_conversation=True)

        # Clear also removes an open viewer and its decoded preview resources.
        chat.show_image(image)
        viewer = viewer_for(chat,image)
        chat.invoke(chat.CLEAR)
        pump()
        assert not chat.image_viewer and not chat.records and not chat.history
        assert viewer.brush is None and viewer.cached is None
        result['clear_closes_image_viewer'] = True

        # Warm once, then compare native GDI handles after repeated complete closures.
        chat.show_image(image)
        close_x(chat,viewer_for(chat,image))
        gc.collect()
        pump()
        baseline = app.user.GetGuiResources(app.kernel.GetCurrentProcess(),0)
        counts = []
        for _ in range(16):
            chat.show_image(image)
            viewer = viewer_for(chat,image)
            close_x(chat,viewer)
            del viewer
            gc.collect()
            pump(.015)
            counts.append(app.user.GetGuiResources(app.kernel.GetCurrentProcess(),0))
        assert max(counts) <= baseline+2,(baseline,counts)
        assert not errors,errors
        network.assert_not_called()
        result.update(repeated_open_close=16,gdi_baseline=baseline,gdi_after_cycles=counts,
                      gdi_growth=max(counts)-baseline,callback_and_window_errors=errors,
                      no_gdi_handle_leak=True)

        # Exercise failures on both sides of native window creation, while only
        # this QA viewer is intercepted and the chat/pet keep their native APIs.
        before_create = []
        def fail_monitor(*unused):
            before_create.append(chat.image_viewer)
            raise RuntimeError('Synthetic monitor lookup failure before viewer creation')
        with patch.object(chat_image_viewer,'monitor_work_area',side_effect=fail_monitor):
            chat.show_image(image)
        pump()
        assert len(before_create)==1 and not chat.image_viewer and chat.hwnd and pet.bits
        failed = before_create[0]
        assert failed.hwnd is None and failed.brush is None and failed.pixels is None
        gc.collect()
        before_gdi = app.user.GetGuiResources(app.kernel.GetCurrentProcess(),0)
        assert before_gdi == baseline,(baseline,before_gdi)

        after_create = []
        native_show = app.user.ShowWindow
        def fail_viewer_show(hwnd,command):
            current = chat.image_viewer
            if current and hwnd == current.hwnd and not after_create:
                after_create.append((current,hwnd))
                raise RuntimeError('Synthetic viewer ShowWindow failure after native creation')
            return native_show(hwnd,command)
        with patch.object(app.user,'ShowWindow',side_effect=fail_viewer_show):
            chat.show_image(image)
        pump()
        assert len(after_create)==1 and not chat.image_viewer and chat.hwnd and pet.bits
        failed,failed_handle = after_create[0]
        assert not app.user.IsWindow(failed_handle)
        assert failed.hwnd is None and failed.brush is None and failed.pixels is None
        gc.collect()
        after_gdi = app.user.GetGuiResources(app.kernel.GetCurrentProcess(),0)
        assert after_gdi == baseline,(baseline,after_gdi)
        chat.show_image(image)
        close_x(chat,viewer_for(chat,image))
        assert not errors,errors
        network.assert_not_called()
        result.update(failed_open_before_window_resources_released=True,
                      failed_open_after_window_resources_released=True,
                      failed_open_leaves_chat_and_pet_running=True,
                      failed_open_can_retry=True,
                      failed_open_gdi_baseline=baseline,
                      failed_open_gdi_before_create=before_gdi,
                      failed_open_gdi_after_create=after_gdi)
    result['passed'] = True
    (ROOT/'work/chat-image-viewer-validation.json').write_text(
        json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if '--preview' in sys.argv:
        chat.records = [('user','请帮我查看蓝色圆形和橙色方框。',image),
                        ('assistant','点击图片就可以放大，滚轮可以缩放。'),
                        ('user','另一张粉色图片也保留在聊天中。',second)]
        chat.render_transcript()
        chat.transcript.scroll_to(0)
        activate(chat.hwnd)
        chat.show_image(image)
        viewer = viewer_for(chat,image)
        # Only this manual-preview fixture becomes an enumerable top-level app
        # window. Default assertions above always exercise the true owned UI.
        app.signature(app.user,'GetWindowLongPtrW',C.c_ssize_t,app.W.HWND,C.c_int)
        extended = app.user.GetWindowLongPtrW(viewer.hwnd,-20)
        app.user.SetWindowLongPtrW(viewer.hwnd,-20,(extended|0x00040000)&~0x00000080)
        app.user.SetWindowLongPtrW(viewer.hwnd,-8,0)
        app.user.SetWindowPos(viewer.hwnd,None,0,0,0,0,0x0037)
        activate(viewer.hwnd)
        (OUTPUT/'ready.json').write_text(json.dumps(
            {'chat_hwnd':chat.hwnd,'viewer_hwnd':viewer.hwnd,'viewer_title':title(viewer.hwnd),
             'synthetic_fixture_only':True,'manual_preview_enumerable_appwindow':True},
            ensure_ascii=False,indent=2),encoding='utf-8')
        deadline = time.monotonic()+180
        while time.monotonic()<deadline and chat.hwnd:pump(.04)
finally:
    if pet.chat:pet.chat.close()
    if outside and app.user.IsWindow(outside):app.user.DestroyWindow(outside)
    if app.user.IsWindow(pet.hwnd):app.user.DestroyWindow(pet.hwnd)
    sys.unraisablehook = old_hook
    logging.getLogger().removeHandler(error_capture)
