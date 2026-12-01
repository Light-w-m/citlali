"""Render math in chat replies offline, without running TeX or HTML."""
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
import math
import re
from xml.etree import ElementTree as ET

from PIL import Image


_ENV = r'(?:align(?:ed|at)?|equation|gather(?:ed)?|split|[pbBvV]?matrix|cases)\*?'
_MARKER = re.compile(r'(?m)^[ \t]*(?P<fence>\x60{3,}|~{3,})[^\n]*'
                     r'|\x60+|\\[\\$]|\\[\[(]|\$\$?'
                     r'|\\begin\s*\{(?P<environment>'+_ENV+r')\}')
_CLOSER = {r'\(': r'\)', r'\[': r'\]', '$': '$', '$$': '$$'}
_UNSUPPORTED = re.compile(
    r'\\(?:newcommand|renewcommand|newenvironment|def|gdef|edef|xdef|'
    r'let|DeclareMathOperator|input|include|includegraphics|href|url|'
    r'html[A-Za-z]*|style|class|write|openout|read|special)\b')
_WORDS = re.compile(r'[\t ]+|[!-~]+|.', re.DOTALL)
_PRICE_PROSE = re.compile(r'^\d[\d.,]*[\t ]+[^\W\d_]{2}', re.UNICODE)
_COLOUR = '#594451'


@dataclass(frozen=True)
class MathSpan:
    source: str
    latex: str
    display: bool


def _closing(text, delimiter, start, end):
    while (index := text.find(delimiter, start, end)) != -1:
        slash = index
        while slash > 0 and text[slash-1] == '\\':
            slash -= 1
        if (index-slash) % 2 == 0:
            return index
        start = index+len(delimiter)
    return -1


def split_math(text):
    """Yield plain text and math spans; keep code, escapes and prices literal."""
    start = position = 0
    while (match := _MARKER.search(text, position)) is not None:
        opening = match.group()
        position = match.end()
        if fence := match['fence']:
            end_fence = re.compile(r'(?m)^[ \t]*'+fence[0]+r'{'+str(len(fence))+r',}[ \t]*(?=\r?$)')
            close = end_fence.search(text, position)
            position = close.end() if close else len(text)
            continue
        if opening[0] == chr(96):
            close = re.compile(r'(?<!\x60)'+opening+r'(?!\x60)').search(text, position)
            if close:
                position = close.end()
            continue
        environment = match['environment']
        closing = r'\end{'+environment+'}' if environment else _CLOSER.get(opening)
        if not closing:
            continue
        display = opening not in ('$', r'\(')
        limit = min(len(text), position+1600)
        if not display:
            for boundary in ('\n', chr(96)):
                index = text.find(boundary, position, limit)
                if index != -1:
                    limit = index
        close = _closing(text, closing, position, limit)
        if close <= position:
            continue
        end = close+len(closing)
        if opening == '$' and (text[position].isspace() or text[close-1].isspace()
                               or _PRICE_PROSE.match(text[position:close])
                               or (end < len(text) and (text[end].isdigit() or text[end] == '$'))):
            continue
        source = text[match.start():end]
        latex = source if environment else text[position:close].strip()
        if not latex:
            continue
        if start < match.start():
            yield text[start:match.start()]
        yield MathSpan(source, latex, display)
        position = start = end
    if start < len(text):
        yield text[start:]


@dataclass(frozen=True)
class Formula:
    preview: tuple
    ascent: int

    @property
    def width(self):
        return self.preview[0][0]

    @property
    def height(self):
        return self.preview[0][1]


