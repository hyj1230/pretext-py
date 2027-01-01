"""Pygame port of upstream pages/demos/rich-note.html.

The browser paints one inline formatting context of text runs, links, code
spans, atomic chips and boxes.  This port keeps the same rich-inline model and
paint order: rows are positioned from Pretext's line ranges, the tallest box
sets a line's height, and the width slider changes both the body width and the
responsive note padding.  Font choices are local substitutes, so glyph shapes
are not expected to match the browser.
"""

import math
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
_EXAMPLES_DIR = os.path.dirname(os.path.abspath(__file__))
if _EXAMPLES_DIR not in sys.path:
    sys.path.insert(0, _EXAMPLES_DIR)

import pygame

from pretext_py import setLocale, set_custom_canvas
from pretext_py.measurement import getMeasureContext
from custom_canvas_pg_font import Context as PgFontContext

from rich_note_model import (
    BODY_DEFAULT_WIDTH,
    BODY_MIN_WIDTH,
    CHIP_CLASS_NAMES,
    CODE_PADDING_X,
    EMOJI_CLASS_NAMES,
    EMOJI_SIZE,
    IMAGE_CLASS_NAME,
    LINE_HEIGHT,
    NARROW_VIEWPORT_WIDTH,
    TEXT_STYLES,
    prepare_rich_inline_note,
    layout_rich_note,
    resolve_rich_note_body_width,
)


INTER_PATH = os.path.join(_REPO_ROOT, 'Inter.ttf')
HEADING_PATH = os.path.join(_REPO_ROOT, 'Domitian-Bold.otf')
NOTE_SANS_PATH = os.path.join(_REPO_ROOT, 'CHSansSC.ttf')
MONO_PATH = os.path.join(_REPO_ROOT, 'DejaVuSansMono.ttf')

WHITE = (255, 255, 255)
PAGE_TOP = (0xfb, 0xf7, 0xf0)
PAGE_BOTTOM = (0xf5, 0xf1, 0xea)
PANEL = (0xff, 0xfd, 0xf8)
INK = (0x20, 0x1b, 0x18)
MUTED = (0x6d, 0x64, 0x5d)
RULE = (0xd8, 0xce, 0xc3)
ACCENT = (0x95, 0x5f, 0x3b)
SHADOW_COLOR = (54, 40, 23)

EYEBROW_TEXT = 'DEMO'
HEADING_TEXT = 'Rich Text'
LEDE_TEXT = (
    'Rich text rendered as text runs, links, code spans, atomic chips, and '
    'boxes for a custom emoji or an image. Adjust the text width to watch the '
    'chips stay whole while the surrounding text and code keep wrapping '
    'naturally when space gets tight.'
)
TOOLBAR_LABEL = 'TEXT WIDTH'


def _blend(color, opacity, base):
    return tuple(
        int(round(color[i] * opacity + base[i] * (1.0 - opacity)))
        for i in range(3)
    )


CARD_BG = _blend(WHITE, 0.06, PANEL)
TOOLBAR_BG = _blend(WHITE, 0.08, PANEL)
CODE_BG = _blend((17, 31, 43), 0.08, CARD_BG)

# CSS colours from the upstream page, flattened over the card background.
CHIP_VISUALS = {}
_CHIP_COLORS = {
    'mention': ((21, 90, 136), 0.12, 0.12, (0x15, 0x5a, 0x88)),
    'status': ((196, 129, 20), 0.12, 0.14, (0x91, 0x62, 0x07)),
    'priority': ((176, 44, 44), 0.10, 0.14, (0x8e, 0x23, 0x23)),
    'time': ((70, 118, 77), 0.11, 0.14, (0x35, 0x5f, 0x38)),
    'count': ((67, 57, 122), 0.10, 0.13, (0x48, 0x3e, 0x83)),
}
for _tone, (_rgb, _alpha, _ring_alpha, _fg) in _CHIP_COLORS.items():
    _chip_bg = _blend(_rgb, _alpha, CARD_BG)
    CHIP_VISUALS[_tone] = {
        'background': _chip_bg,
        'ring': _blend(_rgb, _ring_alpha, _chip_bg),
        'color': _fg,
    }

TEXT_VISUALS = {
    'body': {'color': INK, 'background': None, 'font_size': 17, 'underline': False},
    'link': {'color': ACCENT, 'background': None, 'font_size': 17, 'underline': True},
    'code': {
        'color': INK,
        'background': CODE_BG,
        'font_size': 14,
        'underline': False,
        'padding_x': CODE_PADDING_X,
    },
}

