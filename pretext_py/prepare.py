# Preparation's measurement phase: each segment of a text analysis measured in a font, with
# the facts the line walkers read at a line's edges. layout.py and rich-inline.py prepare
# through it, as they walk through line-break.py.
#
# Ported from chenglou/pretext @ 6ed1edd294698374ab2fb0d3eb36276527084879 src/prepare.ts.
# Text is read through the vendored UTF-16 String helper, as upstream's JS strings are;
# analysis, the engine profile, FontMeasurement/SegmentMetrics and the paragraph lists
# are plain dicts/lists.

import math
import re

from . import unicode_properties
from .analysis import (
    CONTROL,
    DROPPED,
    HARD_BREAK,
    KIND_BITS,
    ONE_CLUSTER,
    PRESERVED_SPACE,
    SOFT_HYPHEN,
    SPACE,
    SPACED,
    TAB,
    TEXT,
    UNBROKEN,
    ZERO_WIDTH_BREAK,
    ZERO_WIDTH_GLUE,
)
from .generated.engine_break_data import scriptClassFacts
from .graphemes import findGraphemeEnds
from .han_kerning import getHanKerningTrims, textMayHanKern
from .intl_segmenter_py import String
from .line_breaks import DEFAULT_IGNORABLE, getClass, hasProperty, unpackClasses
from .measurement import (
    getCorrectedSegmentWidth,
    getEmojiCorrection,
    getExtraSpacings,
    getFollowingSpaceMetrics,
    getFontKanaKerning,
    getFontMeasurement,
    getFontSpaceKerning,
    getHyphenText,
    getKanaKerning,
    getSegmentFit,
    getSegmentMetrics,
    getSpaceKerning,
    getSpaceWidth,
    getTextWidth,
    kanaPairRe,
    noExtraSpacings,
    noSpaceKerning,
    textMayContainEmoji,
    zeros,
)
from .prepared import PreparedText


def _txt(value):
    if isinstance(value, String):
        return value
    return String(value)


# Text and spaces take letter spacing after each grapheme; a ZWSP takes none.
def countRenderedSpacingGraphemes(text, kind, graphemeTable):
    if kind == ZERO_WIDTH_BREAK:
        return 0
    return findGraphemeEnds(graphemeTable, text, 0, text.length, None)


def addInternalLetterSpacing(width, graphemeCount, letterSpacing):
    if graphemeCount > 1:
        return width + (graphemeCount - 1) * letterSpacing
    return width


# Code points that WebKit's FontCascade::characterRangeCodePath sends to the
# complex text path, stored as start/end pairs. So does a ZWJ after an emoji.
complexTextPathRanges = [
    0x02E5, 0x02E9, 0x0300, 0x036F, 0x0591, 0x05BD, 0x05BF, 0x05CF, 0x0600, 0x109F,
    0x1100, 0x11FF, 0x135D, 0x135F, 0x1700, 0x18AF, 0x1900, 0x194F, 0x1980, 0x19DF,
    0x1A00, 0x1CFF, 0x1DC0, 0x1DFF, 0x20D0, 0x20FF, 0x26F9, 0x26F9, 0x2CEF, 0x2CF1,
    0x302A, 0x302F, 0x3099, 0x309C, 0xA67C, 0xA67D, 0xA6F0, 0xA6F1, 0xA800, 0xABFF,
    0xD7B0, 0xD7FF, 0xFE00, 0xFE0F, 0xFE20, 0xFE2F, 0x10A00, 0x10A5F, 0x11000, 0x110CF,
    0x11100, 0x111DF, 0x11200, 0x1124F, 0x112B0, 0x1137F, 0x11400, 0x114DF, 0x11580, 0x1165F,
    0x11680, 0x116CF, 0x11700, 0x11CBF, 0x16B00, 0x16B8F, 0x1E900, 0x1E95F, 0x1F1E6, 0x1F1FF,
    0x1F3FB, 0x1F3FF, 0xE0000, 0xE007F, 0xE0100, 0xE01EF,
]

# Decimal digits and the joiners of numbers, times and dates.
numericRunPunctuation = frozenset(ord(ch) for ch in ':-/×,.+\u2013\u2014')


def needsComplexTextPath(text):
    previousIsEmoji = False
    i = 0
    while i < text.length:
        codePoint = text.codePointAt(i)
        i += 2 if codePoint > 0xFFFF else 1
        if codePoint == 0x200D and previousIsEmoji:
            return True
        previousIsEmoji = (
            codePoint > 0xFFFF and
            unicode_properties.is_extended_pictographic(codePoint)
        )
        rangeIndex = 0
        while (
            rangeIndex < len(complexTextPathRanges) and
            codePoint >= complexTextPathRanges[rangeIndex]
        ):
            if codePoint <= complexTextPathRanges[rangeIndex + 1]:
                return True
            rangeIndex += 2
    return False


def _leadingCombiningMark(text):
    if text.length == 0:
        return False
    return unicode_properties.is_mark(text.codePointAt(0))


def _isNumericRun(text):
    if text.length == 0:
        return False
    i = 0
    while i < text.length:
        codePoint = text.codePointAt(i)
        if (
            not unicode_properties.is_decimal_digit(codePoint) and
            codePoint not in numericRunPunctuation
        ):
            return False
        i += 2 if codePoint > 0xFFFF else 1
    return True


def _isControlCharacter(text):
    if text.length == 0:
        return False
    codePoint = text.codePointAt(0)
    if (2 if codePoint > 0xFFFF else 1) != text.length:
        return False
    return (
        unicode_properties.is_control(codePoint) or
        codePoint == 0x2028 or codePoint == 0x2029
    )


# A character of the right-to-left blocks, whose letters have bidi class R or AL, as RLM
# has, or an explicit bidi control.
mixedDirectionRe = re.compile(
    '[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF\u200F'
    '\U00010800-\U00010FFF\U0001E800-\U0001EFFF'
    '\u202A-\u202E\u2066-\u2069]'
)