@lru_cache(maxsize=48)
def render_formula(latex, display, font_px, max_width):
    # Bound the work done for each service reply and avoid expanding macros
    # supplied by the model. The rasterizer receives generated paths only.
    if len(latex) > 1500 or latex.count('{') > 130 or _UNSUPPORTED.search(latex):
        return None
    try:
        from ziamath import Latex
        from resvg_py import svg_to_bytes

        equation = Latex(latex, size=font_px*(1.15 if display else 1),
                         inline=not display, color=_COLOUR, margin=1)
        if any(re.match(r'\\[a-zA-Z]+', node.text or '') for node in equation.mathml.iter()
               if node.tag in ('mi', 'mo')):
            return None
        if any(not equation.font.glyphindex(char) for node in equation.mathml.iter()
               for char in (node.text or '') if ord(char) >= 0x2e80 and not char.isspace()):
            return None  # Do not replace unsupported labels with missing-glyph boxes.
        svg = equation.svgxml()
        _, y, width, height = map(float, svg.attrib['viewBox'].split())
        if not (0 < width <= 12000 and 0 < height <= 2000 and math.isfinite(y)):
            return None
        scale = min(1, max_width/width, 500/height)
        # Explicit dimensions keep the raster inside the bubble even when
        # the SVG's original width rounds up in the rasterizer.
        size = (max(1, math.floor(width*scale)), max(1, math.ceil(height*scale)))
        svg.set('width', str(size[0]))
        svg.set('height', str(size[1]))
        data = svg_to_bytes(svg_string=ET.tostring(svg, encoding='unicode'),
                            background='white', skip_system_fonts=True)
        with Image.open(BytesIO(data)) as image:
            pixels = image.convert('RGB')
            if pixels.getextrema() == ((255, 255),)*3:
                return None
            ascent = min(pixels.height, max(0, round(-y*pixels.height/height)))
            return Formula((pixels.size, pixels.tobytes('raw', 'BGRX')), ascent)
    except Exception:
        # Unsupported or incomplete math remains readable as the original.
        return None


@dataclass(frozen=True)
class ReplyLayout:
    width: int
    height: int
    text: tuple
    formulas: tuple  # (x, y, Formula), relative to the bubble's content.


def layout_reply(spans, width, font_px, ascent, descent, measure):
    """Wrap prose and keep each inline formula together on its text baseline."""
    text, formulas = [], []
    row = []
    x = y = used = attempts = 0
    pending_space = ''

    def finish_row(force=False):
        nonlocal x, y, used, pending_space
        if row:
            above = max([ascent]+[value.ascent for _, value in row if isinstance(value, Formula)])
            below = max([descent]+[value.height-value.ascent for _, value in row if isinstance(value, Formula)])
            for left, value in row:
                if isinstance(value, Formula):
                    formulas.append((left, y+above-value.ascent, value))
                else:
                    text.append((left, y+above, value))
            y += above+below
            used = max(used, x)
        elif force:
            y += ascent+descent
        row.clear()
        x = 0
        pending_space = ''

    def add(value, pixels):
        nonlocal x, pending_space
        space = measure(pending_space) if x else 0
        if x and x+space+pixels > width:
            finish_row()
            space = 0
        x += space
        pending_space = ''
        row.append((x, value))
        x += pixels

    after_display = False
    for span in spans:
        if isinstance(span, MathSpan):
            math_tile = (render_formula(span.latex, span.display, font_px, width)
                         if attempts < 32 else None)
            attempts += 1
            if math_tile:
                if span.display:
                    finish_row()
                    inset = max(2, font_px//4)
                    formulas.append((0, y+inset, math_tile))
                    y += math_tile.height+2*inset
                    used = max(used, math_tile.width)
                    after_display = True
                else:
                    add(math_tile, math_tile.width)
                    after_display = False
                continue
            span = span.source
        content = span.replace('\r\n', '\n').replace('\r', '\n')
        if after_display:
            content = re.sub(r'^[ \t]*\n', '', content, count=1)
            after_display = False
        for word in _WORDS.findall(content):
            if word == '\n':
                finish_row(force=True)
            elif word.isspace():
                pending_space += word.expandtabs(4)
            else:
                pixels = measure(word)
                if len(word) > 1 and pixels > width:
                    for char in word:
                        add(char, measure(char))
                else:
                    add(word, pixels)
    finish_row()
    if not formulas:
        return None
    return ReplyLayout(used, y, tuple(text), tuple(formulas))
