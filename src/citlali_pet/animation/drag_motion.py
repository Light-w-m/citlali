"""A reversible short fade and independent media clock for the grabbed pose."""


class DragMotion:
    FADE_SECONDS = .16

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
        seconds = max(0,seconds)
        if self.visible:
            self.elapsed += seconds
        direction = 1 if self.active else -1
        self.weight = max(0,min(1,self.weight+direction*seconds/self.FADE_SECONDS))

    def blend(self, frame, size):
        base = self.entry_frame if self.active else self.held_frame
        return blend_frames(base or self.held_frame, frame, size, self.weight)


def blend_frames(base, frame, size, weight):
    if weight >= 1:
        return frame
    if weight <= 0:
        return base
    weight = weight*weight*(3-2*weight)
    # A standing body and a grabbed close-up have different silhouettes. A
    # dissolve draws both as ghosts, and allocates two full canvases per tick.
    # Fade one pose out, then the other in, scaling premultiplied colour and
    # alpha together. Work only on the visible tile and retain its exact bounds.
    chosen,opacity = (base or frame,1-2*weight) if weight < .5 else (frame,2*weight-1)
    table = bytes(round(i*opacity) for i in range(256))
    return dict(chosen,pixels=chosen['pixels'].translate(table))
