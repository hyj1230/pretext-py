# Python port of chenglou/pretext src/line-breaks.ts at commit
# 6ed1edd294698374ab2fb0d3eb36276527084879.
#
# Break opportunities as Chrome and Safari find them: ports of Blink's and WebKit's
# line-break scans over their own pair tables and ICU line rules, which
# scripts/generate-engine-break-data.ts writes to src/generated/engine-break-data.ts.
#
# The generated tables are the Python translations in
# pretext_py/generated/engine_break_data.py. Text is read through the vendored UTF-16
# String helper so that offsets and surrogate handling match JavaScript.

import base64
import locale as _locale
import os

from .generated import engine_break_data as data
from .intl_segmenter_py import Segmenter, String
from .intl_segmenter_py.compat_util import ENCODE_TYPE
from .unicode_properties import (
  is_default_ignorable,
  is_emoji,
  is_hangul,
  is_letter_or_number,
  is_mark,
  is_punctuation,
  is_punctuation_but_dash_or_connector,
)


# What a scan marks at a position of its text, as bits. A line may start at a BREAK. The WebKit
# scan marks a FORCED_BREAK after a U+2028 or U+2029 that starts an item; a rich-inline
# paragraph's analysis marks an ITEM_START where one of its items starts, which starts a segment
# whether or not a line may start there.
BREAK = 1
CLUSTER_START = 2
FORCED_BREAK = 4
SOFT_HYPHEN_BREAK = 8
ITEM_START = 16


def _ensure_string(value):
  if isinstance(value, String):
    return value
  if isinstance(value, str):
    # surrogatepass keeps unpaired UTF-16 code units readable, as JavaScript strings allow.
    return String(value.encode(ENCODE_TYPE, 'surrogatepass'))
  return String(value)


def _locale_to_str(language):
  if language is None:
    return ''
  if isinstance(language, String):
    return str(language)
  return language


def _base64_bytes(value):
  if isinstance(value, String):
    value = str(value)
  return base64.b64decode(value)


def _to_int32(value):
  value &= 0xffffffff
  return value - 0x100000000 if value >= 0x80000000 else value


# The primary language subtag, ASCII case-insensitively, up to `-`, `_` or the
# end.
def getBreakLanguage(tag):
  if tag is None:
    return 'root'
  text = _ensure_string(tag)
  if text.length < 2:
    return 'root'
  if text.length > 2 and text.charCodeAt(2) != 0x2D and text.charCodeAt(2) != 0x5F:
    return 'root'
  first = text.charCodeAt(0) | 0x20
  second = text.charCodeAt(1) | 0x20
  if first == 0x6A and second == 0x61:
    return 'ja'
  if first == 0x6B and second == 0x6F:
    return 'ko'
  if first == 0x7A and second == 0x68:
    return 'zh'
  return 'root'


# The generated tables of bytes ship packed, in base64: the unpacked length, then runs of literal
# bytes, each followed by a copy of earlier bytes (length - 4, then distance back), every count a
# little-endian base-128 varint.
def unpackTable(packed):
  raw = _base64_bytes(packed)
  at = 0

  def varint():
    nonlocal at
    value = 0
    scale = 1
    while True:
      byte = raw[at]
      at += 1
      value += (byte & 0x7f) * scale
      scale *= 0x80
      if byte < 0x80:
        return value

  expected = varint()
  out_bytes = bytearray(expected)
  out = 0
  while at < len(raw):
    n = varint()
    if out + n > expected:
      raise ValueError('A packed table unpacked to the wrong length')
    out_bytes[out:out + n] = raw[at:at + n]
    out += n
    at += n
    if at >= len(raw):
      break
    length = varint() + 4
    source = out - varint()
    if source < 0 or out + length > expected:
      raise ValueError('A packed table unpacked to the wrong length')
    # A copy that overlaps the bytes it writes repeats them, so it goes one byte at a time.
    if source + length <= out:
      out_bytes[out:out + length] = out_bytes[source:source + length]
    else:
      for k in range(length):
        out_bytes[out + k] = out_bytes[source + k]
    out += length
  if out != expected:
    raise ValueError('A packed table unpacked to the wrong length')
  return out_bytes


# The little-endian base-128 varints a table in base64 holds. Tables of varints ship without
# unpackTable's packing, which saves them nothing once the bundle is compressed.
def unpackVarints(base64_text):
  raw = _base64_bytes(base64_text)
  values = [0] * len(raw)
  count = 0
  i = 0
  while i < len(raw):
    byte = raw[i]
    i += 1
    value = byte & 0x7f
    shift = 7
    while byte >= 0x80:
      byte = raw[i]
      i += 1
      value = _to_int32(value | _to_int32((byte & 0x7f) << (shift & 31)))
      shift += 7
    values[count] = _to_int32(value)
    count += 1
  return values[:count]


