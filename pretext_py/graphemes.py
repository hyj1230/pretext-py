# Grapheme clusters as each engine's Intl.Segmenter finds them. Ported from
# chenglou/pretext @ 6ed1edd294698374ab2fb0d3eb36276527084879
# src/graphemes.ts.

from .intl_segmenter_py import String
from .line_breaks import getBreakRules, getClass, START_STATE

CLUSTER_END = 0x80


def isBidiControl(cp):
    return (((cp & 0xff00) == 0x2000 and (
        (0x202a <= cp <= 0x202e) or (0x2066 <= cp <= 0x2069) or (cp & ~1) == 0x200e
    )) or cp == 0x061c)


def parseGraphemeRules(table):
    rules = getBreakRules('chromium/char' if table == 'gecko/char' else table)
    width = rules['rowWidth']
    rows = rules['rows']
    catCount = rules['catCount']
    states = len(rows) // width
    transitions = [0] * (states * catCount)
    for state in range(states):
        base = state * width
        startRow = START_STATE * width
        for category in range(catCount):
            nxt = rows[base + 3 + category]
            if nxt == 0 or rows[nxt * width] > 1:
                transitions[state * catCount + category] = CLUSTER_END | rows[startRow + 3 + category]
            else:
                transitions[state * catCount + category] = nxt
    skipped = getClass(rules['classes'], 0x00ad) if table == 'gecko/char' else -1
    return {'rules': rules, 'transitions': transitions, 'skipped': skipped}


graphemeRules = {}


def findGraphemeEnds(table, text, start, end, ends):
    if isinstance(text, str):
        text = String(text)
    rulesInfo = graphemeRules.get(table)
    if rulesInfo is None:
        rulesInfo = graphemeRules[table] = parseGraphemeRules(table)
    rules = rulesInfo['rules']
    transitions = rulesInfo['transitions']
    skipped = rulesInfo['skipped']
    catCount = rules['catCount']
    state = START_STATE
    count = 0
    i = start
    while i < end:
        c = text.charCodeAt(i)
        nxt = i + 1
        if (c & 0xfc00) == 0xd800 and nxt < end:
            trail = text.charCodeAt(nxt)
            if (trail & 0xfc00) == 0xdc00:
                nxt += 1
                c = ((c - 0xd800) << 10) + trail - 0xdc00 + 0x10000
        category = getClass(rules['classes'], c)
        if category == skipped and (c == 0x00ad or isBidiControl(c)):
            i = nxt
            continue
        transition = transitions[state * catCount + category]
        if (transition & CLUSTER_END) != 0:
            if ends is not None:
                if count < len(ends):
                    ends[count] = i
                else:
                    ends.append(i)
            count += 1
        state = transition & ~CLUSTER_END
        i = nxt
    if state != START_STATE:
        if ends is not None:
            if count < len(ends):
                ends[count] = end
            else:
                ends.append(end)
        count += 1
    return count
