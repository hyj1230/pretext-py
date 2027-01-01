# Python port of chenglou/pretext src/analysis.ts at commit
# 6ed1edd294698374ab2fb0d3eb36276527084879.
#
# Text analysis: white-space and segment-break normalization, the WebKit and Gecko scans'
# break mapping, segment classification and a rich-inline paragraph's item boundaries.
# Text is read through the vendored UTF-16 String helper so that code-unit offsets and
# surrogate handling match JavaScript. Profiles are plain dicts with at least
# 'lineBreakScan', 'graphemeTable' and 'hangTabs'.

from .gecko_line_breaks import (
    getGeckoLineBreaks,
    isDiscardable,
    isEastAsianSegmentBreak,
    isJapaneseOrChinese,
    isSpaceCombiningSequenceTail,
    isSpaceOrTabOrSegmentBreak,
)
from .graphemes import isBidiControl
from .intl_segmenter_py import String
from .intl_segmenter_py.compat_util import ENCODE_TYPE
from .line_breaks import (
    BREAK,
    CLUSTER_START,
    FORCED_BREAK,
    ITEM_START,
    SOFT_HYPHEN_BREAK,
    getBlinkLineBreaks,
    getWebKitBreakBetweenItems,
    getWebKitLineBreaks,
)
from .unicode_properties import is_mark


# A segment's flags byte: its kind's code in the low four bits, then what else the walkers
# read of it.
TEXT = 0
SPACE = 1
ZERO_WIDTH_BREAK = 2
SOFT_HYPHEN = 3
PRESERVED_SPACE = 4
TAB = 5
ZERO_WIDTH_GLUE = 6
CONTROL = 7
# Ends its chunk: a line's walk stops there, and the next line starts after it.
HARD_BREAK = 8
# In a rich-inline paragraph's handle, an atomic item or a box: one object with a break on both
# sides and none inside. No analysis makes one.
OBJECT = 9
KIND_BITS = 0x0F
# The segment takes letter spacing after its graphemes. Set by measurement.
SPACED = 0x10
# The engine's scan gives no break before the segment, so no line ends there.
UNBROKEN = 0x20
# The scan gives a break before the segment, in text that also has unbroken boundaries, where a
# line that overflows at one returns to the latest such break.
RETURNABLE = 0x40
# The engine's clusters don't split the segment, so no emergency break splits it either.
ONE_CLUSTER = 0x80
# In its place on a prepared handle: the zero-width break is a soft hyphen the Gecko scan makes
# one where its break draws no hyphen.
DROPPED = 0x80
# Each kind's name by its code, as prepareWithSegments() gives them.
SEGMENT_KINDS = [
    'text', 'space', 'zero-width-break', 'soft-hyphen', 'preserved-space', 'tab',
    'zero-width-glue', 'control', 'hard-break',
]

_SPACE_TEXT = String(' ')
_LF_TEXT = String('\n')


# --- Small helpers over the UTF-16 String -------------------------------------------

def _ensure_string(value):
    if isinstance(value, String):
        return value
    if isinstance(value, str):
        # surrogatepass keeps unpaired UTF-16 code units readable, as JavaScript strings allow.
        return String(value.encode(ENCODE_TYPE, 'surrogatepass'))
    if isinstance(value, (bytes, bytearray)):
        return String(value)
    raise TypeError('expected str, String, bytes or bytearray')


def _join_strings(chunks):
    return String(b''.join(chunk.data for chunk in chunks))


def _has_east_asian_code_unit(text):
    # maybeEastAsianRe = /[\u1100-\uFFFF]/, on code units.
    for i in range(text.length):
        if text.charCodeAt(i) >= 0x1100:
            return True
    return False


def _has_lone_cr(text):
    # /\r(?!\n)/.test(text)
    for i in range(text.length):
        if text.charCodeAt(i) == 0x0D and text.charCodeAt(i + 1) != 0x0A:
            return True
    return False


def _remove_lone_crs(text):
    # text.replace(/\r(?!\n)/g, '')
    n = text.length
    chunks = []
    copied = 0
    i = 0
    while i < n:
        if text.charCodeAt(i) == 0x0D and text.charCodeAt(i + 1) != 0x0A:
            chunks.append(text.slice(copied, i))
            i += 1
            copied = i
        else:
            i += 1
    chunks.append(text.slice(copied, n))
    return _join_strings(chunks)


