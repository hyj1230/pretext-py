import math

from .analysis import (
    alignToSource,
    analyzeText,
    isCollapsibleSpaceCode,
    DROPPED,
    HARD_BREAK,
    KIND_BITS,
    OBJECT,
    PRESERVED_SPACE,
    RETURNABLE,
    SOFT_HYPHEN,
    SPACE,
    SPACED,
    TAB,
    TEXT,
    UNBROKEN,
    ZERO_WIDTH_BREAK,
    ZERO_WIDTH_GLUE,
)
from .line_text import buildLineTextFromRange, buildRangeText, getGraphemeEnds
from .line_break import (
    getItemTabAdvance,
    normalizeMaxWidth,
    normalizePreparedLineStart,
    stepPreparedLineGeometryFromStart,
    walkPreparedLinesRaw,
)
from .measurement import (
    getEngineProfile,
    getFontMeasurement,
    getPreparationLanguage,
    getSpaceWidth,
    readLetterSpacing,
    zeros,
)
from .prepare import measureAnalysis
from .prepared import PreparedText
from .intl_segmenter_py import String

# Helper for rich-text inline flow under `white-space: normal` or `pre-wrap`: one paragraph's
# text broken across its items, as a browser lays out the text of an inline formatting context
# across its spans. The items' texts join into the paragraph's text, an atomic item or a box as
# one U+FFFC, which is analyzed once, as prepare() analyzes a text, with a segment starting
# wherever an item does. Each item's segments are measured in its font, and the text walkers lay
# the paragraph out.
#
# A line's fragments are its segments cut where the item changes.

PRESERVED_WHITE_SPACE = (1 << PRESERVED_SPACE) | (1 << TAB)

RICH_INLINE_START_CURSOR = {
    'itemIndex': 0,
    'segmentIndex': 0,
    'graphemeIndex': 0,
}


def _join_strings(chunks):
    data = b''.join(
        chunk.data if isinstance(chunk, String) else String(chunk).data
        for chunk in chunks
    )
    return String(data)


def _to_string(text):
    if isinstance(text, String):
        return text
    return String(text)


def _get_item_text(item):
    if 'text' not in item or item['text'] is None:
        return None
    return _to_string(item['text'])


def _extra_width(item):
    value = item.get('extraWidth')
    return 0 if value is None else value


def _item_is_atomic(item, text):
    return item.get('break') == 'never' and text is not None and text.length != 0


def _find_whole_line(flow):
    def on_line(width, start_segment_index, _start_grapheme_index, end_segment_index, _end_grapheme_index=None):
        flow['wholeWidth'] = width
        flow['wholeStart'] = start_segment_index
        flow['wholeEnd'] = end_segment_index

    line_count = walkPreparedLinesRaw(
        flow['data'], float('inf'), on_line
    )
    if line_count != 1:
        flow['wholeWidth'] = None
    return flow


def _zero_list(count):
    return zeros(count) if count > 1024 else [0] * count


def _get_hyphen_rooms(hyphen_widths, item_segments, segment_items):
    rooms = []
    for i in range(len(segment_items)):
        index = segment_items[i]
        rooms.append(0 if i == item_segments[index] else hyphen_widths[index])
    rooms.append(0)
    return rooms


def _is_soft_hyphen_segment(data, i):
    kind = data['segmentFlags'][i] & KIND_BITS
    return kind == SOFT_HYPHEN or (
        (kind == ZERO_WIDTH_BREAK or kind == ZERO_WIDTH_GLUE)
        and data['segments'][i].charCodeAt(0) == 0x00AD
    )


def _set_empty_object_facts(
    segment_data,
    data,
    items,
    item_segments,
    segment_items,
    source,
    starts,
):
    segment_flags = data['segmentFlags']
    widths = data['widths']
    letter_spacing = data['letterSpacing']
    count = len(segment_flags)
    spaces = zeros(count)
    returns = [0] * count
    # The item whose white space ends the paragraph's text after other text of its own, or -1.
    run_start = source.length
    while run_start > 0 and isCollapsibleSpaceCode(source.charCodeAt(run_start - 1)):
        run_start -= 1
    end_space_item = -1
    if run_start < source.length:
        index = len(starts) - 1
        while index > 0 and starts[index] > run_start:
            index -= 1
        if item_segments[index] < item_segments[index + 1]:
            end_space_item = index
    keeps = True
    for index in range(len(items) - 1, -1, -1):
        first = item_segments[index]
        end = item_segments[index + 1]
        if first == end:
            continue
        kind = segment_flags[first] & KIND_BITS
        item = items[index]
        if item.get('text') is None or item.get('break') == 'never':
            if widths[first] != 0:
                keeps = True
                continue
            before = first - 1
            while before >= 0 and _is_soft_hyphen_segment(data, before):
                before -= 1
            before_kind = TEXT if before < 0 else segment_flags[before] & KIND_BITS
            space = -1
            if before_kind == SPACE:
                if segment_items[before] == segment_items[first - 1]:
                    space = widths[before] + (
                        letter_spacing if (segment_flags[before] & SPACED) != 0 else 0
                    )
                else:
                    space = 0
            elif before_kind == TAB or (
                before_kind == PRESERVED_SPACE
                and segment_items[before] != segment_items[before + 1]
            ):
                space = 0
            spaces[first] = space
            last_kind = TEXT if first == 0 else segment_flags[first - 1] & KIND_BITS
            if not keeps and (
                space >= 0 or last_kind == OBJECT or last_kind == SOFT_HYPHEN
            ):
                returns[first] = 1
            continue
        if end_space_item == index:
            keeps = False
        soft_hyphens = True
        holds_space = False
        establishes_line = False
        for i in range(first, end):
            if _is_soft_hyphen_segment(data, i):
                continue
            soft_hyphens = False
            if (segment_flags[i] & KIND_BITS) == SPACE:
                holds_space = True
            else:
                establishes_line = True
        if soft_hyphens:
            continue
        if _extra_width(item) > 0 or (holds_space and not establishes_line):
            keeps = False
        elif kind == SPACE:
            keeps = True
        else:
            keeps = (
                (kind == ZERO_WIDTH_BREAK and not _is_soft_hyphen_segment(data, first))
                or kind == HARD_BREAK
                or kind == PRESERVED_SPACE
            )
    segment_data['emptyObjectSpaces'] = spaces
    segment_data['emptyObjectReturns'] = returns


