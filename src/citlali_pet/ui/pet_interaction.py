"""Hit regions for the recorded poses and timing for short mouse gestures."""

from collections import deque
from itertools import pairwise

# Face centres measured on the original 560 x 480 display canvas. Use the
# presented frame, including the fast sit-down and return, not elapsed time.
FACE_TRACKS = {
    'drinking': (
        (0, 298, 112),
        (10, 296, 116),
        (45, 287, 189),
        (56, 286, 195),
        (125, 288, 169),
        (172, 289, 148),
        (252, 292, 149),
        (322, 286, 172),
        (365, 290, 177),
        (426, 312, 171),
        (468, 306, 170),
        (527, 287, 174),
        (576, 283, 179),
        (612, 292, 175),
        (677, 310, 169),
        (720, 296, 170),
        (780, 265, 185),
        (819, 289, 178),
        (831, 290, 166),
        (853, 293, 105),
        (875, 300, 133),
        (897, 303, 115),
        (929, 298, 112),
    ),
    'reading': (
        (0, 298, 112),
        (26, 298, 112),
        (36, 278, 118),
        (54, 265, 187),
        (66, 263, 209),
        (81, 260, 200),
        (107, 264, 176),
        (240, 264, 178),
        (305, 264, 175),
        (347, 271, 171),
        (368, 256, 198),
        (389, 258, 192),
        (403, 260, 209),
        (421, 265, 191),
        (475, 261, 182),
        (506, 254, 216),
        (540, 260, 211),
        (563, 272, 173),
        (578, 278, 158),
        (612, 277, 159),
        (641, 264, 171),
        (651, 269, 163),
        (661, 305, 94),
        (668, 316, 80),
        (677, 310, 101),
        (690, 298, 140),
        (702, 279, 122),
        (754, 282, 116),
        (786, 298, 112),
    ),
}


def face_center(pose, index):
    track = FACE_TRACKS.get(pose)
    if not track:
        return 298, 112
    for (first, x, y), (last, u, v) in pairwise(track):
        if index <= last:
            t = (index - first) / (last - first)
            return x + (u - x) * t, y + (v - y) * t
    return track[-1][1:]


def opaque_at(frame, x, y):
    if frame is None:
        return False
    left, top = frame['offset']
    width, height = frame['size']
    x, y = x - left, y - top
    return 0 <= x < width and 0 <= y < height and frame['pixels'][(y * width + x) * 4 + 3] > 20


def hit_region(pose, index, frame, point, canvas):
    if not opaque_at(frame, *point):
        return None
    x, y = point[0] * 560 / canvas[0], point[1] * 480 / canvas[1]
    cx, cy = face_center(pose, index)
    if ((x - cx) / 20) ** 2 + ((y - cy) / 17) ** 2 <= 1:
        return 'face'
    if abs(x - cx) <= 35 and cy - 54 <= y <= cy + 17:
        return 'head'
    # The pillow bobs with the pose. Follow its lower edge, and stop
    # accepting hits as soon as it disappears under the returning figure.
    bottom = (frame['offset'][1] + frame['size'][1]) * 480 / canvas[1]
    if pose == 'drinking' and 25 <= index <= 834 and y >= bottom - 108:
        return 'pillow'
    if pose == 'reading' and 43 <= index <= 679:
        if y >= bottom - (215 if index >= 655 else 147):
            return 'pillow'
    return 'body'


class PetClicks:
    """Wait briefly for a native double-click and count completed taps only."""

    def __init__(self):
        self.times = deque(maxlen=4)
        self.pending = None

    def cancel(self):
        self.pending = None
        self.times.clear()

    def release(self, now, region, double):
        self.pending = None
        if region:
            self.times.append(now)
            if len(self.times) == self.times.maxlen and now - self.times[0] <= 1.6:
                self.cancel()
                return 'angry'
        if double:
            return 'double_click'
        if region and region != 'body':
            self.pending = now + 0.22, region
        return None

    def poll(self, now):
        if self.pending and now >= self.pending[0]:
            _, region = self.pending
            self.pending = None
            return region
        return None