# A code point's class in one of the generated maps, in two loads: `index` has, for every 256 code
# points up to U+10FFFF, their block of `values`. Code points that share a class through a whole
# block share one block.
def getClass(table, c):
  return table['values'][(table['index'][c >> 8] << 8) | (c & 0xff)]


# The maps ship as one list of runs over U+0000..U+10FFFF, each run a length - 1 and a joint class:
# the joint classes are the classes all the maps together tell apart, so code points that the
# engines class alike are stored once. `remap` has one map's class for each joint class, and
# `blocks` is how many blocks its table takes. Throws for a list that doesn't end at U+10FFFF, an
# empty one included.
def unpackClassRuns(runs, remap, blocks):
  index = [0] * 0x1100
  values = [0] * (blocks << 8)
  # The block each class fills whole, once a run covers one.
  whole = [-1] * 0x100
  count = 0
  c = 0
  end = 0
  value = -1
  r = 0
  while r <= len(runs):
    # Runs of joint classes that are one class in this map make one run, [c, end), written once
    # the next run's class differs or no run is left.
    following = remap[runs[r + 1]] if r < len(runs) else -1
    if following != value:
      while c < end:
        block = c >> 8
        if (c & 0xff) == 0 and end - c >= 0x100:
          if whole[value] < 0:
            whole[value] = count
            values[count << 8:(count + 1) << 8] = [value] * 0x100
            count += 1
          index[block:end >> 8] = [whole[value]] * ((end >> 8) - block)
          c = end & ~0xff
        else:
          # A block that several runs share is its own: the first of them starts it.
          if (c & 0xff) == 0:
            index[block] = count
            count += 1
          stop = min(end, (block + 1) << 8)
          shift = (index[block] - block) << 8
          values[c + shift:stop + shift] = [value] * (stop - c)
          c = stop
      value = following
    if r < len(runs):
      end += runs[r] + 1
    r += 2
  if end != 0x110000:
    raise ValueError("The class runs don't cover U+0000..U+10FFFF")
  return {'index': index, 'values': values}


# The run list and the remaps, kept for the other maps the engine reads.
classRuns = None
classRemaps = None


def unpackClasses(map_name):
  global classRuns, classRemaps
  row, blocks = data.classMaps[map_name]
  if classRuns is None:
    classRuns = unpackVarints(data.classRunsVarints)
  if classRemaps is None:
    classRemaps = unpackTable(data.classRemapsPacked)
  start = row * data.jointClassCount
  return unpackClassRuns(classRuns, classRemaps[start:], blocks)


# Unicode properties the scans read, as the Python helpers replacing RegExp's \p{...}. The two
# bits per property and code point cache whether it was tested and whether the code point has it.
LETTER_OR_NUMBER = 0
MARK = 1
PUNCTUATION = 2
PUNCTUATION_BUT_DASH_OR_CONNECTOR = 3
DEFAULT_IGNORABLE = 4
EMOJI = 5
HANGUL = 6
PROPERTY_TESTS = (
  is_letter_or_number,
  is_mark,
  is_punctuation,
  is_punctuation_but_dash_or_connector,
  is_default_ignorable,
  is_emoji,
  is_hangul,
)
bmpProperties = None
astralProperties = {}


def hasProperty(cp, property_index):
  global bmpProperties
  if bmpProperties is None:
    bmpProperties = [0] * 0x10000
  has = 1 << (property_index * 2)
  if cp < 0x10000:
    bits = bmpProperties[cp]
  else:
    bits = astralProperties.get(cp, 0)
  if (bits & (has << 1)) == 0:
    bits |= (has << 1) | (has if PROPERTY_TESTS[property_index](cp) else 0)
    if cp < 0x10000:
      bmpProperties[cp] = bits
    else:
      astralProperties[cp] = bits
  return (bits & has) != 0


# The scans read word boundaries only inside runs of Thai, Lao, Khmer and Myanmar
# letters, where no locale changes them. They ask for the segmenter only when such a
# run shows up, so other text prepares without a word segmenter.
# The vendored Segmenter implements UAX #29 word boundaries; unlike Intl.Segmenter it has
# no ICU dictionary engines, so those scripts may see more breaks than Chrome or Safari.
wordSegmenter = None


def getWordSegmenter():
  global wordSegmenter
  if wordSegmenter is None:
    wordSegmenter = Segmenter(None, {'granularity': 'word'})
  return wordSegmenter


def clearWordSegmenter():
  global wordSegmenter
  wordSegmenter = None


# --- ICU's rule-based iterator over compiled line rules ---

START_STATE = 1  # rbbi.cpp:48
STOP_STATE = 0  # rbbi.cpp:51
ACCEPTING_UNCONDITIONAL = 1  # rbbidata.h:127