def _get_opening_fit(flags, from_, to, extra_width, after_text_spaces, profile):
    fit = profile['paddedOpeningFit']
    first_kind = flags[from_] & KIND_BITS
    opens_with_white_space = first_kind == PRESERVED_SPACE or (
        first_kind == TAB and profile['hangTabs']
    )
    opens_with_break = first_kind == HARD_BREAK or first_kind == ZERO_WIDTH_BREAK
    white_space_end = from_
    while white_space_end < to and (
        (flags[white_space_end] & KIND_BITS) == PRESERVED_SPACE
        or (flags[white_space_end] & KIND_BITS) == TAB
    ):
        white_space_end += 1
    if fit == 'start' and (opens_with_white_space or opens_with_break):
        return 0 if after_text_spaces or white_space_end == to else extra_width / 2
    if fit == 'placed' and (opens_with_white_space or opens_with_break):
        only_opening = white_space_end == to or (
            white_space_end == to - 1
            and (flags[white_space_end] & KIND_BITS) == HARD_BREAK
        )
        return extra_width if only_opening else extra_width / 2
    return extra_width


def _get_part_width(data, i, from_, to, starts_line):
    breakable_fit_advances = data['breakableFitAdvances']
    breakable_line_start_extras = data['breakableLineStartExtras']
    letter_spacing = data['letterSpacing']
    items = data.get('items')
    advances = breakable_fit_advances[i]
    if to < 0:
        to = len(advances)
    w = 0
    for g in range(from_, to):
        w += advances[g] + letter_spacing
    start_extras = (
        breakable_line_start_extras[i]
        if starts_line and breakable_line_start_extras is not None
        else None
    )
    if start_extras is not None:
        w += start_extras[from_]
    if items is not None and (
        items['insideExtras'] is not None
        if from_ > 0
        else items['fillExtras'] is not None
    ):
        w += items['insideExtras'][i] if from_ > 0 else items['fillExtras'][i]
    return w


def _create_only_item_line(
    flow,
    width,
    start_segment_index,
    start_grapheme_index,
    end_segment_index,
    end_grapheme_index,
):
    only_item = flow['onlyItem']
    ended = end_segment_index >= len(flow['data']['widths'])
    return {
        'fragments': [{
            'itemIndex': only_item,
            'gapBefore': 0,
            'gapItemIndex': -1,
            'occupiedWidth': width,
            'start': {
                'segmentIndex': start_segment_index,
                'graphemeIndex': start_grapheme_index,
            },
            'end': {
                'segmentIndex': end_segment_index,
                'graphemeIndex': end_grapheme_index,
            },
        }],
        'width': max(0, width),
        'end': {
            'itemIndex': len(flow['itemSegments']) - 1 if ended else only_item,
            'segmentIndex': 0 if ended else end_segment_index,
            'graphemeIndex': end_grapheme_index,
        },
    }