def isSpaceKind(kind):
    return kind == SPACE or kind == PRESERVED_SPACE


# Blink splits a text into script runs and shapes each apart (ScriptRunIterator,
# script_run_iterator.cc; HarfBuzzShaper::Shape, harfbuzz_shaper.cc:1063-1104). Two rules of
# the Chromium profile turn on the run a character is in: a word kerns with a space only
# where the two share a run (spaceSharesScriptRun), and the letters of a run in a script
# whose letters join take no letter spacing (getUnspacedGraphemes). Both read the runs
# through readScriptRuns, with a character's scripts as bits: Cyrillic, Greek, Latin, one bit
# for the seven scripts whose letters join, and one for every other script, so two scripts
# that share a bit read as one; a character of any script has all five. Cyrillic, Greek and
# Latin are in Blink's order for a Common character's extensions, by ICU script code with
# Latin last (GetScripts, :191-198), so a run's lowest bit is the script it resolves to. A
# character's scripts, and a few facts more in the bits above them, come from ICU's Script,
# Script_Extensions and bracket pairs as Chrome's build holds them, and Firefox's: a class
# for every code point ('chromium/script') and each class's bits (scriptClassFacts).
# scripts/generate-engine-break-data.ts has which scripts a character is given there, and
# what that leaves out.
OTHER_SCRIPT = 1
CYRILLIC_SCRIPT = 2
GREEK_SCRIPT = 4
LATIN_SCRIPT = 8
CURSIVE_SCRIPT = 16
ANY_SCRIPT = 31
# A mark that scripts list, as they do the Arabic vowel signs, is of any script itself and has
# those scripts in the next five bits. A Common character that no script lists takes them
# from such a mark right after it (FetchNextCharacter, :624-635), so a digit or a dotted circle
# that carries a fatha starts an Arabic run.
MARK_SCRIPTS_SHIFT = 5
TAKES_MARK_SCRIPTS = 1 << 10
# A character whose own script, whatever else lists it, is one whose letters join.
CURSIVE_LETTER = 1 << 11
# A paired bracket, and from this bit up a closing bracket's code less its opening bracket's.
OPENING_BRACKET = 1 << 12
CLOSING_BRACKET = 1 << 13
OPENING_BRACKET_SHIFT = 14

# Every code point's class, unpacked when a text first asks for a script.
scriptClasses = None


def getScriptFacts(c):
    global scriptClasses
    if scriptClasses is None:
        scriptClasses = unpackClasses('chromium/script')
    return scriptClassFacts[getClass(scriptClasses, c)]


# The facts of the character at text[i], with the scripts it has there, as Blink reads them
# (GetScripts, script_run_iterator.cc:118-215).
def getScriptFactsAt(text, i):
    c = text.codePointAt(i)
    facts = getScriptFacts(c)
    next_ = i + (2 if c > 0xFFFF else 1)
    if (facts & TAKES_MARK_SCRIPTS) != 0 and next_ < text.length:
        markScripts = (getScriptFacts(text.codePointAt(next_)) >> MARK_SCRIPTS_SHIFT) & ANY_SCRIPT
        if markScripts != 0:
            return (facts & ~ANY_SCRIPT) | markScripts
    return facts


# Whether a text holds a character whose scripts are cursive, or a mark that gives them: no
# other text has a grapheme that takes no letter spacing. ASCII, which is Latin letters and
# Common characters, has neither.
def mayHoldCursive(text):
    for i in range(text.length):
        if text.charCodeAt(i) < 0x80:
            continue
        facts = getScriptFacts(text.codePointAt(i))
        if (
            (facts & ANY_SCRIPT) == CURSIVE_SCRIPT or
            ((facts >> MARK_SCRIPTS_SHIFT) & ANY_SCRIPT) == CURSIVE_SCRIPT
        ):
            return True
    return False


# How far a text's script runs are read, the scripts the run there can be in, and each
# bracket open there: its opening character, then the script of the run it was opened in,
# 0 while that run goes on.
def _newScriptRuns():
    return {'read': 0, 'scripts': ANY_SCRIPT, 'openBrackets': []}


# The scripts of the run text[to - 1] is in, read on from the last call as
# ScriptRunIterator::Consume reads them (script_run_iterator.cc:325-429): a run keeps the
# scripts its characters share and ends before one that shares none. A run of no script yet
# takes the script of the first character after it that has one, so the read goes on to that
# character. A closing bracket takes the script of the run its opening bracket is in, once
# that run has ended, among the last 32 opened, and closes the ones opened since; its own
# stays open, so a second closing bracket goes back to that run too (OpenBracket,
# CloseBracket and FixupStack, :431-489, :567-590).
def readScriptRuns(runs, text, to):
    openBrackets = runs['openBrackets']
    while (
        runs['read'] < to or
        (runs['scripts'] == ANY_SCRIPT and runs['read'] < text.length)
    ):
        c = text.codePointAt(runs['read'])
        facts = getScriptFactsAt(text, runs['read'])
        scripts = facts & ANY_SCRIPT
        # No bracket's code is as low as a run's script.
        opened = -1
        if (facts & CLOSING_BRACKET) != 0:
            target = c - (facts >> OPENING_BRACKET_SHIFT)
            for k in range(len(openBrackets) - 1, -1, -1):
                if openBrackets[k] == target:
                    opened = k
                    break
        if opened >= 0:
            if openBrackets[opened + 1] != 0:
                scripts = openBrackets[opened + 1]
            del openBrackets[opened + 2:]
        if (runs['scripts'] & scripts) != 0:
            runs['scripts'] = runs['scripts'] & scripts
        else:
            # The run that ends resolves to its first script (ResolveCurrentScript, :639-642),
            # which the brackets opened in it take.
            k = len(openBrackets) - 1
            while k > 0 and openBrackets[k] == 0:
                openBrackets[k] = runs['scripts'] & -runs['scripts']
                k -= 2
            runs['scripts'] = scripts
        if (facts & OPENING_BRACKET) != 0:
            if len(openBrackets) == 64:
                del openBrackets[:2]
            openBrackets.append(c)
            openBrackets.append(0)
        runs['read'] += 2 if c > 0xFFFF else 1
    return runs['scripts']