# A state table ships as its rows' differences from rows it repeats. The rows start as zeros or
# as `base`, another table's rows of the same shape. Then, for each row that differs from how it
# starts: the rows skipped since the last such row, how many rows back the row it copies is, or 0
# for none, how many cells differ after that, and for each the cells skipped since the last one and
# its value.
def unpackStateRows(width, states, base, differences):
  rows = [0] * (states * width)
  if base is not None:
    if len(base) > len(rows):
      raise ValueError('The state table base has the wrong shape')
    rows[:len(base)] = base
  i = 0
  row = -width
  while i < len(differences):
    row += (differences[i] + 1) * width
    i += 1
    back = differences[i] * width
    i += 1
    if back > 0:
      rows[row:row + width] = rows[row - back:row - back + width]
    at = row - 1
    n = differences[i]
    i += 1
    for _ in range(n):
      at += 1 + differences[i]
      i += 1
      rows[at] = differences[i] & 0xffff
      i += 1
  return rows


# A table's rows. The rows of the table they start from are unpacked for it and not kept.
def unpackTableRows(table):
  catCount, _, _, states, base, differences = data.ruleTables[table]
  return unpackStateRows(
    catCount + 3,
    states,
    None if base is None else unpackTableRows(base),
    unpackVarints(differences),
  )


breakRules = {}


# A line or character table's rules, unpacked the first time a scan asks for them.
def getBreakRules(table):
  rules = breakRules.get(table)
  if rules is None:
    catCount, dictCategoriesStart, lookAheadResultsSize = data.ruleTables[table][:3]
    rules = {
      'catCount': catCount,
      'dictCategoriesStart': dictCategoriesStart,
      'rowWidth': catCount + 3,
      'rows': unpackTableRows(table),
      'lookAheadResultsSize': lookAheadResultsSize,
      'classes': unpackClasses(table),
    }
    breakRules[table] = rules
  return rules


# Apple's quotation remap for a locale: code points the line rules read as another category
# (apple-rbbi.cpp:1061-1084).
NO_OVERRIDES = {'chars': [], 'categories': []}


# ICU's handleNext() (rbbi.cpp:779-952) from each boundary to the next over the whole text:
# flags[b] = 1 at every boundary 0 < b <= text.length, and at Intl.Segmenter word boundaries
# strictly inside each run of dictionary characters of a segment that ICU would give to a
# dictionary: one with a character in a dictionary category since its start (rbbi.cpp:854,
# rbbi_cache.cpp:486-489). The line rules say $dictionary = [$SA]. The text is read like
# utext_next32() over UTF-16 (utext.cpp:272-308), with unpaired surrogates as code points. ICU
# allocates the look-ahead slots uninitialized (rbbi.cpp:122-129) and never resets them between
# calls, since the rules read a slot only after setting it; here they start at -1 for each text.
def markRuleBoundaries(r, text, flags, overrides=None):
  if overrides is None:
    overrides = NO_OVERRIDES
  text = _ensure_string(text)
  rows = r['rows']
  width = r['rowWidth']
  dictionaryStart = r['dictCategoriesStart']
  length = text.length
  matches = [-1] * r['lookAheadResultsSize']
  overrideChars = overrides['chars']
  overrideCategories = overrides['categories']
  overrideCount = len(overrideChars)

  start = 0
  while start < length:  # rbbi.cpp:809-813
    dictionaryCharCount = 0
    result = start
    boundary = -1
    pos = start
    c = text.charCodeAt(pos)
    pos += 1
    if (c & 0xfc00) == 0xd800 and pos < length:
      trail = text.charCodeAt(pos)
      if (trail & 0xfc00) == 0xdc00:
        pos += 1
        c = ((c - 0xd800) << 10) + trail - 0xdc00 + 0x10000
    atEnd = False
    ended = False
    row = START_STATE * width
    category = 0

    while True:
      if atEnd:  # rbbi.cpp:832-843
        if ended:
          break
        ended = True
        category = 1
      else:  # rbbi.cpp:850-855, with Apple's overrides (apple-rbbi.cpp:1061-1084)
        overridden = False
        for i in range(overrideCount):
          if c == overrideChars[i]:
            category = overrideCategories[i]
            overridden = True
            break
        if not overridden:
          category = getClass(r['classes'], c)
          if category >= dictionaryStart:
            dictionaryCharCount += 1
      state = rows[row + 3 + category]  # rbbi.cpp:874-877
      row = state * width

      accepting = rows[row]  # rbbi.cpp:880-896
      if accepting == ACCEPTING_UNCONDITIONAL:
        result = pos
      elif accepting > ACCEPTING_UNCONDITIONAL and matches[accepting] >= 0:
        boundary = matches[accepting]
        break

      rule = rows[row + 1]  # rbbi.cpp:904-910
      if rule > ACCEPTING_UNCONDITIONAL:
        matches[rule] = pos

      if state == STOP_STATE:  # rbbi.cpp:912-917
        break

      if not ended:  # rbbi.cpp:923-929
        if pos >= length:
          atEnd = True
        else:
          c = text.charCodeAt(pos)
          pos += 1
          if (c & 0xfc00) == 0xd800 and pos < length:
            trail = text.charCodeAt(pos)
            if (trail & 0xfc00) == 0xdc00:
              pos += 1
              c = ((c - 0xd800) << 10) + trail - 0xdc00 + 0x10000

    if boundary < 0:
      boundary = result
      if result == start:  # rbbi.cpp:937-942
        boundary = start + 1
        if ((text.charCodeAt(start) & 0xfc00) == 0xd800 and boundary < length and
            (text.charCodeAt(boundary) & 0xfc00) == 0xdc00):
          boundary += 1
    flags[boundary] = 1
    if dictionaryCharCount > 0:
      markDictionaryWords(r, text, start, boundary, flags)
    start = boundary  # rbbi.cpp:945