def _create_line(
    flow,
    width,
    start_segment_index,
    start_grapheme_index,
    end_segment_index,
    end_grapheme_index,
):
    data = flow['data']
    item_segments = flow['itemSegments']
    widths = data['widths']
    segment_flags = data['segmentFlags']
    line_start_extras = data['lineStartExtras']
    letter_spacing = data['letterSpacing']
    items = data['items']
    segment_items = flow['segmentItems']
    gap_segments = flow['gapSegments']
    item_count = len(item_segments) - 1
    end_item_index = (
        item_count
        if end_segment_index >= len(widths)
        else segment_items[end_segment_index]
    )
    end = {
        'itemIndex': end_item_index,
        'segmentIndex': end_segment_index - item_segments[end_item_index],
        'graphemeIndex': end_grapheme_index,
    }
    tabs_in_app_units = getEngineProfile()['tabsInAppUnits']
    item_end_halts = items['itemEndHalts']
    fragments = []
    last_segment_index = (
        end_segment_index if end_grapheme_index > 0 else end_segment_index - 1
    )
    first_part_width = (
        _get_part_width(
            data,
            start_segment_index,
            start_grapheme_index,
            -1 if start_segment_index < end_segment_index else end_grapheme_index,
            True,
        )
        if start_segment_index <= last_segment_index
        and (start_grapheme_index > 0 or start_segment_index == end_segment_index)
        else 0
    )
    last_part_width = (
        _get_part_width(data, end_segment_index, 0, end_grapheme_index, False)
        if end_grapheme_index > 0 and end_segment_index > start_segment_index
        else 0
    )
    bare = (
        flow['plainWidths']
        and start_grapheme_index == 0
        and end_grapheme_index == 0
        and (line_start_extras is None or line_start_extras[start_segment_index] == 0)
    )
    line_w = 0
    gap = 0
    gap_item_index = -1
    fragment = None
    occupied_width = 0
    to = start_segment_index
    if bare:
        for i in range(start_segment_index, last_segment_index + 1):
            if i == to:
                if fragment is not None:
                    fragment['occupiedWidth'] = occupied_width
                item_index = segment_items[i]
                if gap_segments[i] != 0:
                    gap = widths[i]
                    gap_item_index = item_index
                    to = i + 1
                    continue
                first = item_segments[item_index]
                to = min(item_segments[item_index + 1], last_segment_index + 1)
                if gap_segments[to - 1] != 0:
                    to -= 1
                fragment = {
                    'itemIndex': item_index,
                    'gapBefore': gap,
                    'gapItemIndex': gap_item_index,
                    'occupiedWidth': 0,
                    'start': {
                        'segmentIndex': i - first,
                        'graphemeIndex': 0,
                    },
                    'end': {
                        'segmentIndex': to - first,
                        'graphemeIndex': 0,
                    },
                }
                fragments.append(fragment)
                line_w += gap
                gap = 0
                gap_item_index = -1
                occupied_width = 0
            occupied_width += widths[i]
            line_w += widths[i]
    else:
        for i in range(start_segment_index, last_segment_index + 1):
            if i == to:
                if fragment is not None:
                    fragment['occupiedWidth'] = occupied_width
                item_index = segment_items[i]
                if gap_segments[i] != 0:
                    gap = widths[i] + (
                        letter_spacing
                        if letter_spacing != 0 and (segment_flags[i] & SPACED) != 0
                        else 0
                    )
                    gap_item_index = item_index
                    to = i + 1
                    continue
                first = item_segments[item_index]
                to = min(item_segments[item_index + 1], last_segment_index + 1)
                if gap_segments[to - 1] != 0:
                    to -= 1
                ends_inside = to > end_segment_index
                fragment = {
                    'itemIndex': item_index,
                    'gapBefore': gap,
                    'gapItemIndex': gap_item_index,
                    'occupiedWidth': 0,
                    'start': {
                        'segmentIndex': i - first,
                        'graphemeIndex': (
                            start_grapheme_index if i == start_segment_index else 0
                        ),
                    },
                    'end': {
                        'segmentIndex': (
                            end_segment_index if ends_inside else to
                        ) - first,
                        'graphemeIndex': end_grapheme_index if ends_inside else 0,
                    },
                }
                fragments.append(fragment)
                line_w += gap
                gap = 0
                gap_item_index = -1
                occupied_width = 0
            if (i > start_segment_index or start_grapheme_index == 0) and i < end_segment_index:
                start_extra = (
                    line_start_extras[i]
                    if i == start_segment_index and line_start_extras is not None
                    else 0
                )
                if (segment_flags[i] & KIND_BITS) != TAB:
                    w = start_extra + widths[i]
                else:
                    w = start_extra + getItemTabAdvance(
                        data, items, i, line_w + start_extra, tabs_in_app_units
                    )
                if letter_spacing != 0 and (segment_flags[i] & SPACED) != 0:
                    w += letter_spacing
            else:
                w = first_part_width if i == start_segment_index else last_part_width
            if (
                item_end_halts is not None
                and item_end_halts[i] != 0
                and line_w + w - width > 1e-6
            ):
                w -= item_end_halts[i]
            occupied_width += w
            line_w += w
    if fragment is not None:
        fragment['occupiedWidth'] = occupied_width

    rest = line_w - width
    if rest < 0 and len(fragments) > 0:
        fragments[-1]['occupiedWidth'] -= rest
    opening_edges = items['openingEdges']
    for k in range(len(fragments) - 1, -1, -1):
        if rest <= 0:
            break
        last = fragments[k]
        edge = (
            0
            if opening_edges is None or last['start']['graphemeIndex'] > 0
            else opening_edges[
                item_segments[last['itemIndex']] + last['start']['segmentIndex']
            ]
        )
        if last['occupiedWidth'] > edge:
            part = min(rest, last['occupiedWidth'] - edge)
            last['occupiedWidth'] -= part
            rest -= part
        if rest > 0 and last['gapBefore'] > 0:
            part = min(rest, last['gapBefore'])
            last['gapBefore'] -= part
            rest -= part
            if last['gapBefore'] < 1e-9:
                last['gapBefore'] = 0
                last['gapItemIndex'] = -1
    return {'fragments': fragments, 'width': max(0, width), 'end': end}


def _get_segment_index(flow, cursor):
    item_segments = flow['itemSegments']
    if cursor['itemIndex'] < len(item_segments):
        return item_segments[cursor['itemIndex']] + cursor['segmentIndex']
    return len(flow['data']['widths'])


def _get_source_units(offsets, from_, to, item_start):
    if to <= from_ or offsets[to - 1] - offsets[from_] == to - 1 - from_:
        return None
    units = []
    for unit in range(from_, to):
        units.append(offsets[unit] - item_start)
    return units


def _find_segment_sources(flow):
    segments = flow['data']['segments']
    offsets = alignToSource(
        flow['text'],
        _join_strings(segments),
        getEngineProfile()['lineBreakScan'],
    )
    source_starts = []
    source_ends = []
    source_units = []
    at = 0
    for i in range(len(segments)):
        segment = segments[i]
        segment_length = segment.length
        end = offsets[at + segment_length - 1] + 1
        source_starts.append(offsets[at])
        source_ends.append(
            end + 1
            if (
                flow['text'].charCodeAt(end - 1) == 0x0D
                and flow['text'].charCodeAt(end) == 0x0A
                and segment == '\n'
            )
            else end
        )
        source_units.append(
            _get_source_units(offsets, at, at + segment_length, 0)
        )
        at += segment_length
    sources = {
        'sourceStarts': source_starts,
        'sourceEnds': source_ends,
        'sourceUnits': source_units,
    }
    flow['sourceStarts'] = source_starts
    flow['sourceEnds'] = source_ends
    flow['sourceUnits'] = source_units
    return sources


def _get_source_offset(source_starts, source_units, segment_index, unit):
    units = None if source_units is None else source_units[segment_index]
    return source_starts[segment_index] + unit if units is None else units[unit]