# The runs that collapsing changes: a lone space is already the space its run becomes.
def _needs_whitespace_normalization(text):
    # /[\t\n\r\f]| {2,}|^ | $/
    n = text.length
    for i in range(n):
        code = text.charCodeAt(i)
        if code == 0x09 or code == 0x0A or code == 0x0D or code == 0x0C:
            return True
        if code == 0x20 and (
            i == 0 or i == n - 1 or (i + 1 < n and text.charCodeAt(i + 1) == 0x20)
        ):
            return True
    return False


# --- Normalization -----------------------------------------------------------------

def isSegmentBreakRunSpace(code, scan):
    return (
        code == 0x20 or code == 0x09 or code == 0x0A or
        (code == 0x0D and scan == 'blink')
    )


def removeSkippableSegmentBreaks(text, profile, language=None):
    text = _ensure_string(text)
    scan = profile['lineBreakScan']
    if scan == 'webkit' or text.indexOf('\n') == -1:
        return text
    eastAsian = scan == 'gecko' and _has_east_asian_code_unit(text)
    if not eastAsian and not text.includes('\u200B'):
        return text
    japaneseOrChinese = eastAsian and isJapaneseOrChinese(language)
    chunks = []
    copied = 0
    newline = text.indexOf('\n')
    # Only a run containing LF can be removed. Expand each LF to its run once; the next
    # search starts where this run's scan stopped.
    while newline != -1:
        start = newline
        index = newline - 1
        while index >= 0:
            code = text.charCodeAt(index)
            if isSegmentBreakRunSpace(code, scan):
                start = index
            elif not (scan == 'gecko' and isDiscardable(code, False)):
                break
            index -= 1
        end = newline + 1
        index = end
        while index < text.length:
            code = text.charCodeAt(index)
            if isSegmentBreakRunSpace(code, scan):
                end = index + 1
            elif not (scan == 'gecko' and isDiscardable(code, False)):
                break
            index += 1
        newline = text.indexOf('\n', index)
        if (
            scan == 'gecko' and text.charCodeAt(end - 1) == 0x20 and
            isSpaceCombiningSequenceTail(text, end)
        ):
            end -= 1
        if (
            text.charCodeAt(start - 1) != 0x200B and
            text.charCodeAt(end) != 0x200B and
            not (eastAsian and isEastAsianSegmentBreak(text, start, end, japaneseOrChinese))
        ):
            continue
        chunks.append(text.slice(copied, start))
        member = start
        while member < end:
            if not isSegmentBreakRunSpace(text.charCodeAt(member), scan):
                chunks.append(text.charAt(member))
            member += 1
        copied = end
    if copied == 0:
        return text
    chunks.append(text.slice(copied))
    return _join_strings(chunks)


def getTrailingCollapsibleStart(text, from_, profile):
    text = _ensure_string(text)
    start = text.length
    i = text.length - 1
    while i >= from_:
        code = text.charCodeAt(i)
        if isCollapsibleSpaceCode(code):
            start = i
        elif not (profile['lineBreakScan'] == 'gecko' and isBidiControl(code)):
            break
        i -= 1
    return start


def collapseWhitespaceNormal(text):
    text = _ensure_string(text)
    if not _needs_whitespace_normalization(text):
        return text
    chunks = []
    i = 0
    n = text.length
    while i < n:
        code = text.charCodeAt(i)
        if isCollapsibleSpaceCode(code):
            chunks.append(_SPACE_TEXT)
            i += 1
            while i < n and isCollapsibleSpaceCode(text.charCodeAt(i)):
                i += 1
        else:
            start = i
            i += 1
            while i < n and not isCollapsibleSpaceCode(text.charCodeAt(i)):
                i += 1
            chunks.append(text.slice(start, i))
    normalized = _join_strings(chunks)
    if normalized.charCodeAt(0) == 0x20:
        normalized = normalized.slice(1)
    if normalized.length > 0 and normalized.charCodeAt(normalized.length - 1) == 0x20:
        normalized = normalized.slice(0, -1)
    return normalized


def normalizeWhitespacePreWrap(text):
    text = _ensure_string(text)
    n = text.length
    needs = False
    for i in range(n):
        code = text.charCodeAt(i)
        if code == 0x0D or code == 0x0C:
            needs = True
            break
    if not needs:
        return text
    chunks = []
    i = 0
    while i < n:
        code = text.charCodeAt(i)
        if code == 0x0D and text.charCodeAt(i + 1) == 0x0A:
            chunks.append(_LF_TEXT)
            i += 2
        elif code == 0x0D or code == 0x0C:
            chunks.append(_LF_TEXT)
            i += 1
        else:
            start = i
            i += 1
            while i < n and text.charCodeAt(i) != 0x0D and text.charCodeAt(i) != 0x0C:
                i += 1
            chunks.append(text.slice(start, i))
    return _join_strings(chunks)