# --- Line tables ---

# Line_Break=SA for one code point: the line rules' dictionary categories.
def isComplexContext(rules, c):
  return getClass(rules['classes'], c) >= rules['dictCategoriesStart']


def markDictionaryWords(rules, text, start, end, flags):
  runStart = -1
  i = start
  while i <= end:
    dictionary = False
    size = 1
    if i < end:
      c = text.charCodeAt(i)
      if ((c & 0xfc00) == 0xd800 and i + 1 < text.length and
          (text.charCodeAt(i + 1) & 0xfc00) == 0xdc00):
        c = ((c - 0xd800) << 10) + text.charCodeAt(i + 1) - 0xdc00 + 0x10000
        size = 2
      dictionary = isComplexContext(rules, c)
    if dictionary:
      if runStart < 0:
        runStart = i
    elif runStart >= 0:
      if i - runStart > 1:
        for segment in getWordSegmenter().segment(text.slice(runStart, i)):
          if segment['index'] > 0:
            flags[runStart + segment['index']] = 1
      runStart = -1
    i += size


SPACE = 0x20
TAB = 0x09
LF = 0x0A
ZWSP = 0x200B
LINE_SEPARATOR = 0x2028
PARAGRAPH_SEPARATOR = 0x2029
IDEOGRAPHIC_SPACE = 0x3000


# --- Blink ---

blinkPairs = None
blinkDefaultLocale = None


def _normalize_locale_tag(tag):
  if not tag:
    return None
  tag = tag.strip()
  if not tag:
    return None
  at = tag.find('@')
  if at >= 0:
    tag = tag[:at]
  dot = tag.find('.')
  if dot >= 0:
    tag = tag[:dot]
  if not tag:
    return None
  parts = [part for part in tag.replace('_', '-').split('-') if part]
  if not parts:
    return None
  language = parts[0]
  if language.lower() in ('c', 'posix'):
    return None
  if not language.isalpha() or not (2 <= len(language) <= 8):
    return None
  result = [language.lower()]
  for part in parts[1:]:
    if len(part) == 4 and part.isalpha():
      result.append(part[0].upper() + part[1:].lower())
    elif (len(part) == 2 and part.isalpha()) or (len(part) == 3 and part.isdigit()):
      result.append(part.upper())
    else:
      result.append(part.lower())
  return '-'.join(result)


def _detect_default_locale():
  for name in ('LC_ALL', 'LC_CTYPE', 'LANG'):
    value = os.environ.get(name)
    if value:
      normalized = _normalize_locale_tag(value)
      if normalized is not None:
        return normalized
  language = os.environ.get('LANGUAGE')
  if language:
    for item in language.split(':'):
      normalized = _normalize_locale_tag(item)
      if normalized is not None:
        return normalized
  try:
    current = _locale.getlocale()[0]
  except Exception:
    current = None
  normalized = _normalize_locale_tag(current) if current else None
  if normalized is not None:
    return normalized
  return 'en-US'


# Blink's default language as Intl shows it (getBlinkLineBreaks), read once. Python has no
# Intl.DateTimeFormat, so this fallback normalizes the process locale (environment first, then
# Python's locale). A caller that knows the configured locale should pass that instead; this
# function may later be replaced by the caller's configured locale.
def getBlinkDefaultLocale():
  global blinkDefaultLocale
  if blinkDefaultLocale is None:
    blinkDefaultLocale = _detect_default_locale()
  return blinkDefaultLocale


NO_BREAK = 0
CAN_BREAK = 1
UNKNOWN = 2


# tbi.h:203-205
def isBlinkBreakableSpace(c):
  return c == SPACE or c == TAB or c == LF


# Context::ShouldBreakFast, tbi.cc:216-260, with soft hyphens enabled (hyphens: manual).
# The pair table is Chromium's generated kFastLineBreakTable for U+0021..U+00FF
# (gen.cc:422-551).
def shouldBreakFast(pairs, lastLast, last, ch):
  if last < 0x21 or ch < 0x21:
    return NO_BREAK
  if last == 0x2D:
    if ch <= 0x7F:
      if 0x30 <= ch <= 0x39:
        lower = lastLast | 0x20
        return CAN_BREAK if (
          (0x30 <= lastLast <= 0x39) or (0x61 <= lower <= 0x7A)
        ) else NO_BREAK
    else:
      return UNKNOWN
  if last <= 0xFF and ch <= 0xFF:
    x = ch - 0x21
    return CAN_BREAK if (
      pairs[(last - 0x21) * 28 + (x >> 3)] & (1 << (x & 7))
    ) != 0 else NO_BREAK
  return UNKNOWN


