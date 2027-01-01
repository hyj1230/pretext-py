from .analysis import KIND_BITS, SEGMENT_KINDS, analyzeText
from .intl_segmenter_py import String
from .line_break import (
    countPreparedLines,
    normalizeMaxWidth,
    normalizePreparedLineStart,
    stepPreparedLineGeometryFromStart,
    walkPreparedLinesRaw,
)
from .line_breaks import clearWordSegmenter
from .line_text import buildLineTextFromRange, clearLineTextCaches
from .measurement import (
    clearMeasurementCaches,
    getEngineProfile,
    getPreparationLanguage,
    readLetterSpacing,
    setLocaleLanguage,
)
from .prepare import measureAnalysis
from .prepared import PreparedText


def _prepareInternal(text, font, includeSegments, options):
    options = options or {}
    wordBreak = options.get('wordBreak', 'normal')
    engineProfile = getEngineProfile()
    letterSpacing = readLetterSpacing(options.get('letterSpacing', None), engineProfile)
    language = getPreparationLanguage(engineProfile)
    if not isinstance(text, String):
        text = String(text)
    whiteSpace = options.get('whiteSpace', 'normal')
    analysis = analyzeText(text, engineProfile, whiteSpace, wordBreak, language)
    prepared = measureAnalysis(
        analysis,
        0,
        len(analysis['flags']),
        font,
        includeSegments,
        letterSpacing,
        engineProfile,
        language,
        True,
        None,
    )
    if not isinstance(prepared, PreparedText):
        prepared = PreparedText(prepared)
    return prepared


# Prepare text for layout. Segments the text, measures each segment via canvas,
# and stores the widths for fast relayout at any width. Call once per text block
# (e.g. when a comment first appears). The result is width-independent — the
# same PreparedText can be laid out at any maxWidth and lineHeight via layout().
def prepare(text, font, options=None):
    return _prepareInternal(text, font, False, options)


# Rich variant used by callers that need enough information to render the
# laid-out lines themselves.
def prepareWithSegments(text, font, options=None):
    prepared = _prepareInternal(text, font, True, options)
    kinds = []
    for flag in prepared['segmentFlags']:
        kinds.append(SEGMENT_KINDS[flag & KIND_BITS])
    prepared['kinds'] = kinds
    return prepared


# Layout prepared text at a given max width and caller-provided lineHeight.
# Pure arithmetic on cached widths — no canvas calls, no DOM reads, no string
# operations, no per-line allocations. Call on every resize.
def layout(prepared, maxWidth, lineHeight):
    lineCount = countPreparedLines(prepared, normalizeMaxWidth(maxWidth))
    return {'lineCount': lineCount, 'height': lineCount * lineHeight}


# Reported widths are clamped at zero wherever a line is built. A line's
# advance can be negative: the rest of a word after an emergency break can
# hold only invisible characters and the word's kerning with a following
# space, and letter spacing can be strongly negative. Line breaking keeps the
# signed advance.
def _createLayoutLine(prepared, width, startSegmentIndex, startGraphemeIndex, endSegmentIndex, endGraphemeIndex):
    return {
        'text': buildLineTextFromRange(
            prepared,
            startSegmentIndex,
            startGraphemeIndex,
            endSegmentIndex,
            endGraphemeIndex,
        ),
        'width': max(0, width),
        'start': {
            'segmentIndex': startSegmentIndex,
            'graphemeIndex': startGraphemeIndex,
        },
        'end': {
            'segmentIndex': endSegmentIndex,
            'graphemeIndex': endGraphemeIndex,
        },
    }


def _createLayoutLineRange(width, startSegmentIndex, startGraphemeIndex, endSegmentIndex, endGraphemeIndex):
    return {
        'width': max(0, width),
        'start': {
            'segmentIndex': startSegmentIndex,
            'graphemeIndex': startGraphemeIndex,
        },
        'end': {
            'segmentIndex': endSegmentIndex,
            'graphemeIndex': endGraphemeIndex,
        },
    }


def materializeLineRange(prepared, line):
    return _createLayoutLine(
        prepared,
        line['width'],
        line['start']['segmentIndex'],
        line['start']['graphemeIndex'],
        line['end']['segmentIndex'],
        line['end']['graphemeIndex'],
    )


