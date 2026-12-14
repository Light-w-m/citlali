"""Parse and lay out chat replies as native text, rules and formula images."""

import re
from dataclasses import dataclass
from functools import lru_cache

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from .chat_latex import Formula, MathSpan, render_formula, split_math

_MARKDOWN = MarkdownIt('commonmark', {'html': False}).enable('table')
_SPACED_HEADING = re.compile(r'^\*\*([^*\n]+?)\s+\*\*$')
_WORDS = re.compile(r'[\t ]+|[!-~]+|.', re.DOTALL)
_CODE_BG = '#f6eef3'
_TABLE_LINE = '#e8dbe5'
_TABLE_HEADER = '#f4e9f0'


@dataclass(frozen=True)
class Text:
    value: str
    style: str = 'body'


@dataclass(frozen=True)
class Paragraph:
    runs: tuple
    indent: int = 0
    marker: str = ''
    kind: str = 'body'


@dataclass(frozen=True)
class Table:
    rows: tuple
    indent: int


@dataclass(frozen=True)
class Reply:
    blocks: tuple
    formatted: bool


def parse_reply(source):
    if len(source) > 24000:
        return None
    # Protect TeX from Markdown's escapes, underscores and table separators.
    # A numbered placeholder is decoded as literal text inside code.
    prefix = '\ue000'
    while prefix in source:
        prefix += '\ue001'
    protected = []
    math = []
    for span in split_math(source.replace('\r\n', '\n').replace('\r', '\n')):
        if isinstance(span, MathSpan):
            protected.append(f'{prefix}{len(math)}\ue002')
            math.append(span)
        else:
            protected.append(span)
    marker = re.compile(re.escape(prefix) + r'([0-9]{1,4})\ue002')
    document = SyntaxTreeNode(_MARKDOWN.parse(''.join(protected)))
    blocks = []
    formatted = False

    def literal(value):
        return marker.sub(
            lambda match: math[int(match[1])].source if int(match[1]) < len(math) else match[0],
            value,
        )

    def inline(node, style='body'):
        nonlocal formatted
        children = node.children
        # Also accept model replies such as "**核心区别： **".
        if loose := _SPACED_HEADING.fullmatch(node.content):
            children = (
                SyntaxTreeNode(_MARKDOWN.parseInline('**' + loose[1] + '**')).children[0].children
            )
        for child in children:
            kind = child.type
            if kind in ('strong', 'em', 'link'):
                formatted = True
                emphasis = {'strong': 'strong', 'em': 'emphasis', 'link': 'link'}[kind]
                yield from inline(child, style if style == 'heading' else emphasis)
            elif kind == 'code_inline':
                formatted = True
                yield Text(literal(child.content), 'code')
            elif kind in ('softbreak', 'hardbreak'):
                yield Text('\n', style)
            elif kind == 'image':
                formatted = True
                # Show only the description. No attachment or remote request.
                yield Text(literal(child.content), style)
            elif kind in ('text', 'text_special'):
                position = 0
                for match in marker.finditer(child.content):
                    index = int(match[1])
                    if index >= len(math):
                        continue
                    if match.start() > position:
                        yield Text(child.content[position : match.start()], style)
                    yield math[index]
                    position = match.end()
                if position < len(child.content):
                    yield Text(child.content[position:], style)

    def visit(nodes, indent=0, bullet='', quoted=False):
        nonlocal formatted
        for node in nodes:
            kind = node.type
            if kind in ('bullet_list', 'ordered_list'):
                formatted = True
                start = int(node.attrs.get('start', 1))
                for index, item in enumerate(node.children):
                    mark = f'{start + index}.' if kind == 'ordered_list' else '•'
                    visit(item.children, indent + 1, mark, quoted)
            elif kind == 'blockquote':
                formatted = True
                visit(node.children, indent + 1, bullet, True)
            elif kind in ('paragraph', 'heading'):
                style = 'heading' if kind == 'heading' else 'body'
                formatted |= kind == 'heading'
                runs = tuple(inline(node.children[0], style))
                blocks.append(Paragraph(runs, indent, bullet, 'quote' if quoted else style))
            elif kind in ('fence', 'code_block'):
                formatted = True
                blocks.append(
                    Paragraph(
                        (Text(literal(node.content).removesuffix('\n'), 'code'),),
                        indent,
                        bullet,
                        'code',
                    )
                )
            elif kind == 'hr':
                formatted = True
                blocks.append(Paragraph((), indent, kind='rule'))
            elif kind == 'table':
                formatted = True
                rows = tuple(
                    tuple(
                        tuple(inline(cell.children[0], 'strong' if cell.type == 'th' else 'body'))
                        if cell.children
                        else ()
                        for cell in row.children
                    )
                    for group in node.children
                    for row in group.children
                )
                if rows:
                    blocks.append(Table(rows, indent))
            bullet = ''

    visit(document.children)
    if formatted or math:
        return Reply(tuple(blocks), formatted)
    return None


@dataclass(frozen=True)
class SelectionSpan:
    x: int
    y: int
    width: int
    height: int
    start: int
    end: int
    style: str | None = None  # Spaces and formulas are indivisible.