def prepareRichInline(items, options=None):
    white_space = 'normal'
    word_break = 'normal'
    if options is not None:
        if options.get('whiteSpace') is not None:
            white_space = options['whiteSpace']
        if options.get('wordBreak') is not None:
            word_break = options['wordBreak']
    preserve = white_space == 'pre-wrap'
    profile = getEngineProfile()
    language = getPreparationLanguage(profile)
    white_space_item_breaks = profile['lineBreakScan'] == 'webkit'

    item_texts = [_get_item_text(item) for item in items]

    only_index = -1
    for index in range(len(items)):
        text = item_texts[index]
        if text is not None and text.length == 0:
            continue
        if only_index >= 0:
            only_index = -1
            break
        only_index = index
    only = items[only_index] if only_index >= 0 else None
    if (
        only is not None
        and item_texts[only_index] is not None
        and only.get('break') != 'never'
        and _extra_width(only) == 0
    ):
        only_text = item_texts[only_index]
        analysis = analyzeText(
            only_text, profile, white_space, word_break, language
        )
        data = measureAnalysis(
            analysis,
            0,
            len(analysis['flags']),
            only['font'],
            True,
            readLetterSpacing(only.get('letterSpacing'), profile),
            profile,
            language,
            True,
            None,
        )
        item_segments = []
        for index in range(len(items) + 1):
            item_segments.append(
                0 if index <= only_index else len(data['segmentFlags'])
            )
        return _find_whole_line({
            'data': data,
            'onlyItem': only_index,
            'wholeWidth': None,
            'wholeStart': 0,
            'wholeEnd': 0,
            'itemSegments': item_segments,
            'segmentItems': None,
            'gapSegments': None,
            'plainWidths': False,
            'sourceStarts': None,
            'sourceEnds': None,
            'sourceUnits': None,
            'text': only_text,
        })

    source_chunks = []
    source_length = 0
    starts = []
    atomic = []
    padded_or_object = False
    padded = 0
    shared_spacing = None
    spacings_differ = False
    may_narrow = False
    for index in range(len(items)):
        item = items[index]
        item_text = item_texts[index]
        starts.append(source_length)
        if item_text is None:
            width_value = item.get('width')
            if (
                isinstance(width_value, bool)
                or not isinstance(width_value, (int, float))
                or not math.isfinite(width_value)
                or width_value < 0
            ):
                raise ValueError(
                    f"Item {index} has no text, so it's a box, whose width must be a "
                    f"finite number of CSS px, at least 0, not {width_value}"
                )
            atomic.append(True)
            chunk = String('\uFFFC')
            source_chunks.append(chunk)
            source_length += chunk.length
            padded_or_object = True
            continue
        is_atomic = _item_is_atomic(item, item_text)
        atomic.append(is_atomic)
        if is_atomic:
            chunk = String('\uFFFC')
        else:
            chunk = item_text
            if item_text.length != 0:
                letter_spacing = readLetterSpacing(
                    item.get('letterSpacing'), profile
                )
                if shared_spacing is not None and shared_spacing != letter_spacing:
                    spacings_differ = True
                if shared_spacing is None:
                    shared_spacing = letter_spacing
                if letter_spacing < 0:
                    may_narrow = True
        source_chunks.append(chunk)
        source_length += chunk.length
        extra_width = _extra_width(item)
        if is_atomic or extra_width != 0:
            padded_or_object = True
        if not is_atomic and extra_width != 0:
            padded += 1
        if extra_width < 0:
            may_narrow = True

    source = _join_strings(source_chunks)
    paragraph = {
        'items': items,
        'starts': starts,
        'atomic': atomic,
        'ownSegmentBreaks': not profile['transformsSegmentBreaksAcrossItems'],
        'sourceOffsets': None,
    }
    analysis = analyzeText(
        source, profile, white_space, word_break, language, paragraph
    )
    offsets = paragraph['sourceOffsets']
    count = len(analysis['flags'])

    widths = []
    flags = [0] * (count + padded)
    breakable_fit_advances = []
    lists = {
        'widths': widths,
        'segmentFlags': flags,
        'breakableFitAdvances': breakable_fit_advances,
    }
    segments = []
    source_starts = []
    source_ends = []
    source_units = None
    item_segments = []
    breakable_line_start_extras = None
    line_start_extras = None
    line_end_trims = None
    overflow_line_end_trims = None
    item_end_halts = None
    discretionary_hyphen_contexts = None
    inside_extras = None
    fill_extras = None
    opening_edges = None
    reads_item_fonts = source.includes('\u00AD') or (
        preserve and source.includes('\t')
    )
    hyphen_widths = zeros(len(items) if reads_item_fonts else 0)
    tab_stop_advances = zeros(len(items) if reads_item_fonts else 0)
    minimum_tab_advances = zeros(len(items) if reads_item_fonts else 0)
    first_text_item = -1
    fonts_differ = False
    simple = not analysis['hasUnbroken']
    marks_returnable = False
    item_start = 0
    has_empty_object = False

    from_ = 0
    while from_ < count:
        offset = offsets[analysis['starts'][from_]]
        index = 0 if len(item_segments) == 0 else len(item_segments) - 1
        while index + 1 < len(starts) and starts[index + 1] <= offset:
            index += 1
        while len(item_segments) <= index:
            item_segments.append(len(widths))
        item_end = starts[index + 1] if index + 1 < len(starts) else source.length
        to = from_ + 1
        while to < count and offsets[analysis['starts'][to]] < item_end:
            to += 1
        item = items[index]
        previous_item_start = item_start
        item_start = len(widths)

        if item_texts[index] is None or atomic[index]:
            width = 0
            text = String('')
            text_start = 0
            text_end = 0
            if item_texts[index] is None:
                width = item['width']
            else:
                item_text = item_texts[index]
                own_analysis = analyzeText(
                    item_text, profile, 'normal', word_break, language
                )
                own = measureAnalysis(
                    own_analysis,
                    0,
                    len(own_analysis['flags']),
                    item['font'],
                    False,
                    readLetterSpacing(item.get('letterSpacing'), profile),
                    profile,
                    language,
                    False,
                    None,
                )
                start = {'segmentIndex': 0, 'graphemeIndex': 0}
                if normalizePreparedLineStart(own, start):
                    width = stepPreparedLineGeometryFromStart(
                        own, start, float('inf')
                    )
                    if width is None:
                        width = 0
                width += _extra_width(item)
                for i in range(len(own_analysis['texts'])):
                    kind = own['segmentFlags'][i] & KIND_BITS
                    own_text = own_analysis['texts'][i]
                    if (
                        kind != SOFT_HYPHEN
                        and kind != HARD_BREAK
                        and not (
                            (kind == ZERO_WIDTH_GLUE or kind == ZERO_WIDTH_BREAK)
                            and own_text.charCodeAt(0) == 0x00AD
                        )
                    ):
                        text = text + own_text
                while isCollapsibleSpaceCode(item_text.charCodeAt(text_start)):
                    text_start += 1
                text_end = item_text.length
                while text_end > text_start and isCollapsibleSpaceCode(
                    item_text.charCodeAt(text_end - 1)
                ):
                    text_end -= 1
            if width == 0:
                simple = False
                has_empty_object = True
            flags[len(widths)] = OBJECT
            widths.append(width)
            segments.append(text)
            breakable_fit_advances.append(None)
            source_starts.append(text_start)
            source_ends.append(text_end)
            from_ = to
            continue

        item_text = item_texts[index]
        letter_spacing = readLetterSpacing(item.get('letterSpacing'), profile)
        if (
            to == from_ + 1
            and (analysis['flags'][from_] & KIND_BITS) == SPACE
            and analysis['texts'][from_] == ' '
        ):
            if letter_spacing != 0:
                simple = False
            flags[len(widths)] = (
                SPACE
                | (analysis['flags'][from_] & (UNBROKEN | RETURNABLE))
                | (SPACED if letter_spacing != 0 else 0)
            )
            widths.append(
                getSpaceWidth(
                    getFontMeasurement(item['font'], language, letter_spacing != 0)
                )
                + (letter_spacing if spacings_differ else 0)
            )
            segments.append(String(' '))
            breakable_fit_advances.append(None)
            source_starts.append(offset - starts[index])
            source_ends.append(offset + 1 - starts[index])
            from_ = to
            continue

        extra_width = _extra_width(item)
        first = to
        if extra_width != 0:
            first = from_
            while first < to and (
                (analysis['flags'][first] & KIND_BITS) == SOFT_HYPHEN
                or (
                    first == from_
                    and (analysis['flags'][from_] & KIND_BITS) == SPACE
                )
            ):
                first += 1
            first_kind = (
                analysis['flags'][first] & KIND_BITS if first < to else TEXT
            )
            if (
                first_kind == PRESERVED_SPACE
                or first_kind == TAB
                or first_kind == HARD_BREAK
                or (first_kind == ZERO_WIDTH_BREAK and first == from_)
            ):
                at = len(widths)
                after_object = at > 0 and (flags[at - 1] & KIND_BITS) == OBJECT
                after_text_spaces = (
                    at - 1 > previous_item_start
                    and (flags[at - 1] & KIND_BITS) == PRESERVED_SPACE
                    and (
                        (1 << (flags[at - 2] & KIND_BITS))
                        & ((1 << TAB) | (1 << HARD_BREAK))
                    )
                    == 0
                    and (opening_edges is None or opening_edges[at - 2] == 0)
                )
                fit = _get_opening_fit(
                    analysis['flags'],
                    from_,
                    to,
                    extra_width,
                    after_text_spaces,
                    profile,
                )
                if at == 0:
                    breaks_before = True
                elif first_kind == ZERO_WIDTH_BREAK:
                    breaks_before = after_object or (
                        (
                            (1 << (flags[at - 1] & KIND_BITS))
                            & ((1 << SPACE) | PRESERVED_WHITE_SPACE)
                        )
                        != 0
                    )
                elif white_space_item_breaks:
                    breaks_before = first_kind != HARD_BREAK
                else:
                    breaks_before = after_object
                flags[at] = (
                    PRESERVED_SPACE
                    if fit == 0
                    else (OBJECT if breaks_before else OBJECT | UNBROKEN)
                )
                widths.append(extra_width)
                if opening_edges is None:
                    opening_edges = _zero_list(len(flags))
                opening_edges[at] = extra_width
                if not breaks_before and not analysis['hasUnbroken']:
                    marks_returnable = True
                if (
                    first_kind == HARD_BREAK
                    and not breaks_before
                    and profile['hardBreakItemRetreat'] != 'item'
                    and (flags[at - 1] & KIND_BITS) == PRESERVED_SPACE
                    and segments[at - 1].length != 0
                ):
                    spaces = segments[at - 1].length
                    advances = []
                    for _ in range(spaces):
                        advances.append(widths[at - 1] / spaces)
                    breakable_fit_advances[at - 1] = advances
                simple = False
                segments.append(String(''))
                breakable_fit_advances.append(None)
                source_starts.append(offset - starts[index])
                source_ends.append(offset - starts[index])
                if fit != 0 and fit != extra_width:
                    if line_end_trims is None:
                        line_end_trims = _zero_list(len(flags))
                    line_end_trims[at] = extra_width - fit
                first = from_ - 1

        if (
            to == from_ + 1
            and analysis['texts'][from_] == item_text
        ):
            analysis['texts'][from_] = item_text
        item_at = len(widths)
        sub = measureAnalysis(
            analysis,
            from_,
            to,
            item['font'],
            False,
            letter_spacing,
            profile,
            language,
            True,
            lists,
        )
        if not sub['simpleLineCountFastPath']:
            simple = False
        if reads_item_fonts:
            hyphen_widths[index] = (
                sub['discretionaryHyphenWidth'] - letter_spacing
                if spacings_differ
                else sub['discretionaryHyphenWidth']
            )
            tab_stop_advances[index] = sub['tabStopAdvance']
            minimum_tab_advances[index] = sub['minimumTabAdvance']
            if first_text_item < 0:
                first_text_item = index
            elif (
                hyphen_widths[index] != hyphen_widths[first_text_item]
                or tab_stop_advances[index] != tab_stop_advances[first_text_item]
                or minimum_tab_advances[index] != minimum_tab_advances[first_text_item]
            ):
                fonts_differ = True
        for i in range(from_, to):
            s = i - from_
            at = item_at + s
            spaced = spacings_differ and (flags[at] & SPACED) != 0
            holds_extra = i == first
            if spaced or holds_extra:
                advances = breakable_fit_advances[at]
                if advances is not None:
                    advances = advances[:]
                    breakable_fit_advances[at] = advances
                    if spaced:
                        for g in range(len(advances)):
                            advances[g] = advances[g] + letter_spacing
                    if holds_extra:
                        advances[0] = advances[0] + extra_width
                if spaced:
                    widths[at] = widths[at] + letter_spacing
                if holds_extra:
                    widths[at] = widths[at] + extra_width
            if (
                s == 0
                and at > 0
                and not white_space_item_breaks
                and (
                    (1 << (flags[at] & KIND_BITS)) & PRESERVED_WHITE_SPACE
                )
                != 0
                and (
                    (1 << (flags[at - 1] & KIND_BITS)) & PRESERVED_WHITE_SPACE
                )
                != 0
            ):
                flags[at] = flags[at] | UNBROKEN
                if not analysis['hasUnbroken']:
                    marks_returnable = True
            normalized_start = analysis['starts'][i]
            normalized_end = (
                analysis['starts'][i + 1]
                if i + 1 < count
                else analysis['normalized'].length
            )
            source_end = offsets[normalized_end - 1] + 1
            text_end = normalized_end
            source_starts.append(offsets[normalized_start] - starts[index])
            if source_end > item_end:
                while offsets[text_end - 1] >= item_end:
                    text_end -= 1
                segments.append(
                    analysis['normalized'].slice(normalized_start, text_end)
                )
                source_ends.append(item_end - starts[index])
            else:
                segments.append(analysis['texts'][i])
                source_ends.append(
                    (
                        source_end + 1
                        if (
                            preserve
                            and source_end < item_end
                            and source.charCodeAt(source_end - 1) == 0x0D
                            and source.charCodeAt(source_end) == 0x0A
                        )
                        else source_end
                    )
                    - starts[index]
                )
            units = _get_source_units(
                offsets, normalized_start, text_end, starts[index]
            )
            if units is not None:
                if source_units is None:
                    source_units = [None] * len(flags)
                source_units[at] = units
            if (
                sub['breakableLineStartExtras'] is not None
                and sub['breakableLineStartExtras'][s] is not None
            ):
                if breakable_line_start_extras is None:
                    breakable_line_start_extras = [None] * len(flags)
                breakable_line_start_extras[at] = sub[
                    'breakableLineStartExtras'
                ][s]
            start_extra = (
                0
                if sub['lineStartExtras'] is None
                else sub['lineStartExtras'][s]
            ) + (extra_width if i > first else 0)
            if start_extra != 0:
                if line_start_extras is None:
                    line_start_extras = _zero_list(len(flags))
                line_start_extras[at] = start_extra
            if sub['lineEndTrims'] is not None:
                end_trim = sub['lineEndTrims'][s]
                if end_trim != 0:
                    if line_end_trims is None:
                        line_end_trims = _zero_list(len(flags))
                    line_end_trims[at] = end_trim
                if (
                    end_trim != 0
                    and i == to - 1
                    and to < count
                    and extra_width == 0
                    and not analysis['texts'][i].endsWith('\u3000')
                ):
                    if item_end_halts is None:
                        item_end_halts = _zero_list(len(flags))
                    item_end_halts[at] = end_trim
                    simple = False
            if sub['overflowLineEndTrims'] is not None:
                retry_trim = sub['overflowLineEndTrims'][s]
                if retry_trim != 0:
                    if overflow_line_end_trims is None:
                        overflow_line_end_trims = _zero_list(len(flags))
                    overflow_line_end_trims[at] = retry_trim
                if (
                    retry_trim != 0
                    and i == to - 1
                    and to < count
                    and extra_width == 0
                ):
                    if item_end_halts is None:
                        item_end_halts = _zero_list(len(flags))
                    item_end_halts[at] = retry_trim
                    simple = False
            if sub['discretionaryHyphenContexts'] is not None:
                if discretionary_hyphen_contexts is None:
                    discretionary_hyphen_contexts = _zero_list(len(flags))
                discretionary_hyphen_contexts[at] = sub[
                    'discretionaryHyphenContexts'
                ][s]
            if i >= first and first < to:
                if inside_extras is None:
                    inside_extras = _zero_list(len(flags))
                inside_extras[at] = extra_width
            if i > first and first < to:
                if fill_extras is None:
                    fill_extras = _zero_list(len(flags))
                fill_extras[at] = extra_width
        from_ = to

    segment_count = len(widths)
    while len(item_segments) <= len(items):
        item_segments.append(segment_count)
    segment_flags = (
        flags if segment_count == len(flags) else flags[:segment_count]
    )
    if marks_returnable or (
        discretionary_hyphen_contexts is not None
        and not analysis['hasUnbroken']
    ):
        for i in range(segment_count):
            if (segment_flags[i] & UNBROKEN) == 0:
                segment_flags[i] = segment_flags[i] | RETURNABLE

    segment_items = [0] * segment_count
    gap_segments = [0] * segment_count
    for index in range(len(items)):
        first_segment = item_segments[index]
        end = item_segments[index + 1]
        for i in range(first_segment, end):
            segment_items[i] = index
            if (
                (i == first_segment or i == end - 1)
                and (segment_flags[i] & KIND_BITS) == SPACE
                and segments[i].length == 1
            ):
                gap_segments[i] = 1

    segment_hyphen_widths = None
    segment_tab_stop_advances = None
    segment_minimum_tab_advances = None
    if fonts_differ:
        segment_hyphen_widths = []
        segment_tab_stop_advances = []
        segment_minimum_tab_advances = []
        for i in range(segment_count):
            index = segment_items[i]
            segment_hyphen_widths.append(hyphen_widths[index])
            segment_tab_stop_advances.append(tab_stop_advances[index])
            segment_minimum_tab_advances.append(minimum_tab_advances[index])
    segment_data = {
        'hyphenWidths': segment_hyphen_widths,
        'tabStopAdvances': segment_tab_stop_advances,
        'minimumTabAdvances': segment_minimum_tab_advances,
        'itemEndHalts': item_end_halts,
        'hyphenRooms': (
            _get_hyphen_rooms(hyphen_widths, item_segments, segment_items)
            if (
                discretionary_hyphen_contexts is not None
                and profile['unfitHyphenRetreat'] == 'reduced-width'
            )
            else None
        ),
        'insideExtras': inside_extras,
        'fillExtras': fill_extras,
        'openingEdges': opening_edges,
        'emptyObjectSpaces': None,
        'emptyObjectReturns': None,
        'hangEnds': None,
    }
    data = PreparedText({
        'widths': widths,
        'segmentFlags': segment_flags,
        'simpleLineWalkFastPath': simple,
        'simpleLineCountFastPath': False,
        'breakableFitAdvances': breakable_fit_advances,
        'letterSpacing': (
            0 if spacings_differ or shared_spacing is None else shared_spacing
        ),
        'discretionaryHyphenWidth': (
            0 if first_text_item < 0 else hyphen_widths[first_text_item]
        ),
        'discretionaryHyphenContexts': discretionary_hyphen_contexts,
        'breakableLineStartExtras': breakable_line_start_extras,
        'lineStartExtras': line_start_extras,
        'lineEndTrims': line_end_trims,
        'overflowLineEndTrims': overflow_line_end_trims,
        'tabStopAdvance': (
            0 if first_text_item < 0 else tab_stop_advances[first_text_item]
        ),
        'minimumTabAdvance': (
            0 if first_text_item < 0 else minimum_tab_advances[first_text_item]
        ),
        'items': segment_data,
    })
    data['segments'] = segments
    if has_empty_object and profile['emptyAtomicAlwaysFits']:
        _set_empty_object_facts(
            segment_data,
            data,
            items,
            item_segments,
            segment_items,
            source,
            starts,
        )
    if (
        preserve
        and profile['hangsSpacesPerTextFrame']
        and source.includes('\u200B')
    ):
        for i in range(1, segment_count):
            if (
                (
                    segment_flags[i] & (KIND_BITS | DROPPED)
                ) == ZERO_WIDTH_BREAK
                and (segment_flags[i - 1] & KIND_BITS) == PRESERVED_SPACE
                and segment_items[i] == segment_items[i - 1]
            ):
                if segment_data['hangEnds'] is None:
                    segment_data['hangEnds'] = [0] * segment_count
                segment_data['hangEnds'][i] = 1

    only_item = -1
    for index in range(len(items)):
        if padded_or_object:
            break
        if item_segments[index] == item_segments[index + 1]:
            continue
        if only_item >= 0:
            only_item = -1
            break
        only_item = index
    flow = {
        'data': data,
        'onlyItem': only_item,
        'wholeWidth': None,
        'wholeStart': 0,
        'wholeEnd': 0,
        'itemSegments': item_segments,
        'segmentItems': segment_items,
        'gapSegments': gap_segments,
        'plainWidths': (
            data['letterSpacing'] == 0
            and item_end_halts is None
            and not (preserve and source.includes('\t'))
        ),
        'sourceStarts': source_starts,
        'sourceEnds': source_ends,
        'sourceUnits': source_units,
        'text': String(''),
    }
    if (
        may_narrow
        and only_item < 0
        and _narrows_line(data, item_segments)
    ):
        return flow
    return _find_whole_line(flow)


