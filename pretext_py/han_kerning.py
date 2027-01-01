# Blink's HanKerning under the default text-spacing-trim: normal (han_kerning.cc/.h,
# han_kerning_char_type.h and shaping_line_breaker.cc at Chrome 153). Blink halts a fullwidth
# opening mark after an opening, middle, closing or narrow opening mark, and a closing mark
# before a closing, middle or narrow closing mark (HanKerning::ShouldKern and ShouldKernLast,
# han_kerning.h:164-174), reading the characters on both sides of each shaped range, except
# at a wrapped line start: text-spacing-trim: normal doesn't trim there
# (text_spacing_trim.h:31-34), and the line start is reshaped with is_line_start, which skips
# the character before it (shaping_line_breaker.cc:91-109, 307-324; harfbuzz_shaper.cc:1019-1030;
# han_kerning.cc:266). At a line end it halts a closing mark that doesn't otherwise fit, where
# a break follows it (shaping_line_breaker.cc:342-363). The scan gives none before a space, tab
# or line feed (text_break_iterator.cc:284-291), but under overflow-wrap: break-word a line that
# no break of the scan's fits is laid out again with a break after every grapheme (HandleOverflow,
# line_breaker.cc:4259-4263, 4617-4625), so there the halt applies before anything.
#
# Canvas applies the pair rules only inside what it shapes as one word: Blink's Canvas cuts a
# string before and after CJK ideographs and symbols and shapes each word alone
# (plain_text_node.cc:93-155, 377-400). So preparation adds the halts the page gives across
# segment boundaries and across those cuts. A segment's width leaves out the halt of its first
# character after the text before it, which a line start takes back, the halts of pairs it
# holds across a cut, such as `(「`, and the halt of its last character before the text after
# it; a line end can halt its last closing mark. Every character type and trim is read from
# Canvas once per font: in `cc` HanKerning halts exactly one of the two, so a character's trim
# is 2 W(c) - W(cc), and the types of dots, colons, semicolons and quotes follow their ink
# bounds under the page's Han script (han_kerning.cc:47-168, 400-535).
#
# Ported from chenglou/pretext @ 6ed1edd294698374ab2fb0d3eb36276527084879
# src/han-kerning.ts.

from . import unicode_properties
from .intl_segmenter_py import String
from .line_breaks import PUNCTUATION, hasProperty
from .measurement import getContext, getSegmentMetrics, zeros

OTHER = 0
OPEN = 1
CLOSE = 2
MIDDLE = 3
OPEN_NARROW = 4
CLOSE_NARROW = 5
DOT = 6
COLON = 7
SEMICOLON = 8
OPEN_QUOTE = 9
CLOSE_QUOTE = 10

# The flags byte's kind, and the bits getHanKerningTrims reads, from src/analysis.ts. The
# analysis module being ported does not promise the constants, so they are here with the
# upstream values.
TEXT = 0
KIND_BITS = 0x0F
UNBROKEN = 0x20


# Character::MaybeHanKerningOpenOrCloseFast (character.h:138-141): every fullwidth opening
# and closing mark and every quote is in these ranges.
def maybeHanKerns(c):
    return (c >= 0x2018 and c <= 0x301F) or (c >= 0xFF08 and c <= 0xFF60)


def textMayHanKern(text):
    if isinstance(text, str):
        text = String(text)
    for i in range(text.length):
        if maybeHanKerns(text.charCodeAt(i)):
            return True
    return False


# HanKerningCharType (character_property_data_generator.cc:143-167, han_kerning_char_type.h:17-44)
# of the code unit at `index`: the listed quotes, dots, colon, semicolon and middles, then Ps and Pe,
# fullwidth when in the CJK Symbols block or East_Asian_Width F.
def getStaticCharType(text, index):
    if isinstance(text, str):
        text = String(text)
    c = text.charCodeAt(index)
    if c == 0x2018 or c == 0x201C:
        return OPEN_QUOTE
    if c == 0x2019 or c == 0x201D:
        return CLOSE_QUOTE
    if c == 0x3001 or c == 0x3002 or c == 0xFF0C or c == 0xFF0E:
        return DOT
    if c == 0xFF1A:
        return COLON
    if c == 0xFF1B:
        return SEMICOLON
    if c == 0x00B7 or c == 0x2027 or c == 0x3000 or c == 0x30FB:
        return MIDDLE
    if c < 0x28 or not hasProperty(c, PUNCTUATION):
        return OTHER
    wide = ((c >= 0x3000 and c <= 0x303F) or (c >= 0xFF01 and c <= 0xFF60) or
            (c >= 0xFFE0 and c <= 0xFFE6))
    if unicode_properties.is_open_punctuation(c):
        return OPEN if wide else OPEN_NARROW
    if unicode_properties.is_close_punctuation(c):
        return CLOSE if wide else CLOSE_NARROW
    return OTHER