# ShouldKeepAfterKeepAll, tbi.cc:157-165, per UTF-16 code unit.
def shouldKeepAfterKeepAll(rules, lastLast, last, ch):
  pre = lastLast if hasProperty(last, MARK) else last
  return (hasProperty(pre, LETTER_OR_NUMBER) and not isComplexContext(rules, pre) and
          hasProperty(ch, LETTER_OR_NUMBER) and not isComplexContext(rules, ch))


# Where a line may start in text Blink collapsed as Pretext does: flags[i] = 1 for
# 0 < i < text.length. NextBreakablePosition (tbi.cc:270-387) for LineBreakType kNormal
# or kKeepAll and BreakSpaceType kAfterSpaceRun, asked at every offset. Each answer
# depends only on the two units before the offset, the unit at it, and whether ICU has
# a boundary there.
# Under line-break: auto, Chrome opens ICU's line iterator with the plain locale
# (line_breaker.cc:57-71 in core/layout/inline; LazyLineBreakIterator::LocaleWithKeyword,
# tbi.h:274-288; tbi_icu.cc:59-94), and ICU's break-iterator data picks the table by locale,
# falling back by truncation (brkiter.cpp:57-144, 433-452): data/brkitr/zh.txt:6 and
# zh_Hant.txt:6 map `line` to line_normal_cj.brk, and root.txt:8, ja.txt:6 and ko.txt:6 to
# line_normal.brk.
def getBlinkLineBreaks(text, keepAll, language):
  global blinkPairs
  text = _ensure_string(text)
  length = text.length
  breaks = [0] * (length + 1)
  if length < 2:
    return breaks
  if blinkPairs is None:
    blinkPairs = unpackTable(data.blinkLinePairsPacked)
  pairs = blinkPairs
  table = 'line_normal_cj' if getBreakLanguage(language) == 'zh' else 'line_normal'
  rules = getBreakRules('chromium/' + table)
  icu = None
  for i in range(1, length):
    lastLast = text.charCodeAt(i - 2) if i >= 2 else 0
    last = text.charCodeAt(i - 1)
    ch = text.charCodeAt(i)
    if isBlinkBreakableSpace(ch):
      continue  # tbi.cc:284-291
    if isBlinkBreakableSpace(last):
      breaks[i] = 1
      continue
    fast = shouldBreakFast(pairs, lastLast, last, ch)
    if fast == CAN_BREAK:
      breaks[i] = 1
      continue  # tbi.cc:305-309
    if keepAll and shouldKeepAfterKeepAll(rules, lastLast, last, ch):
      continue  # tbi.cc:338-344
    if fast == NO_BREAK:
      continue  # tbi.cc:346-348
    # tbi.cc:350-383: ICU's first boundary after i - 1 is i exactly when i is a boundary,
    # since the unit before it isn't a space here.
    if icu is None:
      icu = [0] * (length + 1)
      markRuleBoundaries(rules, text, icu)
    if icu[i] == 1:
      breaks[i] = 1
  return breaks


# --- WebKit ---

# BreakClass, BP.h:80-102. PI and PF mark opening and closing quotation marks, always
# together with QU.
AL = 1
ID = 2
CM = 4
OP = 8
CP = 16
CL = 32
GL = 64
QU = 128
SP = 256
PI = 512
PF = 1024
WEIRD = 32768

webkitPairs = None
webkitLineRules = {}


# BP.h:125-139 with NoBreakSpaceBehavior::Normal.
def isWebKitBreakableSpace(c):
  return (c == SPACE or c == LF or c == TAB or c == LINE_SEPARATOR or
          c == PARAGRAPH_SEPARATOR)


def isASCIIDigit(c):
  return 0x30 <= c <= 0x39


def isASCIIAlpha(c):
  lower = c | 0x20
  return 0x61 <= lower <= 0x7A


