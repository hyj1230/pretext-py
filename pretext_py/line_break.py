"""Line walker and geometry for prepared line-break data.

Ported from chenglou/pretext src/line-break.ts at commit
6ed1edd294698374ab2fb0d3eb36276527084879.
"""

import math

from .analysis import (
    CONTROL,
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
from .measurement import getEngineProfile


BREAK_AFTER_KINDS = (
    (1 << SPACE)
    | (1 << ZERO_WIDTH_BREAK)
    | (1 << SOFT_HYPHEN)
    | (1 << PRESERVED_SPACE)
    | (1 << TAB)
)


class _LineDecided(Exception):
    """Emulates JavaScript's `break decided` labeled-block exit."""


def _jsRound(value):
    """JavaScript Math.round: ties go toward +infinity."""
    if math.isnan(value) or math.isinf(value):
        return value
    return math.floor(value + 0.5)


def _jsFloor(value):
    if math.isnan(value) or math.isinf(value):
        return value
    return math.floor(value)


def _jsCeil(value):
    if math.isnan(value) or math.isinf(value):
        return value
    return math.ceil(value)


def _jsMax(a, b):
    if a != a or b != b:
        return float('nan')
    if a == 0 and b == 0:
        return 0.0 if (math.copysign(1.0, a) > 0 or math.copysign(1.0, b) > 0) else -0.0
    return a if a > b else b


def _jsMin(a, b):
    if a != a or b != b:
        return float('nan')
    if a == 0 and b == 0:
        return -0.0 if (math.copysign(1.0, a) < 0 or math.copysign(1.0, b) < 0) else 0.0
    return a if a < b else b


def breaksAfterKind(kind):
    return ((1 << kind) & BREAK_AFTER_KINDS) != 0


def isDiscretionaryLineEnd(segmentFlags, segmentCount, endSegmentIndex, endGraphemeIndex):
    return (
        endGraphemeIndex == 0
        and endSegmentIndex > 0
        and endSegmentIndex < segmentCount
        and (segmentFlags[endSegmentIndex - 1] & KIND_BITS) == SOFT_HYPHEN
    )


def consumesAtLineStart(flags):
    kind = flags & KIND_BITS
    return kind == SPACE or kind == SOFT_HYPHEN or (flags & DROPPED) != 0


def getTabAdvance(position, tabStopAdvance, minimumAdvance, appUnits):
    if appUnits:
        stop = _jsRound(tabStopAdvance * 60)
        if stop <= 0:
            return 0
        x = _jsRound(position * 60)
        return (
            _jsCeil((x + _jsRound(minimumAdvance * 120) / 2) / stop) * stop - x
        ) / 60
    if tabStopAdvance <= 0:
        return 0

    pastStop = position - _jsFloor(position / tabStopAdvance) * tabStopAdvance
    advance = tabStopAdvance - pastStop
    return advance + tabStopAdvance if advance < minimumAdvance else advance


def getItemTabAdvance(prepared, items, index, lineWidth, appUnits):
    tabStopAdvances = items.get('tabStopAdvances')
    minimumTabAdvances = items.get('minimumTabAdvances')
    insideExtras = items.get('insideExtras')
    stopAdvance = (
        prepared['tabStopAdvance']
        if tabStopAdvances is None
        else tabStopAdvances[index]
    )
    minimumAdvance = (
        prepared['minimumTabAdvance']
        if minimumTabAdvances is None
        else minimumTabAdvances[index]
    )
    endEdge = 0 if insideExtras is None else insideExtras[index] / 2
    return (
        getTabAdvance(lineWidth - endEdge, stopAdvance, minimumAdvance, appUnits)
        + prepared['widths'][index]
    )


def getTerminalLetterSpacing(
    prepared,
    openingEdges,
    hangingKinds,
    startSegmentIndex,
    startGraphemeIndex,
    endSegmentIndex,
    endGraphemeIndex,
):
    letterSpacing = prepared['letterSpacing']
    segmentFlags = prepared['segmentFlags']
    if letterSpacing == 0:
        return 0

    if endGraphemeIndex > 0:
        return letterSpacing if (segmentFlags[endSegmentIndex] & SPACED) != 0 else 0

    segmentCount = len(prepared['widths'])
    if isDiscretionaryLineEnd(
        segmentFlags, segmentCount, endSegmentIndex, endGraphemeIndex
    ):
        return 0
    if (
        endSegmentIndex > startSegmentIndex
        and endSegmentIndex < segmentCount
        and (segmentFlags[endSegmentIndex] & KIND_BITS) != HARD_BREAK
        and (
            (1 << (segmentFlags[endSegmentIndex - 1] & KIND_BITS)) & hangingKinds
        )
        != 0
    ):
        return 0

    for i in range(endSegmentIndex - 1, startSegmentIndex - 1, -1):
        flags = segmentFlags[i]
        kind = flags & KIND_BITS
        if kind == SPACE or (
            kind != CONTROL
            and kind != TAB
            and (flags & SPACED) == 0
            and kind != OBJECT
            and (openingEdges is None or openingEdges[i] == 0)
        ):
            continue

        if i == startSegmentIndex and startGraphemeIndex > 0:
            return letterSpacing

        return letterSpacing if (flags & SPACED) != 0 else 0

    return 0


def normalizeMaxWidth(maxWidth):
    return maxWidth if maxWidth <= float('inf') else float('inf')


def normalizePreparedLineStart(prepared, cursor):
    segmentFlags = prepared['segmentFlags']
    segmentCount = len(prepared['widths'])
    segmentIndex = cursor['segmentIndex']
    if segmentIndex >= segmentCount:
        return False
    if cursor['graphemeIndex'] > 0:
        return True

    atChunkStart = segmentIndex == 0 or (
        segmentFlags[segmentIndex - 1] & KIND_BITS
    ) == HARD_BREAK
    while True:
        flags = segmentFlags[segmentIndex]
        if (flags & KIND_BITS) == HARD_BREAK:
            if atChunkStart:
                cursor['segmentIndex'] = segmentIndex
                cursor['graphemeIndex'] = 0
                return True
            segmentIndex += 1
            if segmentIndex >= segmentCount:
                return False
            cursor['segmentIndex'] = segmentIndex
            cursor['graphemeIndex'] = 0
            atChunkStart = True
        elif consumesAtLineStart(flags):
            segmentIndex += 1
            if segmentIndex >= segmentCount:
                return False
        else:
            cursor['segmentIndex'] = segmentIndex
            cursor['graphemeIndex'] = 0
            return True


def walkPreparedLinesRaw(prepared, maxWidth, onLine=None, stats=None):
    if stats is None:
        stats = {'lineCount': 0, 'maxLineWidth': 0}

    cursor = {'segmentIndex': 0, 'graphemeIndex': 0}
    if not prepared['simpleLineWalkFastPath']:
        if normalizePreparedLineStart(prepared, cursor):
            walkPreparedComplexLines(prepared, cursor, maxWidth, onLine, stats)
        return stats['lineCount']

    segmentFlags = prepared['segmentFlags']
    segmentCount = len(prepared['widths'])
    while True:
        startSegmentIndex = cursor['segmentIndex']
        while (
            startSegmentIndex < segmentCount
            and consumesAtLineStart(segmentFlags[startSegmentIndex])
        ):
            startSegmentIndex += 1
        if startSegmentIndex >= segmentCount:
            return stats['lineCount']
        startGraphemeIndex = cursor['graphemeIndex']
        cursor['segmentIndex'] = startSegmentIndex
        width = stepPreparedSimpleLineGeometry(prepared, cursor, maxWidth)
        stats['lineCount'] += 1
        if width > stats['maxLineWidth']:
            stats['maxLineWidth'] = width
        if onLine is not None:
            onLine(
                width,
                startSegmentIndex,
                startGraphemeIndex,
                cursor['segmentIndex'],
                cursor['graphemeIndex'],
            )


def countPreparedLines(prepared, maxWidth):
    if (
        not prepared['simpleLineWalkFastPath']
        or prepared['overflowLineEndTrims'] is not None
    ):
        return (
            countSteppedLines(prepared, maxWidth)
            if prepared['simpleLineCountFastPath']
            else walkPreparedLinesRaw(prepared, maxWidth)
        )

    widths = prepared['widths']
    segmentFlags = prepared['segmentFlags']
    breakableFitAdvances = prepared['breakableFitAdvances']
    breakableLineStartExtras = prepared.get('breakableLineStartExtras')
    lineStartExtras = prepared['lineStartExtras']
    lineEndTrims = prepared['lineEndTrims']
    fitLimit = _jsMax(0, maxWidth) + getEngineProfile()['lineFitEpsilon']
    segmentCount = len(widths)
    count = 0
    lineW = 0
    hasContent = False

    for i in range(segmentCount):
        kind = segmentFlags[i] & KIND_BITS
        w = widths[i]
        endTrim = 0 if lineEndTrims is None else lineEndTrims[i]
        if hasContent:
            if lineW + w - endTrim <= fitLimit:
                lineW += w
                continue
            count += 1
            lineW = 0
            hasContent = False
            if kind == SPACE:
                continue
        elif kind == SPACE:
            continue

        startW = w if lineStartExtras is None else w + lineStartExtras[i]
        advances = breakableFitAdvances[i]
        if startW - endTrim <= fitLimit or advances is None:
            lineW += startW
            hasContent = True
            continue

        startExtras = (
            None
            if breakableLineStartExtras is None
            else breakableLineStartExtras[i]
        )
        g = 0
        while g < len(advances):
            if startExtras is not None:
                lineW += startExtras[g]
            lineW += advances[g]
            g += 1
            while g < len(advances) and lineW + advances[g] <= fitLimit:
                lineW += advances[g]
                g += 1
            if g < len(advances):
                count += 1
                lineW = 0
            else:
                hasContent = True
    return count + (1 if hasContent else 0)


def countSteppedLines(prepared, maxWidth):
    segmentFlags = prepared['segmentFlags']
    segmentCount = len(prepared['widths'])
    cursor = {'segmentIndex': 0, 'graphemeIndex': 0}
    count = 0
    while normalizePreparedLineStart(prepared, cursor):
        startSegmentIndex = cursor['segmentIndex']
        startGraphemeIndex = cursor['graphemeIndex']
        stepPreparedSimpleLineGeometry(prepared, cursor, maxWidth)
        if (
            cursor['graphemeIndex'] == 0
            and cursor['segmentIndex'] < segmentCount
            and (segmentFlags[cursor['segmentIndex']] & UNBROKEN) != 0
        ):
            cursor['segmentIndex'] = startSegmentIndex
            cursor['graphemeIndex'] = startGraphemeIndex
            walkPreparedComplexLines(
                prepared, cursor, maxWidth, None, None, True
            )
        count += 1
    return count


def staysAfterObject(segmentFlags, segmentCount, start, hangingKinds):
    after = start + 1
    while (
        after < segmentCount
        and ((1 << (segmentFlags[after] & KIND_BITS)) & hangingKinds) != 0
    ):
        after += 1
    return after == segmentCount or (segmentFlags[after] & KIND_BITS) != TAB


def returnsFromUnfitHyphen(
    prepared,
    lineStartSegmentIndex,
    breakSegmentIndex,
    breakWidth,
    fitLimit,
    endKeepsJoin,
):
    discretionaryHyphenContexts = prepared['discretionaryHyphenContexts']
    segmentFlags = prepared['segmentFlags']
    softHyphenIndex = breakSegmentIndex - 1
    if (
        softHyphenIndex < lineStartSegmentIndex
        or (segmentFlags[softHyphenIndex] & KIND_BITS) != SOFT_HYPHEN
        or breakWidth <= fitLimit
    ):
        return False
    overflow = breakWidth - fitLimit
    narrowing = 0
    last = softHyphenIndex if endKeepsJoin else softHyphenIndex - 1
    if discretionaryHyphenContexts is not None:
        for i in range(lineStartSegmentIndex, last + 1):
            narrowing += discretionaryHyphenContexts[i]
    return narrowing < overflow


def walkPreparedComplexLines(
    prepared, cursor, maxWidth, onLine, stats, singleLine=False
):
    widths = prepared['widths']
    segmentFlags = prepared['segmentFlags']
    breakableFitAdvances = prepared['breakableFitAdvances']
    breakableLineStartExtras = prepared.get('breakableLineStartExtras')
    discretionaryHyphenWidth = prepared['discretionaryHyphenWidth']
    letterSpacing = prepared['letterSpacing']
    lineStartExtras = prepared['lineStartExtras']
    lineEndTrims = prepared['lineEndTrims']
    overflowLineEndTrims = prepared['overflowLineEndTrims']
    tabStopAdvance = prepared['tabStopAdvance']
    minimumTabAdvance = prepared['minimumTabAdvance']
    segmentCount = len(widths)
    items = prepared.get('items')
    hyphenWidths = None if items is None else items.get('hyphenWidths')
    hyphenRooms = None if items is None else items.get('hyphenRooms')
    itemEndHalts = None if items is None else items.get('itemEndHalts')
    insideExtras = None if items is None else items.get('insideExtras')
    fillExtras = None if items is None else items.get('fillExtras')
    openingEdges = None if items is None else items.get('openingEdges')
    emptyObjectSpaces = None if items is None else items.get('emptyObjectSpaces')
    emptyObjectReturns = None if items is None else items.get('emptyObjectReturns')
    engineProfile = getEngineProfile()
    hangingKinds = (1 << PRESERVED_SPACE) | (
        (1 << TAB) if engineProfile['hangTabs'] else 0
    )
    hangGoesOnPastEmpty = (
        items is not None and engineProfile['hangsSpacesPerTextFrame']
    )
    testsHyphenBeforeAtomic = engineProfile['testsHyphenBeforeAtomic']
    zeroWidthGlueTakesLine = engineProfile['zeroWidthGlueTakesLine']
    tabsInAppUnits = engineProfile['tabsInAppUnits']
    paddedOpeningFit = engineProfile['paddedOpeningFit']
    hardBreakItemRetreat = engineProfile['hardBreakItemRetreat']
    availableWidth = _jsMax(0, maxWidth)
    fitLimit = availableWidth + engineProfile['lineFitEpsilon']
    retreatsFromUnfitHyphen = prepared['discretionaryHyphenContexts'] is not None
    reservesHyphenWidth = engineProfile['unfitHyphenRetreat'] == 'reduced-width'
    reservedHyphenWidth = (
        discretionaryHyphenWidth if reservesHyphenWidth else 0
    )
    keepsFirstBreak = (
        retreatsFromUnfitHyphen
        and engineProfile['unfitHyphenRetreat'] == 'full-width-or-first'
    )
    hyphenEndKeepsJoin = engineProfile['unfitHyphenRetreat'] == 'full-width'

    lastLineWidth = None
    while True:
        lineStartSegmentIndex = cursor['segmentIndex']
        lineStartGraphemeIndex = cursor['graphemeIndex']
        lineW = 0
        hasContent = False
        lineEndSegmentIndex = lineStartSegmentIndex
        lineEndGraphemeIndex = lineStartGraphemeIndex
        pendingBreakSegmentIndex = -1
        pendingBreakWidth = 0
        fitBreakSegmentIndex = -1
        fitBreakPaintWidth = 0
        hangEndSegmentIndex = -1
        hangStartWidth = 0
        hangStays = False
        hangEdgesWidth = 0
        lineEndTrimmed = 0
        zeroWidthPrefix = True
        afterUnspacedControl = False
        endSegmentIndex = -1
        endGraphemeIndex = 0
        endWidth = 0
        returnsFromHyphen = False

        lineWidth = None
        if (segmentFlags[lineStartSegmentIndex] & KIND_BITS) == HARD_BREAK:
            cursor['segmentIndex'] = lineStartSegmentIndex + 1
            cursor['graphemeIndex'] = 0
            lineWidth = (
                0
                if lineStartExtras is None
                else lineStartExtras[lineStartSegmentIndex]
            )
        else:
            try:
                consumedEndSegmentIndex = segmentCount
                for i in range(lineStartSegmentIndex, segmentCount):
                    flags = segmentFlags[i]
                    kind = flags & KIND_BITS
                    if kind == HARD_BREAK:
                        consumedEndSegmentIndex = i + 1
                        break

                    fillStart = 0
                    fillSpacing = 0
                    spaced = (flags & SPACED) != 0
                    breakAfter = ((1 << kind) & BREAK_AFTER_KINDS) != 0
                    startGraphemeIndex = (
                        lineStartGraphemeIndex
                        if i == lineStartSegmentIndex
                        else 0
                    )
                    gap = (
                        letterSpacing
                        if letterSpacing != 0
                        and hasContent
                        and not zeroWidthPrefix
                        and not afterUnspacedControl
                        else 0
                    )
                    leadingSpacing = 0
                    if letterSpacing != 0 and (
                        spaced
                        or kind == CONTROL
                        or kind == TAB
                        or kind == OBJECT
                        or (openingEdges is not None and openingEdges[i] != 0)
                    ):
                        leadingSpacing = gap
                        afterUnspacedControl = not spaced
                    if kind != ZERO_WIDTH_BREAK and kind != ZERO_WIDTH_GLUE:
                        zeroWidthPrefix = False

                    if kind != TAB:
                        w = widths[i]
                    elif items is None:
                        w = getTabAdvance(
                            lineW + leadingSpacing,
                            tabStopAdvance,
                            minimumTabAdvance,
                            tabsInAppUnits,
                        )
                    else:
                        w = getItemTabAdvance(
                            prepared,
                            items,
                            i,
                            lineW + leadingSpacing
                            if hasContent
                            else (
                                0
                                if lineStartExtras is None
                                else lineStartExtras[i]
                            ),
                            tabsInAppUnits,
                        )
                    advance = leadingSpacing + w
                    endTrim = 0 if lineEndTrims is None else lineEndTrims[i]

                    if kind == SOFT_HYPHEN and startGraphemeIndex == 0:
                        if hasContent:
                            hyphenWidth = discretionaryHyphenWidth
                            fitsHyphen = True
                            if items is not None:
                                if (
                                    retreatsFromUnfitHyphen
                                    and i > lineStartSegmentIndex
                                    and (
                                        segmentFlags[i - 1] & KIND_BITS
                                    )
                                    == OBJECT
                                ):
                                    fitBreakSegmentIndex = i
                                    fitBreakPaintWidth = lineW
                                if (
                                    hangGoesOnPastEmpty
                                    and hangEndSegmentIndex == i
                                ):
                                    hangEndSegmentIndex = i + 1
                                    hangStartWidth = _jsMax(
                                        hangStartWidth,
                                        _jsMin(lineW, availableWidth),
                                    )
                                if hyphenWidths is not None:
                                    hyphenWidth = hyphenWidths[i]
                                fitsHyphen = (
                                    testsHyphenBeforeAtomic
                                    or i + 1 == segmentCount
                                    or (segmentFlags[i + 1] & KIND_BITS)
                                    != OBJECT
                                    or (
                                        openingEdges is not None
                                        and openingEdges[i + 1] != 0
                                    )
                                )
                            lineEndSegmentIndex = i + 1
                            lineEndGraphemeIndex = 0
                            if (
                                i + 1 < segmentCount
                                and (segmentFlags[i + 1] & KIND_BITS)
                                != HARD_BREAK
                            ):
                                pendingBreakSegmentIndex = i + 1
                                pendingBreakWidth = lineW + hyphenWidth
                                if retreatsFromUnfitHyphen and (
                                    (
                                        pendingBreakWidth
                                        if fitsHyphen
                                        else lineW
                                    )
                                    <= fitLimit
                                    or (
                                        keepsFirstBreak
                                        and fitBreakSegmentIndex < 0
                                    )
                                ):
                                    fitBreakSegmentIndex = (
                                        pendingBreakSegmentIndex
                                    )
                                    fitBreakPaintWidth = pendingBreakWidth
                        continue

                    fitAdvance = 0
                    if (
                        letterSpacing != 0
                        and not spaced
                        and (
                            not breakAfter
                            or (
                                kind == ZERO_WIDTH_BREAK
                                and (flags & DROPPED) == 0
                            )
                        )
                        and kind != CONTROL
                    ):
                        fitAdvance = gap + w
                    elif (
                        kind == TAB
                        if breakAfter
                        else (w != 0 or kind == CONTROL)
                    ):
                        contribution = w + (
                            letterSpacing if spaced else 0
                        )
                        if contribution != 0:
                            fitAdvance = leadingSpacing + contribution

                    hangs = ((1 << kind) & hangingKinds) != 0
                    if (
                        hangGoesOnPastEmpty
                        and kind == ZERO_WIDTH_BREAK
                        and hangEndSegmentIndex == i
                        and (
                            (flags & DROPPED) != 0
                            or (
                                hangStartWidth - hangEdgesWidth <= fitLimit
                                and (
                                    items.get('hangEnds') is None
                                    or items['hangEnds'][i] == 0
                                )
                            )
                        )
                    ):
                        hangs = True
                    if hangs:
                        if hangEndSegmentIndex != i:
                            hangStartWidth = (
                                lineW - lineEndTrimmed + leadingSpacing
                            )
                            hangStays = False
                            if (
                                items is not None
                                and i > lineStartSegmentIndex
                                and (
                                    segmentFlags[i - 1] & KIND_BITS
                                )
                                == OBJECT
                            ):
                                hangStays = staysAfterObject(
                                    segmentFlags,
                                    segmentCount,
                                    i,
                                    hangingKinds,
                                )
                                if not hangStays:
                                    pendingBreakSegmentIndex = i
                                    pendingBreakWidth = lineW - lineEndTrimmed
                            hangEdgesWidth = 0
                        hangEndSegmentIndex = i + 1
                        if openingEdges is not None:
                            hangStartWidth += openingEdges[i]
                            hangEdgesWidth += openingEdges[i]

                    if (
                        not hasContent
                        and kind == ZERO_WIDTH_GLUE
                        and not zeroWidthGlueTakesLine
                    ):
                        lineEndSegmentIndex = i + 1
                        lineEndGraphemeIndex = 0
                        continue

                    if not hasContent:
                        if startGraphemeIndex > 0:
                            fillStart = startGraphemeIndex
                        else:
                            startExtra = (
                                0
                                if lineStartExtras is None
                                else lineStartExtras[i]
                            )
                            startTrim = (
                                overflowLineEndTrims[i]
                                if overflowLineEndTrims is not None
                                and fitAdvance
                                + startExtra
                                - overflowLineEndTrims[i]
                                <= fitLimit
                                else endTrim
                            )
                            if (
                                fitAdvance + startExtra - startTrim
                                > fitLimit
                                and breakableFitAdvances[i] is not None
                                and not hangs
                            ):
                                fillStart = 0
                            else:
                                hasContent = True
                                lineEndSegmentIndex = i + 1
                                lineEndGraphemeIndex = 0
                                lineW = w + startExtra
                                if hangs:
                                    hangStartWidth += startExtra
                                lineEndTrimmed = (
                                    startTrim
                                    if fitAdvance + startExtra > fitLimit
                                    and kind != OBJECT
                                    else 0
                                )
                                if (
                                    itemEndHalts is not None
                                    and lineEndTrimmed != 0
                                    and itemEndHalts[i] != 0
                                ):
                                    lineW -= lineEndTrimmed
                                    lineEndTrimmed = 0
                                if breakAfter and (
                                    i + 1 == segmentCount
                                    or (segmentFlags[i + 1] & UNBROKEN) == 0
                                ):
                                    pendingBreakSegmentIndex = i + 1
                                    pendingBreakWidth = (
                                        hangStartWidth
                                        if hangs
                                        else (
                                            lineW
                                            if kind == TAB
                                            else lineW - advance
                                        )
                                    )
                                if (
                                    retreatsFromUnfitHyphen
                                    and breakAfter
                                    and pendingBreakWidth
                                    + (
                                        reservedHyphenWidth
                                        if hyphenRooms is None
                                        or pendingBreakSegmentIndex < 0
                                        else hyphenRooms[
                                            pendingBreakSegmentIndex
                                        ]
                                    )
                                    <= fitLimit
                                ):
                                    fitBreakSegmentIndex = (
                                        pendingBreakSegmentIndex
                                    )
                                    fitBreakPaintWidth = pendingBreakWidth
                                continue
                    else:
                        newFitW = (
                            hangStartWidth - hangEdgesWidth
                            if hangs
                            else lineW + fitAdvance
                        )
                        overflows = newFitW - endTrim > fitLimit
                        if items is not None:
                            placesEmptyObject = False
                            if (
                                emptyObjectSpaces is not None
                                and kind == OBJECT
                                and w == 0
                                and newFitW > fitLimit
                            ):
                                contentW = (
                                    hangStartWidth
                                    if hangEndSegmentIndex == i
                                    else lineW
                                )
                                space = emptyObjectSpaces[i]
                                placesEmptyObject = contentW <= fitLimit or not (
                                    (
                                        space >= 0
                                        and contentW - space > fitLimit
                                    )
                                    or (
                                        emptyObjectReturns is not None
                                        and emptyObjectReturns[i] == 1
                                    )
                                )
                            narrowsOverflow = (
                                fitAdvance < 0
                                and kind != ZERO_WIDTH_BREAK
                                and lineW - lineEndTrimmed > fitLimit
                            )
                            overflows = (
                                (overflows or narrowsOverflow)
                                and not (hangs and hangStays)
                                and not placesEmptyObject
                            )
                            if (
                                hangGoesOnPastEmpty
                                and not overflows
                                and hangEndSegmentIndex == i
                                and kind == OBJECT
                                and w == 0
                            ):
                                hangEndSegmentIndex = i + 1
                                hangStartWidth = _jsMax(
                                    hangStartWidth,
                                    _jsMin(lineW + advance, availableWidth),
                                )
                        if overflows:
                            contentW = lineW - lineEndTrimmed
                            if breakAfter:
                                afterObject = (
                                    kind == ZERO_WIDTH_BREAK
                                    and (
                                        segmentFlags[i - 1] & KIND_BITS
                                    )
                                    == OBJECT
                                )
                                if (
                                    kind == ZERO_WIDTH_BREAK
                                    and (flags & DROPPED) == 0
                                ):
                                    stays = afterObject and (
                                        engineProfile[
                                            'zeroWidthSpaceStaysAfterAtomic'
                                        ]
                                        or (
                                            openingEdges is not None
                                            and openingEdges[i - 1] != 0
                                        )
                                    )
                                else:
                                    stays = (hangs or kind != TAB) and (
                                        contentW <= fitLimit
                                        or (
                                            pendingBreakSegmentIndex < 0
                                            and kind
                                            in (SPACE, ZERO_WIDTH_BREAK)
                                        )
                                        or afterObject
                                    )
                                if stays:
                                    endWidth = (
                                        hangStartWidth if hangs else contentW
                                    )
                                    lineW += advance
                                    endSegmentIndex = i + 1
                                    if kind == ZERO_WIDTH_BREAK:
                                        while (
                                            endSegmentIndex < segmentCount
                                            and (
                                                segmentFlags[endSegmentIndex]
                                                & KIND_BITS
                                            )
                                            == ZERO_WIDTH_BREAK
                                        ):
                                            endSegmentIndex += 1
                                    endGraphemeIndex = 0
                                    raise _LineDecided

                            if (
                                kind == TAB
                                and not hangs
                                and pendingBreakSegmentIndex < 0
                            ):
                                endSegmentIndex = i
                                endGraphemeIndex = 0
                                endWidth = (
                                    hangStartWidth
                                    if hangEndSegmentIndex == i
                                    and i > lineStartSegmentIndex
                                    else contentW
                                )
                                raise _LineDecided

                            unbroken = (flags & UNBROKEN) != 0
                            joinsOpeningEdge = (
                                kind == OBJECT
                                and unbroken
                                and hangEndSegmentIndex == i
                                and (
                                    (
                                        paddedOpeningFit == 'start'
                                        and hangStartWidth
                                        - hangEdgesWidth / 2
                                        <= fitLimit
                                        and lineW - hangEdgesWidth / 2
                                        > fitLimit
                                    )
                                    or (
                                        paddedOpeningFit == 'placed'
                                        and hangStartWidth
                                        - hangEdgesWidth
                                        + w
                                        - endTrim
                                        <= fitLimit
                                    )
                                )
                            )
                            if joinsOpeningEdge:
                                hangEndSegmentIndex = i + 1
                                hangStartWidth += w
                                hangEdgesWidth += w
                                lineW += advance
                                lineEndSegmentIndex = i + 1
                                lineEndGraphemeIndex = 0
                                continue

                            if unbroken and pendingBreakSegmentIndex >= 0:
                                lineEndSegmentIndex = pendingBreakSegmentIndex
                                lineEndGraphemeIndex = 0
                            if (
                                not unbroken
                                or pendingBreakSegmentIndex >= 0
                            ):
                                returnsFromHyphen = True
                                raise _LineDecided
                            if (
                                overflowLineEndTrims is not None
                                and newFitW - overflowLineEndTrims[i]
                                <= fitLimit
                            ):
                                lineW += advance
                                lineEndSegmentIndex = i + 1
                                lineEndGraphemeIndex = 0
                                lineEndTrimmed = overflowLineEndTrims[i]
                                if (
                                    itemEndHalts is not None
                                    and itemEndHalts[i] != 0
                                ):
                                    lineW -= lineEndTrimmed
                                    lineEndTrimmed = 0
                                continue

                            if (
                                kind == OBJECT
                                and hardBreakItemRetreat != 'item'
                                and i + 1 < segmentCount
                                and (
                                    segmentFlags[i + 1] & KIND_BITS
                                )
                                == HARD_BREAK
                            ):
                                beforeFlags = segmentFlags[i - 1]
                                beforeKind = beforeFlags & KIND_BITS
                                spaceAdvances = (
                                    breakableFitAdvances[i - 1]
                                    if beforeKind == PRESERVED_SPACE
                                    else None
                                )
                                if spaceAdvances is not None:
                                    count = len(spaceAdvances)
                                    spaceAdvance = spaceAdvances[0]
                                    moved = (
                                        1
                                        if hardBreakItemRetreat != 'fit'
                                        or lineW <= fitLimit
                                        else (
                                            _jsMin(
                                                count,
                                                _jsCeil(
                                                    (
                                                        lineW
                                                        - fitLimit
                                                    )
                                                    / spaceAdvance
                                                ),
                                            )
                                            if spaceAdvance > 0
                                            else count
                                        )
                                    )
                                    contentStart = (
                                        lineStartSegmentIndex + 1
                                        if openingEdges is not None
                                        and openingEdges[
                                            lineStartSegmentIndex
                                        ]
                                        != 0
                                        else lineStartSegmentIndex
                                    )
                                    if (
                                        i - 1 > contentStart
                                        or count - moved
                                        > lineStartGraphemeIndex
                                    ):
                                        endSegmentIndex = i - 1
                                        endGraphemeIndex = count - moved
                                        endWidth = hangStartWidth
                                        raise _LineDecided
                                beforeAdvances = (
                                    breakableFitAdvances[i - 1]
                                    if beforeKind == TEXT
                                    or beforeKind == CONTROL
                                    else None
                                )
                                spacing = (
                                    letterSpacing
                                    if (beforeFlags & SPACED) != 0
                                    else 0
                                )
                                if beforeAdvances is not None and (
                                    i - 1 > lineStartSegmentIndex
                                    or len(beforeAdvances) - 1
                                    > lineStartGraphemeIndex
                                ):
                                    endSegmentIndex = i - 1
                                    endGraphemeIndex = (
                                        len(beforeAdvances) - 1
                                    )
                                    endWidth = (
                                        lineW
                                        - beforeAdvances[endGraphemeIndex]
                                        - spacing
                                    )
                                    raise _LineDecided
                                if (
                                    beforeAdvances is None
                                    and (beforeKind == TEXT
                                         or beforeKind == CONTROL)
                                    and i - 1 > lineStartSegmentIndex
                                ):
                                    endSegmentIndex = i - 1
                                    endGraphemeIndex = 0
                                    endWidth = (
                                        lineW - widths[i - 1] - spacing
                                    )
                                    raise _LineDecided
                                if spaceAdvances is not None or (
                                    beforeKind != PRESERVED_SPACE
                                    and beforeKind != TAB
                                ):
                                    lineW += advance
                                    lineEndSegmentIndex = i + 1
                                    lineEndGraphemeIndex = 0
                                    lineEndTrimmed = 0
                                    continue
                            if breakableFitAdvances[i] is None:
                                returnsFromHyphen = True
                                raise _LineDecided
                            fillStart = 0
                            fillSpacing = leadingSpacing
                        else:
                            if (
                                (flags & RETURNABLE) != 0
                                and not breakAfter
                                and pendingBreakSegmentIndex != i
                            ):
                                pendingBreakSegmentIndex = i
                                pendingBreakWidth = lineW
                            if (
                                retreatsFromUnfitHyphen
                                and not breakAfter
                                and (flags & UNBROKEN) == 0
                                and i > lineStartSegmentIndex
                                and not breaksAfterKind(
                                    segmentFlags[i - 1] & KIND_BITS
                                )
                                and (
                                    not reservesHyphenWidth
                                    or lineW
                                    + (
                                        discretionaryHyphenWidth
                                        if hyphenRooms is None
                                        else hyphenRooms[i]
                                    )
                                    <= fitLimit
                                )
                            ):
                                fitBreakSegmentIndex = i
                                fitBreakPaintWidth = lineW
                            lineEndSegmentIndex = i + 1
                            lineEndGraphemeIndex = 0
                            if (
                                itemEndHalts is not None
                                and newFitW > fitLimit
                                and itemEndHalts[i] != 0
                            ):
                                lineW += advance - endTrim
                                lineEndTrimmed = 0
                            else:
                                lineW += advance
                                if fitAdvance != 0 and not hangs:
                                    lineEndTrimmed = (
                                        endTrim
                                        if newFitW > fitLimit
                                        and kind != OBJECT
                                        else 0
                                    )
                            if breakAfter and (
                                i + 1 == segmentCount
                                or (segmentFlags[i + 1] & UNBROKEN) == 0
                            ):
                                pendingBreakSegmentIndex = i + 1
                                pendingBreakWidth = (
                                    hangStartWidth
                                    if hangs
                                    else (
                                        lineW
                                        if kind == TAB
                                        else lineW - advance - lineEndTrimmed
                                    )
                                )
                            if (
                                retreatsFromUnfitHyphen
                                and breakAfter
                                and pendingBreakWidth
                                + (
                                    reservedHyphenWidth
                                    if hyphenRooms is None
                                    or pendingBreakSegmentIndex < 0
                                    else hyphenRooms[
                                        pendingBreakSegmentIndex
                                    ]
                                )
                                <= fitLimit
                            ):
                                fitBreakSegmentIndex = pendingBreakSegmentIndex
                                fitBreakPaintWidth = pendingBreakWidth
                            continue

                    fitAdvances = breakableFitAdvances[i]
                    fitCount = len(fitAdvances)
                    g = fillStart
                    while g < fitCount:
                        baseGw = fitAdvances[g]
                        if not hasContent:
                            hasContent = True
                            lineEndSegmentIndex = i
                            lineEndGraphemeIndex = g + 1
                            startExtras = (
                                None
                                if breakableLineStartExtras is None
                                else breakableLineStartExtras[i]
                            )
                            lineW = (
                                baseGw
                                if startExtras is None
                                else baseGw + startExtras[g]
                            )
                            if g > 0:
                                if insideExtras is not None:
                                    lineW += insideExtras[i]
                            elif fillExtras is not None:
                                lineW += fillExtras[i]
                        else:
                            candidatePaintWidth = lineW + (
                                baseGw
                                + (letterSpacing if g > fillStart else fillSpacing)
                            )
                            if (
                                candidatePaintWidth + letterSpacing
                                > fitLimit
                            ):
                                raise _LineDecided
                            lineW = candidatePaintWidth
                            lineEndSegmentIndex = i
                            lineEndGraphemeIndex = g + 1
                        g += 1
                    if (
                        hasContent
                        and lineEndSegmentIndex == i
                        and lineEndGraphemeIndex == fitCount
                    ):
                        lineEndSegmentIndex = i + 1
                        lineEndGraphemeIndex = 0

                endSegmentIndex = consumedEndSegmentIndex
                endGraphemeIndex = 0
                if (
                    pendingBreakSegmentIndex == consumedEndSegmentIndex
                    and lineEndGraphemeIndex == 0
                ):
                    endWidth = pendingBreakWidth
                    returnsFromHyphen = True
                else:
                    endWidth = lineW - lineEndTrimmed
            except _LineDecided:
                pass

            if hasContent:
                if (
                    returnsFromHyphen
                    and fitBreakSegmentIndex >= 0
                    and pendingBreakSegmentIndex == lineEndSegmentIndex
                    and lineEndGraphemeIndex == 0
                    and returnsFromUnfitHyphen(
                        prepared,
                        lineStartSegmentIndex,
                        lineEndSegmentIndex,
                        pendingBreakWidth,
                        fitLimit,
                        hyphenEndKeepsJoin,
                    )
                ):
                    endSegmentIndex = fitBreakSegmentIndex
                    endGraphemeIndex = 0
                    endWidth = fitBreakPaintWidth
                elif endSegmentIndex < 0:
                    endSegmentIndex = lineEndSegmentIndex
                    endGraphemeIndex = lineEndGraphemeIndex
                    if (
                        pendingBreakSegmentIndex == lineEndSegmentIndex
                        and lineEndGraphemeIndex == 0
                    ):
                        endWidth = pendingBreakWidth
                    elif (
                        items is not None
                        and hangEndSegmentIndex == lineEndSegmentIndex
                        and lineEndGraphemeIndex == 0
                    ):
                        endWidth = hangStartWidth
                    else:
                        endWidth = lineW - lineEndTrimmed
                cursor['segmentIndex'] = endSegmentIndex
                cursor['graphemeIndex'] = endGraphemeIndex
                hangsWhereUnfit = (
                    endGraphemeIndex == 0
                    and hangEndSegmentIndex >= 0
                    and (
                        endSegmentIndex == hangEndSegmentIndex
                        or endSegmentIndex == hangEndSegmentIndex + 1
                    )
                    and (
                        hangEndSegmentIndex == segmentCount
                        or (segmentFlags[hangEndSegmentIndex] & KIND_BITS)
                        == HARD_BREAK
                    )
                )
                paintWidth = (
                    (
                        lineW - lineEndTrimmed
                        if hangsWhereUnfit
                        else endWidth
                    )
                    + getTerminalLetterSpacing(
                        prepared,
                        openingEdges,
                        hangingKinds,
                        lineStartSegmentIndex,
                        lineStartGraphemeIndex,
                        endSegmentIndex,
                        endGraphemeIndex,
                    )
                )
                lineWidth = (
                    _jsMax(
                        hangStartWidth,
                        _jsMin(paintWidth, availableWidth),
                    )
                    if hangsWhereUnfit
                    else paintWidth
                )
        if lineWidth is None:
            break
        lastLineWidth = lineWidth
        if stats is not None:
            stats['lineCount'] += 1
            if lineWidth > stats['maxLineWidth']:
                stats['maxLineWidth'] = lineWidth
        if onLine is not None:
            onLine(
                lineWidth,
                lineStartSegmentIndex,
                lineStartGraphemeIndex,
                cursor['segmentIndex'],
                cursor['graphemeIndex'],
            )
        if singleLine or not normalizePreparedLineStart(prepared, cursor):
            break
    return lastLineWidth


def stepPreparedSimpleLineGeometry(prepared, cursor, maxWidth):
    widths = prepared['widths']
    segmentFlags = prepared['segmentFlags']
    breakableFitAdvances = prepared['breakableFitAdvances']
    breakableLineStartExtras = prepared.get('breakableLineStartExtras')
    lineStartExtras = prepared['lineStartExtras']
    lineEndTrims = prepared['lineEndTrims']
    overflowLineEndTrims = prepared['overflowLineEndTrims']
    engineProfile = getEngineProfile()
    fitLimit = _jsMax(0, maxWidth) + engineProfile['lineFitEpsilon']
    start = cursor['segmentIndex']

    startAdvances = breakableFitAdvances[start]
    startW = (
        widths[start]
        if lineStartExtras is None
        else widths[start] + lineStartExtras[start]
    )
    startEndTrim = 0 if lineEndTrims is None else lineEndTrims[start]
    startTrim = (
        overflowLineEndTrims[start]
        if overflowLineEndTrims is not None
        and startW - overflowLineEndTrims[start] <= fitLimit
        else startEndTrim
    )
    endTrimmed = 0
    if cursor['graphemeIndex'] > 0 or (
        startW - startTrim > fitLimit and startAdvances is not None
    ):
        fitAdvances = startAdvances
        startExtras = (
            None
            if breakableLineStartExtras is None
            else breakableLineStartExtras[start]
        )
        g = cursor['graphemeIndex'] + 1
        lineW = (
            fitAdvances[g - 1]
            if startExtras is None
            else fitAdvances[g - 1] + startExtras[g - 1]
        )
        items = prepared.get('items')
        if items is not None:
            if g > 1:
                if items.get('insideExtras') is not None:
                    lineW += items['insideExtras'][start]
            elif items.get('fillExtras') is not None:
                lineW += items['fillExtras'][start]
        while g < len(fitAdvances):
            if lineW + fitAdvances[g] > fitLimit:
                cursor['graphemeIndex'] = g
                return lineW
            lineW += fitAdvances[g]
            g += 1
    else:
        lineW = startW
        if startW > fitLimit:
            endTrimmed = startTrim

    for i in range(start + 1, len(widths)):
        w = widths[i]
        endTrim = 0 if lineEndTrims is None else lineEndTrims[i]
        if lineW + w - endTrim > fitLimit:
            kind = segmentFlags[i] & KIND_BITS
            end = i
            if kind == SPACE:
                end = i + 1
            elif (
                kind == ZERO_WIDTH_BREAK
                and engineProfile['zeroWidthSpaceStaysAfterAtomic']
                and (segmentFlags[i - 1] & KIND_BITS) == OBJECT
            ):
                end = i + 1
                while (
                    end < len(widths)
                    and (segmentFlags[end] & KIND_BITS) == ZERO_WIDTH_BREAK
                ):
                    end += 1
            cursor['segmentIndex'] = end
            cursor['graphemeIndex'] = 0
            if end == i and breaksAfterKind(
                segmentFlags[i - 1] & KIND_BITS
            ):
                return lineW - widths[i - 1]
            return lineW - endTrimmed
        lineW += w
        endTrimmed = endTrim if lineW > fitLimit else 0
    cursor['segmentIndex'] = len(widths)
    cursor['graphemeIndex'] = 0
    return lineW - endTrimmed


def stepPreparedLineGeometryFromStart(prepared, cursor, maxWidth):
    if prepared['simpleLineWalkFastPath']:
        return stepPreparedSimpleLineGeometry(prepared, cursor, maxWidth)
    return walkPreparedComplexLines(prepared, cursor, maxWidth, None, None, True)


# Legacy compatibility helpers used by older embedding code and tests. The
# upstream names above stay primary.
def stepPreparedLineGeometry(prepared, cursor, maxWidth):
    if not normalizePreparedLineStart(prepared, cursor):
        return None
    return stepPreparedLineGeometryFromStart(prepared, cursor, maxWidth)


def stepPreparedLineGeometryFromChunk(prepared, cursor, chunkIndex, maxWidth):
    # Chunks are no longer part of prepared handles; every older chunk start is
    # a normalized line start in the new walker.
    return stepPreparedLineGeometryFromStart(prepared, cursor, maxWidth)


def measurePreparedLineGeometry(prepared, maxWidth):
    stats = {'lineCount': 0, 'maxLineWidth': 0}
    walkPreparedLinesRaw(prepared, maxWidth, None, stats)
    return stats