def _narrows_line(data, item_segments):
    widths = data['widths']
    segment_flags = data['segmentFlags']
    letter_spacing = data['letterSpacing']
    for index in range(len(item_segments) - 1):
        width = 0
        for i in range(item_segments[index], item_segments[index + 1]):
            width += widths[i] + (
                letter_spacing if (segment_flags[i] & SPACED) != 0 else 0
            )
        if width < 0:
            return True
    return False


def _fits_whole(flow, max_width):
    return (
        flow['wholeWidth'] is not None
        and flow['wholeWidth'] <= max_width + getEngineProfile()['lineFitEpsilon']
    )


def layoutNextRichInlineLineRange(prepared, maxWidth, start=None):
    if start is None:
        start = RICH_INLINE_START_CURSOR
    flow = prepared
    safe_width = max(0, maxWidth)
    if (
        start['itemIndex'] == 0
        and start['segmentIndex'] == 0
        and start['graphemeIndex'] == 0
        and _fits_whole(flow, safe_width)
    ):
        return (
            _create_only_item_line(
                flow,
                flow['wholeWidth'],
                flow['wholeStart'],
                0,
                flow['wholeEnd'],
                0,
            )
            if flow['onlyItem'] >= 0
            else _create_line(
                flow,
                flow['wholeWidth'],
                flow['wholeStart'],
                0,
                flow['wholeEnd'],
                0,
            )
        )
    line_end = {
        'segmentIndex': _get_segment_index(flow, start),
        'graphemeIndex': start['graphemeIndex'],
    }
    if not normalizePreparedLineStart(flow['data'], line_end):
        return None
    start_segment_index = line_end['segmentIndex']
    start_grapheme_index = line_end['graphemeIndex']
    width = stepPreparedLineGeometryFromStart(
        flow['data'], line_end, safe_width
    )
    if width is None:
        return None
    return (
        _create_only_item_line(
            flow,
            width,
            start_segment_index,
            start_grapheme_index,
            line_end['segmentIndex'],
            line_end['graphemeIndex'],
        )
        if flow['onlyItem'] >= 0
        else _create_line(
            flow,
            width,
            start_segment_index,
            start_grapheme_index,
            line_end['segmentIndex'],
            line_end['graphemeIndex'],
        )
    )