# Whether the space before the text segment text[at..end) is in the script run of the segment's
# first character past default ignorables, the one it kerns with: a space joins the run of the
# text before it (ScriptRunIterator::MergeSets, :490-510). The nearest character before the
# space that has one script names that run, so the search back starts before the space, at
# text[at - 2], and ends there; a closing bracket, or a character of several scripts, takes its
# script from the runs before it, which are then read.
def spaceSharesScriptRun(runs, text, at, end):
    scripts = getScriptFactsAt(text, at) & ANY_SCRIPT
    # A default ignorable with a script of its own, as U+3164, counts as the word's first letter.
    first = at
    while (
        scripts == ANY_SCRIPT and first + 1 < end and
        hasProperty(text.charCodeAt(first), DEFAULT_IGNORABLE)
    ):
        scripts = getScriptFactsAt(text, first + 1) & ANY_SCRIPT
        first += 1
    if scripts == ANY_SCRIPT:
        return True
    i = at - 2
    while i >= 0:
        if (text.charCodeAt(i) & 0xFC00) == 0xDC00 and i > 0:
            i -= 1
        facts = getScriptFactsAt(text, i)
        if (facts & CLOSING_BRACKET) != 0:
            break
        before = facts & ANY_SCRIPT
        if before == ANY_SCRIPT:
            i -= 1
            continue
        if (before & (before - 1)) == 0:
            return (before & scripts) != 0
        break
    return (readScriptRuns(runs, text, at) & scripts) != 0


# The scripts whose letters join, Arabic, Syriac, N'Ko, Mandaic, Mongolian, Phags-pa and
# Hanifi Rohingya, take no letter spacing in Blink and Gecko, which name the same seven
# (IsCursiveScript, shape_result.cc:977-990; UnicodeProperties.h:350-355). Gecko asks the
# script of a cluster's first character (GetSpacingInternal, nsTextFrame.cpp:4202-4213), so
# digits and punctuation among the letters keep their spacing. Blink asks the script of the
# shaping run the cluster is in and spaces only its spaces (ComputeSpacing,
# shape_result_spacing.cc:103-131, behind the runtime flag
# IgnoreLetterSpacingInCursiveScripts): a run takes in the characters of no script after
# it, the ones that start the text, and the punctuation its script shares, so of an Arabic
# word, a space and `123.` only the space is spaced. That is Chrome since 149; 138 to 148
# don't space the run's spaces either, and before 138 every letter is spaced, which no
# version check here follows (ENGINE_FOLLOWUPS.md, Letter spacing). WebKit spaces every
# glyph with an advance. Chrome 154, Firefox 156 and webkit-host lay 67 strings out so
# (2026-10-03). The profile's unspacedCursive names the engine's rule. This gives the
# graphemes of the text segment text[start..end) that take no letter spacing, as ascending
# indices, or null without any: in Gecko, which is given no runs, those whose first
# character is a letter of a cursive script; in Blink those whose first character is in a
# run that resolves to one and isn't a no-break space. A rich item's text starts a run of
# its own (ENGINE_FOLLOWUPS.md, Letter spacing).
def getUnspacedGraphemes(text, start, end, graphemeTable, runs):
    ends = [0] * (end - start)
    count = findGraphemeEnds(graphemeTable, text, start, end, ends)
    unspaced = None
    g = 0
    at = start
    while g < count:
        joins = (
            (getScriptFacts(text.codePointAt(at)) & CURSIVE_LETTER) != 0
            if runs is None
            else (
                readScriptRuns(runs, text, at + 1) == CURSIVE_SCRIPT and
                text.charCodeAt(at) != 0xA0
            )
        )
        if joins:
            if unspaced is None:
                unspaced = []
            unspaced.append(g)
        at = ends[g]
        g += 1
    return unspaced


# The lists of a rich-inline paragraph's handle that each item's measurement adds its segments
# to; segmentFlags has room for them from widths.length on. Upstream types these as
# ParagraphLists: widths (number[]), segmentFlags (Uint8Array) and breakableFitAdvances
# ((number[] | null)[]). The Python port uses plain lists in that same shape.

# The functions from here to measureAnalysis() are its loop's. They are given what they read
# and not nested in it: nested, every call makes an object for the variables they read and
# one for each of them, in every engine. (Upstream keeps them at module level for the same
# reason; Python matches that shape.)

# A WebKit text item runs to its next break opportunity, so it also owns any
# zero-width breaks before the space. The item is measured with one following
# U+0020 minus a space measured alone, which keeps the kerning between the item's
# end and that space. Under letter spacing both measurements hold the space's
# spacing (TextUtil::width over singleSpaceWidth, TextUtil.cpp:54-100, in WebKit
# 7625), so the item keeps that kerning there too. WebKit's item is never narrower
# than 0 (TextUtil.cpp:103), which the per-grapheme gap model does not represent.
# A soft hyphen before the space takes no kerning: on an RTL page WebKit needs
# about a hyphen's width more to fit such an item, and preparation cannot see the
# page direction. WebKit splits a text item where the bidi level changes before it
# measures it (breakAndComputeBidiLevels, InlineItemsBuilder.cpp:637-728), and
# format characters between a word and the space resolve with the space. Premise:
# the space resolves to the word's direction, so they stay in the word's item and
# the word keeps its kerning. Its gap is a space that resolves to the other
# direction, where Safari measures the word alone (ENGINE_FOLLOWUPS.md, Bidi
# levels, direction and script runs). Returns the zero-width breaks between the
# text and the space, or null when the text takes no kerning.
def getFollowingSpaceTail(analysis, analysisIndex, to):
    normalized = _txt(analysis['normalized'])
    spaceSources = analysis['spaceSources']
    starts = analysis['starts']
    flags = analysis['flags']
    next_ = analysisIndex + 1
    while next_ < to and (flags[next_] & KIND_BITS) == ZERO_WIDTH_BREAK:
        next_ += 1
    if next_ >= to:
        return None
    nextKind = flags[next_] & KIND_BITS
    # A collapsed space's first source character: WebKit looks at the source after a text item.
    spaceStart = starts[next_]
    if (
        (nextKind != SPACE and nextKind != PRESERVED_SPACE) or
        (normalized.charCodeAt(spaceStart) if spaceSources is None else spaceSources[spaceStart]) != 0x20
    ):
        return None
    return normalized.slice(starts[analysisIndex + 1], spaceStart)