# BP.h:330-539. The 0x3000..0x303F switch reads only the low five bits, so it answers for
# 0x3020..0x303F too.
def classify(c):
  high = c >> 7
  if high == 0:
    middle = c >> 4
    if middle == 0:
      return WEIRD
    if middle == 1:
      return CM
    if middle == 2:
      if c == 0x20:
        return SP
      if c == 0x22 or c == 0x27:
        return QU
      if c == 0x28:
        return OP
      if c == 0x29:
        return CP
      return WEIRD
    if middle == 3:
      return AL if c <= 0x39 else WEIRD
    if middle == 4:
      return AL
    if middle == 5:
      if c <= 0x5A:
        return AL
      if c == 0x5B:
        return OP
      if c == 0x5D:
        return CP
      return WEIRD
    if middle == 6:
      return AL
    if c <= 0x7A:
      return AL
    if c == 0x7B:
      return OP
    if c == 0x7D:
      return CL
    return WEIRD
  if high == 1:
    if c == 0xA0:
      return GL
    if c > 0xC0:
      return AL
    if c == 0xA1 or c == 0xBF:
      return OP
    if c == 0xAB:
      return QU | PI
    if c == 0xBB:
      return QU | PF
    return WEIRD
  if high == 2 or high == 3 or high == 4:
    return AL
  if high == 5:
    return WEIRD if c in (0x2C8, 0x2CC, 0x2DF) else AL
  if high == 6:
    if c == 0x34F or 0x35C <= c <= 0x362:
      return GL
    if c < 0x370:
      return CM
    if c == 0x37E:
      return WEIRD
    return AL
  if high == 7 or high == 8 or high == 10:
    return AL
  if high == 9:
    return CM if 0x483 <= c <= 0x489 else AL
  if high == 11:
    if c <= 0x588 or c >= 0x5C8:
      return AL
    if 0x591 <= c <= 0x5BD:
      return CM
    if c in (0x5BF, 0x5C1, 0x5C2, 0x5C4, 0x5C5, 0x5C7):
      return CM
    return WEIRD
  if high == 64:
    if c == 0x2018 or c == 0x201C:
      return QU | PI
    if c == 0x2019 or c == 0x201D:
      return QU | PF
    return WEIRD
  if 0x2E80 <= c <= 0xA4CF:
    if (c & 0xFF00) == 0x3000:
      if c <= 0x303F:
        low = c & 0x1F
        if low in (0x01, 0x02, 0x09, 0x0B, 0x0D, 0x0F, 0x11, 0x15, 0x17,
                   0x19, 0x1B, 0x1E, 0x1F):
          return CL
        if low in (0x08, 0x0A, 0x0C, 0x0E, 0x10, 0x16, 0x14, 0x18, 0x1A,
                   0x1D):
          return OP
        return WEIRD
      return WEIRD
    if (c & 0xFFF0) == 0x31F0:
      return WEIRD
    if (c & 0xFFF8) == 0x3248:
      return AL
    if (c & 0xFFC0) == 0x4DC0:
      return AL
    if c == 0xA015:
      return WEIRD
    return ID
  if 0xAC00 <= c <= 0xD7AF:
    return ID
  if 0xF900 <= c <= 0xFAFF:
    return ID
  return WEIRD


# CachedLineBreakIteratorFactory (TBI.h:236-351) with two characters of prior context
# (TBI.h:239-290), and ubrk_following over the prior context followed by the text
# (TBIICU.h:99-124, 136-142).
def createFactory(text, line):
  return {
    'text': _ensure_string(text),
    'secondToLast': 0,
    'last': 0,
    # PriorContext::length counts trailing non-zero characters (TBI.h:277-283).
    'priorLength': 0,
    'line': line,
    'nextBoundary': None,
  }


def _string_from_code_units(codes):
  out = bytearray()
  for code in codes:
    if ENCODE_TYPE == 'utf-16be':
      out.append((code >> 8) & 0xFF)
      out.append(code & 0xFF)
    else:
      out.append(code & 0xFF)
      out.append((code >> 8) & 0xFF)
  return String(out)


# The first ICU boundary after `location`, or -1. `location` is -1 only with a prior
# context; WebKit's unsigned arithmetic then lands on the last prior character
# (TBIICU.h:136-142).
def following(f, location):
  nextBoundary = f['nextBoundary']
  if nextBoundary is None:
    if f['priorLength'] == 2:
      prior = _string_from_code_units((f['secondToLast'], f['last']))
    elif f['priorLength'] == 1:
      prior = _string_from_code_units((f['last'],))
    else:
      prior = String('')
    text = prior + f['text']
    flags = [0] * (text.length + 1)
    markRuleBoundaries(f['line']['rules'], text, flags, f['line']['overrides'])
    nextBoundary = [-1] * (text.length + 2)
    nextBoundary[text.length + 1] = -1
    for p in range(text.length, -1, -1):
      nextBoundary[p] = p if flags[p] == 1 else nextBoundary[p + 1]
    f['nextBoundary'] = nextBoundary
  o = location + f['priorLength'] + 1
  if o < 0 or o >= len(nextBoundary):
    return -1
  b = nextBoundary[o]
  return -1 if b < 0 else b - f['priorLength']


