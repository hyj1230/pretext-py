# Break opportunities as Firefox finds them: a port of how Gecko transforms a text node's
# white space, sets up its text run and breaks its words with nsLineBreaker over ICU4X's
# line iterator, with Firefox's baked line data and the Unicode properties Gecko reads,
# which scripts/generate-engine-break-data.ts writes to src/generated/engine-break-data.ts.
#
# Ported from chenglou/pretext @ 6ed1edd294698374ab2fb0d3eb36276527084879
# src/gecko-line-breaks.ts.

from .generated import engine_break_data as data
from .graphemes import findGraphemeEnds, isBidiControl
from .intl_segmenter_py import String
from .line_breaks import (
    BREAK as OPPORTUNITY,
    CLUSTER_START,
    DEFAULT_IGNORABLE,
    EMOJI,
    HANGUL,
    MARK,
    PUNCTUATION,
    SOFT_HYPHEN_BREAK,
    getBreakLanguage,
    getClass,
    hasProperty,
    getWordSegmenter,
    unpackClasses,
    unpackTable,
)

CH_SHY = 0x00ad


def _isSurrogatePair(a, b):
    return (a & 0xfc00) == 0xd800 and (b & 0xfc00) == 0xdc00


def _combine(a, b):
    return 0x10000 + ((a - 0xd800) << 10) + (b - 0xdc00)


# East_Asian_Width H (2), F (3) or W (5), and 0 for any other value, which the first East Asian
# segment break test unpacks (isEastAsianSegmentBreak).
eastAsianWidths = None


# --- Character classes ---

# nsUnicodeProperties.h:202-207, nsUnicodeProperties.cpp:130-138
def isClusterExtender(cp):
    return cp >= 0x0300 and (hasProperty(cp, MARK) or cp == 0x200c or cp == 0x200d or
                             (cp >= 0xff9e and cp <= 0xff9f) or
                             (cp >= 0x1f3fb and cp <= 0x1f3ff) or (cp >= 0xe0020 and cp <= 0xe007f))


# nsUnicodeProperties.h:211-214, nsUnicodeProperties.cpp:140-147
def isClusterExtenderExcludingJoiners(cp):
    return cp >= 0x0300 and (hasProperty(cp, MARK) or (cp >= 0xff9e and cp <= 0xff9f) or
                             (cp >= 0x1f3fb and cp <= 0x1f3ff) or (cp >= 0xe0020 and cp <= 0xe007f))


# UnicodeProperties.h:205-218
def isEastAsianWidthFHWExcludingEmoji(widths, cp):
    width = getClass(widths, cp)
    return width == 2 or width == 3 or (width == 5 and not hasProperty(cp, EMOJI))


# nsUnicharUtils.cpp:500-504
def isSegmentBreakSkipChar(widths, cp):
    return isEastAsianWidthFHWExcludingEmoji(widths, cp) and not hasProperty(cp, HANGUL) and cp != 0x20a9


# nsUnicharUtils.cpp:506-527, with UnicodeProperties.h:187-199
def isEastAsianPunctuation(widths, cp):
    return getClass(widths, cp) != 0 and ((hasProperty(cp, PUNCTUATION) and cp != 0x20a9) or
                                          cp == 0xff5e or cp == 0x3000)


# gfxFontGroup::IsInvalidChar(char16_t), gfxTextRun.h:975-992. Below U+0100 it answers as
# IsInvalidChar(uint8_t), gfxTextRun.h:971-973.
def isInvalidChar(ch):
    if ch >= 0x20 and ch < 0x7f:
        return False
    if ch <= 0x9f:
        return True
    return (((ch & 0xff00) == 0x2000 and
             (ch == 0x200b or ch == 0x2028 or ch == 0x2029 or ch == 0x2060)) or
            ch == 0xfeff or isBidiControl(ch))


# --- 1. TransformText (nsTextFrameUtils.cpp:84-401) ---

# Whether the text run leaves out a bidi control, which only 16-bit text does (IsDiscardable), is
# noted as it leaves them out, as IsDiscardable notes a soft hyphen (HasShy): testing the text for
# one before the scan costs every text a pass (RESEARCH.md, Keeping Work Bounded). `leftOut` is
# GeckoLineBreaks'.


# IsDiscardable, nsTextFrameUtils.cpp:32-49
def isDiscardable(ch, is8bit):
    return ch == CH_SHY or (not is8bit and isBidiControl(ch))


