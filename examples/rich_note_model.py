"""Layout model for the rich-note demo.

Python port of upstream pages/demos/rich-note.model.ts at
chenglou/pretext@6ed1edd294698374ab2fb0d3eb36276527084879.  The browser's
paint order and CSS live in rich_note.py; this module only prepares the
rich-inline paragraph and turns the line ranges into positioned lines.
"""

import unicodedata

from pretext_py.rich_inline import (
    materializeRichInlineLineRange,
    prepareRichInline,
    walkRichInlineLineRanges,
)


# Upstream uses Helvetica Neue and SF Mono here.  The port uses the bundled
# fonts so it does not depend on system font fallback: NoteSans (CHSansSC) has
# the CJK and Arabic glyphs the note contains, and code uses the bundled
# DejaVu Sans Mono file registered as "Mono".
BODY_FONT = '500 17px NoteSans'
CODE_FONT = '600 14px Mono'
CHIP_FONT = '700 12px NoteSans'

LINE_HEIGHT = 34
NOTE_PADDING_X = 20
NARROW_NOTE_PADDING_X = 14
NARROW_VIEWPORT_WIDTH = 640
BODY_MIN_WIDTH = 260
BODY_DEFAULT_WIDTH = 516
BODY_MAX_WIDTH = 760
PAGE_MARGIN = 28
CODE_PADDING_X = 7
CHIP_PADDING_X = 11
EMOJI_SIZE = 24
EMOJI_BOX_WIDTH = 28

TEXT_STYLES = {
    'body': {
        'class_name': 'frag frag--body',
        'font': BODY_FONT,
        'extra_width': 0,
    },
    'code': {
        'class_name': 'frag frag--code',
        'font': CODE_FONT,
        'extra_width': CODE_PADDING_X * 2,
    },
    # Links keep the body weight; colour and underline mark them.
    'link': {
        'class_name': 'frag frag--link',
        'font': BODY_FONT,
        'extra_width': 0,
    },
}

CHIP_CLASS_NAMES = {
    'count': 'frag chip chip--count',
    'mention': 'frag chip chip--mention',
    'priority': 'frag chip chip--priority',
    'status': 'frag chip chip--status',
    'time': 'frag chip chip--time',
}

EMOJI_CLASS_NAMES = {
    'party': 'box emoji emoji--party',
    'sparkles': 'box emoji emoji--sparkles',
}

IMAGE_CLASS_NAME = 'box image'


def _text(text, style='body', href=None):
    spec = {'kind': 'text', 'text': text, 'style': style}
    if href is not None:
        spec['href'] = href
    return spec


def _chip(label, tone):
    return {'kind': 'chip', 'label': label, 'tone': tone}


def _emoji(name):
    return {'kind': 'emoji', 'name': name}


def _image(label, width, height):
    spec = {'kind': 'image', 'label': label, 'width': width, 'height': height}
    return spec


DEFAULT_RICH_NOTE_SPECS = [
    _text('Ship '),
    _chip('@maya', 'mention'),
    _text("'s "),
    _text('rich-note', 'code'),
    _text(' card once '),
    _text('pre-wrap', 'code'),
    _text(' lands '),
    _emoji('party'),
    _text('. Status '),
    _chip('blocked', 'status'),
    _text(' by '),
    _text('vertical text', 'link', 'https://x.com/_chenglou'),
    _text(' research, but 北京 copy and Arabic QA are both green ✅. Keep '),
    _chip('جاهز', 'status'),
    _text(' for '),
    _text('Cmd+K', 'code'),
    _text(' docs; the review bundle now includes 中文 labels, عربي fallback, the new empty state '),
    _image('Empty state mock', 88, 56),
    _text(' and one more launch pass 🚀 for '),
    _chip('Fri 2:30 PM', 'time'),
    _text('. Keep '),
    _text('layoutNextLine()', 'code'),
    _text(' public, tag this '),
    _chip('P1', 'priority'),
    _text(', keep '),
    _chip('3 reviewers', 'count'),
    _text(', and route feedback to '),
    _text('design sync', 'link', 'https://x.com/_chenglou'),
    _emoji('sparkles'),
    _text('.'),
]

# Strong characters as the upstream direction sniffing reads them: letters,
# spacing marks and the three direction marks.  The RTL script set is the same
# one the browser heuristic names (Hebrew, Arabic, Syriac, Thaana, NKo,
# Samaritan, Mandaic, Adlam and Hanifi Rohingya).
RTL_RANGES = (
    (0x0590, 0x05FF),       # Hebrew
    (0x0600, 0x06FF),       # Arabic
    (0x0700, 0x074F),       # Syriac
    (0x0750, 0x077F),       # Arabic Supplement
    (0x0780, 0x07BF),       # Thaana
    (0x07C0, 0x07FF),       # NKo
    (0x0800, 0x083F),       # Samaritan
    (0x0840, 0x085F),       # Mandaic
    (0x0860, 0x086F),       # Syriac Supplement
    (0x0870, 0x089F),       # Arabic Extended-B
    (0x08A0, 0x08FF),       # Arabic Extended-A
    (0xFB50, 0xFDFF),       # Arabic Presentation Forms-A
    (0xFE70, 0xFEFF),       # Arabic Presentation Forms-B
    (0x1EE00, 0x1EEFF),     # Arabic Mathematical Alphabetic Symbols
    (0x10D00, 0x10D3F),     # Hanifi Rohingya
    (0x1E900, 0x1E95F),     # Adlam
)


