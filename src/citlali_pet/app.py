"""A local Windows desktop pet with per-pixel transparency and original frames."""

from __future__ import annotations

import copy
import ctypes as C
import json
import logging
import math
import os
import random
import sys
import time
from bisect import bisect_right
from ctypes import wintypes as W

from .animation.drag_motion import DragMotion
from .animation.frame_stream import FrameArchive, FrameStream
from .animation.pacing import FrameWait
from .animation.playback import Playback, presentation_timeline
from .animation.shake_motion import ShakeDetector, StompMotion
from .animation.walking import WalkingMotion, WalkingSpeech
from .audio.voice_actions import VoiceActions
from .audio.voice_library import VoiceLibrary
from .audio.voices import VoicePicker, VoicePlayer
from .paths import APP_DIR, RESOURCE_DIR
from .qa import PlaybackQA
from .ui import win32
from .ui.chat_reactions import choose_reaction
from .ui.chat_window import ChatWindow
from .ui.cursors import system_cursors
from .ui.daily_routine import DailyRoutine
from .ui.expressions import (
    ExpressionBadge,
    ExpressionPicker,
    GreetingBadge,
    StickerLibrary,
    ThinkingBadge,
)
from .ui.menu_view import ACTIONS, SCALES, MenuCommand
from .ui.pet_interaction import PetClicks, hit_region, opaque_at
from .ui.pet_menu import PinkMenu, monitor_work_area
from .ui.pixel_surface import PixelSurface
from .ui.win32 import (
    BITMAPINFO,
    BITMAPINFOHEADER,
    BLEND,
    LPARAM,
    POINT,
    SIZE,
    WNDCLASS,
    WNDPROC,
    WPARAM,
    gdi,
    kernel,
    signature,
    user,
    winmm,
)

ASSETS = (
    APP_DIR / 'assets'
    if (APP_DIR / 'assets' / 'manifest.json').exists()
    else RESOURCE_DIR / 'assets'
)
SETTINGS = APP_DIR / 'pet-settings.json'