def isCollapsibleSpaceCode(code):
    return (
        code == 0x20 or code == 0x09 or code == 0x0A or code == 0x0D or code == 0x0C
    )


# --- Segment classification --------------------------------------------------------

def classifySegmentBreakCode(code, whiteSpace, scan):
    if whiteSpace == 'pre-wrap':
        if code == 0x20:
            return PRESERVED_SPACE
        if code == 0x09:
            return TAB
        if code == 0x0A:
            return HARD_BREAK
    if code == 0x20:
        return SPACE
    if code == 0x200B:
        return ZERO_WIDTH_BREAK
    if code == 0x00AD:
        return SOFT_HYPHEN
    # NEL has its own control segment in WebKit for letter spacing; the other engines keep it
    # as ordinary text.
    if code == 0x0085 and scan == 'webkit':
        return CONTROL
    return TEXT


def followsChunkContent(normalized, i):
    j = i - 1
    while j >= 0 and normalized.charCodeAt(j) == 0x00AD:
        j -= 1
    return j >= 0 and normalized.charCodeAt(j) != 0x0A


def classifySegmentUnit(normalized, breaks, i, code, whiteSpace, scan):
    if (code == 0x2028 or code == 0x2029) and (breaks[i + 1] & FORCED_BREAK) != 0:
        return HARD_BREAK
    if (
        code == 0x00AD and (breaks[i + 1] & SOFT_HYPHEN_BREAK) != 0 and
        followsChunkContent(normalized, i)
    ):
        return ZERO_WIDTH_BREAK
    return classifySegmentBreakCode(code, whiteSpace, scan)


def gathersKind(kind):
    return (
        kind == TEXT or kind == SPACE or kind == PRESERVED_SPACE or kind == SOFT_HYPHEN
    )


def isControlSegmentCode(code):
    return (
        code < 0x20 or (code >= 0x7F and code <= 0x9F) or
        code == 0x2028 or code == 0x2029
    )


# --- Break mapping -----------------------------------------------------------------

def mapSourceLineBreaks(source, normalizedLength, sourceBreaks, whiteSpace, spaceSources):
    source = _ensure_string(source)
    breaks = [0] * (normalizedLength + 1)
    normalizedIndex = 0
    if whiteSpace == 'pre-wrap':
        i = 0
        while i < source.length:
            breaks[normalizedIndex] = sourceBreaks[i]
            if source.charCodeAt(i) == 0x0D and source.charCodeAt(i + 1) == 0x0A:
                i += 1
                if (sourceBreaks[i] & BREAK) != 0:
                    breaks[normalizedIndex] = sourceBreaks[i]
            i += 1
            normalizedIndex += 1
        breaks[normalizedLength] = sourceBreaks[source.length]
        return breaks
    i = 0
    while i < source.length and isCollapsibleSpaceCode(source.charCodeAt(i)):
        i += 1
    while i < source.length:
        end = i + 1
        if isCollapsibleSpaceCode(source.charCodeAt(i)):
            while end < source.length and isCollapsibleSpaceCode(source.charCodeAt(end)):
                end += 1
            if end == source.length:
                break
        if (sourceBreaks[i] & BREAK) == 0 and breaks[normalizedIndex] == 0:
            breaks[normalizedIndex] = sourceBreaks[i]
        if spaceSources is not None:
            spaceSources[normalizedIndex] = source.charCodeAt(i)
        start = i
        while i < end:
            if (sourceBreaks[i] & BREAK) != 0:
                breaks[normalizedIndex if i == start else normalizedIndex + 1] = sourceBreaks[i]
            i += 1
        normalizedIndex += 1
    breaks[normalizedLength] = (
        sourceBreaks[i] if (sourceBreaks[i] & BREAK) == 0
        else sourceBreaks[i] & FORCED_BREAK
    )
    return breaks


# --- Segment construction ----------------------------------------------------------