@dataclass(frozen=True)
class ReplyLayout:
    width: int
    height: int
    text: tuple  # (x, baseline, text, style)
    formulas: tuple  # (x, y, Formula)
    boxes: tuple  # (x, y, width, height, fill)
    copy_text: str
    spans: tuple[SelectionSpan, ...]


class ReplyLayouter:
    def __init__(self, dpi, metrics, measure):
        self.unit = max(1, round(1 * dpi))
        self.dpi = dpi
        self.font_px = max(1, round(14 * dpi))
        self.metrics = metrics
        self.measure = lru_cache(maxsize=512)(measure)
        self.attempts = 0
        self.text = []
        self.formulas = []
        self.boxes = []
        self.copy_parts = []
        self.copy_length = 0
        self.spans = []

    def append_copy(self, text):
        start = self.copy_length
        self.copy_parts.append(text)
        self.copy_length += len(text)
        return start, self.copy_length

    def px(self, logical):
        return max(1, round(logical * self.dpi))

    def paragraph(self, runs, left, top, width, background='#ffffff', code_block=False):
        """Place line boxes with hanging indents and a shared math baseline."""
        row = []
        x = used = 0
        y = top
        spaces = ''
        after_display = False
        body_ascent, body_descent = self.metrics['code' if code_block else 'body']

        def finish(force=False):
            nonlocal x, y, used, spaces
            if row:
                above, below = body_ascent, body_descent
                for _, _, run, _, _ in row:
                    ascent, descent = (
                        (run.ascent, run.height - run.ascent)
                        if isinstance(run, Formula)
                        else self.metrics[run.style]
                    )
                    above, below = max(above, ascent), max(below, descent)
                for offset, pixels, run, start, end in row:
                    if isinstance(run, Formula):
                        upper = y + above - run.ascent
                        self.formulas.append((left + offset, upper, run))
                        self.spans.append(
                            SelectionSpan(
                                left + offset, upper, pixels, run.height, start, end, 'formula'
                            )
                        )
                    else:
                        baseline = y + above
                        ascent, descent = self.metrics[run.style]
                        if run.value.isspace():
                            self.spans.append(
                                SelectionSpan(
                                    left + offset,
                                    baseline - ascent,
                                    pixels,
                                    ascent + descent,
                                    start,
                                    end,
                                )
                            )
                            continue
                        if run.style == 'code' and not code_block:
                            self.boxes.append(
                                (
                                    left + offset,
                                    baseline - ascent,
                                    pixels,
                                    ascent + descent,
                                    _CODE_BG,
                                )
                            )
                        self.text.append((left + offset, baseline, run.value, run.style))
                        self.spans.append(
                            SelectionSpan(
                                left + offset,
                                baseline - ascent,
                                pixels,
                                ascent + descent,
                                start,
                                end,
                                run.style,
                            )
                        )
                y += above + below
                used = max(used, x)
            elif force:
                y += body_ascent + body_descent
            row.clear()
            x = 0
            spaces = ''

        def add(run, pixels, value):
            nonlocal x, spaces
            style = 'body' if isinstance(run, Formula) else run.style
            gap = self.measure(spaces, style) if x or code_block else 0
            if gap:
                gap_start, gap_end = self.append_copy(spaces)
            if x and x + gap + pixels > width:
                finish()
                gap = 0
            gap = min(gap, max(0, width - x - pixels))
            if gap:
                row.append((x, gap, Text(' ', style), gap_start, gap_end))
                x += gap
            spaces = ''
            start, end = self.append_copy(value)
            if row and isinstance(run, Text) and isinstance(row[-1][2], Text):
                previous_x, previous_width, previous_run, previous_start, previous_end = row[-1]
                if (
                    not previous_run.value.isspace()
                    and previous_end == start
                    and previous_run.style == run.style
                    and previous_x + previous_width == x
                ):
                    row[-1] = (
                        previous_x,
                        previous_width + pixels,
                        Text(previous_run.value + run.value, run.style),
                        previous_start,
                        end,
                    )
                    x += pixels
                    return
            row.append((x, pixels, run, start, end))
            x += pixels

        for run in runs:
            if isinstance(run, MathSpan):
                tile = (
                    render_formula(run.latex, run.display, self.font_px, width, background)
                    if self.attempts < 32
                    else None
                )
                self.attempts += 1
                if tile:
                    if run.display:
                        if x:
                            self.append_copy('\n')
                        finish()
                        inset = self.px(4)
                        self.formulas.append((left, y + inset, tile))
                        start, end = self.append_copy(run.source)
                        self.spans.append(
                            SelectionSpan(
                                left, y + inset, tile.width, tile.height, start, end, 'formula'
                            )
                        )
                        self.append_copy('\n')
                        y += tile.height + 2 * inset
                        used = max(used, tile.width)
                        after_display = True
                    else:
                        add(tile, tile.width, run.source)
                        after_display = False
                    continue
                run = Text(run.source)
            content = run.value
            if after_display:
                content = re.sub(r'^[ \t]*\n', '', content, count=1)
                after_display = False
            for word in _WORDS.findall(content):
                if word == '\n':
                    self.append_copy('\n')
                    finish(force=True)
                elif word.isspace():
                    spaces += word.expandtabs(4)
                else:
                    pixels = self.measure(word, run.style)
                    if pixels > width and len(word) > 1:
                        for char in word:
                            add(Text(char, run.style), self.measure(char, run.style), char)
                    else:
                        add(Text(word, run.style), pixels, word)
        finish()
        return used, max(y, top + body_ascent + body_descent)

    def table(self, rows, left, top, width):
        columns = len(rows[0])
        pad = self.px(5)
        minimum = self.px(54)
        if not columns:
            return top
        if columns * minimum >= width:
            # Wide tables become labelled records so columns never turn into
            # one-character-wide strips in the desktop pet's narrow panel.
            for index, row in enumerate(rows[1:] or (tuple(() for _ in rows[0]),)):
                if index:
                    self.append_copy('\n')
                y = top + pad
                box_index = len(self.boxes)
                for column, (title, cell) in enumerate(zip(rows[0], row)):
                    if column:
                        self.append_copy('\n')
                    _, y = self.paragraph(
                        title + (Text('：', 'strong'),) + cell,
                        left + pad,
                        y,
                        max(1, width - 2 * pad),
                        _CODE_BG,
                    )
                    y += self.px(3)
                self.boxes.insert(box_index, (left, top, width, y + pad - top, _CODE_BG))
                top = y + 2 * pad
            return top - pad

        natural = [minimum] * columns
        for row in rows:
            for column, cell in enumerate(row):
                extent = sum(
                    self.measure(run.value, run.style) if isinstance(run, Text) else self.px(50)
                    for run in cell
                )
                natural[column] = max(natural[column], min(width, extent + 2 * pad))
        shares = [size - minimum + 1 for size in natural]
        spare = width - 1 - columns * minimum
        widths = [minimum + spare * share // sum(shares) for share in shares]
        widths[-1] += width - 1 - sum(widths)
        start = top
        border_index = len(self.boxes)
        for index, row in enumerate(rows):
            if index:
                self.append_copy('\n')
            colour = _TABLE_HEADER if index == 0 else '#ffffff'
            x = left + 1
            bottom = top
            backgrounds = len(self.boxes)
            for column, (column_width, cell) in enumerate(zip(widths, row)):
                if column:
                    self.append_copy('\t')
                _, end = self.paragraph(
                    cell, x + pad, top + pad + 1, max(1, column_width - 2 * pad - 1), colour
                )
                bottom = max(bottom, end + pad + 1)
                x += column_width
            x = left + 1
            for column_width in widths:
                self.boxes.insert(
                    backgrounds, (x, top + 1, column_width - 1, bottom - top - 1, colour)
                )
                x += column_width
            top = bottom
        self.boxes.insert(border_index, (left, start, width, top - start + 1, _TABLE_LINE))
        return top + 1

    def layout(self, reply, width):
        y = used = 0
        for block in reply.blocks:
            if self.copy_parts and not self.copy_parts[-1].endswith('\n'):
                self.append_copy('\n')
            left = min(self.px(18) * block.indent, width // 3)
            available = max(1, width - left)
            if isinstance(block, Table):
                y = self.table(block.rows, left, y, available)
                used = width
            elif block.kind == 'rule':
                self.boxes.append((left, y + self.px(3), available, self.unit, _TABLE_LINE))
                y += self.px(8)
                used = width
            else:
                if block.marker and left:
                    marker_width = self.measure(block.marker, 'strong')
                    marker_x = max(0, left - marker_width - self.px(4))
                    baseline = y + self.metrics['body'][0]
                    self.text.append((marker_x, baseline, block.marker, 'strong'))
                    start, end = self.append_copy(block.marker)
                    self.append_copy(' ')
                    ascent, descent = self.metrics['strong']
                    self.spans.append(
                        SelectionSpan(
                            marker_x, baseline - ascent, marker_width, ascent + descent, start, end
                        )
                    )
                if block.kind == 'code':
                    pad = self.px(6)
                    start = len(self.boxes)
                    _, bottom = self.paragraph(
                        block.runs,
                        left + pad,
                        y + pad,
                        max(1, available - 2 * pad),
                        _CODE_BG,
                        code_block=True,
                    )
                    self.boxes.insert(start, (left, y, available, bottom + pad - y, _CODE_BG))
                    y, used = bottom + pad, width
                else:
                    extent, bottom = self.paragraph(block.runs, left, y, available)
                    if block.kind == 'quote':
                        self.boxes.append(
                            (max(0, left - self.px(7)), y, self.px(2), bottom - y, _TABLE_LINE)
                        )
                    y, used = bottom, max(used, left + extent)
            y += self.px(4 if isinstance(block, Paragraph) and block.indent else 8)
        if not (reply.formatted or self.formulas):
            return None
        return ReplyLayout(
            used,
            y,
            tuple(self.text),
            tuple(self.formulas),
            tuple(self.boxes),
            ''.join(self.copy_parts),
            tuple(self.spans),
        )