def _is_rtl_letter(ch):
    code = ord(ch)
    return any(start <= code <= end for start, end in RTL_RANGES)


def resolve_direction(items):
    """Return 'rtl' or 'ltr' from the first strong character in the note."""
    for item in items:
        text = item.get('text')
        if text is None:
            continue
        for ch in str(text):
            code = ord(ch)
            strong = (
                unicodedata.category(ch).startswith('L') or
                unicodedata.category(ch) == 'Mc' or
                code in (0x200E, 0x200F, 0x061C)
            )
            if not strong:
                continue
            if code in (0x200F, 0x061C) or _is_rtl_letter(ch):
                return 'rtl'
            return 'ltr'
    return 'ltr'


def prepare_rich_inline_note(specs=None):
    """Prepare the note's rich-inline items and their per-item paint data."""
    if specs is None:
        specs = DEFAULT_RICH_NOTE_SPECS

    class_names = []
    hrefs = []
    items = []

    for spec in specs:
        kind = spec['kind']
        if kind == 'text':
            style = TEXT_STYLES[spec['style']]
            class_names.append(style['class_name'])
            hrefs.append(spec.get('href') if spec['style'] == 'link' else None)
            items.append({
                'text': spec['text'],
                'font': style['font'],
                'extraWidth': style['extra_width'],
            })
        elif kind == 'chip':
            class_names.append(CHIP_CLASS_NAMES[spec['tone']])
            hrefs.append(None)
            items.append({
                'text': spec['label'],
                'font': CHIP_FONT,
                'break': 'never',
                'extraWidth': CHIP_PADDING_X * 2,
            })
        elif kind == 'emoji':
            name = spec['name']
            class_names.append(EMOJI_CLASS_NAMES[name])
            hrefs.append(None)
            items.append({
                'width': EMOJI_BOX_WIDTH,
                'height': LINE_HEIGHT,
                'label': ':%s:' % name,
            })
        elif kind == 'image':
            class_names.append(IMAGE_CLASS_NAME)
            hrefs.append(None)
            items.append({
                'width': spec['width'],
                'height': spec['height'],
                'label': spec['label'],
            })
        else:
            raise ValueError('unknown rich-note spec kind: %r' % (kind,))

    return {
        'class_names': class_names,
        'direction': resolve_direction(items),
        'flow': prepareRichInline(items),
        'hrefs': hrefs,
        'items': items,
    }


def layout_rich_inline_items(prepared, max_width):
    """Materialize the note's line ranges with heights and line tops."""
    lines = []
    top = 0

    def on_line(range_line):
        nonlocal top
        line = materializeRichInlineLineRange(prepared['flow'], range_line)
        fragments = []
        height = LINE_HEIGHT

        for fragment in line['fragments']:
            item_index = fragment['itemIndex']
            item = prepared['items'][item_index]
            class_name = prepared['class_names'][item_index]
            is_box = item.get('text') is None

            if is_box:
                item_height = item.get('height', LINE_HEIGHT)
                if item_height > height:
                    height = item_height
                fragments.append({
                    'kind': 'box',
                    'class_name': class_name,
                    'gap_item_index': fragment['gapItemIndex'],
                    'gap_before': fragment['gapBefore'],
                    'item_index': item_index,
                    'occupied_width': fragment['occupiedWidth'],
                    'width': item.get('width', 0),
                    'height': item_height,
                    'label': item.get('label', ''),
                })
            else:
                fragments.append({
                    'kind': 'text',
                    'class_name': class_name,
                    'gap_item_index': fragment['gapItemIndex'],
                    'gap_before': fragment['gapBefore'],
                    'item_index': item_index,
                    'occupied_width': fragment['occupiedWidth'],
                    'text': str(fragment['text']),
                    'font': item['font'],
                    'href': prepared['hrefs'][item_index],
                })

        lines.append({
            'fragments': fragments,
            'height': height,
            'top': top,
            'width': line['width'],
        })
        top += height

    walkRichInlineLineRanges(prepared['flow'], max_width, on_line)
    return lines


def resolve_rich_note_body_width(viewport_width, narrow_viewport, requested_width):
    note_padding_x = NARROW_NOTE_PADDING_X if narrow_viewport else NOTE_PADDING_X
    max_body_width = max(
        BODY_MIN_WIDTH,
        min(
            BODY_MAX_WIDTH,
            viewport_width - PAGE_MARGIN * 2 - note_padding_x * 2,
        ),
    )
    return {
        'body_width': max(BODY_MIN_WIDTH, min(max_body_width, requested_width)),
        'max_body_width': max_body_width,
        'note_padding_x': note_padding_x,
    }


def layout_rich_note(prepared, body_width, note_padding_x):
    lines = layout_rich_inline_items(prepared, body_width)
    last = lines[-1] if lines else None
    return {
        'body_width': body_width,
        'direction': prepared['direction'],
        'line_count': len(lines),
        'lines': lines,
        'note_body_height': (
            last['top'] + last['height'] if last is not None else LINE_HEIGHT
        ),
        'note_width': body_width + note_padding_x * 2,
        'note_padding_x': note_padding_x,
    }