def _isSpaceOrTab(ch):
    return ch == 0x20 or ch == 0x09


# IsSpaceOrTabOrSegmentBreak, nsTextFrameUtils.cpp:51-57: a white-space run's white space, which a CR or FF isn't.
def isSpaceOrTabOrSegmentBreak(ch):
    return ch == 0x20 or ch == 0x09 or ch == 0x0a


# IsSpaceCombiningSequenceTail(const char16_t*, int32_t), nsTextFrameUtils.cpp:24-30, on code units.
def isSpaceCombiningSequenceTail(text, from_):
    if isinstance(text, str):
        text = String(text)
    i = from_
    while i < text.length:
        ch = text.charCodeAt(i)
        if isClusterExtenderExcludingJoiners(ch):
            return True
        if not isBidiControl(ch):
            return False
        i += 1
    return False


# aLangIsJapaneseOrChinese, nsTextFrameUtils.cpp:273-285, which takes only `-` after the subtag.
def isJapaneseOrChinese(language):
    breakLanguage = getBreakLanguage(language)
    if language is not None and not isinstance(language, String):
        language = String(language)
    return (breakLanguage == 'ja' or breakLanguage == 'zh') and language.charCodeAt(2) != 0x5f


# Gecko's East Asian test for the white-space run [start, end) (TransformWhiteSpaces,
# nsTextFrameUtils.cpp:120-150): the code points before and after it, past default-ignorable
# ones, both segment-break skip characters, or on a `ja` or `zh` page either one East Asian
# punctuation. Only an interior run qualifies.
def isEastAsianSegmentBreak(text, start, end, japaneseOrChinese):
    global eastAsianWidths
    if isinstance(text, str):
        text = String(text)
    if start == 0 or end >= text.length:
        return False
    if eastAsianWidths is None:
        eastAsianWidths = unpackClasses('gecko/east_asian_width')
    widths = eastAsianWidths
    pos = start
    while True:
        low = text.charCodeAt(pos - 1)
        high = text.charCodeAt(pos - 2) if pos > 1 else 0
        if _isSurrogatePair(high, low):
            before = _combine(high, low)
            pos -= 2
        else:
            before = low
            pos -= 1
        if not (hasProperty(before, DEFAULT_IGNORABLE) and pos > 0):
            break
    pos = end
    while True:
        after = text.codePointAt(pos)
        pos += 2 if after > 0xffff else 1
        if not (hasProperty(after, DEFAULT_IGNORABLE) and pos < text.length):
            break
    return ((isSegmentBreakSkipChar(widths, before) and isSegmentBreakSkipChar(widths, after)) or
            (japaneseOrChinese and (isEastAsianPunctuation(widths, before) or
                                    isEastAsianPunctuation(widths, after))))