# A zero-width break before the space ends the measured item, so only the
# item's kerning with the space is added to the text's own width.
def getTailKerning(item, measurement, spaceWidth):
    return (
        getFollowingSpaceMetrics(item, measurement)['width'] -
        getSegmentMetrics(item, measurement)['width'] -
        spaceWidth
    )


# Pieces split by a soft hyphen are measured apart, but Blink and Gecko shape
# the unbroken text together: cursive joins, marks and kerning across the soft
# hyphen. Canvas shows how much narrower the neighbors measure joined than
# apart, which isolated widths can't show when proving that a hyphen overflows.
# A line counts it for the soft hyphens it passes, and in Gecko for the one it
# ends at (returnsFromUnfitHyphen in src/line-break.ts). WebKit's return fits each
# side as measured alone and takes none (unfitHyphenRetreat).
def getJoinedNarrowing(
    analysis, analysisIndex, to, before, beforeMetrics, measurement,
    emojiCorrection, lineFitEpsilon,
):
    if before is None:
        return 0
    texts = analysis['texts']
    flags = analysis['flags']
    next_ = analysisIndex + 1
    while next_ < to and (flags[next_] & KIND_BITS) == SOFT_HYPHEN:
        next_ += 1
    if next_ >= to or (flags[next_] & KIND_BITS) != TEXT:
        return 0
    after = _txt(texts[next_])
    apart = (
        getCorrectedSegmentWidth(before, beforeMetrics, measurement, emojiCorrection) +
        getTextWidth(after, measurement, emojiCorrection)
    )
    together = getTextWidth(before + after, measurement, emojiCorrection)
    return apart - together if apart - together > lineFitEpsilon else 0


# A text segment's width as measured: alone, or together with the following space less
# that space, plus the item's kerning with a space that follows zero-width breaks. Apart
# from measureAnalysis()'s loop, whose code JavaScriptCore otherwise never optimizes fully
# on CJK text (RESEARCH.md, Keeping Work Bounded).
def getTextSegmentWidth(text, textMetrics, measurement, emojiCorrection,
                        followingSpaceWidth, followingSpaceKerning):
    return (
        getCorrectedSegmentWidth(text, textMetrics, measurement, emojiCorrection) -
        followingSpaceWidth +
        followingSpaceKerning
    )