# Batch low-level line-range pass. This is the non-materializing counterpart
# to layoutWithLines(), useful for shrinkwrap and other aggregate stats work.
# It, measureLineStats(), measureNaturalWidth() and layoutNextLineRange() return
# widths and cursors and no text, from the line-break data layout() reads, so they
# take a prepare() handle as well.
def walkLineRanges(prepared, maxWidth, onLine):
    def callback(width, startSegmentIndex, startGraphemeIndex, endSegmentIndex, endGraphemeIndex):
        onLine(_createLayoutLineRange(
            width,
            startSegmentIndex,
            startGraphemeIndex,
            endSegmentIndex,
            endGraphemeIndex,
        ))

    return walkPreparedLinesRaw(prepared, normalizeMaxWidth(maxWidth), callback)


def measureLineStats(prepared, maxWidth):
    stats = {'lineCount': 0, 'maxLineWidth': 0}
    walkPreparedLinesRaw(prepared, normalizeMaxWidth(maxWidth), None, stats)
    return stats


# Intrinsic-width helper for rich/userland layout work. This asks "how wide is
# the prepared text when container width is not the thing forcing wraps?".
# Explicit hard breaks still count, so this returns the widest forced line.
def measureNaturalWidth(prepared):
    return measureLineStats(prepared, float('inf'))['maxLineWidth']


def _stepNextLine(prepared, maxWidth, start, lineStart, lineEnd):
    lineEnd['segmentIndex'] = start['segmentIndex']
    lineEnd['graphemeIndex'] = start['graphemeIndex']
    if not normalizePreparedLineStart(prepared, lineEnd):
        return None

    lineStart['segmentIndex'] = lineEnd['segmentIndex']
    lineStart['graphemeIndex'] = lineEnd['graphemeIndex']
    width = stepPreparedLineGeometryFromStart(prepared, lineEnd, maxWidth)
    return None if width is None else max(0, width)


# The line streams take the width before the cursor, as layoutNextRichInlineLineRange()
# does, and start at the text's first line without one: pass each line's `end` back
# for the next.
def layoutNextLine(prepared, maxWidth, start=None):
    if start is None:
        start = {'segmentIndex': 0, 'graphemeIndex': 0}
    lineStart = {'segmentIndex': 0, 'graphemeIndex': 0}
    end = {'segmentIndex': 0, 'graphemeIndex': 0}
    width = _stepNextLine(prepared, maxWidth, start, lineStart, end)
    if width is None:
        return None

    return {
        'text': buildLineTextFromRange(
            prepared,
            lineStart['segmentIndex'],
            lineStart['graphemeIndex'],
            end['segmentIndex'],
            end['graphemeIndex'],
        ),
        'width': width,
        'start': lineStart,
        'end': end,
    }


def layoutNextLineRange(prepared, maxWidth, start=None):
    if start is None:
        start = {'segmentIndex': 0, 'graphemeIndex': 0}
    lineStart = {'segmentIndex': 0, 'graphemeIndex': 0}
    end = {'segmentIndex': 0, 'graphemeIndex': 0}
    width = _stepNextLine(prepared, maxWidth, start, lineStart, end)
    return None if width is None else {'width': width, 'start': lineStart, 'end': end}


# Rich layout API for callers that want the actual line contents and widths.
# Caller still supplies lineHeight at layout time. Mirrors layout()'s break
# decisions, but keeps extra per-line bookkeeping so it should stay off the
# resize hot path.
def layoutWithLines(prepared, maxWidth, lineHeight):
    lines = []

    def callback(width, startSegmentIndex, startGraphemeIndex, endSegmentIndex, endGraphemeIndex):
        lines.append(_createLayoutLine(
            prepared,
            width,
            startSegmentIndex,
            startGraphemeIndex,
            endSegmentIndex,
            endGraphemeIndex,
        ))

    lineCount = walkPreparedLinesRaw(prepared, normalizeMaxWidth(maxWidth), callback)
    return {'lineCount': lineCount, 'height': lineCount * lineHeight, 'lines': lines}


def clearCache():
    clearWordSegmenter()
    clearMeasurementCaches()
    clearLineTextCaches()


# Sets the language later preparation breaks and measures under in place of
# `<html lang>`, which a worker doesn't have; an empty one is a page's without a
# language. Prepared handles keep theirs.
def setLocale(locale=None):
    setLocaleLanguage(locale)
    clearCache()