NOTE_STYLES = {}
for _name, _style in TEXT_STYLES.items():
    NOTE_STYLES[_style['class_name']] = dict(TEXT_VISUALS[_name], kind='text')
for _tone, _class_name in CHIP_CLASS_NAMES.items():
    NOTE_STYLES[_class_name] = dict(CHIP_VISUALS[_tone], kind='chip', font_size=12)
for _name, _class_name in EMOJI_CLASS_NAMES.items():
    NOTE_STYLES[_class_name] = {'kind': 'emoji', 'name': _name}
NOTE_STYLES[IMAGE_CLASS_NAME] = {'kind': 'image'}


class PageFonts:
    def __init__(self):
        pygame.font.init()
        self._cache = {}

    def sans(self, size, bold=False):
        key = ('sans', size, bold)
        font = self._cache.get(key)
        if font is None:
            font = pygame.font.Font(INTER_PATH, size)
            if bold:
                font.set_bold(True)
            self._cache[key] = font
        return font

    def heading(self, size):
        key = ('heading', size)
        font = self._cache.get(key)
        if font is None:
            font = pygame.font.Font(HEADING_PATH, size)
            self._cache[key] = font
        return font


def _wrap_text(text, font, max_width):
    words = text.split()
    lines = []
    current = ''
    for word in words:
        trial = word if not current else current + ' ' + word
        if not current or font.size(trial)[0] <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _blit_line(surface, text, font, color, x, y, line_height):
    image = font.render(text, True, color)
    surface.blit(
        image,
        (
            int(round(x)),
            int(round(y + (line_height - image.get_height()) / 2.0)),
        ),
    )