def materializeRichInlineLineRange(prepared, line):
    flow = prepared
    data = flow['data']
    item_segments = flow['itemSegments']
    source_starts = flow['sourceStarts']
    source_ends = flow['sourceEnds']
    source_units = flow['sourceUnits']
    if source_starts is None:
        sources = _find_segment_sources(flow)
        source_starts = sources['sourceStarts']
        source_ends = sources['sourceEnds']
        source_units = sources['sourceUnits']
    line_end_segment_index = _get_segment_index(flow, line['end'])
    fragments = []
    for i in range(len(line['fragments'])):
        fragment = line['fragments'][i]
        item_index = fragment['itemIndex']
        if (
            item_index < 0
            or item_index + 1 >= len(item_segments)
        ):
            raise RuntimeError('Missing rich-text inline item for fragment')
        first = item_segments[item_index]
        item_end = item_segments[item_index + 1]
        start_segment_index = min(
            first + fragment['start']['segmentIndex'], item_end
        )
        start_grapheme_index = fragment['start']['graphemeIndex']
        end_segment_index = min(
            first + fragment['end']['segmentIndex'], item_end
        )
        end_grapheme_index = (
            fragment['end']['graphemeIndex']
            if end_segment_index < item_end
            else 0
        )
        ends_line = (
            i == len(line['fragments']) - 1
            and end_segment_index == line_end_segment_index
            and end_grapheme_index == line['end']['graphemeIndex']
        )
        source_start = (
            source_starts[start_segment_index]
            if start_segment_index < item_end
            else (
                source_ends[start_segment_index - 1]
                if start_segment_index > first
                else 0
            )
        )
        if start_grapheme_index > 0 and start_segment_index < item_end:
            source_start = _get_source_offset(
                source_starts,
                source_units,
                start_segment_index,
                getGraphemeEnds(data, start_segment_index)[
                    start_grapheme_index - 1
                ],
            )
        source_end = source_start
        if end_grapheme_index > 0:
            source_end = (
                _get_source_offset(
                    source_starts,
                    source_units,
                    end_segment_index,
                    getGraphemeEnds(data, end_segment_index)[
                        end_grapheme_index - 1
                    ]
                    - 1,
                )
                + 1
            )
        elif end_segment_index > start_segment_index:
            source_end = source_ends[end_segment_index - 1]
        fragments.append({
            'itemIndex': item_index,
            'text': (
                buildLineTextFromRange(
                    data,
                    start_segment_index,
                    start_grapheme_index,
                    end_segment_index,
                    end_grapheme_index,
                )
                if ends_line
                else buildRangeText(
                    data,
                    start_segment_index,
                    start_grapheme_index,
                    end_segment_index,
                    end_grapheme_index,
                )
            ),
            'gapBefore': fragment['gapBefore'],
            'gapItemIndex': fragment['gapItemIndex'],
            'occupiedWidth': fragment['occupiedWidth'],
            'start': fragment['start'],
            'end': fragment['end'],
            'sourceStart': source_start,
            'sourceEnd': source_end,
        })
    return {'fragments': fragments, 'width': line['width'], 'end': line['end']}