# BP.h:142-255 for LineBreakRules::Normal, WordBreakBehavior::Normal and
# NoBreakSpaceBehavior::Normal. During the fast-forward over units where ICU agrees
# (BP.h:241-249) the characters before are not read again.
def nextBreakablePosition(pairs, f, startPosition):
  s = f['text']
  length = s.length
  if startPosition == 0 and f['priorLength'] == 0:
    if length <= 1:
      return length
    startPosition += 1
  beforeBefore = s.charCodeAt(startPosition - 2) if startPosition > 1 else f['secondToLast']
  before = s.charCodeAt(startPosition - 1) if startPosition > 0 else f['last']
  beforeType = 0
  after = 0
  afterType = 0
  nextBreak = -1
  i = startPosition
  while i < length:
    try:
      after = s.charCodeAt(i)
      afterType = 0
      if isWebKitBreakableSpace(after):
        return i
      # ASCII rapid lookup.
      if before == 0x2D and isASCIIDigit(after):
        if isASCIIDigit(beforeBefore) or isASCIIAlpha(beforeBefore):
          return i
        continue
      if before <= 0xFF and after <= 0xFF:
        if before >= 0x21 and after >= 0x21:
          x = after - 0x21
          if (pairs[(before - 0x21) * 28 + (x >> 3)] & (1 << (x & 7))) != 0:
            return i
        continue
      # Non-ASCII rapid lookup.
      if beforeType == 0:
        beforeType = classify(before)
      afterType = classify(after)
      pair = beforeType | afterType
      if (pair & ~(SP | AL | QU | PI | PF)) == 0:
        continue
      if (pair | AL) == (ID | AL):
        return i
      if (pair & (GL | QU)) != 0 and (pair & WEIRD) == 0:
        # A quotation mark next to East Asian text breaks before it when it opens and
        # after it when it closes (LB19a).
        if ((pair & ID) != 0 and (pair & QU) != 0 and
            ((afterType & PI) != 0 or (beforeType & PF) != 0)):
          return i
        continue
      if afterType == CM:
        afterType = beforeType
        continue
      if (pair & WEIRD) == 0 and (pair & (CL | CP | OP)) != 0:
        if afterType == CL or afterType == CP or beforeType == OP:
          continue
        if (pair & ID) != 0:
          return i
      # ICU lookup.
      if nextBreak < i:
        nextBreak = following(f, i - 1)
      if nextBreak >= 0 and i < nextBreak:
        max_i = min(nextBreak, length - 1)
        while i < max_i:
          lookahead = s.charCodeAt(i + 1)
          if lookahead <= 0xFF and not isASCIIAlpha(lookahead):
            break
          beforeBefore = before
          before = after
          beforeType = afterType
          i += 1
      if i == nextBreak and not isWebKitBreakableSpace(before):
        return i
    finally:
      # The JavaScript for-loop update. It runs after continue and after a return's
      # expression is evaluated, and it must not run for a break out of the inner loop.
      beforeBefore = before
      before = after
      beforeType = afterType
      i += 1
  return length


# BP.h:258-274: keep-all breaks at spaces, before ZWSP and after U+3000, and with
# punctuation breaks after any punctuation but the text's last character.
def nextBreakableSpace(s, startPosition, punctuationBreaks):
  s = _ensure_string(s)
  i = startPosition
  while i < s.length:
    c = s.charCodeAt(i)
    if isWebKitBreakableSpace(c) or c == ZWSP:
      return i
    if c == IDEOGRAPHIC_SPACE:
      return i + 1
    if (punctuationBreaks and
        hasProperty(c, PUNCTUATION_BUT_DASH_OR_CONNECTOR) and
        i + 1 < s.length):
      return i + 1
    i += 1
  return s.length


# ubrk_open(UBRK_LINE, locale) in libicucore (TBIICU.h:63-67): line_normal.brk for ja and
# ko, line_cj.brk for zh and line.brk otherwise, plus the locale's quotation remap
# (apple-brkiter.cpp:458-473, apple-rbbi.cpp:406-487), looked up with ICU's parent fallback
# under ICU's case: lowercase language, title-case script, uppercase region (uloc_getName).
def getWebKitLineRules(language):
  locale = _locale_to_str(language)
  line = webkitLineRules.get(locale)
  if line is not None:
    return line
  breakLanguage = getBreakLanguage(locale)
  if breakLanguage == 'ja' or breakLanguage == 'ko':
    table = 'apple/line_normal'
  elif breakLanguage == 'zh':
    table = 'apple/line_cj'
  else:
    table = 'apple/line'
  rules = getBreakRules(table)
  subtags = locale.replace('_', '-').split('-')
  name = subtags[0].lower()
  for k in range(1, len(subtags)):
    subtag = subtags[k]
    if len(subtag) == 4:
      name += '_' + subtag[0].upper() + subtag[1:].lower()
    else:
      name += '_' + subtag.upper()
  remap = data.appleQuoteRemaps.get(name)
  while remap is None:
    cut = name.rfind('_')
    name = '' if cut < 0 else name[:cut]
    remap = data.appleQuoteRemaps.get(name)
  chars = []
  categories = []
  for k in range(0, len(remap), 2):
    chars.append(remap[k])
    categories.append(getClass(rules['classes'], 0x7B if remap[k + 1] == 0 else 0x7D))
  line = {'rules': rules, 'overrides': {'chars': chars, 'categories': categories}}
  webkitLineRules[locale] = line
  return line