# Measures segments [from, to) of an analysis in a font, alone: all of a text's, or those of one
# item of a rich-inline paragraph (RESEARCH.md, Rich Inline As One Paragraph), where only the
# marks Blink halts and a run of U+3000 read the text around the item (getHanKerningTrims,
# addIdeographicSpaceHangs). Each segment's width, flags byte and advances go on the end of
# three lists: a text's own, or for an item its paragraph's, so an item is measured with no
# copy of its part of the analysis and no lists of its own to copy from. The handle returned
# holds those lists; what else it holds is the measured segments' alone, each list from the
# first of them.
def measureAnalysis(
    analysis,
    from_index,
    to_index,
    font,
    includeSegments,
    letterSpacing,
    engineProfile,
    language,
    overflowBreaks,
    paragraph,
):
    normalized = _txt(analysis['normalized'])
    texts = analysis['texts']
    starts = analysis['starts']
    flags = analysis['flags']
    # The measured text and where it starts in the analysis's: what is asked of the whole text
    # is asked of it, and places in it count from its start.
    ownStart = 0 if from_index == 0 else starts[from_index]
    if from_index == 0 and to_index == len(flags):
        own = normalized
    elif to_index == from_index + 1:
        own = _txt(texts[from_index])
    else:
        own = normalized.slice(
            ownStart,
            starts[to_index] if to_index < len(flags) else normalized.length,
        )
    # A text's lists are made here, where they are filled, and not by its caller: V8 types a
    # list by what the `[]` that made it has seen, and with every caller making them, in a loop
    # that pushed, Chrome prepared long texts 5-11% slower and Firefox walked CJK lines 12%
    # slower. A paragraph's lists are its caller's, and the measuring loop below stores by index
    # for them. With those stores a text's lists made by its caller weren't timed, so whether
    # they still have to be made here isn't known (RESEARCH.md, Keeping Work Bounded, JavaScript
    # Engines, under A list made where it is filled).
    # A text's lists start empty and receive one entry per measured segment. Python lists
    # don't grow at an index the way JS arrays do, so make room for the measured segments
    # up front; a paragraph's lists may already hold other items' segments.
    if paragraph is None:
        widths = [0] * (to_index - from_index)
        # An engine's scan makes one prepared segment per analysis segment, whose flags the
        # walkers, layout()'s count and rich-inline layout read where the scan gives no break.
        segmentFlags = [0] * (to_index - from_index)
        breakableFitAdvances = [None] * (to_index - from_index)
        base = 0
    else:
        widths = paragraph['widths']
        segmentFlags = paragraph['segmentFlags']
        breakableFitAdvances = paragraph['breakableFitAdvances']
        # Where the first measured segment goes in the lists.
        base = len(widths)
        needed = base + (to_index - from_index)
        if len(widths) < needed:
            widths.extend([0] * (needed - len(widths)))
        if len(breakableFitAdvances) < needed:
            breakableFitAdvances.extend([None] * (needed - len(breakableFitAdvances)))
        if len(segmentFlags) < needed:
            segmentFlags.extend([0] * (needed - len(segmentFlags)))
    segments = [None] * (to_index - from_index) if includeSegments else None
    hasLetterSpacing = letterSpacing != 0
    fontMeasurement = getFontMeasurement(font, language, hasLetterSpacing)
    emojiCorrection = (
        getEmojiCorrection(font, fontMeasurement)
        if textMayContainEmoji(own) else 0
    )
    # Whether the text holds a U+0020. Only then can a space follow one of its text segments
    # (getFollowingSpaceTail), so a text of none, as most CJK paragraphs are, doesn't look for
    # one after each segment.
    hasSpace = own.includes(' ')
    # The font's space, asked for only by a text that holds a space or a tab. A web font split by
    # unicode-range has the part with U+0020 loaded only once a text that holds a character of
    # that part was loaded for (document.fonts.load(font, text)), so a text of other characters
    # alone, a CJK label or one Cyrillic word, would measure the fallback font's space and the
    # font would keep it for every later text.
    spaceWidth = getSpaceWidth(fontMeasurement) if hasSpace or own.includes('\t') else 0
    # The advance between tab stops: eight spaces, each with its letter spacing where the
    # engine counts it (EngineProfile's letterSpaceTabStops). Gecko rounds the space and the
    # letter spacing to app units, sixtieths of a pixel, each on its own
    # (ComputeTabWidthAppUnits, nsTextFrame.cpp:3875-3906).
    tabStopSpacing = letterSpacing if engineProfile['letterSpaceTabStops'] else 0
    tabStopAdvance = (
        (math.floor(spaceWidth * 60 + 0.5) + math.floor(tabStopSpacing * 60 + 0.5)) * 8 / 60
        if engineProfile['tabsInAppUnits']
        else (spaceWidth + tabStopSpacing) * 8
    )
    # The least a tab advances, measured at a text's first tab (EngineProfile's tabMinimumCharacter).
    minimumTabAdvance = 0

    # The font's kerning with the space where words take Blink's kerning with the spaces beside
    # them, or null. Blink shapes nothing across a change of direction
    # (ShouldBreakShapingBeforeText, inline_node.cc:472-490), and which spaces share a word's
    # direction depends on the paragraph's, which preparation can't see, so text with a
    # right-to-left letter or an explicit bidi control takes none.
    fontSpaceKerning = (
        getFontSpaceKerning(fontMeasurement)
        if engineProfile['kernsAcrossCanvasWords'] and own.includes(' ') else None
    )
    if fontSpaceKerning is not None and mixedDirectionRe.search(str(own)):
        fontSpaceKerning = None
    scriptRuns = _newScriptRuns()
    # What the word before a space adds to that space, the next segment.
    spaceShare = 0

    # Whether the text may hold graphemes that take no letter spacing in this engine.
    cursiveSpacing = (
        hasLetterSpacing and
        engineProfile['unspacedCursive'] != 'none' and
        mayHoldCursive(own)
    )

    # Text of the simple walkers' kinds without letter spacing. They lay it out where
    # the scan breaks at every segment boundary, and layout() counts it with the
    # simple stepper where it doesn't (countPreparedLines).
    simpleKinds = not hasLetterSpacing
    breakableLineStartExtras = None
    discretionaryHyphenContexts = None
    previousJoinablePiece = None
    previousJoinableMetrics = None
    # WebKit's return from an unfit hyphen fits each side as measured alone (getJoinedNarrowing).
    returnFitsEachSideAlone = engineProfile['unfitHyphenRetreat'] == 'full-width-or-first'

    # Each segment is stored at its index: `at` in the text's or the paragraph's three lists,
    # `mi - from` in the lists of the measured segments alone. Stored and not pushed, for V8:
    # once it has deoptimized at a push onto a paragraph's list, it compiles that push as a call
    # from then on, for texts too. With stores Chrome 154 prepares plain text again 4-9% faster
    # than with pushes on a page of mostly plain text whose first rich paragraphs are short, and
    # they cost about 1% of preparing a text again in Safari 27, 1.9% at most in one run
    # (RESEARCH.md, Keeping Work Bounded, JavaScript Engines, under A list made where it is
    # filled; Decisions Log, 2026-10-09, a paragraph's lists).
    at = base
    for mi in range(from_index, to_index):
        text = _txt(texts[mi])
        segment = flags[mi]
        kind = segment & KIND_BITS
        width = 0
        # Graphemes that take letter spacing after them.
        spacingGraphemeCount = 0
        fitAdvances = None
        # A TEXT segment does the work; the other kinds store their widths below.
        if kind == TEXT:
            # A control the engine hides takes no advance, only letter spacing.
            if engineProfile['hidesControlCharacters'] and _isControlCharacter(text):
                spacingGraphemeCount = 1
            else:
                # With an empty following-space tail, the text is measured together with the space,
                # so its kerned width costs no extra Canvas call, and other occurrences of the same
                # text measure it alone; with a zero-width tail, the item's kerning is added.
                followingSpaceTail = (
                    getFollowingSpaceTail(analysis, mi, to_index)
                    if engineProfile['measureTextWithFollowingSpace'] and hasSpace else None
                )
                measuredWithSpace = followingSpaceTail == ''
                textMetrics = (
                    getFollowingSpaceMetrics(text, fontMeasurement)
                    if measuredWithSpace else getSegmentMetrics(text, fontMeasurement)
                )
                previousJoinablePiece = text
                previousJoinableMetrics = textMetrics
                followingSpaceKerning = (
                    0 if followingSpaceTail is None or measuredWithSpace
                    else getTailKerning(text + followingSpaceTail, fontMeasurement, spaceWidth)
                )
                if (
                    fontSpaceKerning is not None and
                    textMetrics['spaceKerning'] is not noSpaceKerning
                ):
                    spaceBefore = mi > from_index and isSpaceKind(flags[mi - 1] & KIND_BITS)
                    spaceAfter = mi + 1 < to_index and isSpaceKind(flags[mi + 1] & KIND_BITS)
                    if spaceBefore or spaceAfter:
                        kerning = textMetrics['spaceKerning']
                        if kerning is None:
                            kerning = getSpaceKerning(
                                text, textMetrics, fontMeasurement, fontSpaceKerning
                            )
                        if spaceAfter:
                            # Premise: a kerning that tightens the word and the space after it goes on the
                            # space, which hangs, so a line that ends there has the word without it, as in
                            # Blink under a text-align other than start and for text whose element has a
                            # decoration or a background (NeedsAccurateEndPosition, line_breaker.cc:255-268).
                            # One that widens stays on the word, whose end Blink finds in the run shaped
                            # whole. In other text a line's last word is wider here than there by the
                            # kerning, never narrower (RESEARCH.md, Kerning At Line Edges).
                            followingSpaceKerning = max(kerning['after'], 0)
                            spaceShare = min(kerning['after'], 0)
                        # The space takes its kerning with this word, and takes it along where it hangs: a
                        # line that breaks between the two is shaped again without it
                        # (shaping_line_breaker.cc:307-324). Preserved spaces that start the text or follow
                        # a forced break are a Blink item of their own (inline_items_builder.cc:988-1034),
                        # which kerns with nothing.
                        if (
                            spaceBefore and kerning['before'] != 0 and
                            not (
                                (flags[mi - 1] & KIND_BITS) == PRESERVED_SPACE and
                                (
                                    mi == from_index + 1 or
                                    (flags[mi - 2] & KIND_BITS) == HARD_BREAK
                                )
                            ) and
                            spaceSharesScriptRun(
                                scriptRuns, own, starts[mi] - ownStart,
                                starts[mi] - ownStart + text.length,
                            )
                        ):
                            widths[at - 1] = widths[at - 1] + kerning['before']
                width = getTextSegmentWidth(
                    text, textMetrics, fontMeasurement, emojiCorrection,
                    spaceWidth if measuredWithSpace else 0, followingSpaceKerning,
                )
                # The walkers put a gap after every grapheme of a spaced segment, so a grapheme
                # the engine gives none takes one back from its advance, here and in the advances
                # a break inside the segment falls by, and one whose glyphs WebKit gives more or
                # fewer takes the difference (EngineProfile's letterSpacesGlyphs), in text of its
                # complex path.
                unspaced = None
                extraSpacings = noExtraSpacings
                if hasLetterSpacing:
                    spacingGraphemeCount = countRenderedSpacingGraphemes(
                        text, kind, engineProfile['graphemeTable']
                    )
                    if cursiveSpacing:
                        unspaced = getUnspacedGraphemes(
                            own,
                            starts[mi] - ownStart,
                            starts[mi] - ownStart + text.length,
                            engineProfile['graphemeTable'],
                            scriptRuns if engineProfile['unspacedCursive'] == 'run' else None,
                        )
                        if unspaced is not None:
                            width -= len(unspaced) * letterSpacing
                    if engineProfile['letterSpacesGlyphs']:
                        extraSpacings = textMetrics['extraSpacings']
                        if extraSpacings is None:
                            extraSpacings = (
                                getExtraSpacings(text, fontMeasurement)
                                if needsComplexTextPath(text) else noExtraSpacings
                            )
                            textMetrics['extraSpacings'] = extraSpacings
                        for k in range(len(extraSpacings)):
                            width += extraSpacings[k] * letterSpacing
                # Under break-word, Blink retries an overflowing line with a break allowed between
                # any two graphemes (line_breaker.cc), WebKit searches the word's grapheme prefixes
                # (TextUtil::breakWord) and Gecko may wrap before any cluster (gfxTextRun.cpp:1069-1072),
                # so every text segment takes emergency grapheme breaks, unless it is one Gecko cluster
                # or an atomic item's.
                if overflowBreaks and (segment & ONE_CLUSTER) == 0 and text.length != 1:
                    fitMode = (
                        'segment-prefixes' if letterSpacing != 0
                        else 'pair-context' if _isNumericRun(text)
                        else 'sum-graphemes' if textMetrics['width'] < engineProfile['prefixFitMinWidth']
                        else engineProfile['cutWordFit']
                    )
                    fit = getSegmentFit(
                        text, textMetrics, fontMeasurement, emojiCorrection, fitMode,
                        spaceWidth if measuredWithSpace else None,
                    )
                    fitAdvances = fit['advances']
                    if fitAdvances is not None:
                        # A difference from the advance, so it holds whatever the advances take below.
                        if fit['lineStartExtras'] is not None:
                            if breakableLineStartExtras is None:
                                breakableLineStartExtras = [None] * (to_index - from_index)
                            breakableLineStartExtras[mi - from_index] = fit['lineStartExtras']
                        # The cached advances are shared by every occurrence of this text; only
                        # the final grapheme touches the following space.
                        if followingSpaceKerning != 0:
                            fitAdvances = list(fitAdvances)
                            fitAdvances[-1] = fitAdvances[-1] + followingSpaceKerning
                        if len(extraSpacings) != 0:
                            fitAdvances = list(fitAdvances)
                            for k in range(len(extraSpacings)):
                                fitAdvances[k] = fitAdvances[k] + extraSpacings[k] * letterSpacing
                        if unspaced is not None:
                            fitAdvances = list(fitAdvances)
                            for k in unspaced:
                                fitAdvances[k] = fitAdvances[k] - letterSpacing
        elif kind == SPACE or kind == PRESERVED_SPACE or kind == ZERO_WIDTH_BREAK:
            width = getTextWidth(text, fontMeasurement, emojiCorrection) + spaceShare
            spaceShare = 0
            if hasLetterSpacing:
                spacingGraphemeCount = countRenderedSpacingGraphemes(
                    text, kind, engineProfile['graphemeTable']
                )
        elif kind == TAB:
            if engineProfile['letterSpaceTabs']:
                spacingGraphemeCount = 1
            if minimumTabAdvance == 0:
                minimumTabAdvance = (
                    getTextWidth(
                        engineProfile['tabMinimumCharacter'], fontMeasurement, emojiCorrection
                    ) / 2
                )
        elif kind == CONTROL:
            width = getTextWidth(text, fontMeasurement, emojiCorrection)
            # NEL shares a WebKit text item with the text before it and with
            # combining marks after it, and the complex text path spaces it. Complex
            # text shares the item only when its direction matches the page's, which
            # preparation cannot see, so NEL next to complex text keeps its spacing.
            nextText = _txt(texts[mi + 1]) if mi + 1 < to_index else _txt('')
            if hasLetterSpacing and (
                (
                    mi > from_index and
                    (flags[mi - 1] & KIND_BITS) == TEXT and
                    needsComplexTextPath(_txt(texts[mi - 1]))
                ) or
                (_leadingCombiningMark(nextText) and needsComplexTextPath(nextText))
            ):
                spacingGraphemeCount = 1
        # SOFT_HYPHEN, ZERO_WIDTH_GLUE and HARD_BREAK leave width 0.
        if kind != TEXT and kind != SPACE and kind != ZERO_WIDTH_BREAK:
            simpleKinds = False
        if kind != TEXT and kind != SOFT_HYPHEN:
            previousJoinablePiece = None
        segmentFlags[at] = (
            (segment & ~ONE_CLUSTER) |
            (SPACED if hasLetterSpacing and spacingGraphemeCount > 0 else 0)
        )
        widths[at] = addInternalLetterSpacing(width, spacingGraphemeCount, letterSpacing)
        breakableFitAdvances[at] = fitAdvances
        if segments is not None:
            segments[mi - from_index] = text
        # Contexts for every segment of soft hyphens, whatever its kind here, one that is glue
        # too, where the scan gives no break after it: a handle with contexts is one whose lines
        # return from an unfit hyphen, measured below. One that is a zero-width break is marked
        # (DROPPED), which tells it from a zero-width space, and its text is the full walker's: the
        # simple walkers take every zero-width break for a zero-width space.
        if kind != TEXT and text.charCodeAt(0) == 0xAD:
            if kind == ZERO_WIDTH_BREAK:
                segmentFlags[at] = segmentFlags[at] | DROPPED
                simpleKinds = False
            if discretionaryHyphenContexts is None:
                # Upstream makes zeros(mi - from) and the assignment at mi - from grows
                # the JS array; every later segment stores a context too, so the list
                # ends up as long as the measured range.
                discretionaryHyphenContexts = zeros(to_index - from_index)
            discretionaryHyphenContexts[mi - from_index] = (
                0 if returnFitsEachSideAlone else
                getJoinedNarrowing(
                    analysis, mi, to_index, previousJoinablePiece,
                    previousJoinableMetrics, fontMeasurement, emojiCorrection,
                    engineProfile['lineFitEpsilon'],
                )
            )
        elif discretionaryHyphenContexts is not None:
            discretionaryHyphenContexts[mi - from_index] = 0
        at += 1

    # The hyphen a chosen soft hyphen paints, which only a text that holds one asks for, with
    # the gap before it, plus the hyphen's own spacing where the engine letter-spaces it.
    hyphenText = (
        '-' if discretionaryHyphenContexts is None
        else getHyphenText(fontMeasurement) if engineProfile['hyphenFromPrimaryFont']
        else '\u2010'
    )
    discretionaryHyphenWidth = getTextWidth(hyphenText, fontMeasurement, emojiCorrection) + (
        0 if letterSpacing == 0 else
        letterSpacing * (2 if engineProfile['letterSpaceDiscretionaryHyphen'] else 1)
    )

    # A segment's width is its width between the text before and after it; one that starts
    # a line takes back the halt Blink gives its first character there.
    hanKerning = {
        'widthTrims': None,
        'lineStartExtras': None,
        'lineEndTrims': None,
        'overflowLineEndTrims': None,
    }
    if engineProfile['hanKerning'] and textMayHanKern(own):
        hanKerning = getHanKerningTrims(fontMeasurement, analysis, from_index, to_index)
        trims = hanKerning['widthTrims']
        if trims is not None:
            for i in range(len(trims)):
                widths[base + i] = widths[base + i] - trims[i]
    # The loop above has measured every segment in the font, so text in a font that has measured
    # no kana, as in one that has answered that it kerns none, isn't looked through for kana.
    lineStartExtras = hanKerning['lineStartExtras']
    if (
        engineProfile['kernsAcrossCanvasWords'] and
        fontMeasurement.get('measuredKana', False) and
        (
            'kanaKerning' not in fontMeasurement or
            fontMeasurement['kanaKerning'] is not None
        ) and
        kanaPairRe.search(str(own))
    ):
        kanaKerning = getFontKanaKerning(fontMeasurement)
        if kanaKerning is not None:
            lineStartExtras = addKanaKerning(
                lineStartExtras, widths, base, analysis, from_index, to_index,
                fontMeasurement, kanaKerning,
            )
    lineEndTrims = hanKerning['lineEndTrims']
    if engineProfile['hangsIdeographicSpace'] and own.includes('\u3000'):
        lineEndTrims = addIdeographicSpaceHangs(
            lineEndTrims, analysis, fontMeasurement, letterSpacing,
            discretionaryHyphenWidth, from_index, to_index,
        )
    prepared = PreparedText({
        'widths': widths,
        'segmentFlags': segmentFlags,
        'simpleLineWalkFastPath': simpleKinds and not analysis['hasUnbroken'],
        'simpleLineCountFastPath': simpleKinds,
        'breakableFitAdvances': breakableFitAdvances,
        'breakableLineStartExtras': breakableLineStartExtras,
        'lineStartExtras': lineStartExtras,
        'lineEndTrims': lineEndTrims,
        'overflowLineEndTrims': hanKerning['overflowLineEndTrims'],
        'letterSpacing': letterSpacing,
        'discretionaryHyphenWidth': discretionaryHyphenWidth,
        'discretionaryHyphenContexts': discretionaryHyphenContexts,
        'tabStopAdvance': tabStopAdvance,
        'minimumTabAdvance': minimumTabAdvance,
    })
    if segments is not None:
        prepared['segments'] = segments
    return prepared


