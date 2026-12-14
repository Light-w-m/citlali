"""Scripted playback and timing reports for source and packaged builds."""

import argparse
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .paths import APP_DIR

if TYPE_CHECKING:
    from .app import DesktopPet


class PlaybackQA:
    """Keep test scenarios and their measurements out of the playback loop."""

    def __init__(self, argv: list[str]):
        parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        parser.add_argument('--qa-seconds', type=float)
        parser.add_argument('--qa-scale', type=float)
        parser.add_argument('--qa-assets', type=Path)
        parser.add_argument('--qa-ui', action='store_true')
        parser.add_argument('--qa-passive', action='store_true')
        for name in ('reading', 'drinking', 'standing', 'walk', 'stomp', 'drag'):
            parser.add_argument(f'--qa-{name}', dest='action', action='store_const', const=name)
        options, _ = parser.parse_known_args(argv)
        self.enabled = options.qa_seconds is not None
        self.seconds = options.qa_seconds or 0.0
        self.scale = options.qa_scale
        self.assets = options.qa_assets
        self.show_ui = options.qa_ui
        self.passive = options.qa_passive
        self.action = options.action
        self.target = None
        prefix = f'{self.action}-' if self.action else ''
        self.report_path = APP_DIR / 'work' / f'{prefix}playback-qa.json'
        self.draw_times = []
        self.render_ms = []
        self.walking_states = []
        self.reaction_states = []

    def finished(self, age: float) -> bool:
        return self.seconds != 0 and age >= self.seconds

    def advance(self, pet: 'DesktopPet', now: float) -> None:
        age = now - pet.started
        if self.action == 'walk':
            if age >= 0.5 and self.target is None:
                self.target = 'walking'
                pet.start_walking()
                pet.walking.left, pet.walking.right = pet.x - 80, pet.x + 80
            if age >= self.seconds - 1 and self.target == 'walking':
                self.target = 'stopped'
                pet.stop_walking()
        elif self.action == 'stomp':
            if age >= 0.6 and self.target is None:
                self.target = 'dragging'
                pet.start_drag_animation()
            if age >= 1.2 and self.target == 'dragging':
                self.target = 'stomping'
                pet.start_stomp(now)
        elif self.action == 'drag':
            active = 1.5 <= age < self.seconds - 1.5
            if active and not pet.drag_motion.active:
                pet.start_drag_animation()
            elif not active and pet.drag_motion.active:
                pet.drag_motion.stop()
        elif self.action in ('reading', 'drinking'):
            if age >= 0.5 and self.target is None:
                self.target = self.action
                pet.switch(self.action, False)
            elif self.target == self.action and pet.current == self.action:
                # Queue idle via the normal clock so the entire outro plays.
                self.target = 'standing'
                pet.switch('standing', False)
        else:
            names = (
                ('standing',) if self.action == 'standing' else ('standing', 'drinking', 'reading')
            )
            index = min(len(names) - 1, int(age / max(3, self.seconds / 3)))
            if self.target != names[index]:
                self.target = names[index]
                pet.switch(self.target, False)

    def record_frame(self, pet: 'DesktopPet', name: str, index: int, started: float) -> None:
        completed = time.perf_counter()
        self.draw_times.append((name, index, completed))
        self.render_ms.append((completed - started) * 1000)
        if self.action == 'stomp':
            self.reaction_states.append(
                {
                    'pose': name,
                    'time': completed,
                    'weight': pet.stomp_motion.weight,
                    'elapsed': pet.stomp_motion.elapsed,
                    'main_pose': pet.current,
                    'main_position': pet.clock.position,
                }
            )

    def record_walk(self, pet: 'DesktopPet') -> None:
        walk = pet.walking
        self.walking_states.append(
            {
                'x': pet.x,
                'y': pet.y,
                'direction': walk.direction,
                'active': walk.active,
                'left': walk.left,
                'right': walk.right,
                'time': time.perf_counter(),
            }
        )

    def write_report(self, pet: 'DesktopPet') -> None:
        stream = pet.stream
        report = {
            'draws': self.draw_times,
            'render_ms': self.render_ms,
            'peak_cache_bytes': stream.peak_cache_bytes,
            'peak_cache_frames': stream.peak_cache_frames,
            'native_cache_peak_bytes': stream.archive.peak_raw_cache_bytes,
            'loop_cache_peak_bytes': stream.archive.loop_cache.peak_bytes,
            'cold_retries': pet.cold_retries,
            'walking_states': self.walking_states,
            'reaction_states': self.reaction_states,
        }
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.report_path.write_text(json.dumps(report), encoding='utf-8')