# The scan transforms a text node's text as one text frame's. Firefox transforms a frame at a
# time, each from the white-space state the frame before it left (mNextRunContextInfo,
# nsTextFrame.cpp:2515-2518), and bidi resolution splits a text node into a frame for each level
# run (nsBidiPresUtils.cpp:1037-1053). A frame that starts at a character the text run drops ends
# the white-space run there (nsTextFrameUtils.cpp:370-379), and a line's start trims the white
# space a frame starts with while the line holds nothing (nsTextFrame.cpp:10904-10944). A
# dropped character starts a frame only where it is a bidi control that starts a level run, and
# whether one does turns on the paragraph's direction, which Pretext doesn't take: after a
# space, U+200F between Latin words starts one in a left-to-right paragraph and none in a
# right-to-left one, and U+200E between Hebrew words the other way around. So a white-space run
# reads through every character the text run drops. That is Firefox's run wherever the control
# keeps the level of the white space before it, as a mark of the paragraph's own direction does
# outside an embedding or isolate; ENGINE_FOLLOWUPS.md, White space and controls, has the rest.
# A rich-inline paragraph's items are text frames too: `frameStarts` has where each starts in the
# input, in order, or is null for one text. A white-space run goes on from one frame into white
# space that starts the next (INCOMING_WHITESPACE, :286, :382-386), whose own scan ends with its
# frame, and a dropped character that starts a frame ends it, as it follows no white space in
# that frame. In 16px Arial at 56px Firefox fits `see this` of items `see`, ` \u00AD`,
# ` this word` on a 55.15px line, and not of `see `, `\u00AD `, `this word`, whose text in one node
# it fits.
def transformText(input_, is8bit, preserveWhiteSpace, frameStarts):
    len_ = input_.length
    # The source index of each kept unit.
    orig = [0] * len_
    skipped = [0] * len_
    leftOut = None
    n = 0
    dropsBidiControl = False
    if preserveWhiteSpace:
        # COMPRESS_NONE, nsTextFrameUtils.cpp:222-271
        for i in range(len_):
            ch = input_.charCodeAt(i)
            if not isDiscardable(ch, is8bit):
                orig[n] = i
                n += 1
            else:
                skipped[i] = 1
                dropsBidiControl = dropsBidiControl or ch != CH_SHY
    else:
        # COMPRESS_WHITESPACE_NEWLINE, :272-387
        inWhitespace = False
        i = 0
        # Where the frame a white-space run starts in ends, the next frame start past the run's start:
        # the input's end for one text. Only a run reads it, so it is found where one starts.
        frame = 0
        frameEnd = len_ if frameStarts is None else 0
        while i < len_:
            ch = input_.charCodeAt(i)
            if not isSpaceOrTabOrSegmentBreak(ch) and not isDiscardable(ch, is8bit):
                # A CR or FF is no white space to TransformText (:51-57), so it ends a white-space run and
                # stays in the text run, which gives it no glyph and no advance: it skips a control
                # character it doesn't draw as a hexbox, which is never CR and, in release and beta builds,
                # no other one either (gfxFont::SplitAndInitTextRun, gfxFont.cpp:3620-3627 and :3874-3892;
                # layout.css.control-characters.visible, StaticPrefList.yaml:10926-10929). Every Canvas
                # measures it as a space (Firefox's: CanvasRenderingContext2D.cpp:4634-4637), so a layout
                # of the source leaves it out. Kept as a control of no advance, as the profile keeps the
                # other controls Firefox hides (hidesControlCharacters), it is text at a line's edges,
                # where Firefox trims it, and takes text with CRLF off the simple line walk (RESEARCH.md,
                # Dead Ends). A CR right before a line feed needs no mark: the run that starts there keeps
                # that line feed, and the CR, a breakable space to the scan too, collapses into it.
                if ch == 0x0c or (ch == 0x0d and input_.charCodeAt(i + 1) != 0x0a):
                    if leftOut is None:
                        leftOut = [0] * len_
                    leftOut[i] = 1
                orig[n] = i
                n += 1
                inWhitespace = False
                i += 1
                continue
            if isSpaceOrTabOrSegmentBreak(ch):
                if i >= frameEnd:
                    while frame < len(frameStarts) and frameStarts[frame] <= i:
                        frame += 1
                    frameEnd = frameStarts[frame] if frame < len(frameStarts) else len_
                keepLastSpace = False
                hasSegmentBreak = ch == 0x0a
                trailingDiscardables = 0
                # How many characters the run holds that the text run drops.
                dropped = 0
                # A run that goes on from the frame before, after the characters that frame's run dropped at
                # its end, leaves out white space that doesn't touch the unit the run kept.
                goesOnPastDropped = inWhitespace and i > 0 and isDiscardable(input_.charCodeAt(i - 1), is8bit)
                j = i + 1
                while j < frameEnd:
                    c = input_.charCodeAt(j)
                    if c == 0x0a:
                        hasSegmentBreak = True
                    elif isDiscardable(c, is8bit):
                        dropped += 1
                    elif not _isSpaceOrTab(c):
                        break
                    j += 1
                while isDiscardable(input_.charCodeAt(j - 1), is8bit):
                    j -= 1
                    trailingDiscardables += 1
                if (not is8bit and input_.charCodeAt(j - 1) == 0x20 and j < frameEnd and
                        isSpaceCombiningSequenceTail(input_, j)):
                    keepLastSpace = True
                    j -= 1
                # TransformWhiteSpaces over [i, j), :84-209. The runs it deletes whole, next to a ZWSP or
                # between East Asian characters (:120-150), are gone already (removeSkippableSegmentBreaks in
                # src/analysis.ts), so a run keeps one space. A space or tab in a run with a segment break
                # goes (:152-162), and the run's first segment break stays as a space (:181-193).
                for k in range(i, j):
                    c = input_.charCodeAt(k)
                    if isDiscardable(c, is8bit):
                        skipped[k] = 1
                        dropsBidiControl = dropsBidiControl or c != CH_SHY
                    elif inWhitespace or (hasSegmentBreak and _isSpaceOrTab(c)):
                        skipped[k] = 1
                        # Where the run reads through a dropped character, white space it leaves out may not
                        # touch the unit it keeps, so collapsing adjacent white space wouldn't drop it.
                        if dropped > trailingDiscardables or goesOnPastDropped:
                            if leftOut is None:
                                leftOut = [0] * len_
                            leftOut[k] = 1
                    else:
                        orig[n] = k
                        n += 1
                        inWhitespace = True
                if keepLastSpace:
                    orig[n] = j
                    n += 1
                    j += 1
                for _k in range(trailingDiscardables):
                    dropsBidiControl = dropsBidiControl or input_.charCodeAt(j) != CH_SHY
                    skipped[j] = 1
                    j += 1
                i = j
                continue
            skipped[i] = 1  # :370-379
            dropsBidiControl = dropsBidiControl or ch != CH_SHY
            inWhitespace = False
            i += 1
    # The kept units, as slices of the input where they run unchanged: in collapsed white space, a kept
    # tab or segment break becomes a space.
    text = String('')
    sliceStart = 0
    sliceEnd = 0
    for k in range(n):
        i = orig[k]
        ch = input_.charCodeAt(i)
        if not preserveWhiteSpace and (ch == 0x09 or ch == 0x0a):
            text = text + input_.slice(sliceStart, sliceEnd) + ' '
            sliceStart = i + 1
            sliceEnd = i + 1
        elif i != sliceEnd:
            text = text + input_.slice(sliceStart, sliceEnd)
            sliceStart = i
            sliceEnd = i + 1
        else:
            sliceEnd += 1
    text = text + input_.slice(sliceStart, sliceEnd)
    return {'text': text, 'orig': orig[:n], 'skipped': skipped, 'leftOut': leftOut,
            'dropsBidiControl': dropsBidiControl}