def walkRichInlineLineRanges(prepared, maxWidth, onLine):
    flow = prepared
    safe_width = max(0, normalizeMaxWidth(maxWidth))
    if _fits_whole(flow, safe_width):
        onLine(
            _create_only_item_line(
                flow,
                flow['wholeWidth'],
                flow['wholeStart'],
                0,
                flow['wholeEnd'],
                0,
            )
            if flow['onlyItem'] >= 0
            else _create_line(
                flow,
                flow['wholeWidth'],
                flow['wholeStart'],
                0,
                flow['wholeEnd'],
                0,
            )
        )
        return 1

    def on_line(
        width,
        start_segment_index,
        start_grapheme_index,
        end_segment_index,
        end_grapheme_index,
    ):
        onLine(
            _create_only_item_line(
                flow,
                width,
                start_segment_index,
                start_grapheme_index,
                end_segment_index,
                end_grapheme_index,
            )
            if flow['onlyItem'] >= 0
            else _create_line(
                flow,
                width,
                start_segment_index,
                start_grapheme_index,
                end_segment_index,
                end_grapheme_index,
            )
        )

    return walkPreparedLinesRaw(flow['data'], safe_width, on_line)


def measureRichInlineStats(prepared, maxWidth):
    flow = prepared
    safe_width = max(0, normalizeMaxWidth(maxWidth))
    if _fits_whole(flow, safe_width):
        return {
            'lineCount': 1,
            'maxLineWidth': max(0, flow['wholeWidth']),
        }
    stats = {'lineCount': 0, 'maxLineWidth': 0}
    walkPreparedLinesRaw(flow['data'], safe_width, None, stats)
    return stats
