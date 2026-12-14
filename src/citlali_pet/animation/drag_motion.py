"""A reversible short fade and independent media clock for the grabbed pose."""


class DragMotion:
    FADE_SECONDS = 0.12

    def __init__(self):
        self.active = False
        self.weight = self.elapsed = 0.0
        self.held_frame = None
        self.entry_frame = None

    @property
    def visible(self):
        return self.active or self.weight > 0

    def start(self, frame, return_frame=None):
        if not self.visible:
            self.elapsed = 0
            self.entry_frame = frame
            self.held_frame = return_frame or frame
        self.active = True

    def stop(self):
        self.active = False

    def clear(self):
        self.active = False
        self.weight = self.elapsed = 0.0
        self.held_frame = self.entry_frame = None

    def advance(self, seconds):
        seconds = max(0, seconds)
        if self.visible:
            self.elapsed += seconds
        direction = 1 if self.active else -1
        self.weight = max(0, min(1, self.weight + direction * seconds / self.FADE_SECONDS))

    def blend(self, frame, size):
        base = self.entry_frame if self.active else self.held_frame
        return blend_frames(base or self.held_frame, frame, size, self.weight)


def blend_frames(base, frame, size, weight):
    if weight >= 1:
        return frame
    if weight <= 0:
        return base
    # A close-up and a full body have incompatible silhouettes. Show only
    # one at any instant. Ease both sides to a visible midpoint so there
    # is no transparent flash or hole in the window's alpha hit test.
    chosen = (base or frame) if weight < 0.5 else frame
    distance = abs(2 * weight - 1)
    opacity = 0.36 + 0.64 * distance * distance * (3 - 2 * distance)
    table = bytes(round(i * opacity) for i in range(256))
    return dict(chosen, pixels=chosen['pixels'].translate(table))
