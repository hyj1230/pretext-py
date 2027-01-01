from .analysis import HARD_BREAK, KIND_BITS, SOFT_HYPHEN, ZERO_WIDTH_BREAK, ZERO_WIDTH_GLUE
from .graphemes import findGraphemeEnds
from .line_break import isDiscretionaryLineEnd
from .measurement import getEngineProfile
from .intl_segmenter_py import String


lineTextCacheGeneration = 0


class _LineTextCache(dict):
    pass


def getLineTextCache(prepared):
    # The cache belongs to the prepared object, like upstream's WeakMap.
    cache = getattr(prepared, '_lineTextCache', None)
    cacheGeneration = getattr(prepared, '_lineTextCacheGeneration', None)
    if cache is None and isinstance(prepared, dict):
        # Fallback for copies of prepared data that lost the dict subclass.
        cache = prepared.get('_lineTextCache')
        cacheGeneration = prepared.get('_lineTextCacheGeneration')

    if cache is not None and cacheGeneration == lineTextCacheGeneration:
        return cache

    cache = _LineTextCache()
    try:
        prepared._lineTextCache = cache
        prepared._lineTextCacheGeneration = lineTextCacheGeneration
    except (AttributeError, TypeError):
        prepared['_lineTextCache'] = cache
        prepared['_lineTextCacheGeneration'] = lineTextCacheGeneration
    return cache


def clearLineTextCaches():
    global lineTextCacheGeneration
    lineTextCacheGeneration += 1


def getGraphemeEnds(prepared, segmentIndex):
    cache = getLineTextCache(prepared)
    ends = cache.get(segmentIndex)
    if ends is None:
        segment = prepared['segments'][segmentIndex]
        ends = [0] * segment.length
        findGraphemeEnds(getEngineProfile()['graphemeTable'], segment, 0, segment.length, ends)
        cache[segmentIndex] = ends
    return ends


def getGraphemeStart(prepared, segmentIndex, graphemeIndex):
    return 0 if graphemeIndex == 0 else getGraphemeEnds(prepared, segmentIndex)[graphemeIndex - 1]


def buildRangeText(prepared, startSegmentIndex, startGraphemeIndex, endSegmentIndex, endGraphemeIndex):
    segmentFlags = prepared['segmentFlags']
    segmentCount = len(prepared['segments'])
    segmentEnd = endSegmentIndex if endSegmentIndex < segmentCount else segmentCount
    text = String('')
    for i in range(startSegmentIndex, segmentEnd):
        kind = segmentFlags[i] & KIND_BITS
        if (
            kind == SOFT_HYPHEN or kind == HARD_BREAK or
            ((kind == ZERO_WIDTH_GLUE or kind == ZERO_WIDTH_BREAK) and
             prepared['segments'][i].charCodeAt(0) == 0x00AD)
        ):
            continue
        if i == startSegmentIndex and startGraphemeIndex > 0:
            text = text + prepared['segments'][i].slice(getGraphemeStart(prepared, i, startGraphemeIndex))
        else:
            text = text + prepared['segments'][i]

    if endGraphemeIndex > 0 and endSegmentIndex < segmentCount:
        text = text + prepared['segments'][endSegmentIndex].slice(
            getGraphemeStart(
                prepared,
                endSegmentIndex,
                startGraphemeIndex if startSegmentIndex == endSegmentIndex else 0,
            ),
            getGraphemeStart(prepared, endSegmentIndex, endGraphemeIndex),
        )

    return text


def buildLineTextFromRange(prepared, startSegmentIndex, startGraphemeIndex, endSegmentIndex, endGraphemeIndex):
    text = buildRangeText(prepared, startSegmentIndex, startGraphemeIndex, endSegmentIndex, endGraphemeIndex)
    return text + '-' if isDiscretionaryLineEnd(
        prepared['segmentFlags'],
        len(prepared['widths']),
        endSegmentIndex,
        endGraphemeIndex,
    ) else text