# IsTrimmableSpace, nsTextFrame.cpp:921-942, in normal white space.
def isTrimmableSpace(source, pos, is8bit):
    ch = source.charCodeAt(pos)
    if ch == 0x20 or ch == 0x1680:
        return is8bit or not isSpaceCombiningSequenceTail(source, pos + 1)
    if ch == 0x0a or ch == 0x09 or ch == 0x0d or ch == 0x0c:
        return True
    return False


# HasCompressedLeadingWhitespace, nsTextFrame.cpp:2869-2887
def hasCompressedLeadingWhitespace(source, skipped, is8bit, preserveWhiteSpace):
    if preserveWhiteSpace or skipped[0] == 0:
        return False
    for k in range(source.length):
        if skipped[k] != 1:
            break
        if isTrimmableSpace(source, k, is8bit):
            return True
    return False


# --- 2. Text-run glyph records (gfxTextRun.cpp, gfxFont.cpp) ---
#
# Only the facts SetPotentialLineBreaks reads are recorded: which positions start a cluster and
# which are spaces. Every position belongs to one shaped word, space or invalid character.


# CompressedGlyph::MakeComplex(false, true), gfxFont.cpp:716
def extendCluster(g, i):
    g['clusterStart'][i] = 0
    g['isSpace'][i] = 0


# gfxShapedText::SetupClusterBoundaries(uint32_t, const char16_t*, uint32_t), gfxFont.cpp:708-769,
# for one shaped word, without the emergency wraps after hyphens. GraphemeClusterBreakIteratorUtf16
# reads the word alone (intl/lwbrk/Segmenter.cpp:174-187). Below U+0300 only CR and LF share a
# cluster, which the generator checks, and words hold neither, so a word of such units has a
# cluster at every unit. `ends` has room for the word's clusters.
def setupClusterBoundaries(g, text, from_, to, graphemeTable, ends):
    ch0 = text.charCodeAt(from_)
    if to - from_ > 1 and _isSurrogatePair(ch0, text.charCodeAt(from_ + 1)):
        ch0 = _combine(ch0, text.charCodeAt(from_ + 1))
    if isClusterExtender(ch0):
        extendCluster(g, from_)
    low = from_
    while low < to and text.charCodeAt(low) < 0x300:
        low += 1
    count = 0 if low == to else findGraphemeEnds(graphemeTable, text, from_, to, ends)
    k = 0
    pos = from_
    while pos < to:
        ch = text.charCodeAt(pos)
        if ch == 0x20 or ch == 0x3000:
            g['isSpace'][pos] = 1
        elif ch == 0x09af and pos > from_ and text.charCodeAt(pos - 1) == 0x09cd:
            extendCluster(g, pos)  # BENGALI_YA after BENGALI_VIRAMA
        end = pos + 1 if count == 0 else ends[k]
        pos += 1
        while pos < end:
            extendCluster(g, pos)
            pos += 1
        k += 1