class DesktopPet:
    INTERACTION_EXPRESSIONS = {
        'head': ('wink', 'hello'),
        'face': ('blush', 'hide'),
        'pillow': ('sleep', 'wake'),
        'double_click': ('annoyed', 'blush'),
        'drag': ('hide', 'hello'),
    }
    IDLE_AFTER = 3.0
    FULLSCREEN_INTERVAL = 0.25

    def __init__(self):
        self.settings = {}
        try:
            self.settings = json.loads(SETTINGS.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
        self.scale = float(self.settings.get('scale', 1.0))
        self.qa = PlaybackQA(sys.argv[1:])
        self.qa_mode = self.qa.enabled
        self.click_through = self.qa_mode and self.qa.passive
        if self.qa_mode and self.qa.scale is not None:
            self.scale = self.qa.scale
        self.scale = max(0.6, min(1.5, self.scale))
        self.auto = False
        self.paused = False
        self.drag_motion = DragMotion()
        self.stomp_motion = StompMotion()
        self.walking = WalkingMotion()
        self.walking_speech = WalkingSpeech()
        self.shake = ShakeDetector()
        self.last_stomp_time = float('-inf')
        self.clicks = PetClicks()
        self.reset_drag()
        self.interaction_random = random.Random()
        self.current = 'standing'
        self.last_frame = -1
        self.last_drag_frame = None
        self.last_stomp_frame = None
        self.last_walk_frame = None
        self.frame_index = 0
        self.elapsed = 0.0
        self.last_tick = time.perf_counter()
        self.started = self.last_tick
        self.fullscreen_hidden = False
        # Scripted playback measurements must not depend on the user's desktop.
        self.next_screen_check = math.inf if self.qa_mode else 0.0
        self.next_daily_check = math.inf if self.qa_mode else 0.0
        self.daily = DailyRoutine()
        self.animations = {}
        self.popup = None
        self.chat = None
        self.expression = None
        self.expression_key = None
        self.expression_expires_at = None
        self.last_chat_expression_at = float('-inf')
        self.stickers = StickerLibrary(
            APP_DIR / 'assets' / 'expressions', RESOURCE_DIR / 'assets' / 'expressions'
        )
        self.voices = VoiceLibrary(APP_DIR, RESOURCE_DIR)
        try:
            voice_volume = int(self.settings.get('voice_volume', 100))
        except (TypeError, ValueError):
            voice_volume = 100
        self.voice_player = VoicePlayer(
            volume=voice_volume, muted=self.settings.get('voice_muted', False)
        )
        self.voice_actions = VoiceActions()
        self.voice_manual = False
        self.voice_reaction = False
        self.displayed_frame = None
        self.waiting_for_frame = False
        self.cold_retries = 0
        self.hwnd = None
        self.dc = self.bitmap = self.old_bitmap = self.bits = None
        self.surface = None
        self.blend = BLEND(0, 0, 255, 1)
        self.load_frames()
        self.stream.request(self.current, 0, (self.width, self.height))
        self.clock = Playback(
            {name: animation['duration'] for name, animation in self.animations.items()}
        )
        self.restore_position()
        self.create_window()
        self.create_surface()
        self.stream.get(self.current, 0, (self.width, self.height), prime=True)
        self.draw(0)
        self.check_fullscreen(time.perf_counter())
        if not self.fullscreen_hidden:
            user.ShowWindow(self.hwnd, 4)
        self.last_tick = self.started = time.perf_counter()
        self.active_until = self.started + self.IDLE_AFTER
        logging.info(
            'Started. hwnd=%s size=%sx%s frames=%s bounded streaming cache',
            self.hwnd,
            self.width,
            self.height,
            {k: len(v['frames']) for k, v in self.animations.items()},
        )

    def restore_position(self):
        work = W.RECT()
        if not user.SystemParametersInfoW(0x0030, 0, C.byref(work), 0):
            raise C.WinError(C.get_last_error())
        self.x = int(self.settings.get('x', work.right - self.width - 35))
        self.y = int(self.settings.get('y', work.bottom - self.height))
        if 'y' in self.settings:
            # Preserve the bottom anchor when upgrading the old 420px canvas
            # or when the saved scale/canvas dimensions change.
            saved_height = int(self.settings.get('height', round(420 * self.scale)))
            self.y += saved_height - self.height
        self.clamp_position()

    def create_window(self):
        self.callback = WNDPROC(self.window_proc)
        self.instance = kernel.GetModuleHandleW(None)
        classname = win32.WINDOW_CLASS
        wc = WNDCLASS()
        wc.style = 0x0008  # CS_DBLCLKS: let Windows recognize the user's double-click timing.
        wc.lpfnWndProc = self.callback
        wc.hInstance = self.instance
        icon_file = APP_DIR / 'assets/app.ico'
        if not icon_file.is_file():
            icon_file = RESOURCE_DIR / 'assets/app.ico'
        if icon_file.is_file():
            wc.hIcon = user.LoadImageW(None, str(icon_file), 1, 0, 0, 0x10 | 0x40)
        wc.hCursor = user.LoadCursorW(None, C.c_void_p(32512))
        wc.lpszClassName = classname
        if not user.RegisterClassW(C.byref(wc)):
            raise C.WinError(C.get_last_error())
        # Layered + topmost + tool window: alpha edges, no frame or taskbar button.
        extended_style = 0x00080000 | 0x00000008
        extended_style |= 0x00040000 if self.qa.show_ui else 0x00000080
        if self.click_through:
            extended_style |= win32.WS_EX_TRANSPARENT | 0x08000000  # no activation
        self.hwnd = user.CreateWindowExW(
            extended_style,
            classname,
            win32.WINDOW_TITLE,
            0x80000000,
            self.x,
            self.y,
            self.width,
            self.height,
            None,
            None,
            self.instance,
            None,
        )
        if not self.hwnd:
            raise C.WinError(C.get_last_error())

    def load_frames(self):
        assets = self.qa.assets or ASSETS
        manifest = json.loads((assets / 'manifest.json').read_text(encoding='utf-8'))
        self.width, self.height = [
            round(x * self.scale) for x in manifest.get('display_canvas', manifest['canvas'])
        ]
        if not self.animations:
            archive_path = assets / manifest['playback_pack']
            if not archive_path.is_file():
                # Ship the pack inside the standalone EXE without keeping a
                # second copy beside it. Source runs reuse the build output.
                folder = (
                    RESOURCE_DIR / 'assets'
                    if getattr(sys, 'frozen', False)
                    else APP_DIR / 'work' / 'repaired-assets'
                )
                archive_path = folder / manifest['playback_pack']
            archive = FrameArchive(archive_path)
            for name in ('dragging', 'stomping', 'walking'):
                if name in archive.animations or (
                    name == 'walking' and 'walking_left' in archive.animations
                ):
                    continue
                for folder in (APP_DIR / 'assets', RESOURCE_DIR / 'assets', assets):
                    optional = folder / name / 'pet-frames.json'
                    if optional.is_file():
                        archive.include(optional)
                        break
            self.animations = {
                name: presentation_timeline(name, recording)
                for name, recording in archive.animations.items()
            }
            # Stable upper-right pose bounds in default display coordinates.
            sx, sy = (d / n for d, n in zip(archive.display_canvas, archive.canvas))
            self.pose_bounds = {
                name: (
                    min(f['native'][2] for f in animation['frames']) * sx,
                    min(f['native'][3] for f in animation['frames']) * sy,
                    max(f['native'][4] for f in animation['frames']) * sx,
                    max(f['native'][5] for f in animation['frames']) * sy,
                )
                for name, animation in self.animations.items()
            }
            self.expression_anchors = {
                name: (bounds[2], bounds[1]) for name, bounds in self.pose_bounds.items()
            }
            self.stream = FrameStream(archive, self.animations)
        else:
            self.stream.clear()

    def create_surface(self):
        self.free_surface()
        self.dc = gdi.CreateCompatibleDC(None)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = C.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self.width
        bmi.bmiHeader.biHeight = -self.height
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        self.bits = C.c_void_p()
        self.bitmap = gdi.CreateDIBSection(self.dc, C.byref(bmi), 0, C.byref(self.bits), None, 0)
        if not self.dc or not self.bitmap or not self.bits:
            raise C.WinError(C.get_last_error())
        self.old_bitmap = gdi.SelectObject(self.dc, self.bitmap)
        self.surface = PixelSurface(self.bits.value, (self.width, self.height))

    def free_surface(self):
        if self.surface:
            self.surface.close()
            self.surface = None
        if self.dc:
            if self.old_bitmap:
                gdi.SelectObject(self.dc, self.old_bitmap)
            if self.bitmap:
                gdi.DeleteObject(self.bitmap)
            gdi.DeleteDC(self.dc)
        self.dc = self.bitmap = self.old_bitmap = self.bits = None

    def draw(self, index, *, realtime=False):
        # Only startup, explicit seeks and surface recreation may block.
        # On a cold read keep the old surface and retry without consuming
        # the next media frame or blocking mouse and keyboard messages.
        next_request = None

        def read(name, number, canvas):
            nonlocal next_request
            if not realtime:
                return self.stream.get(name, number, canvas)
            ready = self.stream.peek(name, number, canvas)
            if ready is None:
                return self.stream.try_get(name, number, canvas, step=self.frame_step())
            # Submit a ready frame to Windows before waking the decoder. A
            # native AVIF read can otherwise delay presentation by several ms.
            next_request = name, number, canvas
            return ready

        self.waiting_for_frame = True
        render_start = time.perf_counter()
        self.frame_index = index
        size = self.width, self.height
        render_name, render_index = self.current, index
        if self.walking.visible:
            walk = self.walking
            if walk.preparing:
                frame = self.displayed_frame
            else:
                animation = self.animations[walk.name]
                phase = walk.elapsed % animation['duration']
                render_index = min(
                    bisect_right(animation['endpoints'], phase), len(animation['frames']) - 1
                )
                render_name = walk.name
                # This fade displays one pose at a time. Do not decode both
                # sides or switch the reader's plan twice during each exit tick.
                if walk.weight < 0.5:
                    base = walk.entry_frame if walk.active else read(self.current, index, size)
                    if base is None:
                        return
                    frame = walk.blend(base, size, base)
                else:
                    pose = read(walk.name, render_index, size)
                    if pose is None:
                        return
                    frame = walk.blend(pose, size, None)
        elif self.stomp_motion.visible and not self.stomp_motion.preparing:
            if self.stomp_motion.held_frame is None:
                base = read(self.current, index, size)
                if base is None:
                    return
                self.stomp_motion.held_frame = self.stomp_motion.entry_frame = base
            animation = self.animations['stomping']
            render_index = min(
                bisect_right(animation['endpoints'], self.stomp_motion.elapsed),
                len(animation['frames']) - 1,
            )
            render_name = 'stomping'
            base = None
            if self.stomp_motion.weight < 0.5 and self.drag_motion.visible:
                drag_index = self.drag_index()
                outgoing = self.stream.peek('dragging', drag_index, size)
                if outgoing is not None:
                    base = self.drag_motion.blend(outgoing, size)
            pose = read('stomping', render_index, size)
            if pose is None:
                return
            frame = self.stomp_motion.blend(pose, size, base)
        elif self.stomp_motion.preparing and not self.drag_motion.visible:
            frame = self.displayed_frame
        elif self.drag_motion.visible and 'dragging' in self.animations:
            if self.drag_motion.held_frame is None:
                self.drag_motion.held_frame = read(self.current, index, size)
                if self.drag_motion.held_frame is None:
                    return
                self.drag_motion.entry_frame = self.drag_motion.held_frame
            animation = self.animations['dragging']
            phase = self.drag_motion.elapsed % animation['duration']
            render_index = min(
                bisect_right(animation['endpoints'], phase), len(animation['frames']) - 1
            )
            render_name = 'dragging'
            if self.drag_motion.weight < 0.5:
                source = self.drag_motion.entry_frame
                if not self.drag_motion.active:
                    self.stream.request(self.current, index, size)
                    ready = self.stream.peek(self.current, index, size)
                    if ready is not None:
                        self.drag_motion.held_frame = ready
                    source = self.drag_motion.held_frame
            else:
                source = read('dragging', render_index, size)
                if source is None:
                    return
            frame = self.drag_motion.blend(source, size)
        else:
            self.drag_motion.clear()
            self.stomp_motion.clear()
            frame = read(self.current, index, size)
        if frame is None:
            return
        self.waiting_for_frame = False
        self.displayed_frame = frame
        self.surface.paint(frame)
        pt = POINT(self.x, self.y)
        src = POINT(0, 0)
        size = SIZE(self.width, self.height)
        if not user.UpdateLayeredWindow(
            self.hwnd,
            None,
            C.byref(pt),
            C.byref(size),
            self.dc,
            C.byref(src),
            0,
            C.byref(self.blend),
            2,
        ):
            raise C.WinError(C.get_last_error())
        self.last_frame = index
        self.last_drag_frame = render_index if render_name == 'dragging' else None
        self.last_stomp_frame = render_index if render_name == 'stomping' else None
        self.last_walk_frame = (
            (render_name, render_index) if render_name.startswith('walking_') else None
        )
        if self.expression:
            self.expression.follow()
        if self.popup:
            self.popup.follow()
        if getattr(self, 'chat', None):
            self.chat.follow()
        if self.qa_mode:
            self.qa.record_frame(self, render_name, render_index, render_start)
        if next_request is not None:
            self.stream.request(*next_request, step=self.frame_step())

    def switch(self, name, automatic=False):
        if self.walking.visible:
            self.stop_walking()
            self.clock.current = self.current = name
            self.clock.position = self.elapsed = self.clock.stage_elapsed = 0.0
            self.stream.prefetch([(name, i, (self.width, self.height)) for i in range(3)])
            self.last_frame = -1
        self.clock.request(name, automatic)
        self.auto = automatic
        logging.info(
            'Requested %s auto=%s current=%s pending=%s',
            name,
            automatic,
            self.current,
            self.clock.pending,
        )

    def frame_step(self):
        # Keep the original media clock. Switch on an even pose so entering
        # idle never causes a backwards jump, including after a partial tick.
        if (
            self.current == 'standing'
            and self.last_tick >= self.active_until
            and self.last_frame % 2 == 0
            and not self.clock.pending
            and not self.drag_offset
            and not self.drag_motion.visible
            and not self.stomp_motion.visible
            and not self.walking.visible
            and not self.popup
            and not self.expression
        ):
            return 2
        return 1

    def update_click_through(self):
        # A layered window needs WS_EX_TRANSPARENT to pass input to other
        # processes. While transparent it receives no mouse messages, so
        # use the existing animation clock to notice Alt being released.
        if self.qa_mode and self.qa.passive:
            return
        held = bool(user.GetAsyncKeyState(win32.VK_MENU) & 0x8000)
        if held == self.click_through:
            return
        style = user.GetWindowLongW(self.hwnd, win32.GWL_EXSTYLE)
        if held:
            style |= win32.WS_EX_TRANSPARENT
        else:
            style &= ~win32.WS_EX_TRANSPARENT
        if user.SetWindowLongW(self.hwnd, win32.GWL_EXSTYLE, style):
            self.click_through = held
            if held:
                self.clicks.cancel()
            if held and self.drag_offset:
                self.reset_drag()
                user.ReleaseCapture()

    def check_fullscreen(self, now):
        if now < self.next_screen_check:
            return
        self.next_screen_check = now + self.FULLSCREEN_INTERVAL
        covered = not self.drag_offset and win32.fullscreen_at(
            self.x + self.width // 2, self.y + self.height // 2
        )
        if covered != self.fullscreen_hidden:
            self.set_hidden(covered)

    def set_hidden(self, hidden):
        self.fullscreen_hidden = hidden
        if hidden:
            self.daily.reset_presence()
            self.dismiss_greeting()
            self.clicks.cancel()
            if self.chat:
                self.chat.cancel_reaction()
            if self.popup:
                self.popup.close()
            if self.voice_player.current_id is not None:
                self.stop_voice()
            if self.chat and self.chat.hwnd:
                user.ShowOwnedPopups(self.chat.hwnd, False)
            user.ShowOwnedPopups(self.hwnd, False)
            user.ShowWindow(self.hwnd, 0)
        else:
            if (
                self.expression_expires_at is not None
                and time.perf_counter() >= self.expression_expires_at
            ):
                self.show_expression(None)
            user.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            user.ShowOwnedPopups(self.hwnd, True)
            if self.chat and self.chat.hwnd:
                user.ShowOwnedPopups(self.chat.hwnd, True)
            # Never charge time spent hidden to the animation or voice clock.
            self.last_tick = time.perf_counter()
            if not self.qa_mode:
                self.next_daily_check = 0.0

    def check_daily(self, now):
        if now < self.next_daily_check:
            return
        self.next_daily_check = now + 1.0
        available = not (
            self.paused
            or self.fullscreen_hidden
            or self.click_through
            or self.popup
            or self.expression
            or (self.chat and self.chat.hwnd)
            or self.walking.visible
            or self.stomp_motion.visible
            or self.drag_motion.visible
            or self.drag_offset
            or self.clicks.pending
            or self.clock.pending
            or self.clock.once
            or (self.voice_manual and self.voice_player.current_id is not None)
        )
        was_quiet = self.daily.quiet
        idle = None if self.paused else win32.idle_seconds()
        greeting = self.daily.sample(now, time.localtime().tm_hour, idle, available=available)
        self.clock.night = self.daily.night
        if greeting or (was_quiet and not self.daily.quiet):
            self.voice_actions.defer(cancel_drinking=True)
            self.walking_speech.defer()
        if greeting:
            try:
                self.stickers.path(greeting.sticker)
            except FileNotFoundError:
                return
            self.expression = GreetingBadge(self, win32, greeting)
            self.expression.open(self.x, self.y)
            self.expression_expires_at = now + 5.0

    def dismiss_greeting(self):
        if isinstance(self.expression, GreetingBadge):
            self.show_expression(None)

    def tick(self):
        self.check_fullscreen(time.perf_counter())
        if self.fullscreen_hidden:
            return
        self.update_click_through()
        if getattr(self, 'chat', None):
            self.chat.poll()
            self.chat.follow()
        now = time.perf_counter()
        dt = max(0, now - self.last_tick)
        if self.waiting_for_frame:
            dt = 0.0
            self.cold_retries += 1
        elif dt > 0.003:
            # Advance through at most one deadline. Allow the walking clock
            # to recover a little more of a late turn without skipping a pose.
            slack = 0.006 if self.walking.visible else 0.003
            dt = min(dt, self.next_deadline() - self.last_tick + slack)
        self.last_tick = now
        if self.qa_mode:
            if self.qa.finished(now - self.started):
                user.DestroyWindow(self.hwnd)
                return
            self.qa.advance(self, now)
        if self.expression_expires_at is not None and now >= self.expression_expires_at:
            self.show_expression(None)
        region = self.clicks.poll(now)
        if region:
            self.show_interaction_expression(region)
        self.voice_player.poll()
        self.check_daily(now)
        if self.popup:
            self.popup.refresh()
        if self.walking.visible:
            self.tick_walking(dt)
            return
        if self.dragging and self.shake.idle(now):
            self.try_stomp(now)
        was_dragging = self.drag_motion.visible
        was_stomping = self.stomp_motion.visible
        was_interacting = was_dragging or was_stomping
        stomp = self.stomp_motion
        if stomp.visible:
            if stomp.elapsed < stomp.FADE_IN and self.drag_motion.visible:
                self.drag_motion.active = True
            if stomp.preparing:
                keys = self.warm_stomp()
                if all(self.stream.peek(*key) is not None for key in keys):
                    self.stream.request('stomping', 0, (self.width, self.height))
                    stomp.held_frame = self.stream.peek('standing', 0, (self.width, self.height))
                    stomp.preparing = False
                    # Start the media clock after decoding/preparation. A slow
                    # disk must not skip the first part of the crossfade.
                    self.last_tick = time.perf_counter()
                    dt = 0
                    self.play_stomp_voice()
            if not stomp.preparing:
                if stomp.weight < 0.5 and self.drag_motion.visible:
                    self.drag_motion.active = True
                    self.stream.prefetch(self.drag_keys(dt))
                elif stomp.elapsed >= stomp.duration - stomp.FADE_OUT - stomp.RETURN_PRELOAD:
                    keys = self.return_keys(dt)
                    self.stream.prefetch(keys)
                    base = self.stream.peek(*keys[0])
                    if base is not None:
                        self.stomp_motion.held_frame = base
                else:
                    # Let the short reaction's lookahead fill after its entry
                    # fade before decoding the return animation. Its neutral
                    # standing frame is already held from initial preparation.
                    self.stream.prefetch()
        if self.drag_motion.visible and not self.drag_motion.active and not stomp.visible:
            # The drag held the main clock. Warm that exact phase now,
            # including its delta dependencies, while the close-up exits.
            self.stream.prefetch(self.return_keys(0))
        if self.drag_motion.active and self.last_drag_frame is None and not stomp.visible:
            # An input event can arrive just before the old frame deadline.
            # Do not charge the previous action's elapsed time to the drag.
            dt = 0
        self.drag_motion.advance(dt)
        if (
            self.drag_motion.active
            and self.drag_motion.weight >= 1
            and not self.stomp_motion.visible
        ):
            self.warm_stomp()
        unused = self.stomp_motion.advance(dt)
        if was_stomping and not stomp.preparing:
            if not stomp.visible and not self.paused:
                # The last reaction frame has already shown idle frame zero.
                # Continue with frame one and carry only the real overshoot.
                self.clock.advance(self.animations['standing']['endpoints'][0] + unused)
            if stomp.elapsed >= stomp.FADE_IN:
                self.drag_motion.clear()
        interacting = self.drag_motion.visible or self.stomp_motion.visible
        if self.paused and not (was_interacting or interacting or self.waiting_for_frame):
            return
        previous = self.current
        if not self.paused and not (was_interacting or interacting):
            self.warm_main_transition(dt)
            self.clock.advance(dt)
        self.current = self.clock.current
        self.elapsed = self.clock.position
        if self.current != previous:
            self.last_frame = -1
            logging.info('Animation %s after native return from %s', self.current, previous)
            if self.clock.once and self.current == 'reading':
                self.play_chat_voice('闲聊·小说')
        if not self.qa_mode and not interacting and not self.paused:
            self.update_automatic_voice(
                dt, quiet=self.daily.quiet or isinstance(self.expression, GreetingBadge)
            )
        animation = self.animations[self.current]
        t = self.elapsed % animation['duration']
        index = min(bisect_right(animation['endpoints'], t), len(animation['frames']) - 1)
        # Input can wake the message loop between two scheduled frames.
        index -= index % self.frame_step()
        drag_changed = False
        if self.drag_motion.visible and (not stomp.visible or stomp.preparing):
            drag = self.animations['dragging']
            phase = self.drag_motion.elapsed % drag['duration']
            drag_index = min(bisect_right(drag['endpoints'], phase), len(drag['frames']) - 1)
            drag_changed = drag_index != self.last_drag_frame
        stomp_changed = False
        if self.stomp_motion.visible and not self.stomp_motion.preparing:
            stomp = self.animations['stomping']
            stomp_index = min(
                bisect_right(stomp['endpoints'], self.stomp_motion.elapsed),
                len(stomp['frames']) - 1,
            )
            stomp_changed = stomp_index != self.last_stomp_frame
        if (
            self.waiting_for_frame
            or index != self.last_frame
            or drag_changed
            or stomp_changed
            or (was_interacting and not interacting)
        ):
            self.draw(index, realtime=True)
        if was_stomping and not interacting:
            self.stream.prefetch()

    def warm_main_transition(self, seconds=0):
        # The next action's first frames share the decoder budget with the
        # outgoing pose. Prepare them before its recorded ending is reached.
        future = copy.copy(self.clock)
        future.advance(max(0, seconds) + 0.25)
        keys = []
        if future.current != self.clock.current:
            count = len(self.animations[future.current]['frames'])
            keys = [(future.current, i, (self.width, self.height)) for i in range(min(3, count))]
        self.stream.prefetch(keys)

    def start_walking(self):
        if not all(name in self.animations for name in ('walking_left', 'walking_right')):
            return False
        self.reset_drag()
        self.drag_motion.clear()
        self.stomp_motion.clear()
        self.clock.current = self.current = 'standing'
        self.clock.position = self.elapsed = self.clock.stage_elapsed = 0.0
        self.clock.request('standing')
        self.clock.cycle += 1
        self.auto = self.paused = False
        self.voice_actions.defer(cancel_drinking=True)
        self.walking_speech.restart()
        bounds = [self.pose_bounds[name] for name in ('walking_left', 'walking_right')]
        left = min(b[0] for b in bounds) * self.scale
        right = max(b[2] for b in bounds) * self.scale
        area = monitor_work_area(
            win32, round(self.x + (left + right) / 2), self.y + self.height // 2
        )
        limits = area.left - left + 2, area.right - right - 2
        if limits[1] < limits[0]:
            return False
        self.walking.start(self.x, self.y, limits, self.scale, self.displayed_frame)
        self.stream.prefetch()
        self.stream.request(self.walking.name, 0, (self.width, self.height))
        self.last_tick = time.perf_counter()
        return True

    def stop_walking(self):
        if not self.walking.visible:
            return
        self.walking.stop()
        if self.walking_speech.owns(self.voice_player.current_id):
            self.voice_player.stop()
        self.walking_speech.restart()
        self.voice_actions.defer(cancel_drinking=True)
        self.stream.prefetch([('standing', i, (self.width, self.height)) for i in range(3)])

    def tick_walking(self, dt):
        walk = self.walking
        old_position = self.x, self.y
        size = self.width, self.height
        if walk.preparing:
            # The first half of the transition uses the outgoing surface.
            # Start it immediately while the reader prepares the gait.
            walk.preparing = False
            dt = 0
        if walk.active:
            other = 'walking_right' if walk.direction < 0 else 'walking_left'
            edge_distance = walk.x - walk.left if walk.direction < 0 else walk.right - walk.x
            seconds_to_edge = edge_distance / walk.speed
            if seconds_to_edge < 0.5:
                # Stagger work across the approach instead of decoding the
                # entire incoming stride just as the pet turns.
                count = min(6, 1 + int((0.5 - seconds_to_edge) / 0.075))
                self.stream.prefetch([(other, i, size) for i in range(count)])
            else:
                self.stream.prefetch()
        previous_weight = walk.weight
        walk.advance(dt)
        if walk.active:
            self.x, self.y = round(walk.x), walk.y
            if not self.qa_mode:
                player = self.voice_player
                title = self.walking_speech.advance(
                    dt,
                    player.current_id,
                    {r['title'] for r in self.voices.records},
                    enabled=not self.daily.quiet and not player.muted and player.volume > 0,
                    busy=isinstance(self.popup, VoicePicker),
                )
                if title:
                    record = next(r for r in self.voices.records if r['title'] == title)
                    if self.play_voice(record['id'], automatic=True):
                        self.walking_speech.started(record['id'])
                    else:
                        self.walking_speech.defer()
        elif not self.paused and walk.weight < 0.5:
            # Use the incoming clock for the visible side of the exit.
            # Start at zero so the first idle frame lasts a full interval.
            if previous_weight < 0.5:
                self.clock.advance(dt)
            self.elapsed = self.clock.position
        animation = self.animations[self.current]
        index = min(
            bisect_right(animation['endpoints'], self.clock.position), len(animation['frames']) - 1
        )
        animation = self.animations[walk.name]
        phase = walk.elapsed % animation['duration']
        walking_index = min(
            bisect_right(animation['endpoints'], phase), len(animation['frames']) - 1
        )
        if (
            self.waiting_for_frame
            or not walk.visible
            or index != self.last_frame
            or self.last_walk_frame != (walk.name, walking_index)
        ):
            self.draw(index, realtime=True)
        elif old_position != (self.x, self.y):
            # An input/message can wake us before the next media deadline.
            # Move the existing surface without decoding or repainting it.
            user.SetWindowPos(self.hwnd, None, self.x, self.y, 0, 0, 0x0001 | 0x0004 | 0x0010)
            if self.expression:
                self.expression.follow()
        if self.qa_mode:
            self.qa.record_walk(self)
        if not walk.visible:
            walk.clear()
            self.stream.prefetch()

    def warm_stomp(self):
        if 'stomping' not in self.animations:
            return []
        keys = [('stomping', i, (self.width, self.height)) for i in range(2)]
        keys.append(('standing', 0, (self.width, self.height)))
        self.stream.prefetch(keys)
        return keys

    def drag_index(self):
        animation = self.animations['dragging']
        return min(
            bisect_right(animation['endpoints'], self.drag_motion.elapsed % animation['duration']),
            len(animation['frames']) - 1,
        )

    def drag_keys(self, dt):
        # Only the first half of a stomp fade displays the outgoing pose.
        # Pin that short run before the new plan evicts the prepared drag
        # frames. Re-seeking the old clip mid-fade blocks both decoders.
        remaining = self.stomp_motion.FADE_IN * 0.5 - self.stomp_motion.elapsed - dt
        if remaining <= 0:
            return []
        animation = self.animations['dragging']
        position = self.drag_motion.elapsed + dt
        start = bisect_right(animation['endpoints'], position % animation['duration'])
        count = math.ceil(remaining * len(animation['frames']) / animation['duration'])
        return [
            ('dragging', (start + i) % len(animation['frames']), (self.width, self.height))
            for i in range(min(8, count))
        ]

    def return_keys(self, seconds):
        stomp = self.stomp_motion
        clock = copy.copy(self.clock)
        if stomp.visible and not self.paused and stomp.elapsed + seconds >= stomp.duration:
            clock.advance(
                self.animations['standing']['endpoints'][0]
                + max(0, stomp.elapsed + seconds - stomp.duration)
            )
        keys = []
        for _ in range(3):
            animation = self.animations[clock.current]
            index = min(
                bisect_right(animation['endpoints'], clock.position), len(animation['frames']) - 1
            )
            keys.append((clock.current, index, (self.width, self.height)))
            if not self.paused:
                # Follow the exact deadlines, including the adjusted common
                # endpoint. A fixed 1/60 tick can request frame zero twice.
                clock.advance(animation['endpoints'][index] - clock.position + 1e-9)
        return keys

    def clamp_position(self):
        left = user.GetSystemMetrics(76)
        top = user.GetSystemMetrics(77)
        right = left + user.GetSystemMetrics(78)
        bottom = top + user.GetSystemMetrics(79)
        self.x = max(left, min(self.x, right - self.width))
        self.y = max(top, min(self.y, bottom - self.height))

    def resize(self, scale):
        self.clicks.cancel()
        self.dismiss_thinking()
        self.stop_walking()
        self.walking.clear()
        oldwidth, oldheight = self.width, self.height
        self.scale = max(0.6, min(1.5, scale))
        self.load_frames()
        self.drag_motion.held_frame = None
        self.drag_motion.entry_frame = None
        self.stomp_motion.held_frame = self.stomp_motion.entry_frame = None
        self.x += (oldwidth - self.width) // 2
        self.y += oldheight - self.height
        self.clamp_position()
        self.create_surface()
        self.last_frame = -1
        animation = self.animations[self.current]
        index = min(
            bisect_right(animation['endpoints'], self.elapsed % animation['duration']),
            len(animation['frames']) - 1,
        )
        self.draw(index)
        if self.expression_key:
            self.show_expression(self.expression_key, reset_timer=False)
        # Decoding resized frames takes real time; it must not advance media.
        self.last_tick = time.perf_counter()
        logging.info('Resize %s', self.scale)

    def popup_bounds(self, name=None):
        left, top, right, bottom = self.pose_bounds[name or self.visual_pose]
        return (
            self.x + math.floor(left * self.scale),
            self.y + math.floor(top * self.scale),
            self.x + math.ceil(right * self.scale),
            self.y + math.ceil(bottom * self.scale),
        )

    def menu(self, position=None, picker=False, voices=False):
        self.clicks.cancel()
        if self.chat:
            self.chat.cancel_reaction()
        self.stop_walking()
        self.reset_drag()
        user.ReleaseCapture()
        p = POINT()
        user.GetCursorPos(C.byref(p))
        if self.popup:
            self.popup.close()
        if position:
            p.x, p.y = position
        menu_type = VoicePicker if voices else ExpressionPicker if picker else PinkMenu
        self.popup = menu_type(self, win32)
        self.popup.open(p.x, p.y)

    def open_chat(self):
        self.dismiss_greeting()
        self.clicks.cancel()
        if self.fullscreen_hidden:
            self.set_hidden(False)
        self.stop_walking()
        if not self.chat:
            self.chat = ChatWindow(self, win32)
        self.chat.open()

    def reset_drag(self):
        self.pressed_region = None
        self.double_click = False
        self.drag_offset = self.drag_origin = None
        self.dragging = False
        self.drag_motion.stop()
        self.shake.cancel()

    @property
    def visual_pose(self):
        if self.walking.visible and not self.walking.preparing:
            return self.walking.name
        if self.stomp_motion.visible:
            return 'stomping'
        return (
            'dragging'
            if self.drag_motion.visible and 'dragging' in self.animations
            else self.current
        )

    def start_drag_animation(self):
        self.clicks.cancel()
        leaving_walk = self.walking.visible
        if leaving_walk:
            self.stop_walking()
            self.walking.clear()
        if 'dragging' in self.animations:
            if self.stomp_motion.visible:
                base = self.stomp_motion.held_frame
                self.stomp_motion.clear()
                self.drag_motion.clear()
                self.drag_motion.start(self.displayed_frame, base)
            else:
                self.drag_motion.start(self.displayed_frame)
                if leaving_walk:
                    idle = self.stream.peek('standing', 0, (self.width, self.height))
                    if idle is not None:
                        self.drag_motion.held_frame = idle
            self.stream.prefetch()
            self.stream.request('dragging', self.drag_index(), (self.width, self.height))
            self.last_frame = -1

    def try_stomp(self, now):
        if not self.shake.consume(now) or now - self.last_stomp_time < 2.5:
            return False
        return self.start_stomp(now)

    def start_stomp(self, now):
        self.stop_walking()
        if 'stomping' not in self.animations:
            return False
        try:
            self.stickers.path('shake_angry')
        except FileNotFoundError:
            logging.warning('Hidden shake sticker is unavailable; skipping reaction')
            return False
        base = self.drag_motion.held_frame or self.displayed_frame
        self.stomp_motion.start_once(
            self.displayed_frame, base, self.animations['stomping']['duration']
        )
        # This reaction includes its own standing recovery. Start the main
        # standing clock at the shared neutral pose, preserving auto/manual
        # playback and pause preferences while cancelling the previous pose.
        self.clock.current = self.current = 'standing'
        self.clock.position = self.elapsed = 0.0
        self.clock.stage_elapsed = 0.0
        self.clock.request('standing', self.auto)
        self.warm_stomp()
        self.last_stomp_time = now
        self.last_stomp_frame = None
        self.last_frame = -1
        self.show_expression('shake_angry')
        logging.info('Stomp reaction, then normal standing')
        return True

    def play_stomp_voice(self):
        if self.qa_mode:
            return
        player = self.voice_player
        title = self.voice_actions.stomp(
            {r['title'] for r in self.voices.records},
            enabled=not player.muted and player.volume > 0,
            busy=player.current_id is not None and self.voice_manual,
        )
        if title:
            record = next(r for r in self.voices.records if r['title'] == title)
            if self.play_voice(record['id'], automatic=True):
                self.voice_reaction = True

    def show_interaction_expression(self, interaction):
        choices = self.INTERACTION_EXPRESSIONS[interaction]
        if interaction in ('head', 'face', 'pillow') and self.expression_key in choices:
            choices = tuple(key for key in choices if key != self.expression_key)
        self.show_expression(self.interaction_random.choice(choices))

    def finish_click(self, now):
        if self.stomp_motion.visible:
            return
        reaction = self.clicks.release(now, self.pressed_region, self.double_click)
        if reaction == 'angry':
            # Stomping ends in standing. Never discard a manual pose, a
            # queued menu choice or a pause just because the user tapped.
            if (
                self.current == 'standing'
                and not self.clock.pending
                and not self.paused
                and now - self.last_stomp_time >= 2.5
                and self.start_stomp(now)
            ):
                return
            self.show_expression('annoyed')
        elif reaction:
            self.show_interaction_expression(reaction)

    def chat_reaction_blocked(self):
        return bool(
            not self.chat
            or not self.chat.hwnd
            or self.chat.settings_visible
            or self.chat.image_viewer
            or self.fullscreen_hidden
            or self.paused
            or self.walking.visible
            or (self.expression and not isinstance(self.expression, ThinkingBadge))
            or self.popup
            or self.drag_offset
            or self.clicks.pending
            or self.drag_motion.visible
            or self.stomp_motion.visible
        )

    def show_thinking(self, elapsed):
        if self.chat_reaction_blocked():
            self.dismiss_thinking()
            return
        if not self.expression:
            self.expression = ThinkingBadge(self, win32, None)
            self.expression.open(self.x, self.y)
        self.expression.phase = int(elapsed / 0.25) % 3
        self.expression.refresh()

    def dismiss_thinking(self):
        if isinstance(self.expression, ThinkingBadge):
            self.show_expression(None)

    def show_chat_expression(self, question, answer):
        if self.chat_reaction_blocked():
            return False
        now = time.perf_counter()
        if now - self.last_chat_expression_at < 15.0:
            return False
        reaction = choose_reaction(question, answer)
        if not reaction:
            return False
        idle = self.current == 'standing' and not self.clock.pending
        if (
            idle
            and reaction.motion == 'stomping'
            and now - self.last_stomp_time >= 2.5
            and self.start_stomp(now)
        ):
            self.last_chat_expression_at = now
            return True
        try:
            self.show_expression(reaction.expression)
        except FileNotFoundError:
            logging.warning('Chat expression is unavailable: %s', reaction.expression)
            return False
        if idle:
            if reaction.motion in ('reading', 'drinking'):
                self.clock.play_once(reaction.motion)
            if reaction.voice:
                self.play_chat_voice(reaction.voice)
        self.last_chat_expression_at = now
        return True

    def play_chat_voice(self, title):
        player = self.voice_player
        if self.qa_mode or player.muted or player.volume <= 0 or player.current_id is not None:
            return
        record = next((r for r in self.voices.records if r['title'] == title), None)
        if record and self.play_voice(record['id'], automatic=True):
            self.voice_reaction = True
            self.voice_actions.defer(cancel_drinking=True)

    def show_expression(self, key, *, reset_timer=True):
        if key is not None:
            self.stickers.path(key)
        if self.expression:
            self.expression.close()
            self.expression = None
        self.expression_key = key
        if key is not None:
            self.expression = ExpressionBadge(self, win32, key)
            self.expression.open(self.x, self.y)
            self.expression.follow()
            if reset_timer or self.expression_expires_at is None:
                self.expression_expires_at = time.perf_counter() + 5.0
        else:
            self.expression_expires_at = None
        logging.info('Expression %s', key)

    def update_automatic_voice(self, seconds, *, quiet=False):
        player = self.voice_player
        busy = player.current_id is not None
        if self.current == 'drinking':
            busy = busy and (self.voice_manual or self.voice_reaction)
        else:
            busy = busy or isinstance(self.popup, VoicePicker)
        title = self.voice_actions.advance(
            seconds,
            self.current,
            self.clock.cycle,
            position=self.clock.position,
            # The usual drinking line is about alcohol, not a request for water.
            enabled=not quiet and not self.clock.once and not player.muted and player.volume > 0,
            busy=busy,
            paused=self.paused,
            automatic=self.clock.automatic,
        )
        if title:
            record = next((r for r in self.voices.records if r['title'] == title), None)
            if record:
                self.play_voice(record['id'], automatic=True)

    def play_voice(self, identifier, *, automatic=False):
        if not automatic:
            self.walking_speech.defer()
        try:
            played = self.voice_player.play(self.voices.get(identifier))
            if played:
                self.voice_manual = not automatic
                self.voice_reaction = False
                if not automatic:
                    self.voice_actions.defer(cancel_drinking=True)
            return played
        except (FileNotFoundError, StopIteration):
            if not automatic:
                self.voice_player.stop()
            self.voices.refresh()
            logging.info('Selected voice is no longer available: %s', identifier)
            return False

    def stop_voice(self):
        self.voice_player.stop()
        self.walking_speech.defer()
        self.voice_actions.defer(cancel_drinking=True)

    def configure_voice(self, *, volume=None, muted=None):
        self.voice_player.configure(volume=volume, muted=muted)
        self.voice_actions.defer(
            cancel_drinking=self.voice_player.muted or self.voice_player.volume == 0
        )
        if self.voice_player.muted or self.voice_player.volume == 0:
            self.walking_speech.defer()
        self.save_settings()

    def save_settings(self):
        if self.qa_mode:
            return
        self.settings.update(
            x=self.x,
            y=self.y,
            scale=self.scale,
            height=self.height,
            voice_volume=self.voice_player.volume,
            voice_muted=self.voice_player.muted,
        )
        try:
            SETTINGS.write_text(json.dumps(self.settings, ensure_ascii=False), encoding='utf-8')
        except OSError:
            logging.warning('Could not save pet preferences', exc_info=True)

    def menu_command(self, command, position=None):
        if command == MenuCommand.AUTO:
            self.switch('standing', True)
        elif command in ACTIONS:
            self.switch(ACTIONS[command])
        elif command == MenuCommand.WALK:
            self.start_walking()
        elif command == MenuCommand.PAUSE:
            self.stop_walking()
            self.paused = not self.paused
        elif command in SCALES:
            self.resize(SCALES[command])
        elif command == MenuCommand.EXIT:
            user.DestroyWindow(self.hwnd)
        elif command == MenuCommand.EXPRESSIONS:
            self.menu(position=position, picker=True)
        elif command == MenuCommand.VOICES:
            self.menu(position=position, voices=True)
        elif command == MenuCommand.CHAT:
            self.open_chat()

    def window_proc(self, hwnd, msg, wparam, lparam):
        try:
            if self.chat and hwnd == self.chat.hwnd:
                return self.chat.window_proc(hwnd, msg, wparam, lparam)
            if self.popup and hwnd == self.popup.hwnd:
                return self.popup.window_proc(hwnd, msg, wparam, lparam)
            if self.expression and hwnd == self.expression.hwnd:
                return self.expression.window_proc(hwnd, msg, wparam, lparam)
            if msg == 0x0047 and hwnd == self.hwnd and self.expression:
                self.expression.follow()
            if msg == 0x0113:
                self.tick()
                return 0
            if msg == win32.WM_OPEN_CHAT:
                self.open_chat()
                return 0
            if 0x0201 <= msg <= 0x020E and not self.qa_mode:
                self.update_click_through()
                if self.click_through:
                    return 0
            if msg in (0x0200, 0x0201, 0x0203, 0x0205, 0x020A, 0x0100):
                self.active_until = time.perf_counter() + self.IDLE_AFTER
                if msg != 0x0200:
                    self.dismiss_greeting()
            if msg in (0x0201, 0x0203):
                if self.chat:
                    self.chat.cancel_reaction()
                self.clicks.pending = None
                self.stop_walking()
                p = POINT()
                user.GetCursorPos(C.byref(p))
                self.drag_offset = (p.x - self.x, p.y - self.y)
                self.drag_origin = (p.x, p.y)
                self.dragging = False
                self.double_click = msg == 0x0203
                self.pressed_region = (
                    hit_region(
                        self.visual_pose,
                        self.last_frame,
                        self.displayed_frame,
                        self.drag_offset,
                        (self.width, self.height),
                    )
                    if self.visual_pose in ('standing', 'reading', 'drinking')
                    else None
                )
                self.shake.begin(p.x, p.y, time.perf_counter(), self.scale)
                user.SetCapture(hwnd)
                return 0
            if msg == 0x0200 and self.drag_offset:
                if not wparam & 1:
                    self.reset_drag()
                    user.ReleaseCapture()
                    return 0
                p = POINT()
                user.GetCursorPos(C.byref(p))
                if not self.dragging:
                    dx, dy = p.x - self.drag_origin[0], p.y - self.drag_origin[1]
                    if abs(dx) < max(4, abs(user.GetSystemMetrics(68))) and abs(dy) < max(
                        4, abs(user.GetSystemMetrics(69))
                    ):
                        return 0
                old_position = self.x, self.y
                self.x = p.x - self.drag_offset[0]
                self.y = p.y - self.drag_offset[1]
                self.clamp_position()
                if (self.x, self.y) == old_position:
                    return 0
                user.SetWindowPos(hwnd, None, self.x, self.y, 0, 0, 0x0001 | 0x0004 | 0x0010)
                first_drag = not self.dragging
                self.dragging = True
                self.shake.record(p.x, p.y, time.perf_counter())
                if self.stomp_motion.visible or not self.drag_motion.active:
                    self.start_drag_animation()
                if first_drag:
                    self.show_interaction_expression('drag')
                if self.expression:
                    self.expression.follow()
                return 0
            if msg == 0x0202:
                if self.dragging:
                    self.try_stomp(time.perf_counter())
                elif self.drag_offset:
                    self.finish_click(time.perf_counter())
                self.reset_drag()
                user.ReleaseCapture()
                return 0
            if msg == 0x0215:
                self.reset_drag()
                return 0
            if msg == 0x0205:
                self.menu()
                return 0
            if msg == 0x020A:
                delta = C.c_short((wparam >> 16) & 0xFFFF).value
                self.resize(round(self.scale + (0.1 if delta > 0 else -0.1), 2))
                return 0
            if msg == 0x0100:
                if wparam == 27:
                    user.DestroyWindow(hwnd)
                elif wparam == 13:
                    self.open_chat()
                elif wparam == 32:
                    if self.chat:
                        self.chat.cancel_reaction()
                    self.stop_walking()
                    self.paused = not self.paused
                return 0
            if msg == 0x007E:  # Display topology changed: stop before using old bounds.
                self.stop_walking()
                return 0
            if msg == 0x0084 and self.hwnd:
                self.update_click_through()
                if self.click_through:
                    return -1
                x = C.c_short(lparam & 0xFFFF).value - self.x
                y = C.c_short((lparam >> 16) & 0xFFFF).value - self.y
                return 1 if opaque_at(self.displayed_frame, x, y) else -1
            if msg == 0x0010:
                user.DestroyWindow(hwnd)
                return 0
            if msg == 0x0002:
                user.KillTimer(hwnd, 1)
                if self.chat:
                    self.chat.close()
                if self.popup:
                    self.popup.close()
                if self.expression:
                    self.expression.close()
                    self.expression = None
                self.voice_player.close()
                self.stream.close()
                self.free_surface()
                self.save_settings()
                logging.info('Exited cleanly')
                if self.qa_mode:
                    self.qa.write_report(self)
                user.PostQuitMessage(0)
                return 0
        except Exception:
            logging.exception('Window procedure failed')
            if self.hwnd:
                user.DestroyWindow(hwnd)
            return 0
        return user.DefWindowProcW(hwnd, msg, wparam, lparam)

    def next_deadline(self):
        if self.fullscreen_hidden:
            return self.next_screen_check
        if self.waiting_for_frame or self.stomp_motion.preparing:
            return self.last_tick + 0.002
        if self.walking.visible and (
            self.walking.active or self.walking.weight >= 0.5 or self.paused
        ):
            name, elapsed = self.walking.name, self.walking.elapsed
        elif self.stomp_motion.visible:
            name, elapsed = 'stomping', self.stomp_motion.elapsed
        elif self.drag_motion.visible:
            name, elapsed = 'dragging', self.drag_motion.elapsed
        elif self.paused:
            return self.last_tick + 0.030
        else:
            name, elapsed = self.current, self.elapsed
        animation = self.animations[name]
        phase = elapsed % animation['duration']
        deadlines = animation['endpoints']
        index = bisect_right(deadlines, phase)
        step = self.frame_step()
        end = min(len(deadlines) - 1, index - index % step + step - 1)
        return self.last_tick + (deadlines[end] - phase)

    def run(self):
        message = W.MSG()
        waiter = FrameWait(kernel, user)
        try:
            while True:
                # Bound the message batch: continuous mouse movement must
                # not starve the renderer while dragging.
                for _ in range(32):
                    if not user.PeekMessageW(C.byref(message), None, 0, 0, 1):
                        break
                    if message.message == 0x0012:
                        return
                    if self.chat and self.chat.dialog_key(message):
                        continue
                    user.TranslateMessage(C.byref(message))
                    user.DispatchMessageW(C.byref(message))
                if not self.bits:
                    continue
                self.tick()
                if self.bits:
                    waiter.wait(self.next_deadline())
        finally:
            waiter.close()


def main():
    logging.basicConfig(
        filename=APP_DIR / 'pet.log', level=logging.INFO, format='%(asctime)s %(message)s'
    )
    try:
        chat_requested = '--chat' in sys.argv or '--deepseek' in sys.argv or '--qa-chat' in sys.argv
        try:
            user.SetProcessDPIAware()
        except AttributeError:
            pass
        mutex_name = 'Local\\CitlaliDesktopPet_20261014'
        if '--qa-seconds' in sys.argv:
            mutex_name += f'_QA_{os.getpid()}'
        mutex = kernel.CreateMutexW(None, False, mutex_name)
        if C.get_last_error() == 183:
            if chat_requested:
                signature(user, 'FindWindowW', W.HWND, W.LPCWSTR, W.LPCWSTR)
                signature(user, 'PostMessageW', W.BOOL, W.HWND, W.UINT, WPARAM, LPARAM)
                existing = user.FindWindowW(win32.WINDOW_CLASS, win32.WINDOW_TITLE)
                if existing:
                    user.PostMessageW(existing, win32.WM_OPEN_CHAT, 0, 0)
            kernel.CloseHandle(mutex)
            return
        timer_period = winmm.timeBeginPeriod(1) == 0
        try:
            pet = DesktopPet()
            with system_cursors(enabled=not pet.qa_mode):
                if chat_requested:
                    pet.open_chat()
                pet.run()
        finally:
            if timer_period:
                winmm.timeEndPeriod(1)
            kernel.CloseHandle(mutex)
    except Exception as error:
        logging.exception('Startup failed')
        user.MessageBoxW(
            None, f'桌宠启动失败：{error}\n请查看程序旁的 pet.log。', '茜特菈莉桌宠', 0x10
        )
        raise


if __name__ == '__main__':
    main()
