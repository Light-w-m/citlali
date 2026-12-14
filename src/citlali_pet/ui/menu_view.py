"""Soft pink context card, drawn at the window's DPI without bitmap assets."""

import os
from enum import IntEnum
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

WIDTH, HEIGHT = 140, 266


class MenuCommand(IntEnum):
    AUTO = 10
    STANDING = 11
    DRINKING = 12
    READING = 13
    WALK = 14
    EXPRESSIONS = 50
    VOICES = 60
    CHAT = 70
    PAUSE = 20
    SMALL = 31
    MEDIUM = 32
    LARGE = 33
    EXIT = 40


ACTIONS = {
    MenuCommand.STANDING: 'standing',
    MenuCommand.DRINKING: 'drinking',
    MenuCommand.READING: 'reading',
}
ACTION_COMMANDS = {action: command for command, action in ACTIONS.items()}
ACTION_LABELS = {
    MenuCommand.AUTO: '自动轮换',
    MenuCommand.STANDING: '站立待机',
    MenuCommand.DRINKING: '坐着喝饮料',
    MenuCommand.READING: '趴着读书',
    MenuCommand.WALK: '自由走动',
}
SCALES = {MenuCommand.SMALL: 0.7, MenuCommand.MEDIUM: 1.0, MenuCommand.LARGE: 1.3}
SCALE_LABELS = {MenuCommand.SMALL: '小', MenuCommand.MEDIUM: '中', MenuCommand.LARGE: '大'}

# The order of the hit regions is also the keyboard navigation order.
HITS = {
    MenuCommand.AUTO: (9, 31, 131, 50),
    MenuCommand.STANDING: (9, 51, 131, 70),
    MenuCommand.DRINKING: (9, 71, 131, 90),
    MenuCommand.READING: (9, 91, 131, 110),
    MenuCommand.WALK: (9, 111, 131, 130),
    MenuCommand.EXPRESSIONS: (9, 135, 68, 156),
    MenuCommand.VOICES: (72, 135, 131, 156),
    MenuCommand.CHAT: (9, 160, 131, 181),
    MenuCommand.PAUSE: (9, 186, 131, 207),
    MenuCommand.SMALL: (9, 213, 47, 234),
    MenuCommand.MEDIUM: (51, 213, 89, 234),
    MenuCommand.LARGE: (93, 213, 131, 234),
    MenuCommand.EXIT: (9, 241, 131, 260),
}


COMMANDS = tuple(HITS)


def hit_test(x, y, hits=HITS):
    for command, (left, top, right, bottom) in hits.items():
        if left <= x < right and top <= y < bottom:
            return command
    return None


@lru_cache(maxsize=16)
def font(size, bold=False):
    path = (
        Path(os.environ.get('WINDIR', r'C:\Windows'))
        / 'Fonts'
        / ('msyhbd.ttc' if bold else 'msyh.ttc')
    )
    return ImageFont.truetype(str(path), size)