# gfxFont::SplitAndInitTextRun, gfxFont.cpp:3707-3900: sets up the shaped words of the text run. A
# word ends at a space or NBSP before no cluster extender (IsBoundarySpace, :3317-3330) or at an
# invalid character (:3778-3790). A space glyph (SetSpaceGlyphIfSimple, gfxTextRun.cpp:1612-1619)
# only sets isSpace, and an invalid character (:3877-3892) keeps a zero record. Below U+0100,
# IsBoundarySpace and SetupClusterBoundaries(uint8_t) (gfxFont.cpp:771-795) answer as the char16_t
# versions, so 8-bit text and 8-bit words take the char16_t path, at any word length (:3569-3577,
# :3817-3821).
def splitAndInitTextRun(g, text, graphemeTable, ends):
    end_ = text.length
    wordStart = 0
    for i in range(end_):
        ch = text.charCodeAt(i)
        boundary = ((ch == 0x20 or ch == 0xa0) and
                    not (i + 1 < end_ and isClusterExtender(text.charCodeAt(i + 1))))
        if not boundary and not isInvalidChar(ch):
            continue
        if i > wordStart:
            setupClusterBoundaries(g, text, wordStart, i, graphemeTable, ends)
        if ch == 0x20:
            g['isSpace'][i] = 1
        wordStart = i + 1
    if end_ > wordStart:
        setupClusterBoundaries(g, text, wordStart, end_, graphemeTable, ends)


# --- 3. ICU4X 2.1.2's line iterator for one word (icu_segmenter src/line.rs) ---

# Firefox's line data, which the first scan unpacks (getGeckoLineBreaks).
lineData = None


# The Line_Break value, with error value 0 above U+10FFFF.
def getLineBreakClass(line, c):
    return 0 if c > 0x10ffff else getClass(line['classes'], c)


# Line_Break property values of the data (line.rs:18-128).
AI = 1
AL = 3
BK = 10
CJ = 12
CM = 14
CR = 16
H2 = 21
H3 = 22
HY = 24
ID = 25
JL = 29
JT = 30
JV = 31
LF = 32
NL = 33
NU = 35
SA = 46
SP = 47
ZW = 53
ZWJ = 54
# BreakState bytes (provider/mod.rs:288-310).
BREAK = 253
NO_MATCH = 254
KEEP = 255
INTERMEDIATE = 120


# LanguageIteratorUtf16 (complex/language.rs:17-45, 78-102) reads single code units: Thai, Lao,
# Burmese, Khmer, or 0 for Unknown, and Chinese and Japanese, for which the LSTM segmenter has no
# model (complex/mod.rs:161-180).
def getComplexLanguage(u):
    if u >= 0xe01 and u <= 0xe7f:
        return 1
    if u >= 0xe80 and u <= 0xeff:
        return 2
    if ((u >= 0x1000 and u <= 0x109f) or (u >= 0xa9e0 and u <= 0xa9ff) or
            (u >= 0xaa60 and u <= 0xaa7f)):
        return 3
    if (u >= 0x1780 and u <= 0x17ff) or (u >= 0x19e0 and u <= 0x19ff):
        return 4
    return 0


# complex_language_segment_utf16 (complex/mod.rs:135-156): splits a run of SA code units by
# language, and Intl.Segmenter words supply boundaries inside each Thai, Lao, Burmese and Khmer
# slice. Every slice reports its end; other languages report nothing else (:149-151).
def segmentComplex(units):
    result = []
    i = 0
    while i < len(units):
        language = getComplexLanguage(units[i])
        j = i + 1
        while j < len(units) and getComplexLanguage(units[j]) == language:
            j += 1
        if language != 0:
            slice_ = String('')
            k = i
            while k < j:
                slice_ = slice_ + String.fromCharCode(*units[k:min(j, k + 4096)])
                k += 4096
            for part in getWordSegmenter().segment(slice_):
                if part['index'] > 0:
                    result.append(i + part['index'])
        result.append(j)
        i = j
    return result