# Blink's layout shapes a run of one script in one call and takes katakana for hiragana, so
# that the two stay in one run (GetScriptForOpenType, script_run_iterator.cc:20-36), so a kana
# kerns with the kana after it in fonts that pair them, as Hiragino Sans and Hiragino Mincho
# ProN do (GPOS pair positioning). Canvas cuts the two apart and preparation measures segments
# apart, so each such pair's kerning (getKanaKerning) is added here, for a font that kerns
# kana (getFontKanaKerning). The adjustment sits on the pair's first glyph, and a line that
# breaks between the two is shaped again without it (ShapingLineBreaker::ShapeLine,
# shaping_line_breaker.cc:511-584): one that tightens the pair goes on the second kana's
# segment, which gives it back where it starts a line. One that widens it stays on the first
# kana's, since Blink looks for a line's end in the run shaped whole
# (shaping_line_breaker.cc:325-333), where the first kana has it. A segment cut between two of
# its kana takes the same in its advances (getSegmentFit). `widths` holds segments [from, to)
# of the analysis from `base`, a rich-inline item's in its paragraph's, and `extras` holds
# them from index 0; a kana that starts an item takes no kerning with the item before it.
def addKanaKerning(extras, widths, base, analysis, from_index, to_index,
                   measurement, kernings):
    normalized = _txt(analysis['normalized'])
    starts = analysis['starts']
    flags = analysis['flags']
    for i in range(from_index, to_index):
        if (flags[i] & KIND_BITS) != TEXT:
            continue
        start = starts[i]
        end = starts[i + 1] if i + 1 < len(flags) else normalized.length
        at = base + i - from_index
        for k in range(start if i > from_index else start + 1, end):
            kerning = getKanaKerning(normalized, start, k, measurement, kernings)
            if kerning == 0:
                continue
            if k > start:
                widths[at] = widths[at] + kerning
            elif kerning > 0:
                widths[at - 1] = widths[at - 1] + kerning
            else:
                widths[at] = widths[at] + kerning
                if extras is None:
                    extras = zeros(to_index - from_index)
                extras[i - from_index] = extras[i - from_index] - kerning
    return extras