# CharTypeFromBounds (han_kerning.cc:48-73), horizontal, of c as HanKerning::FontData
# shapes it: under the locale's Han script (han_kerning.cc:462), where `locl` can move
# punctuation. Under zh-Hans, PingFang TC draws `。` in the left half of its em, and alone
# centered. Canvas shapes a CJK symbol next to 中 as Han, so its right edge comes from `中c`
# and its left edge from `c中`, where 中's ink covers neither. Curly quotes and U+FF1B are
# words of their own in Canvas (NextWordEndIndex) and are measured alone.
#
# `hasBounds` is false when the Canvas backend does not report ink bounds; getFontData then
# disables Han kerning, since the types can't be read.
def getTypeFromBounds(ctx, c, hanWidth):
    s = chr(c)
    if isCanvasCjkSymbol(c):
        after = ctx.measureText('\u4E2D' + s)
        advance = after['width'] - hanWidth
        if 'actualBoundingBoxRight' not in after:
            return {'advance': advance, 'type': OTHER, 'hasBounds': False}
        before = ctx.measureText(s + '\u4E2D')
        if 'actualBoundingBoxLeft' not in before:
            return {'advance': advance, 'type': OTHER, 'hasBounds': False}
        right = after['actualBoundingBoxRight'] - hanWidth
        left = -before['actualBoundingBoxLeft']
    else:
        metrics = ctx.measureText(s)
        advance = metrics['width']
        if 'actualBoundingBoxLeft' not in metrics or 'actualBoundingBoxRight' not in metrics:
            return {'advance': advance, 'type': OTHER, 'hasBounds': False}
        left = -metrics['actualBoundingBoxLeft']
        right = metrics['actualBoundingBoxRight']
    halfEm = advance / 2
    if right <= halfEm:
        type_ = CLOSE
    elif left >= halfEm:
        type_ = OPEN
    elif right - left <= halfEm and left >= halfEm / 2:
        type_ = MIDDLE
    else:
        type_ = OTHER
    return {'advance': advance, 'type': type_, 'hasBounds': True}


def getTrim(data, c, measurement):
    trim = data['trims'].get(c)
    if trim is None:
        one = chr(c)
        trim = (2 * getSegmentMetrics(one, measurement)['width'] -
                getSegmentMetrics(one + one, measurement)['width'])
        data['trims'][c] = trim
    return trim


# HanKerning::FontData (han_kerning.cc:400-535); null where the font that draws 「 has no halt.
def getFontData(measurement):
    if 'hanKerning' in measurement:
        return measurement['hanKerning']
    data = {'typeForDot': OTHER, 'typeForColon': OTHER, 'typeForSemicolon': OTHER,
            'quoteFullwidth': False, 'trims': {}}
    if getTrim(data, 0x300C, measurement) <= 1e-3:
        measurement['hanKerning'] = None
        return None
    hanWidth = getSegmentMetrics('\u4E2D', measurement)['width']
    ctx = getContext(measurement)
    glyphs = [getTypeFromBounds(ctx, c, hanWidth) for c in
              [0x3001, 0x3002, 0xFF0C, 0xFF0E, 0xFF1A, 0xFF1B, 0x201C, 0x2018, 0x201D, 0x2019]]
    for glyph in glyphs:
        if not glyph['hasBounds']:
            measurement['hanKerning'] = None
            return None

    # A group has one type only when its glyphs share the advance and the type (han_kerning.cc:88-135).
    def group(from_, to):
        for i in range(from_ + 1, to):
            if glyphs[i]['advance'] != glyphs[from_]['advance'] or glyphs[i]['type'] != glyphs[from_]['type']:
                return OTHER
        return glyphs[from_]['type']

    data['typeForDot'] = group(0, 4)
    data['typeForColon'] = glyphs[4]['type']
    data['typeForSemicolon'] = glyphs[5]['type']
    data['quoteFullwidth'] = group(6, 8) == OPEN and group(8, 10) == CLOSE
    measurement['hanKerning'] = data
    return data


# HanKerning::GetCharType (han_kerning.cc:142-168).
def getCharType(data, text, index):
    type_ = getStaticCharType(text, index)
    if type_ == DOT:
        return data['typeForDot']
    if type_ == COLON:
        return data['typeForColon']
    if type_ == SEMICOLON:
        return data['typeForSemicolon']
    if type_ == OPEN_QUOTE:
        return OPEN if data['quoteFullwidth'] else OPEN_NARROW
    if type_ == CLOSE_QUOTE:
        return CLOSE if data['quoteFullwidth'] else CLOSE_NARROW
    return type_