def segmentAtLineBreaks(normalized, spaceSources, breaks, whiteSpace, scan, hangTabs,
                        dropsBidiControl):
    normalized = _ensure_string(normalized)
    oneCluster = ONE_CLUSTER if scan == 'gecko' else 0
    starts = []
    flags = []
    lastAlone = False
    markRun = False
    # Where the last run of what the text run drops, handled at its start, ends.
    droppedEnd = -1
    # The last segment's kind, -1 before the first unit, which starts one.
    lastKind = -1
    length = normalized.length
    i = 0
    while i < length:
        code = normalized.charCodeAt(i)
        if dropsBidiControl and i < droppedEnd:
            i += 1
            continue
        if (
            dropsBidiControl and isDiscardable(code, False) and
            (i == 0 or (breaks[i] & ITEM_START) != 0 or
             not isDiscardable(normalized.charCodeAt(i - 1), False))
        ):
            # The run of what the text run drops from here, and where its last bidi control
            # ends.
            j = i
            controlEnd = -1
            while (
                j < length and isDiscardable(normalized.charCodeAt(j), False) and
                (j == i or (breaks[j] & ITEM_START) == 0)
            ):
                if isBidiControl(normalized.charCodeAt(j)):
                    controlEnd = j + 1
                j += 1
            if controlEnd > 0:
                startsItem = (
                    lastKind >= 0 and lastKind != HARD_BREAK and
                    (breaks[i] & ITEM_START) != 0
                )
                chunkStart = lastKind < 0 or lastKind == HARD_BREAK or startsItem
                if chunkStart:
                    endsChunk = (
                        j == length or
                        classifySegmentUnit(
                            normalized, breaks, j, normalized.charCodeAt(j), whiteSpace, scan
                        ) == HARD_BREAK
                    )
                    if not endsChunk:
                        if startsItem:
                            breaks[i] = breaks[i] | (breaks[j] & BREAK)
                        breaks[j] = breaks[j] & ~(BREAK | SOFT_HYPHEN_BREAK)
                    droppedEnd = j
                    if endsChunk and lastKind >= 0:
                        i += 1
                        continue
                else:
                    droppedEnd = controlEnd
                if chunkStart or lastAlone or markRun:
                    starts.append(i)
                    flags.append(TEXT | oneCluster)
                    lastKind = TEXT
                    lastAlone = False
                    markRun = False
                i += 1
                continue
        kind = classifySegmentUnit(normalized, breaks, i, code, whiteSpace, scan)
        alone = kind == TEXT and isControlSegmentCode(code)
        unbroken = (breaks[i] & BREAK) == 0
        if (
            (breaks[i] & (BREAK | ITEM_START)) == 0 and not alone and not lastAlone and
            not (markRun and not is_mark(code)) and
            kind == lastKind and gathersKind(kind)
        ):
            if (breaks[i] & CLUSTER_START) != 0:
                flags[-1] = flags[-1] & ~ONE_CLUSTER
            i += 1
            continue
        markRun = (
            unbroken and kind == TEXT and is_mark(code) and
            (lastAlone or lastKind == ZERO_WIDTH_BREAK or
             lastKind == SOFT_HYPHEN or lastKind == CONTROL)
        )
        starts.append(i)
        flags.append(kind | oneCluster)
        lastKind = kind
        lastAlone = alone
        i += 1
    # A line ends only where the scan breaks, so the walkers learn where it doesn't: before
    # text, zero-width glue or a control, other than at a line start.
    hasUnbroken = False
    count = len(flags)
    j = count - 2
    while j >= 0:
        kind = flags[j] & KIND_BITS
        nextKind = flags[j + 1] & KIND_BITS
        if (breaks[starts[j + 1]] & BREAK) != 0 or kind == HARD_BREAK:
            j -= 1
            continue
        if not hangTabs and (nextKind == TAB or (nextKind == PRESERVED_SPACE and kind == TAB)):
            if kind == SOFT_HYPHEN:
                j -= 1
                continue
        elif nextKind == TEXT or nextKind == ZERO_WIDTH_GLUE or nextKind == CONTROL:
            if kind == ZERO_WIDTH_BREAK or kind == SOFT_HYPHEN:
                flags[j] = (flags[j] & ~KIND_BITS) | ZERO_WIDTH_GLUE
        else:
            if (
                nextKind == ZERO_WIDTH_BREAK and kind == ZERO_WIDTH_BREAK and
                normalized.charCodeAt(starts[j + 1]) == 0x200B
            ):
                flags[j + 1] = flags[j + 1] | UNBROKEN
            j -= 1
            continue
        flags[j + 1] = flags[j + 1] | UNBROKEN
        hasUnbroken = True
        j -= 1
    if hasUnbroken:
        for j in range(count):
            if (flags[j] & UNBROKEN) == 0:
                flags[j] = flags[j] | RETURNABLE
    texts = []
    for j in range(count):
        texts.append(normalized.slice(
            starts[j],
            starts[j + 1] if j + 1 < count else normalized.length,
        ))
    return {
        'normalized': normalized,
        'spaceSources': spaceSources,
        'texts': texts,
        'starts': starts,
        'flags': flags,
        'hasUnbroken': hasUnbroken,
    }