class RichNoteView:
    def __init__(self):
        pygame.font.init()
        set_custom_canvas(PgFontContext)
        self.context = getMeasureContext()
        self.context.registry.register('NoteSans', NOTE_SANS_PATH)
        self.context.registry.register('Mono', MONO_PATH)
        setLocale('en')
        self.prepared = prepare_rich_inline_note()
        self.fonts = PageFonts()
        self._note_fonts = {}
        self._backgrounds = {}
        self._emoji_icons = {}
        self._image_surfaces = {}

    def note_font(self, font_string):
        font = self._note_fonts.get(font_string)
        if font is None:
            self.context.font = font_string
            font = self.context.get_font()
            self._note_fonts[font_string] = font
        return font

    def build_layout(self, viewport_width, viewport_height, requested_width):
        narrow = viewport_width <= NARROW_VIEWPORT_WIDTH
        page_pad_top = 22 if narrow else 32
        page_w = max(1.0, min(940.0, viewport_width - (20.0 if narrow else 32.0)))
        page_x = (viewport_width - page_w) / 2.0

        size = resolve_rich_note_body_width(
            viewport_width, narrow, requested_width
        )
        body_width = size['body_width']
        max_body_width = size['max_body_width']
        note_padding_x = size['note_padding_x']
        note = layout_rich_note(self.prepared, body_width, note_padding_x)

        intro_w = min(720.0, page_w)
        intro_x = page_x + (page_w - intro_w) / 2.0
        heading_size = 30 if narrow else 34
        heading_font = self.fonts.heading(heading_size)
        eyebrow_font = self.fonts.sans(12)
        lede_font = self.fonts.sans(15)
        eyebrow_lh = int(round(12 * 1.2))
        heading_lh = int(round(heading_size * 1.08))
        lede_lh = int(round(15 * 1.52))

        ch_width = lede_font.size('0')[0] or 8
        lede_max_width = min(intro_w, 63.0 * ch_width)
        lede_lines = _wrap_text(LEDE_TEXT, lede_font, max(1.0, lede_max_width))
        intro_h = (
            eyebrow_lh + 8 + heading_lh + 10 + len(lede_lines) * lede_lh
        )

        toolbar_w = min(720.0, page_w)
        toolbar_x = page_x + (page_w - toolbar_w) / 2.0
        toolbar_y = page_pad_top + intro_h + 20
        label_font = self.fonts.sans(11, True)
        value_font = self.fonts.sans(13, True)
        label_h = label_font.get_height()
        value_h = value_font.get_height()
        label_text = TOOLBAR_LABEL
        value_text = '%dpx' % round(body_width)
        label_w = label_font.size(label_text)[0]
        value_w = value_font.size(value_text)[0]
        toolbar_pad_x = 18
        toolbar_pad_y = 16
        border = 1
        gap = 14
        slider_row_h = 20
        inner_x = toolbar_x + border + toolbar_pad_x
        inner_w = toolbar_w - 2 * (border + toolbar_pad_x)
        inner_y = toolbar_y + border + toolbar_pad_y

        if narrow:
            toolbar_h = (
                2 * (border + toolbar_pad_y)
                + label_h + gap + slider_row_h + gap + value_h
            )
            label_y = inner_y
            slider_row_y = label_y + label_h + gap
            value_y = slider_row_y + slider_row_h + gap
            label_x = inner_x
            value_x = inner_x
            slider_x = inner_x
            slider_w = inner_w
        else:
            row_h = max(slider_row_h, label_h, value_h)
            toolbar_h = 2 * (border + toolbar_pad_y) + row_h
            label_y = inner_y + (row_h - label_h) / 2.0
            value_y = inner_y + (row_h - value_h) / 2.0
            slider_row_y = inner_y + (row_h - slider_row_h) / 2.0
            label_x = inner_x
            value_x = inner_x + inner_w - value_w
            slider_x = label_x + label_w + gap
            slider_w = max(0.0, inner_w - label_w - gap - value_w - gap)

        track_h = 4.0
        track_y = slider_row_y + (slider_row_h - track_h) / 2.0
        slider_track = {
            'x': slider_x,
            'y': track_y,
            'w': slider_w,
            'h': track_h,
        }
        slider_hit = pygame.Rect(
            int(round(slider_x)),
            int(round(track_y - 12)),
            max(1, int(round(slider_w))),
            28,
        )

        card_y = toolbar_y + toolbar_h + 24
        card_w = note['note_width']
        card_h = note['note_body_height'] + 28
        card_x = page_x + (page_w - card_w) / 2.0
        card = pygame.Rect(
            int(round(card_x)),
            int(round(card_y)),
            max(1, int(round(card_w))),
            max(1, int(round(card_h))),
        )
        content_bottom = card_y + card_h + 48
        max_scroll = max(0.0, content_bottom - viewport_height)

        return {
            'viewport_width': viewport_width,
            'viewport_height': viewport_height,
            'requested_width': requested_width,
            'narrow': narrow,
            'page_x': page_x,
            'page_w': page_w,
            'page_top': page_pad_top,
            'intro_x': intro_x,
            'intro_w': intro_w,
            'eyebrow_font': eyebrow_font,
            'heading_font': heading_font,
            'lede_font': lede_font,
            'eyebrow_lh': eyebrow_lh,
            'heading_lh': heading_lh,
            'lede_lh': lede_lh,
            'lede_lines': lede_lines,
            'toolbar': pygame.Rect(
                int(round(toolbar_x)),
                int(round(toolbar_y)),
                max(1, int(round(toolbar_w))),
                max(1, int(round(toolbar_h))),
            ),
            'toolbar_radius': 22 if narrow else 18,
            'label_font': label_font,
            'value_font': value_font,
            'label_text': label_text,
            'value_text': value_text,
            'label_x': label_x,
            'label_y': label_y,
            'label_h': label_h,
            'value_x': value_x,
            'value_y': value_y,
            'value_h': value_h,
            'slider_track': slider_track,
            'slider_hit': slider_hit,
            'slider_min': float(BODY_MIN_WIDTH),
            'slider_max': max_body_width,
            'body_width': body_width,
            'max_body_width': max_body_width,
            'note_padding_x': note_padding_x,
            'note': note,
            'card': card,
            'content_bottom': content_bottom,
            'max_scroll': max_scroll,
        }

    def set_slider_from_x(self, layout, x, state):
        track = layout['slider_track']
        if track['w'] <= 0:
            return False
        fraction = (x - track['x']) / track['w']
        fraction = max(0.0, min(1.0, fraction))
        value = int(round(
            layout['slider_min'] +
            fraction * (layout['slider_max'] - layout['slider_min'])
        ))
        if value != state['requested_width']:
            state['requested_width'] = value
            return True
        return False

    def render(self, surface, state):
        width, height = surface.get_size()
        layout = self.build_layout(width, height, state['requested_width'])
        max_scroll = layout['max_scroll']
        scroll_y = max(0.0, min(max_scroll, state.get('scroll_y', 0.0)))
        state['scroll_y'] = scroll_y
        self.draw(surface, layout, scroll_y)
        state['layout'] = layout
        return layout

    def draw(self, surface, layout, scroll_y):
        dy = -scroll_y
        self._draw_background(surface)

        # Intro
        x = layout['intro_x']
        y = layout['page_top'] + dy
        _blit_line(
            surface, EYEBROW_TEXT, layout['eyebrow_font'], ACCENT,
            x, y, layout['eyebrow_lh'],
        )
        y += layout['eyebrow_lh'] + 8
        _blit_line(
            surface, HEADING_TEXT, layout['heading_font'], INK,
            x, y, layout['heading_lh'],
        )
        y += layout['heading_lh'] + 10
        for line in layout['lede_lines']:
            _blit_line(
                surface, line, layout['lede_font'], MUTED,
                x, y, layout['lede_lh'],
            )
            y += layout['lede_lh']

        self._draw_toolbar(surface, layout, dy)
        self._draw_note_card(surface, layout, dy)

    def _draw_background(self, surface):
        size = surface.get_size()
        background = self._backgrounds.get(size)
        if background is None:
            background = pygame.Surface(size)
            width, height = size
            for y in range(height):
                t = y / float(height - 1) if height > 1 else 0.0
                background.fill(
                    (
                        int(round(PAGE_TOP[0] * (1 - t) + PAGE_BOTTOM[0] * t)),
                        int(round(PAGE_TOP[1] * (1 - t) + PAGE_BOTTOM[1] * t)),
                        int(round(PAGE_TOP[2] * (1 - t) + PAGE_BOTTOM[2] * t)),
                    ),
                    (0, y, width, 1),
                )
            self._backgrounds[size] = background
        surface.blit(background, (0, 0))

    def _draw_soft_shadow(self, surface, rect, radius, spread, offset_y, alpha):
        pad = int(spread)
        shadow = pygame.Surface(
            (
                rect.width + 2 * pad,
                rect.height + 2 * pad + max(0, int(offset_y)),
            ),
            pygame.SRCALPHA,
        )
        pygame.draw.rect(
            shadow,
            SHADOW_COLOR + (alpha,),
            (
                pad,
                pad + max(0, int(offset_y)),
                rect.width,
                rect.height,
            ),
            border_radius=radius,
        )
        small = pygame.transform.smoothscale(
            shadow,
            (
                max(1, shadow.get_width() // 6),
                max(1, shadow.get_height() // 6),
            ),
        )
        shadow = pygame.transform.smoothscale(small, shadow.get_size())
        surface.blit(shadow, (rect.x - pad, rect.y - pad))

    def _draw_toolbar(self, surface, layout, dy):
        toolbar = layout['toolbar'].move(0, dy)
        self._draw_soft_shadow(surface, toolbar, layout['toolbar_radius'], 14, 10, 18)
        pygame.draw.rect(
            surface, TOOLBAR_BG, toolbar,
            border_radius=layout['toolbar_radius'],
        )
        pygame.draw.rect(
            surface, RULE, toolbar, width=1,
            border_radius=layout['toolbar_radius'],
        )

        _blit_line(
            surface, layout['label_text'], layout['label_font'], MUTED,
            layout['label_x'], layout['label_y'] + dy, layout['label_h'],
        )
        _blit_line(
            surface, layout['value_text'], layout['value_font'], MUTED,
            layout['value_x'], layout['value_y'] + dy, layout['value_h'],
        )

        track = layout['slider_track']
        track_x = track['x']
        track_y = track['y'] + dy
        track_w = track['w']
        track_h = track['h']
        if track_w <= 0:
            return
        pygame.draw.rect(
            surface, RULE,
            (int(round(track_x)), int(round(track_y)),
             max(1, int(round(track_w))), max(1, int(round(track_h)))),
            border_radius=2,
        )
        slider_max = layout['slider_max']
        slider_min = layout['slider_min']
        if slider_max > slider_min:
            fraction = max(0.0, min(
                1.0,
                (layout['body_width'] - slider_min) / (slider_max - slider_min),
            ))
        else:
            fraction = 0.0
        fill_w = max(0.0, track_w * fraction)
        if fill_w > 0:
            pygame.draw.rect(
                surface, ACCENT,
                (int(round(track_x)), int(round(track_y)),
                 max(1, int(round(fill_w))), max(1, int(round(track_h)))),
                border_radius=2,
            )
        knob_x = track_x + fill_w
        knob_y = track_y + track_h / 2.0
        pygame.draw.circle(
            surface, ACCENT,
            (int(round(knob_x)), int(round(knob_y))), 7,
        )
        pygame.draw.circle(
            surface, TOOLBAR_BG,
            (int(round(knob_x)), int(round(knob_y))), 3,
        )

    def _draw_note_card(self, surface, layout, dy):
        card = layout['card'].move(0, dy)
        note = layout['note']
        radius = 24 if layout['narrow'] else 20
        self._draw_soft_shadow(surface, card, radius, 24, 18, 20)
        pygame.draw.rect(surface, CARD_BG, card, border_radius=radius)
        pygame.draw.rect(
            surface, RULE, card, width=1, border_radius=radius
        )

        x0 = card.x + note['note_padding_x']
        y0 = card.y + 14
        # Upstream sets the row's dir from the prepared note.  Pygame has no
        # bidi reordering, so this port paints the fragments in logical order.
        for line in note['lines']:
            x = x0
            line_y = y0 + line['top']
            for fragment in line['fragments']:
                x += fragment['gap_before']
                style = NOTE_STYLES[fragment['class_name']]
                if fragment['kind'] == 'box':
                    self._draw_note_box(
                        surface, fragment, style, x, line_y
                    )
                else:
                    self._draw_note_text(
                        surface, fragment, style, x, line_y
                    )
                x += fragment['occupied_width']

    def _draw_note_text(self, surface, fragment, style, x, line_y):
        text = fragment['text']
        if not text:
            return
        font = self.note_font(fragment['font'])
        color = style['color']
        image = font.render(text, True, color)
        width = fragment['occupied_width']
        text_w = image.get_width()

        if style.get('background') is not None:
            if style['kind'] == 'chip':
                bg_h = 24
                bg_y = line_y + (LINE_HEIGHT - bg_h) / 2.0 - 1
                radius = bg_h // 2
            else:
                bg_h = float(style.get('font_size', 14) + 5)
                bg_y = line_y + (LINE_HEIGHT - bg_h) / 2.0
                radius = 3
            bg_rect = pygame.Rect(
                int(round(x)), int(round(bg_y)),
                max(1, int(round(width))), max(1, int(round(bg_h))),
            )
            pygame.draw.rect(
                surface, style['background'], bg_rect, border_radius=radius
            )
            if style.get('ring') is not None:
                pygame.draw.rect(
                    surface, style['ring'], bg_rect, width=1,
                    border_radius=radius,
                )
            text_x = x + (width - text_w) / 2.0
            text_y = bg_y + (bg_h - image.get_height()) / 2.0
        else:
            text_x = x
            text_y = line_y + (LINE_HEIGHT - image.get_height()) / 2.0

        surface.blit(
            image, (int(round(text_x)), int(round(text_y)))
        )
        if style.get('underline'):
            underline_y = text_y + image.get_height() - 2
            pygame.draw.line(
                surface, ACCENT,
                (int(round(x)), int(round(underline_y))),
                (int(round(x + image.get_width())),
                 int(round(underline_y))),
                1,
            )

    def _draw_note_box(self, surface, fragment, style, x, line_y):
        width = fragment['width']
        height = fragment['height']
        if style['kind'] == 'emoji':
            icon = self._emoji_icon(style['name'])
            surface.blit(
                icon,
                (
                    int(round(x + (width - icon.get_width()) / 2.0)),
                    int(round(line_y + (height - icon.get_height()) / 2.0)),
                ),
            )
            return

        image = self._image_surface(width, height)
        surface.blit(image, (int(round(x)), int(round(line_y))))

    def _emoji_icon(self, name):
        icon = self._emoji_icons.get(name)
        if icon is not None:
            return icon
        icon = pygame.Surface((EMOJI_SIZE, EMOJI_SIZE), pygame.SRCALPHA)
        if name == 'party':
            gold = (232, 163, 61)
            red = (184, 50, 42)
            blue = (21, 90, 136)
            green = (70, 118, 77)
            pygame.draw.polygon(icon, gold, [(3, 21), (8, 6), (18, 16)])
            pygame.draw.line(icon, red, (5, 16), (10, 11), 2)
            pygame.draw.line(icon, red, (8, 19), (14, 14), 2)
            pygame.draw.circle(icon, blue, (17, 5), 2)
            pygame.draw.circle(icon, red, (21, 10), 2)
            pygame.draw.arc(icon, green, (10, 1, 8, 8),
                            -0.2, 1.7, 2)
            pygame.draw.arc(icon, green, (16, 10, 8, 8),
                            -0.2, 1.7, 2)
        else:
            gold = (232, 163, 61)
            self._star(icon, gold, 9, 10, 7, 2.4)
            self._star(icon, gold, 18, 16, 4, 1.8)
        self._emoji_icons[name] = icon
        return icon

    @staticmethod
    def _star(surface, color, cx, cy, outer, inner):
        points = []
        for i in range(8):
            angle = -1.5707963267948966 + i * 0.7853981633974483
            radius = outer if i % 2 == 0 else inner
            points.append((
                cx + radius * math.cos(angle),
                cy + radius * math.sin(angle),
            ))
        pygame.draw.polygon(surface, color, points)

    def _image_surface(self, width, height):
        key = (width, height)
        image = self._image_surfaces.get(key)
        if image is not None:
            return image
        image = pygame.Surface((width, height), pygame.SRCALPHA)
        top = (0xcf, 0xe0, 0xea)
        bottom = (0xf1, 0xe6, 0xd8)
        for y in range(height):
            t = y / float(max(1, height - 1))
            color = tuple(
                int(round(top[i] * (1 - t) + bottom[i] * t))
                for i in range(3)
            )
            pygame.draw.line(image, color, (0, y), (width, y))
        sun_x = int(width * 0.70)
        sun_y = int(height * 0.32)
        sun_r = max(3, int(width * 0.09))
        pygame.draw.circle(image, (243, 197, 103), (sun_x, sun_y), sun_r)
        pygame.draw.polygon(
            image, (0x7f, 0x9a, 0x73),
            [(0, height), (int(width * 0.32), int(height * 0.58)),
             (int(width * 0.62), height)],
        )
        pygame.draw.polygon(
            image, (0x5f, 0x7d, 0x5a),
            [(int(width * 0.32), height),
             (int(width * 0.72), int(height * 0.66)),
             (width, height)],
        )
        mask = pygame.Surface((width, height), pygame.SRCALPHA)
        pygame.draw.rect(
            mask, (255, 255, 255, 255), (0, 0, width, height),
            border_radius=6,
        )
        image.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        self._image_surfaces[key] = image
        return image


def main():
    pygame.init()
    pygame.display.set_caption('Rich Text · Pretext demo')
    info = pygame.display.Info()
    screen_w = info.current_w or 1024
    screen_h = info.current_h or 768
    width = min(1000, max(360, screen_w - 80))
    height = min(900, max(480, screen_h - 80))
    screen = pygame.display.set_mode((width, height), pygame.RESIZABLE)
    clock = pygame.time.Clock()

    view = RichNoteView()
    state = {
        'requested_width': BODY_DEFAULT_WIDTH,
        'scroll_y': 0.0,
        'slider_dragging': False,
        'layout': None,
    }
    view.render(screen, state)
    pygame.display.flip()

    running = True
    while running:
        dirty = False
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                running = False
            elif event.type == pygame.VIDEORESIZE:
                width, height = event.w, event.h
                screen = pygame.display.set_mode(
                    (width, height), pygame.RESIZABLE
                )
                dirty = True
            elif event.type == pygame.MOUSEWHEEL:
                layout = state.get('layout')
                if layout is not None:
                    new_scroll = max(
                        0.0,
                        min(
                            layout['max_scroll'],
                            state['scroll_y'] - event.y * 40.0,
                        ),
                    )
                    if new_scroll != state['scroll_y']:
                        state['scroll_y'] = new_scroll
                        dirty = True
            elif event.type == pygame.MOUSEBUTTONDOWN:
                if event.button == 1 and state.get('layout') is not None:
                    layout = state['layout']
                    content_y = event.pos[1] + state['scroll_y']
                    if layout['slider_hit'].collidepoint(
                        event.pos[0], content_y
                    ):
                        state['slider_dragging'] = True
                        if view.set_slider_from_x(
                            layout, event.pos[0], state
                        ):
                            dirty = True
            elif event.type == pygame.MOUSEMOTION:
                if state['slider_dragging'] and state.get('layout') is not None:
                    if view.set_slider_from_x(
                        state['layout'], event.pos[0], state
                    ):
                        dirty = True
            elif event.type == pygame.MOUSEBUTTONUP:
                if event.button == 1:
                    state['slider_dragging'] = False
        if dirty:
            view.render(screen, state)
            pygame.display.flip()
        clock.tick(60)

    pygame.quit()


if __name__ == '__main__':
    main()