TEXT = 0
WHITESPACE = 1
SOFT_LINE_BREAK = 2


# Where a line may start in a text node's source: flags[i] = 1 for 0 < i < source.length.
# These are the soft wrap opportunities between the items InlineItemsBuilder::build
# makes (IIB:122-130), as the soft wrap index loop finds them (IFU:456-510): every item
# boundary that isn't next to a forced break. A U+2028 or U+2029 that starts an item
# forces a break after it, marked FORCED_BREAK; one that ICU's fast-forward passed stays
# inside a text item and doesn't.
def getWebKitLineBreaks(source, preserveNewlines, keepAll, language):
  global webkitPairs
  source = _ensure_string(source)
  if webkitPairs is None:
    webkitPairs = unpackTable(data.webkitLinePairsPacked)
  pairs = webkitPairs
  f = createFactory(source, getWebKitLineRules(language))
  length = source.length
  breaks = [0] * (length + 1)
  # WebKit stores a text holding a code unit above U+00FF in 16 bits, where keep-all also
  # breaks after punctuation.
  sixteenBit = False
  i = 0
  while keepAll and i < length and not sixteenBit:
    sixteenBit = source.charCodeAt(i) > 0xFF
    i += 1
  previousKind = -1
  # handleTextContent, IIB:924-1051, for hyphens manual and nbsp-mode normal.
  position = 0
  while position < length:
    kind = WHITESPACE
    end = position
    c = source.charCodeAt(position)
    if (c == LINE_SEPARATOR or c == PARAGRAPH_SEPARATOR or
        (preserveNewlines and c == LF)):
      # handleSegmentBreak, IIB:954-962.
      kind = SOFT_LINE_BREAK
      end += 1
      if c != LF:
        breaks[end] = FORCED_BREAK
    else:
      # handleWhitespace, IIB:963-992, with moveToNextNonWhitespacePosition (IIB:55-73).
      while end < length:
        nextC = source.charCodeAt(end)
        if nextC != SPACE and nextC != TAB and (preserveNewlines or nextC != LF):
          break
        end += 1
      if end == position:
        # handleNonWhitespace, IIB:1012-1038, with moveToNextBreakablePosition (IIB:75-87),
        # TU:398-422 with line-break auto (LineMode Default, TU:450-466) and BP.h:287-300.
        kind = TEXT
        end = length
        p = position
        while p < length:
          nextPos = (nextBreakableSpace(source, p, sixteenBit) if keepAll
                     else nextBreakablePosition(pairs, f, p))
          if nextPos != position:
            end = nextPos
            break
          p += 1
    # IFU:336-355, 406-418: the scan split same-level items, and wrapping is allowed next
    # to white space.
    if (previousKind >= 0 and previousKind != SOFT_LINE_BREAK and
        kind != SOFT_LINE_BREAK):
      breaks[position] = 1
    previousKind = kind
    position = end
  return breaks


# TU:374-396: whether a line may start where the next inline box starts, from a fresh
# factory on that box with the previous box's last two characters as prior context.
# hyphens: manual, so a trailing soft hyphen doesn't block the break. Keep-all reads no
# prior context (TU:403-407, BP.h:288-300): the box starts at a break only where it
# starts with a breakable space or ZWSP. The soft wrap index loop skips a soft line break
# item (IFU:456-510), a preserved line feed or a line or paragraph separator
# (IIB:954-962), so no break comes before one, and wrapping is allowed next to a
# white-space item (IFU:406-418), which a box's preserved spaces and tabs make
# (IIB:963-992).
def getWebKitBreakBetweenItems(previous, next, keepAll, language):
  global webkitPairs
  previous = _ensure_string(previous)
  next = _ensure_string(next)
  last = previous.charCodeAt(previous.length - 1)
  first = next.charCodeAt(0)
  if first == LF or first == LINE_SEPARATOR or first == PARAGRAPH_SEPARATOR:
    return False
  if last == SPACE or last == TAB or first == SPACE or first == TAB:
    return True
  if keepAll:
    return nextBreakableSpace(next, 0, False) == 0
  if webkitPairs is None:
    webkitPairs = unpackTable(data.webkitLinePairsPacked)
  pairs = webkitPairs
  f = createFactory(next, getWebKitLineRules(language))
  n = previous.length
  f['secondToLast'] = previous.charCodeAt(n - 2) if n > 1 else 0
  f['last'] = previous.charCodeAt(n - 1) if n > 0 else 0
  f['priorLength'] = 0 if f['last'] == 0 else (1 if f['secondToLast'] == 0 else 2)
  return nextBreakablePosition(pairs, f, 0) == 0