# --- Paragraph items ---------------------------------------------------------------

def removeItemsSkippableSegmentBreaks(text, starts, profile, language, resultStarts):
    text = _ensure_string(text)
    if profile['lineBreakScan'] == 'webkit' or text.indexOf('\n') == -1:
        return text
    chunks = []
    resultLength = 0
    copied = 0
    newline = text.indexOf('\n')
    for k in range(len(starts)):
        start = starts[k]
        end = starts[k + 1] if k + 1 < len(starts) else text.length
        resultStarts.append(resultLength + start - copied)
        if newline < 0 or newline >= end:
            continue
        item = text.slice(start, end)
        transformed = removeSkippableSegmentBreaks(item, profile, language)
        if transformed.length != item.length:
            chunk = text.slice(copied, start) + transformed
            chunks.append(chunk)
            resultLength += chunk.length
            copied = end
        newline = text.indexOf('\n', end)
    if copied == 0:
        return text
    chunks.append(text.slice(copied))
    return _join_strings(chunks)


def alignToSource(source, normalized, scan):
    source = _ensure_string(source)
    normalized = _ensure_string(normalized)
    offsets = [0] * normalized.length
    # The units no space comes from under `scan`, or -1.
    cr = -1 if scan == 'blink' else 0x0D
    ff = 0x0C if scan == 'gecko' else -1
    i = 0
    for j in range(normalized.length):
        unit = normalized.charCodeAt(j)
        while i < source.length:
            code = source.charCodeAt(i)
            if code == unit or (
                isCollapsibleSpaceCode(code) and
                ((code != cr and code != ff) if unit == 0x20 else unit == 0x0A)
            ):
                break
            i += 1
        offsets[j] = i
        i += 1
        # CRLF became one LF.
        if (
            unit == 0x0A and source.charCodeAt(i - 1) == 0x0D and
            source.charCodeAt(i) == 0x0A
        ):
            i += 1
    return offsets


def markItemStarts(text, normalized, breaks, paragraph, scan):
    text = _ensure_string(text)
    normalized = _ensure_string(normalized)
    offsets = alignToSource(text, normalized, scan)
    paragraph['sourceOffsets'] = offsets
    starts = paragraph['starts']
    atomic = paragraph['atomic']
    j = 0
    for k in range(len(starts)):
        while j < normalized.length and offsets[j] < starts[k]:
            j += 1
        if j == normalized.length:
            break
        breaks[j] = breaks[j] | ITEM_START
        if atomic[k] and offsets[j] == starts[k]:
            breaks[j] = breaks[j] | BREAK
            breaks[j + 1] = breaks[j + 1] | BREAK | ITEM_START


def getWebKitParagraphBreaks(source, paragraph, preserve, keepAll, language):
    source = _ensure_string(source)
    items = paragraph['items']
    starts = paragraph['starts']
    atomic = paragraph['atomic']
    breaks = [0] * (source.length + 1)
    previous = -1
    for k in range(len(starts)):
        start = starts[k]
        end = starts[k + 1] if k + 1 < len(starts) else source.length
        if start == end:
            continue
        # An item of one unit, as a space between two styled words or an atomic item's
        # U+FFFC, has no break inside, and its scan marks its end only after a line or
        # paragraph separator, so only those are scanned.
        first = source.charCodeAt(start)
        if end - start > 1 or first == 0x2028 or first == 0x2029:
            itemBreaks = getWebKitLineBreaks(items[k]['text'], preserve, keepAll, language)
            for i in range(1, end - start + 1):
                # A shorter scan answers undefined there, which a Uint8Array stores as 0.
                breaks[start + i] = itemBreaks[i] if i < len(itemBreaks) else 0
        if previous >= 0 and not atomic[k] and not atomic[previous]:
            last = source.charCodeAt(start - 1)
            collapses = not preserve and (
                (first != 0x0D and isCollapsibleSpaceCode(first)) or
                (last != 0x0D and isCollapsibleSpaceCode(last))
            )
            if collapses or getWebKitBreakBetweenItems(
                items[previous]['text'], items[k]['text'], keepAll, language
            ):
                breaks[start] = breaks[start] | BREAK
        previous = k
    return breaks