# KeepAll pairs (line.rs:901-907).
def isKeepAllLetter(p):
    return (p == AI or p == AL or p == ID or p == NU or p == HY or p == H2 or p == H3 or
            p == JL or p == JV or p == JT or p == CJ)


# Utf16Indices::next (indices.rs:58-83): the code point at text[i], in a pair that ends before `end`,
# or an unpaired surrogate as a code point of its own.
def readCodePoint(text, i, end):
    c = text.charCodeAt(i)
    if (c & 0xfc00) == 0xd800 and i + 1 < end:
        next_ = text.charCodeAt(i + 1)
        if (next_ & 0xfc00) == 0xdc00:
            return ((c & 0x3ff) << 10) + (next_ & 0x3ff) + 0x10000
    return c


# LineBreakIterator (line.rs:820-1130) over the word text[start, end), drained: state[start + p] = 1
# at each break p inside the word that Iterator::next returns (:833-1067), which starts at the
# word's first code point after the break at 0 and stops at the word's end. The position is
# Utf16Indices' front_offset and current_pos_data (:821-823): `pos` is the current code point's
# offset in the word, `cp` its code point and `front` the next one's offset, and `pos` reaches
# the word's length past its end.
def markWordBreaks(line, text, start, end, keepAll, state):
    states = line['states']
    len_ = end - start
    pos = 0
    cp = readCodePoint(text, start, end)
    front = 2 if cp > 0xffff else 1
    # Break points cached by a complex-script run, each less `cacheOffset`, from `cacheAt`.
    cache = []
    cacheAt = 0
    cacheOffset = 0

    while True:
        # Break points cached by a complex-script run (:840-855).
        if cacheAt < len(cache):
            firstPos = cache[cacheAt] - cacheOffset
            cacheAt += 1
            i = 0
            while i != firstPos:
                i += 2 if cp > 0xffff else 1  # Utf16::char_len (rule_segmenter.rs:335-341)
                pos = front
                if pos >= len_:
                    return
                cp = readCodePoint(text, start + pos, end)
                front += 2 if cp > 0xffff else 1
            cacheOffset += i
            state[start + pos] = 1
            continue

        lb9Left = -1  # (:858)
        lb8aAfterLb9 = False  # (:861)
        while True:  # outer:
            outer_continue = False
            outer_break = False
            leftCodepoint = cp
            leftProp = lb9Left if lb9Left >= 0 else getLineBreakClass(line, leftCodepoint)
            afterZwj = lb8aAfterLb9 or (lb9Left < 0 and leftProp == ZWJ)
            pos = front
            if pos >= len_:
                return
            cp = readCodePoint(text, start + pos, end)
            front += 2 if cp > 0xffff else 1
            rightProp = getLineBreakClass(line, cp)

            # LB9 (:878-893)
            if ((rightProp == CM or rightProp == ZWJ) and leftProp != BK and leftProp != CR and
                    leftProp != LF and leftProp != NL and leftProp != SP and leftProp != ZW):
                lb9Left = leftProp
                lb8aAfterLb9 = rightProp == ZWJ
                continue
            lb9Left = -1
            lb8aAfterLb9 = False

            # CSS word-break (:896-909)
            if keepAll and isKeepAllLetter(leftProp) and isKeepAllLetter(rightProp):
                continue

            # Complex scripts (:941-950), Utf16 line_handle_complex_language (:1263-1316), which counts
            # code points one unit each: they are truncated to u16 there.
            if getLineBreakClass(line, leftCodepoint) == SA and rightProp == SA:
                units = [leftCodepoint & 0xffff]
                p = pos
                c = cp
                while True:
                    units.append(c & 0xffff)
                    p += 2 if c > 0xffff else 1
                    if p >= len_:
                        break
                    c = readCodePoint(text, start + p, end)
                    if getLineBreakClass(line, c) != SA:
                        break
                cache = segmentComplex(units)
                cacheAt = 1
                i = 1
                while i != cache[0]:
                    i += 1
                    pos = front
                    if pos >= len_:
                        return
                    cp = readCodePoint(text, start + pos, end)
                    front += 2 if cp > 0xffff else 1
                cacheOffset = i
                break

            breakState = states[leftProp * data.geckoLinePropertyCount + rightProp]  # (:702-706, 953)
            if breakState == BREAK or breakState == NO_MATCH:
                if afterZwj:
                    continue
                break
            if breakState == KEEP:
                continue

            index = breakState - INTERMEDIATE if breakState >= INTERMEDIATE else breakState
            prevFront = front
            prevPos = pos
            prevCp = cp
            previousIsAfterZwj = afterZwj
            leftPropPreLb9 = rightProp
            # (:976-981), where lb8a_after_lb9 is false once LB9 has passed.
            isIntermediateRuleNoMatch = index > data.geckoLineLastCodepointProperty

            while True:  # for (;;) inner
                innerAfterZwj = leftPropPreLb9 == ZWJ
                previousBreakStateIsCpProp = index <= data.geckoLineLastCodepointProperty
                pos = front
                if pos >= len_:  # (:990-1007)
                    if states[index * data.geckoLinePropertyCount + data.geckoLineEotProperty] != NO_MATCH:
                        return
                    front = prevFront
                    pos = prevPos
                    cp = prevCp
                    if previousIsAfterZwj:
                        outer_continue = True
                    else:
                        outer_break = True
                    break
                cp = readCodePoint(text, start + pos, end)
                front += 2 if cp > 0xffff else 1
                prop = getLineBreakClass(line, cp)

                if ((prop == CM or prop == ZWJ) and leftPropPreLb9 != BK and leftPropPreLb9 != CR and
                        leftPropPreLb9 != LF and leftPropPreLb9 != NL and leftPropPreLb9 != SP and
                        leftPropPreLb9 != ZW):  # (:1009-1019)
                    leftPropPreLb9 = prop
                    continue

                next_ = states[index * data.geckoLinePropertyCount + prop]  # (:1021-1061)
                if next_ == KEEP:
                    outer_continue = True
                    break
                if next_ == NO_MATCH:
                    front = prevFront
                    pos = prevPos
                    cp = prevCp
                    if innerAfterZwj:
                        if isIntermediateRuleNoMatch and not previousIsAfterZwj:
                            outer_break = True
                        else:
                            outer_continue = True
                        break
                    if previousIsAfterZwj:
                        outer_continue = True
                    else:
                        outer_break = True
                    break
                if next_ == BREAK:
                    if innerAfterZwj:
                        outer_continue = True
                    else:
                        outer_break = True
                    break
                if next_ >= INTERMEDIATE:
                    index = next_ - INTERMEDIATE
                    prevFront = front
                    prevPos = pos
                    prevCp = cp
                    previousIsAfterZwj = innerAfterZwj
                else:
                    index = next_
                    if previousBreakStateIsCpProp:
                        prevFront = front
                        prevPos = pos
                        prevCp = cp
                        previousIsAfterZwj = innerAfterZwj
                leftPropPreLb9 = prop
            if outer_continue:
                continue
            if outer_break:
                break
        state[start + pos] = 1