def render_menu(state, hover=None, dpi=1.0):
    # Supersampling keeps the rounded border and small icons smooth at 100%.
    factor = max(2, round(dpi * 2))
    canvas = Image.new('RGBA', (WIDTH * factor, HEIGHT * factor))
    draw = ImageDraw.Draw(canvas)

    def box(rect):
        return tuple(round(v * factor) for v in rect)

    def rounded(rect, radius, fill, outline=None, width=1):
        draw.rounded_rectangle(
            box(rect),
            radius=round(radius * factor),
            fill=fill,
            outline=outline,
            width=max(1, round(width * factor)),
        )

    def line(points, fill, width=1.4):
        draw.line(
            [tuple(round(v * factor) for v in point) for point in points],
            fill=fill,
            width=max(1, round(width * factor)),
            joint='curve',
        )

    def text(x, y, label, size=13, fill='#714b5d', bold=False, anchor=None):
        draw.text(
            (round(x * factor), round(y * factor)),
            label,
            font=font(round(size * factor), bold),
            fill=fill,
            anchor=anchor,
        )

    shadow = Image.new('RGBA', canvas.size)
    ImageDraw.Draw(shadow).rounded_rectangle(
        box((6, 6, 134, HEIGHT - 4)), radius=11 * factor, fill=(106, 52, 76, 35)
    )
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(3 * factor)))
    rounded((4, 3, 136, HEIGHT - 4), 10, '#fff8fb', '#ecc5d5')
    # A quiet rose header with two small star accents.
    rounded((5, 4, 135, 27), 9, '#fce5ee')
    draw.rectangle(box((5, 17, 135, 28)), fill='#fce5ee')
    text(14, 8, '茜特菈莉', 11.5, '#824b65', True)

    def star(x, y, r, color):
        draw.polygon(
            [
                box((x, y - r)),
                box((x + r * 0.28, y - r * 0.28)),
                box((x + r, y)),
                box((x + r * 0.28, y + r * 0.28)),
                box((x, y + r)),
                box((x - r * 0.28, y + r * 0.28)),
                box((x - r, y)),
                box((x - r * 0.28, y - r * 0.28)),
            ],
            fill=color,
        )

    star(119, 16, 5, '#d58fab')
    if state.get('walking'):
        selected = MenuCommand.WALK
    elif state['auto']:
        selected = MenuCommand.AUTO
    else:
        selected = ACTION_COMMANDS[state['requested']]
    for command, label in ACTION_LABELS.items():
        left, top, right, bottom = HITS[command]
        active = command == selected
        if active or command == hover:
            rounded(
                (left, top, right, bottom),
                5,
                '#f6d5e3' if active else '#fce8f0',
                '#ecc0d1' if active else None,
            )
        color = '#b2698b' if active else '#b591a2'
        cx, cy = left + 10, top + 9.5
        if command == MenuCommand.AUTO:
            # Two offset arrows form the loop icon.
            line([(cx - 4, cy - 1), (cx - 4, cy - 4), (cx + 4, cy - 4), (cx + 4, cy - 1)], color, 1)
            line([(cx + 2, cy - 3), (cx + 4, cy - 1), (cx + 6, cy - 3)], color, 1)
            line([(cx + 4, cy + 1), (cx + 4, cy + 4), (cx - 4, cy + 4), (cx - 4, cy + 1)], color, 1)
            line([(cx - 6, cy + 3), (cx - 4, cy + 1), (cx - 2, cy + 3)], color, 1)
        elif command == MenuCommand.STANDING:
            star(cx, cy, 5, color)
        elif command == MenuCommand.DRINKING:
            line(
                [
                    (cx - 4, cy - 3),
                    (cx - 3, cy + 5),
                    (cx + 3, cy + 5),
                    (cx + 4, cy - 3),
                    (cx - 4, cy - 3),
                ],
                color,
                1,
            )
            line([(cx, cy - 3), (cx + 1, cy - 6), (cx + 4, cy - 6)], color, 1)
        elif command == MenuCommand.WALK:
            line(
                [(cx - 5, cy + 4), (cx - 1, cy - 1), (cx + 2, cy + 1), (cx + 5, cy - 4)], color, 1.2
            )
            line([(cx + 1, cy - 4), (cx + 5, cy - 4), (cx + 5, cy)], color, 1.2)
        else:
            line(
                [
                    (cx, cy - 3),
                    (cx - 5, cy - 4),
                    (cx - 5, cy + 3),
                    (cx, cy + 5),
                    (cx + 5, cy + 3),
                    (cx + 5, cy - 4),
                    (cx, cy - 3),
                    (cx, cy + 5),
                ],
                color,
                1,
            )
        text(left + 22, top + 3, label, 9.5, '#824b65' if active else '#806375', active)
        if active:
            if state.get('pending') and command != MenuCommand.AUTO:
                text(right - 6, top + 4, '待切换', 7.5, '#b2698b', anchor='rt')
            else:
                line(
                    [(right - 14, top + 9), (right - 12, top + 11), (right - 8, top + 6)],
                    '#b2698b',
                    1.2,
                )
    rounded(
        HITS[MenuCommand.EXPRESSIONS],
        6,
        '#f6d5e3' if hover == MenuCommand.EXPRESSIONS else '#fff1f6',
        '#efcedc',
    )
    draw.ellipse(box((14, 140, 25, 151)), outline='#b2698b', width=factor)
    draw.arc(box((16, 143, 23, 149)), 0, 180, fill='#b2698b', width=factor)
    for x in (17, 21):
        draw.ellipse(box((x, 143, x + 1, 144)), fill='#b2698b')
    text(31, 139, '表情', 9.5, '#985d7b', True)
    rounded(
        HITS[MenuCommand.VOICES],
        6,
        '#f6d5e3' if hover == MenuCommand.VOICES else '#fff1f6',
        '#efcedc',
    )
    draw.polygon(
        [
            box((78, 143)),
            box((81, 143)),
            box((85, 140)),
            box((85, 151)),
            box((81, 148)),
            box((78, 148)),
        ],
        fill='#b2698b',
    )
    draw.arc(box((83, 140, 90, 152)), -70, 70, fill='#b2698b', width=factor)
    text(96, 139, '语音', 9.5, '#985d7b', True)
    rounded(
        HITS[MenuCommand.CHAT], 6, '#f6d5e3' if hover == MenuCommand.CHAT else '#fff1f6', '#efcedc'
    )
    text(70, 164, '和她聊天', 9.5, '#985d7b', True, 'mt')
    rounded(
        HITS[MenuCommand.PAUSE],
        6,
        '#f9e0eb' if hover == MenuCommand.PAUSE else '#fcebf2',
        '#efcedc',
    )
    text(70, 190, '▷  继续播放' if state['paused'] else 'Ⅱ  暂停动画', 9.5, '#985d7b', anchor='mt')
    for command, scale in SCALES.items():
        label = SCALE_LABELS[command]
        active = abs(state['scale'] - scale) < 0.01
        rounded(
            HITS[command],
            5,
            '#f4d0e0' if active else '#fbe4ee' if hover == command else '#fffafd',
            '#e9b7cd' if active else '#eed5e0',
        )
        left, top, right, bottom = HITS[command]
        text(
            (left + right) / 2,
            top + 4,
            label,
            9.5,
            '#9b607e' if active else '#a38293',
            active,
            'mt',
        )
    line([(12, 238), (128, 238)], '#eed6e1', 0.7)
    if hover == MenuCommand.EXIT:
        rounded(HITS[MenuCommand.EXIT], 5, '#fbe4ed')
    text(70, 244, '退出桌宠', 9, '#ad8095', anchor='mt')
    return canvas.resize((round(WIDTH * dpi), round(HEIGHT * dpi)), Image.Resampling.LANCZOS)