# --- Analysis ----------------------------------------------------------------------

def analyzeText(text, profile, whiteSpace='normal', wordBreak='normal', language=None,
                paragraph=None):
    text = _ensure_string(text)
    if whiteSpace is None:
        whiteSpace = 'normal'
    if wordBreak is None:
        wordBreak = 'normal'
    preserve = whiteSpace == 'pre-wrap'
    # Where each of a paragraph's items starts in the source the engine scans.
    scanStarts = [] if paragraph is not None else None
    # The source a text node's engine scans, after the segment break transformation.
    if preserve:
        source = text
    elif paragraph is not None and paragraph['ownSegmentBreaks']:
        source = removeItemsSkippableSegmentBreaks(
            text, paragraph['starts'], profile, language, scanStarts
        )
    else:
        source = removeSkippableSegmentBreaks(text, profile, language)
    if paragraph is not None and len(scanStarts) == 0:
        for k in range(len(paragraph['starts'])):
            scanStarts.append(paragraph['starts'][k])
    normalized = normalizeWhitespacePreWrap(text) if preserve else collapseWhitespaceNormal(source)
    keepAll = wordBreak == 'keep-all'
    spaceSources = None
    dropsBidiControl = False
    scan = profile['lineBreakScan']
    if scan == 'blink':
        breaks = getBlinkLineBreaks(normalized, keepAll, language)
    else:
        # WebKit and Gecko scan the source. Gecko's scan collapses its white space as Firefox
        # does.
        if scan == 'webkit':
            if paragraph is None:
                sourceBreaks = getWebKitLineBreaks(source, preserve, keepAll, language)
            else:
                sourceBreaks = getWebKitParagraphBreaks(
                    source, paragraph, preserve, keepAll, language
                )
            # A CR is no white space to WebKit and stays in its text item with no advance and
            # no letter spacing; the source leaves it out, and white space on its two sides is
            # one space. The CR of a CRLF stays, to collapse into the line feed's space.
            if not preserve and source != normalized and _has_lone_cr(source):
                count = 0
                i = 0
                while i < source.length:
                    if source.charCodeAt(i) != 0x0D or source.charCodeAt(i + 1) == 0x0A:
                        sourceBreaks[count] = sourceBreaks[i]
                        count += 1
                    else:
                        sourceBreaks[i + 1] = sourceBreaks[i + 1] | sourceBreaks[i]
                    i += 1
                sourceBreaks[count] = sourceBreaks[source.length]
                source = _remove_lone_crs(source)
                normalized = collapseWhitespaceNormal(source)
        else:
            gecko = getGeckoLineBreaks(
                source, preserve, keepAll, profile['graphemeTable'], scanStarts
            )
            dropsBidiControl = gecko['dropsBidiControl']
            sourceBreaks = gecko['breaks']
            # Gecko's line breaker starts again after an atomic frame, so the text after one
            # has no break of the scan's at its start.
            if paragraph is not None:
                for k in range(len(paragraph['atomic'])):
                    if not paragraph['atomic'][k]:
                        continue
                    after = scanStarts[k] + 1
                    while after < source.length and isDiscardable(
                        source.charCodeAt(after), False
                    ):
                        after += 1
                    # A Uint8Array ignores a write past its end, where this list would raise.
                    if after < len(sourceBreaks):
                        sourceBreaks[after] = sourceBreaks[after] & ~SOFT_HYPHEN_BREAK
            # Gecko's white-space run reads through the soft hyphens and bidi controls in it,
            # which its text run drops, and keeps its segment break if it holds one, or else
            # its first white space.
            leftOut = gecko['leftOut']
            trailing = (
                getTrailingCollapsibleStart(source, 0, profile)
                if not preserve and (dropsBidiControl or leftOut is not None)
                else source.length
            )
            if leftOut is not None or trailing < source.length:
                # A run that goes on into that trailing white space and keeps its one white
                # space there keeps its first white space instead.
                runSpace = -1
                if leftOut is not None and trailing < source.length:
                    i = trailing - 1
                    while i >= 0:
                        code = source.charCodeAt(i)
                        if (
                            not isSpaceOrTabOrSegmentBreak(code) and
                            not isDiscardable(code, False)
                        ):
                            break
                        if isSpaceOrTabOrSegmentBreak(code) and leftOut[i] != 1:
                            runSpace = -1
                            break
                        if isSpaceOrTabOrSegmentBreak(code):
                            runSpace = i
                        i -= 1
                # Only the units from the first one that leaves move.
                startFrom = trailing if leftOut is None else 0
                kept = []
                copied = 0
                count = startFrom
                last = startFrom - 1
                i = startFrom
                while i < source.length:
                    removes = (
                        leftOut is not None and leftOut[i] == 1 and i != runSpace
                        if i < trailing
                        else isCollapsibleSpaceCode(source.charCodeAt(i))
                    )
                    if removes:
                        kept.append(source.slice(copied, i))
                        copied = i + 1
                        i += 1
                        continue
                    breakBefore = sourceBreaks[i]
                    sourceBreaks[count] = (
                        breakBefore | SOFT_HYPHEN_BREAK
                        if (
                            last >= 0 and last < i - 1 and (breakBefore & BREAK) != 0 and
                            source.charCodeAt(last) == 0x00AD
                        )
                        else breakBefore
                    )
                    count += 1
                    last = i
                    i += 1
                sourceBreaks[count] = sourceBreaks[source.length]
                source = _join_strings(kept) + source.slice(copied)
                normalized = collapseWhitespaceNormal(source)
        if scan == 'webkit' and not preserve and source != normalized:
            spaceSources = [0] * normalized.length
        breaks = (
            sourceBreaks if source == normalized
            else mapSourceLineBreaks(
                source, normalized.length, sourceBreaks, whiteSpace, spaceSources
            )
        )
    if paragraph is not None:
        markItemStarts(text, normalized, breaks, paragraph, scan)
    return segmentAtLineBreaks(
        normalized, spaceSources, breaks, whiteSpace, scan, profile['hangTabs'],
        dropsBidiControl,
    )