# --- 4. nsLineBreaker (dom/base/nsLineBreaker.cpp) ---

# kNonBreakableASCII, nsLineBreaker.cpp:33-48
NON_BREAKABLE_ASCII = [
    0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 0, 1, 0, 1, 0,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 1, 1,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 1, 0,
]


# The break states of one text node: nsLineBreaker::AppendText with flags 0 while no word is
# buffered (16-bit :235-400, 8-bit :505-650), after AppendInvisibleWhitespace when leading white
# space was compressed (nsTextFrame.cpp:2978-2981, nsLineBreaker.cpp:695-708), then the last
# word's FlushCurrentWord from Reset (nsLineBreaker.cpp:134-226, 710-720). Each word of more than
# ASCII letters goes to LineBreaker::ComputeBreakPositions (intl/lwbrk/LineBreaker.cpp:112-194),
# which keeps the state before its first unit (AutoRestore, :342, :604; skipSet = 1, :200-206).
def getBreakStates(line, text, is8bit, afterLeadingWhitespace, keepAll):
    len_ = text.length
    state = [0] * len_
    afterBreakableSpace = afterLeadingWhitespace
    wordStart = 0
    wordMightBeBreakable = False
    for offset in range(len_ + 1):
        ch = text.charCodeAt(offset) if offset < len_ else -1
        # nsLineBreaker::IsSegmentSpace, nsLineBreaker.h:260-264
        isSpace = ch == 0x20 or ch == 0x09 or ch == 0x0d
        if afterBreakableSpace and not isSpace and ch >= 0:
            state[offset] = 1
        afterBreakableSpace = isSpace
        if ch >= 0 and not isSpace and (is8bit or ch != 0x0a):  # :332, :595
            # IsNonBreakableChar, nsLineBreaker.cpp:50-56
            if not (ch >= 0x20 and ch <= 0x7f and NON_BREAKABLE_ASCII[ch - 0x20] == 1):
                wordMightBeBreakable = True
            continue
        if offset > wordStart and wordMightBeBreakable:
            markWordBreaks(line, text, wordStart, offset, keepAll, state)
        wordMightBeBreakable = False
        wordStart = offset + 1
    return state


