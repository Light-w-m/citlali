"""Media clock that switches only at a recorded standing boundary."""

import random


def presentation_timeline(name, recording):
    """Use even deadlines for the 60 Hz recordings, independent of ms rounding.

    Main clips end on a copy of the shared first pose. Keep that endpoint
    in the archive for editing, but present it once across each loop/cut.
    Preserve the original duration for voice and rotation scheduling.
    """
    frames = recording['frames']
    if len(frames) < 2 or any(f['ms'] not in (16, 17) for f in frames):
        return recording
    if name in ('standing', 'drinking', 'reading'):
        frames = frames[:-1]
    duration = recording['duration']
    endpoints = [i * duration / len(frames) for i in range(1, len(frames))]
    return dict(recording, frames=frames, endpoints=[*endpoints, duration])


class Playback:
    STANDING_INTERVAL = (30.0, 45.0)

    def __init__(self, durations, *, seed=None):
        self.durations = dict(durations)
        self.current = 'standing'
        self.position = 0.0
        self.stage_elapsed = 0.0
        self.pending = None
        self.once = False
        self.automatic = False
        self._seed = random.getrandbits(64) if seed is None else seed
        self._recent = ()
        self.next_action = None
        self.night = False
        self._day_hold = 0.0
        self.cycle = 0

    @property
    def hold(self):
        # A time change never redraws a planned action or cuts the current clip.
        return self._day_hold * (3 if self.night else 1)

    @property
    def requested(self):
        return self.pending or self.current

    def request(self, name, automatic=False):
        if name not in self.durations:
            raise ValueError(name)
        self.once = False
        self.automatic = automatic
        # Re-selecting an action preserves its phase and cancels a queued one.
        self.pending = name if name != self.current else None
        if automatic and not self.pending and self.current == 'standing':
            self.stage_elapsed = 0.0
            self._plan_idle()

    def play_once(self, name):
        """Borrow one idle boundary without changing the selected playback mode."""
        if self.current != 'standing' or self.pending or name not in ('reading', 'drinking'):
            return False
        if name not in self.durations:
            return False
        self.pending = name
        self.once = True
        return True

    def cancel_queued_once(self):
        # Once the pose has begun it needs its recorded return to standing.
        if self.once and self.pending:
            self.pending = None
            self.once = False

    def _plan_idle(self):
        # Decoder lookahead advances shallow copies of this clock. Store a
        # seed and immutable history so previews never consume a real draw.
        rng = random.Random(self._seed)
        self._seed = rng.getrandbits(64)
        self._day_hold = rng.uniform(*self.STANDING_INTERVAL)
        actions = [name for name in ('reading', 'drinking') if name in self.durations]
        if len(actions) > 1 and len(self._recent) == 2 and self._recent[0] == self._recent[1]:
            actions.remove(self._recent[0])
        self.next_action = rng.choice(actions) if actions else None

    def advance(self, seconds):
        remaining = max(0.0, seconds)
        while remaining > 0:
            duration = self.durations[self.current]
            step = min(remaining, duration - self.position)
            self.position += step
            self.stage_elapsed += step
            remaining -= step
            if self.position + 1e-9 < duration:
                break
            self.position = 0.0
            self.cycle += 1
            target = self.pending
            if target is None and self.once:
                target = 'standing'
                self.once = False
            if target is None and self.automatic:
                if self.current != 'standing':
                    target = 'standing'
                elif self.stage_elapsed + 1e-9 >= self.hold:
                    target = self.next_action
            if target is not None:
                self.current = target
                self.pending = None
                self.stage_elapsed = 0.0
                if self.automatic:
                    if target == 'standing':
                        self._plan_idle()
                    else:
                        self._recent = (*self._recent[-1:], target)