# HanKerning::ShouldKern and ShouldKernLast (han_kerning.h:164-174): the halted character of
# the pair (earlier, later), 1 for the later, -1 for the earlier, 0 for neither.
def haltedSide(earlier, later):
    if later == OPEN and (earlier == OPEN or earlier == MIDDLE or earlier == CLOSE or earlier == OPEN_NARROW):
        return 1
    if earlier == CLOSE and (later == CLOSE or later == MIDDLE or later == CLOSE_NARROW):
        return -1
    return 0


# Character::IsCjkIdeographOrSymbol (character_property_data.h:17-110) for the characters
# HanKerning types. Canvas starts a word where exactly one of two such characters is a CJK
# symbol (NextWordEndIndex, plain_text_node.cc:93-155): curly quotes, U+00B7, U+2027, U+FF1B
# and the narrow brackets aren't.
def isCanvasCjkSymbol(c):
    return ((c >= 0x3000 and c <= 0x30FF) or (c >= 0xFE30 and c <= 0xFE6F) or
            (c >= 0xFF00 and c <= 0xFFEF and c != 0xFF1B))


# The trims of an analysis' text segments, read from the characters before and after each. For a
# rich-inline item, those of its segments, [from, to) of its paragraph's analysis, in lists that
# start at `from`: Blink reads the character before a shaped run and the one after it from the
# paragraph's text, whatever items they are in, and types both by the font of the run it shapes
# (HanKerning::AppendFontFeatures, han_kerning.cc:242-243, 266-273, 288-294, 314-319), so a pair
# of marks an item start splits halts as in one text, each mark by its own item's font.
def getHanKerningTrims(measurement, analysis, from_, to):
    out = {'widthTrims': None, 'lineStartExtras': None, 'lineEndTrims': None,
           'overflowLineEndTrims': None}
    data = getFontData(measurement)
    if data is None:
        return out
    flags = analysis['flags']
    starts = analysis['starts']
    normalized = analysis['normalized']
    if isinstance(normalized, str):
        normalized = String(normalized)
    count = len(flags)

    def addWidthTrim(i, trim):
        if out['widthTrims'] is None:
            out['widthTrims'] = zeros(to - from_)
        out['widthTrims'][i - from_] = out['widthTrims'][i - from_] + trim

    for i in range(from_, to):
        if (flags[i] & KIND_BITS) != TEXT:
            continue
        start = starts[i]
        end = starts[i + 1] if i + 1 < count else normalized.length
        first = normalized.charCodeAt(start)
        if (i > 0 and maybeHanKerns(first) and
                haltedSide(getCharType(data, normalized, start - 1),
                           getCharType(data, normalized, start)) == 1):
            trim = getTrim(data, first, measurement)
            if out['lineStartExtras'] is None:
                out['lineStartExtras'] = zeros(to - from_)
            out['lineStartExtras'][i - from_] = trim
            addWidthTrim(i, trim)
        for k in range(start + 1, end):
            earlier = normalized.charCodeAt(k - 1)
            later = normalized.charCodeAt(k)
            if (not (maybeHanKerns(earlier) or maybeHanKerns(later)) or
                    isCanvasCjkSymbol(earlier) == isCanvasCjkSymbol(later)):
                continue
            side = haltedSide(getCharType(data, normalized, k - 1),
                              getCharType(data, normalized, k))
            if side != 0:
                addWidthTrim(i, getTrim(data, later if side == 1 else earlier, measurement))
        last = normalized.charCodeAt(end - 1)
        if not maybeHanKerns(last):
            continue
        # The text after it halts a closing mark wherever the line ends.
        atEnd = i + 1 == count
        if (not atEnd and
                haltedSide(getCharType(data, normalized, end - 1),
                           getCharType(data, normalized, end)) == -1):
            addWidthTrim(i, getTrim(data, last, measurement))
            continue
        # Character::MaybeHanKerningClose (character.h:131-133, character.cc:130-135). Blink then
        # halts the character whatever the font types it (han_kerning.cc:284-285, 312-313); the
        # port asks for a closing type, since only then does 2 W(c) - W(cc) measure the halt.
        lastType = getStaticCharType(normalized, end - 1)
        if ((lastType != CLOSE and lastType != CLOSE_QUOTE) or
                getCharType(data, normalized, end - 1) != CLOSE):
            continue
        # A break directly after the segment: text after a break, or the end of the text.
        if (atEnd or
                ((flags[i + 1] & KIND_BITS) == TEXT and (flags[i + 1] & UNBROKEN) == 0)):
            if out['lineEndTrims'] is None:
                out['lineEndTrims'] = zeros(to - from_)
            out['lineEndTrims'][i - from_] = getTrim(data, last, measurement)
        else:
            if out['overflowLineEndTrims'] is None:
                out['overflowLineEndTrims'] = zeros(to - from_)
            out['overflowLineEndTrims'][i - from_] = getTrim(data, last, measurement)
    return out