# Where a line may start in a text node's source, after the segment break transformation that
# removeSkippableSegmentBreaks applies: a BREAK at flags[i] for 0 < i < source.length, at a normal
# break (FLAG_BREAK_TYPE_NORMAL) or after a soft hyphen. gfxTextRun::SetPotentialLineBreaks
# (gfxTextRun.cpp:210-236) keeps a break only at a cluster start or after a space. A normal break
# right after a soft hyphen adds SOFT_HYPHEN_BREAK: BreakAndMeasureText takes it as the normal
# break, which neither fits nor draws a hyphen (gfxTextRun.cpp:1053-1063). A CLUSTER_START marks
# where a cluster starts without a break, where only break-word can wrap (gfxTextRun.cpp:1068-1074).
# The breaks, whether the text run left out a bidi control, and 1 at each unit that a layout of
# the source leaves out where collapsing each run of adjacent white space wouldn't, or null where
# there is none: white space the text run collapsed in a run that read past a character it drops,
# and, in normal white space, an FF or a CR that no line feed follows, which the text run keeps
# with no advance (transformText).
def getGeckoLineBreaks(source, preserveWhiteSpace, keepAll, graphemeTable, frameStarts=None):
    global lineData
    if isinstance(source, str):
        source = String(source)
    len_ = source.length
    flags = [0] * (len_ + 1)
    if len_ == 0:
        return {'breaks': flags, 'leftOut': None, 'dropsBidiControl': False}
    is8bit = True
    i = 0
    while i < len_ and is8bit:
        is8bit = source.charCodeAt(i) < 0x100
        i += 1
    # CharacterDataBuffer::SetTo stores 1b text when every unit is below 256 (CharacterDataBuffer.cpp:235-286).
    tr = transformText(source, is8bit, preserveWhiteSpace, frameStarts)
    n = tr['text'].length
    if n == 0:
        return {'breaks': flags, 'leftOut': None, 'dropsBidiControl': tr['dropsBidiControl']}

    # The text run is built before the break sinks are set up (nsTextFrame.cpp:2860-2864), in one
    # piece: Firefox splits it where the bidi level changes, which the scan leaves out (above).
    g = {'clusterStart': [1] * n, 'isSpace': [0] * n}
    splitAndInitTextRun(g, tr['text'], graphemeTable, [0] * n)

    if lineData is None:
        lineData = {'classes': unpackClasses('gecko/line'),
                    'states': unpackTable(data.geckoLineBreakStatesPacked)}
    line = lineData
    state = getBreakStates(line, tr['text'], is8bit,
                           hasCompressedLeadingWhitespace(source, tr['skipped'], is8bit,
                                                          preserveWhiteSpace),
                           keepAll)
    for t in range(1, n):
        rawPos = tr['orig'][t]
        normal = state[t] == 1 and (g['clusterStart'][t] == 1 or g['isSpace'][t - 1] == 1)
        afterSoftHyphen = (tr['skipped'][rawPos - 1] == 1 and
                           source.charCodeAt(rawPos - 1) == CH_SHY)
        if normal or afterSoftHyphen:
            flags[rawPos] = (OPPORTUNITY | SOFT_HYPHEN_BREAK) if normal and afterSoftHyphen else OPPORTUNITY
        elif g['clusterStart'][t] == 1:
            flags[rawPos] = CLUSTER_START
    return {'breaks': flags, 'leftOut': tr['leftOut'], 'dropsBidiControl': tr['dropsBidiControl']}