# Blink (Chrome 153) hangs a run of U+3000 that ends a line, as it hangs spaces: ShapingLineBreaker
# counts U+3000 as a breakable space (IsBreakableSpace, shaping_line_breaker.cc:38-41, with
# Character::IsOtherSpaceSeparator, character.h:156-158), so a line whose width runs out on
# the run ends after it and fits without it (shaping_line_breaker.cc:384-452), and the line
# breaker keeps the run as trailing space (HandleTrailingSpaces, line_breaker.cc:2447-2514),
# in normal and pre-wrap white space alike. A text segment that ends in such a run, where a
# line can end after it or a collapsible space follows, which hangs with it, drops the run
# and its letter spacing at a line end. The line then ends where the run starts
# (shaping_line_breaker.cc:490-493), so after a soft hyphen it ends with a hyphen
# (SetBreakOffset, shaping_line_breaker.cc:212-216), which has to fit. Gecko (Firefox 156)
# marks U+3000 as a space glyph, like SPACE (SetupClusterBoundaries, gfxFont.cpp:749-750), and
# BreakAndMeasureText fits a line without its trailing space glyphs (gfxTextRun.cpp:1152-1160,
# 1175), so Firefox hangs the run too. `trims` holds segments [from, to) of the analysis, a
# rich-inline item's in its paragraph's, from index 0. A run that ends an item hangs whatever
# the next item starts with, as the engines hang it wherever a line ends; a text's run before
# a ZWSP, a soft hyphen or a character no line starts with doesn't yet (ENGINE_FOLLOWUPS.md,
# Line edges).
def addIdeographicSpaceHangs(trims, analysis, measurement, letterSpacing,
                             hyphenWidth, from_index, to_index):
    normalized = _txt(analysis['normalized'])
    starts = analysis['starts']
    flags = analysis['flags']
    for i in range(from_index, to_index):
        end = starts[i + 1] if i + 1 < len(flags) else normalized.length
        if (
            (flags[i] & KIND_BITS) != TEXT or
            normalized.charCodeAt(end - 1) != 0x3000
        ):
            continue
        if i + 1 < to_index:
            nextKind = flags[i + 1] & KIND_BITS
            if (
                nextKind != HARD_BREAK and nextKind != SPACE and
                not (nextKind == TEXT and (flags[i + 1] & UNBROKEN) == 0)
            ):
                continue
        start = end - 1
        while start > starts[i] and normalized.charCodeAt(start - 1) == 0x3000:
            start -= 1
        run = normalized.slice(start, end)
        afterSoftHyphen = (
            i > 0 and start == starts[i] and
            normalized.charCodeAt(start - 1) == 0xAD
        )
        hang = (
            getSegmentMetrics(run, measurement)['width'] +
            run.length * letterSpacing -
            (hyphenWidth if afterSoftHyphen else 0)
        )
        if hang <= 0:
            continue
        if trims is None:
            trims = zeros(to_index - from_index)
        trims[i - from_index] = trims[i - from_index] + hang
    return trims