# --- Legacy compatibility ----------------------------------------------------------
# The old measurement.py still imports isCJK until its upstream port lands.

def isCJKCodePoint(codePoint):
    return (
        (codePoint >= 0x4E00 and codePoint <= 0x9FFF) or
        (codePoint >= 0x3400 and codePoint <= 0x4DBF) or
        (codePoint >= 0x20000 and codePoint <= 0x2A6DF) or
        (codePoint >= 0x2A700 and codePoint <= 0x2B73F) or
        (codePoint >= 0x2B740 and codePoint <= 0x2B81F) or
        (codePoint >= 0x2B820 and codePoint <= 0x2CEAF) or
        (codePoint >= 0x2CEB0 and codePoint <= 0x2EBEF) or
        (codePoint >= 0x2EBF0 and codePoint <= 0x2EE5D) or
        (codePoint >= 0x2F800 and codePoint <= 0x2FA1F) or
        (codePoint >= 0x30000 and codePoint <= 0x3134F) or
        (codePoint >= 0x31350 and codePoint <= 0x323AF) or
        (codePoint >= 0x323B0 and codePoint <= 0x33479) or
        (codePoint >= 0xF900 and codePoint <= 0xFAFF) or
        (codePoint >= 0x3000 and codePoint <= 0x303F) or
        (codePoint >= 0x3040 and codePoint <= 0x309F) or
        (codePoint >= 0x3130 and codePoint <= 0x318F) or
        (codePoint >= 0x30A0 and codePoint <= 0x30FF) or
        (codePoint >= 0xAC00 and codePoint <= 0xD7AF) or
        (codePoint >= 0xFF00 and codePoint <= 0xFFEF)
    )


def isCJK(s):
    s = _ensure_string(s)
    i = 0
    while i < s.length:
        first = s.charCodeAt(i)
        if first < 0x3000:
            i += 1
            continue
        if first >= 0xD800 and first <= 0xDBFF and i + 1 < s.length:
            second = s.charCodeAt(i + 1)
            if second >= 0xDC00 and second <= 0xDFFF:
                codePoint = ((first - 0xD800) << 10) + (second - 0xDC00) + 0x10000
                if isCJKCodePoint(codePoint):
                    return True
                i += 2
                continue
        if isCJKCodePoint(first):
            return True
        i += 1
    return False
