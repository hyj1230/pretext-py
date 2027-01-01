# Port of chenglou/pretext @ 6ed1edd294698374ab2fb0d3eb36276527084879
# src/measurement.ts.
#
# Text is read through the vendored UTF-16 String helper where offsets, slices and
# code units matter. Font strings and language tags are ordinary Python str.
#
# The TS source distinguishes `undefined` (a question not yet asked) from `null` (the
# answer was none) on FontMeasurement's spaceKerning, kanaKerning and hanKerning. In
# Python a field is left out of the dict until asked, and None means the answer was
# none. han_kerning.py relies on the same convention with `'hanKerning' in measurement`.

import math
import re
import struct

from .graphemes import findGraphemeEnds
from .line_breaks import DEFAULT_IGNORABLE, MARK, getBlinkDefaultLocale, hasProperty
from .generated.webkit_generic_families import (
  webkitGenericFamilies,
  webkitGenericFamilyNames,
  webkitScriptLanguages,
  webkitScriptSubtags,
)
from . import unicode_properties
from .intl_segmenter_py import String
from .py_canvas import get_context


def _as_string(value):
  return value if isinstance(value, String) else String(value)


def _plain(value):
  return str(value) if isinstance(value, String) else value


def _js_round(value):
  # Math.round: halves go towards positive infinity, as on abs(units) below.
  return math.floor(value + 0.5)


def _char_code_at(text, index):
  code = text.charCodeAt(index)
  if isinstance(code, float) and math.isnan(code):
    return 0
  return code


def _fround(value):
  try:
    return struct.unpack('<f', struct.pack('<f', value))[0]
  except OverflowError:
    return math.copysign(math.inf, value)


# Prefix fits, which preparation picks by engine, width and letter spacing
# (measureAnalysis in src/prepare.ts), measure every growing prefix of a
# segment. Past this size the cheaper pair-context model keeps preparation linear.
MAX_PREFIX_FIT_GRAPHEMES = 96

# The Canvas letterSpacing a context measures letter-spaced text under: not 0, so the
# engine shapes the text as its page does under letter spacing, and too small to add
# any width, so one measurement serves every spacing.
LETTER_SPACED_SHAPING = '0.000001px'

# The most segments the fonts' caches hold between them when a preparation starts
# (getPreparationLanguage): past it they are all dropped before that preparation
# measures anything.
MAX_CACHED_SEGMENTS = 1 << 18

# A quoted family name, or an unquoted generic keyword with what precedes it.
genericKeywords = ['serif', 'sans-serif', 'cursive', 'fantasy', 'monospace']
familyListItemRe = re.compile(
  r'''("[^"]*"|'[^']*')|(^|,)(\s*)(serif|sans-serif|cursive|fantasy|monospace)(?=\s*(?:,|$))''',
  re.IGNORECASE,
)
# A font string's size, with its line height, after which its family list starts.
fontSizeRe = re.compile(r'[0-9]px(?:\s*\/\s*\S+)?\s+')
# One family of a family list, with the white space around it.
familyRe = re.compile(r'''(?:"[^"]*"|'[^']*'|[^,])+''')
# A failed size can restart at the next digit run, not at every digit in it.
parseFontSizeRe = re.compile(r'(?:^|\D)([0-9]+(?:\.[0-9]+)?)\s*px')

# A character of the Hiragana and Katakana blocks, two of them in a row, and how many
# the blocks hold.
kanaRe = re.compile(r'[\u3041-\u30FF]')
kanaPairRe = re.compile(r'[\u3041-\u30FF]{2}')
KANA_COUNT = 0x30ff - 0x3041 + 1

# The kerning of every segment that takes none.
noSpaceKerning = {'after': 0, 'before': 0}

# The spacings of a segment whose graphemes each take one, and of any segment where
# Canvas can't be asked.
noExtraSpacings = []

# The Canvas letterSpacing a text is measured under to count the glyphs it spaces.
GLYPH_COUNT_SPACING = 2 ** 20

# Canvas reports a width as a 32-bit float, so equal advances measure that many times
# one only within that float's rounding.
CANVAS_WIDTH_ROUNDING = 2 ** -20

# What a word's width may differ by from its graphemes' widths added up and still be
# their sum.
WORD_SUM_ROUNDING = 2 ** -17

# The most app units a Gecko length holds (nscoord_MAX, nsCoord.h:28).
MAX_APP_UNITS = (1 << 30) - 1

# Twelve kana in a row, nine of whose eleven pairs or more kern in each Japanese face
# measured that kerns kana at all (getFontKanaKerning).
KANA_PROBE = '\u30D7\u30C0\u30B0\u30BF\u30CE\u30E0\u30D6\u30A4\u30E1\u3048\u305A\u307A'

# Text each of macOS's families in the table draws some of: Latin, Hangul, Han,
# Devanagari, Khmer, Kannada, Lao, Malayalam, Myanmar, Oriya, Sinhala and Tibetan.
familyProbeText = 'Hamburg 한中 नम សួ ನಮ ສະ നമ မင ନମ ආය བཀ'

# A sentinel standing for a FontMeasurement field that is absent (TS undefined) in
# checks that must tell absent from None (TS null).
_UNDEFINED = object()

# What preparation knows of a segment in a font.
# SegmentMetrics: width, emojiCount, fit, spaceKerning, extraSpacings
# SegmentFit: mode, advances, lineStartExtras
# SpaceKerning: after, before


def zeros(count):
  out = []
  for _ in range(count):
    out.append(0)
  return out


def _has_ink_bounds(metrics):
  return 'actualBoundingBoxLeft' in metrics and 'actualBoundingBoxRight' in metrics


def _context_takes_font_kerning(context):
  return hasattr(context, 'fontKerning')


def _context_takes_letter_spacing(context):
  # Read the capability before anything has assigned letterSpacing: an ordinary
  # Python object would gain the attribute from an assignment later.
  return isinstance(getattr(context, 'letterSpacing', None), str)


def _emoji_grapheme(grapheme):
  # /\p{Emoji_Presentation}|\p{Extended_Pictographic}|\p{Emoji}\uFE0F/u
  chars = list(grapheme) if not isinstance(grapheme, String) else list(str(grapheme))
  for i, ch in enumerate(chars):
    cp = ord(ch)
    if (unicode_properties.is_emoji_presentation(cp) or
        unicode_properties.is_extended_pictographic(cp)):
      return True
    if (unicode_properties.is_emoji(cp) and
        i + 1 < len(chars) and ord(chars[i + 1]) == 0xFE0F):
      return True
  return False


def _emoji_stretches(grapheme):
  # /[\p{Extended_Pictographic}\p{Emoji_Component}\uFE0E]+/gu
  stretches = []
  current = []
  for ch in grapheme:
    cp = ord(ch)
    if (unicode_properties.is_extended_pictographic(cp) or
        unicode_properties.is_emoji_component(cp) or cp == 0xFE0E):
      current.append(ch)
    elif current:
      stretches.append(''.join(current))
      current = []
  if current:
    stretches.append(''.join(current))
  return stretches


def _maybe_emoji(text):
  # /[\p{Emoji_Presentation}\p{Extended_Pictographic}\p{Regional_Indicator}\uFE0F\u20E3]/u
  value = _plain(_as_string(text))
  for ch in value:
    cp = ord(ch)
    if (unicode_properties.is_emoji_presentation(cp) or
        unicode_properties.is_extended_pictographic(cp) or
        unicode_properties.is_regional_indicator(cp) or
        cp == 0xFE0F or cp == 0x20E3):
      return True
  return False


def getWebKitGenericFamilies(language, ctx):
  tag = language.lower().replace('_', '-')
  han = None
  at = tag
  while han is None:
    if (' ' + at + ' ') in webkitScriptLanguages:
      han = at == 'zh'
    else:
      cut = at.rfind('-')
      if cut < 0 or at.endswith('-zyyy'):
        return None
      if (' ' + at[cut + 1:] + ' ') in webkitScriptSubtags:
        han = at.endswith('-hani')
      at = at[:cut]
  if han:
    tag = 'zh-hans'
  row = webkitGenericFamilies.get(tag)
  while row is None:
    tag = tag[:max(0, tag.rfind('-'))]
    row = webkitGenericFamilies.get(tag)
  families = []
  for i in range(len(row)):
    first = row.index(row[i])
    if first < i:
      families.append(families[first])
      continue
    name = webkitGenericFamilyNames[row[i]]
    pair = name.find('|')
    if pair < 0:
      family = name
    else:
      left = name[:pair]
      family = left if hasFamily(ctx, left) else name[pair + 1:]
    families.append('' if family == '' else '"' + family + '"')
  return families


def hasFamily(ctx, family):
  for fallback in ('monospace', 'serif'):
    ctx.font = '16px ' + fallback
    width = ctx.measureText(familyProbeText)['width']
    ctx.font = '16px "' + family + '", ' + fallback
    if ctx.measureText(familyProbeText)['width'] != width:
      return True
  return False


def getCanvasFont(font, families):
  size = fontSizeRe.search(font)
  if size is None:
    return font
  start = size.end()

  def replace_family(item):
    quoted = item.group(1)
    if quoted is not None:
      return item.group(0)
    keyword = item.group(4)
    if keyword is None:
      return item.group(0)
    named = families[genericKeywords.index(keyword.lower())]
    if named == '':
      return item.group(0)
    return (item.group(2) or '') + (item.group(3) or '') + named

  return font[:start] + familyListItemRe.sub(replace_family, font[start:])


def getHyphenText(measurement):
  if measurement['hyphenText'] is not None:
    return measurement['hyphenText']
  font = measurement['canvasFont']
  size = fontSizeRe.search(font)
  hyphenText = '-'
  if (size is not None and
      getSegmentMetrics('\u2010', measurement)['width'] !=
      getSegmentMetrics('-', measurement)['width']):
    context = getContext(measurement)
    start = size.end()
    prefix = font[:start]
    families = familyRe.findall(font[start:])
    monospace = prefix + 'monospace'
    serif = prefix + 'serif'
    if (measureIn(context, monospace, ' ') != measureIn(context, serif, ' ') and
        measureIn(context, monospace, '\u2010') != measureIn(context, serif, '\u2010')):
      for family in families:
        beforeMonospace = prefix + family + ', monospace'
        beforeSerif = prefix + family + ', serif'
        if measureIn(context, beforeMonospace, ' ') != measureIn(context, beforeSerif, ' '):
          continue
        if measureIn(context, beforeMonospace, '\u2010') == measureIn(context, beforeSerif, '\u2010'):
          hyphenText = '\u2010'
        break
    context.font = font
  measurement['hyphenText'] = hyphenText
  return hyphenText


def measureIn(context, font, text):
  context.font = font
  return context.measureText(text)['width']


# The language setLocale() gave, which preparation reads in place of the page's, or
# None where it is unset. documentLanguage stands in for `<html lang>`.
localeLanguage = None
documentLanguage = None


def setLocaleLanguage(locale):
  global localeLanguage
  localeLanguage = locale


def getPreparationLanguage(profile):
  # A preparation starts with this read, so the fonts' caches are bounded here,
  # between two preparations.
  if measureState is not None and measureState['segments'] > MAX_CACHED_SEGMENTS:
    clearMeasurementCaches()
  language = None if localeLanguage is None else localeLanguage
  if localeLanguage is None and isinstance(documentLanguage, str):
    language = documentLanguage
  if language == '' and profile['laysOutUnderDefaultLocale']:
    return getBlinkDefaultLocale()
  return language


def readLetterSpacing(letterSpacing, profile):
  value = 0 if letterSpacing is None else letterSpacing
  try:
    finite = (isinstance(value, (int, float)) and not isinstance(value, bool) and
              math.isfinite(value))
  except TypeError:
    finite = False
  if not finite:
    raise ValueError('letterSpacing must be a finite number of CSS px, not %s' % (value,))
  if not profile['letterSpacingInAppUnits']:
    return value
  units = _fround(_fround(value) * 60)
  if math.isinf(units):
    return (MAX_APP_UNITS / 60.0) * (1 if units > 0 else -1)
  sign = (units > 0) - (units < 0)
  return min(math.floor(abs(units) + 0.5), MAX_APP_UNITS) * sign / 60.0


def getExtraSpacings(seg, measurement):
  if not measurement['state']['takesLetterSpacing']:
    return noExtraSpacings
  seg_string = _as_string(seg)
  ends = [0] * seg_string.length
  count = findGraphemeEnds(
    getEngineProfile()['graphemeTable'], seg_string, 0, seg_string.length, ends)
  prefixes = count <= MAX_PREFIX_FIT_GRAPHEMES
  counts = measurement['glyphCounts']
  context = None
  extras = noExtraSpacings
  try:
    before = 0
    i = 0
    start = 0
    while i < count:
      text = _plain(seg_string.slice(0 if prefixes else start, ends[i]))
      glyphs = counts.get(text)
      if glyphs is None:
        if context is None:
          context = getContext(measurement)
          context.letterSpacing = '%dpx' % GLYPH_COUNT_SPACING
        glyphs = _js_round(context.measureText(text)['width'] / GLYPH_COUNT_SPACING)
        counts[text] = glyphs
      extra = glyphs - (before if prefixes else 0) - 1
      before = glyphs
      if not (extra == 0 and len(extras) == 0):
        if len(extras) == 0:
          extras = zeros(count)
        extras[i] = extra
      start = ends[i]
      i += 1
  finally:
    if context is not None:
      context.letterSpacing = measurement['letterSpacing']
  return extras


def getSegmentMetrics(seg, measurement):
  key = _plain(seg)
  metrics = measurement['metrics'].get(key)
  if metrics is not None:
    return metrics
  return addMetrics(measurement['metrics'], key, key, measurement)


def getFollowingSpaceMetrics(seg, measurement):
  key = _plain(seg)
  metrics = measurement['followingSpaceMetrics'].get(key)
  if metrics is not None:
    return metrics
  return addMetrics(measurement['followingSpaceMetrics'], key, key + ' ', measurement)


def addMetrics(cache, seg, text, measurement):
  metrics = {
    'width': getContext(measurement).measureText(text)['width'],
    'emojiCount': -1,
    'fit': None,
    'spaceKerning': None,
    'extraSpacings': None,
  }
  cache[seg] = metrics
  measurement['state']['segments'] += 1
  if not measurement['measuredKana'] and kanaRe.search(_plain(seg)):
    measurement['measuredKana'] = True
  return metrics


def isCanvasWordLetter(code):
  return ((code >= 0x3041 and code <= 0x3096) or
          (code >= 0x30a1 and code <= 0x30fa) or
          (code >= 0x3400 and code <= 0x9fff) or
          (code >= 0xf900 and code <= 0xfaff))


def takesNoSpaceKerning(code):
  return (hasProperty(code, MARK) or (code & 0xf800) == 0xd800 or
          isCanvasWordLetter(code) or (code >= 0xac00 and code <= 0xd7a3))


def getFontSpaceKerning(measurement):
  if 'spaceKerning' not in measurement:
    context = getContext(measurement)
    if not _context_takes_font_kerning(context):
      measurement['spaceKerning'] = None
      return None
    probe = '\u2028'
    for code in range(0x21, 0x7f):
      probe += chr(code) + '\u2028'
    kerned = context.measureText(probe)['width']
    context.fontKerning = 'none'
    unkerned = context.measureText(probe)['width']
    context.fontKerning = 'auto'
    measurement['spaceKerning'] = (
      {} if (kerned != unkerned and
             context.measureText('\u2028')['width'] ==
             getSegmentMetrics(' ', measurement)['width']) else None
    )
  return measurement['spaceKerning']


def getCharacterSpaceKerning(code, spaceFirst, measurement, kernings):
  key = (code << 1) | (1 if spaceFirst else 0)
  kerning = kernings.get(key)
  if kerning is None:
    kerning = 0
    if not takesNoSpaceKerning(code):
      character = String.fromCharCode(code)
      plain = _plain(character)
      pairWidth = getContext(measurement).measureText(
        ('\u2028' + plain) if spaceFirst else (plain + '\u2028'))['width']
      kerning = (pairWidth - getSegmentMetrics(character, measurement)['width'] -
                 getSegmentMetrics(' ', measurement)['width'])
      if abs(kerning) <= pairWidth / 0x400000:
        kerning = 0
    kernings[key] = kerning
  return kerning


def getSpaceKerning(seg, metrics, measurement, kernings):
  seg_string = _as_string(seg)
  if kernings is None:
    metrics['spaceKerning'] = noSpaceKerning
    return noSpaceKerning
  first = 0
  last = seg_string.length - 1
  while (first < last and
         hasProperty(_char_code_at(seg_string, first), DEFAULT_IGNORABLE)):
    first += 1
  while (last > first and
         hasProperty(_char_code_at(seg_string, last), DEFAULT_IGNORABLE)):
    last -= 1
  before = 0
  if not (first < last and
          hasProperty(_char_code_at(seg_string, first + 1), MARK)):
    before = getCharacterSpaceKerning(
      _char_code_at(seg_string, first), True, measurement, kernings)
  after = getCharacterSpaceKerning(
    _char_code_at(seg_string, last), False, measurement, kernings)
  metrics['spaceKerning'] = (
    noSpaceKerning if after == 0 and before == 0 else {'after': after, 'before': before})
  return metrics['spaceKerning']


def getSpaceWidth(measurement):
  value = measurement['spaceWidth']
  if value is None:
    value = getSegmentMetrics(' ', measurement)['width']
    measurement['spaceWidth'] = value
  return value


def getWholeRunContext(measurement):
  state = measurement['state']
  if state['wholeRunContext'] is None:
    state['wholeRunContext'] = createContext(state['language'])
    if hasattr(state['wholeRunContext'], 'textRendering'):
      state['wholeRunContext'].textRendering = 'optimizeLegibility'
  whole = state['wholeRunContext']
  shared = whole is state['context']
  if state['wholeRunFont'] != measurement['kanaFont']:
    try:
      whole.font = measurement['kanaFont']
      applied = True
    except Exception:
      # Canvas ignores a string that isn't a font shorthand; the Python Context
      # raises instead, so keep the font it had.
      applied = False
    state['wholeRunFont'] = measurement['kanaFont']
    if shared:
      state['font'] = getattr(whole, 'font', measurement['kanaFont'])
      if not applied and state['font'] == measurement['kanaFont']:
        # Context's setter stores the value before failing to parse it.
        state['font'] = ''
  if shared and state['takesLetterSpacing']:
    if getattr(state['context'], 'letterSpacing', None) != '0px':
      state['context'].letterSpacing = '0px'
    state['letterSpacing'] = '0px'
  return whole


def sameInk(a, b):
  if not _has_ink_bounds(a) or not _has_ink_bounds(b):
    return False
  bound = a['width'] / 0x400000
  return (abs(a['width'] - b['width']) <= bound and
          abs(a['actualBoundingBoxLeft'] - b['actualBoundingBoxLeft']) <= bound and
          abs(a['actualBoundingBoxRight'] - b['actualBoundingBoxRight']) <= bound)


def getFontKanaKerning(measurement):
  if 'kanaKerning' in measurement:
    return measurement['kanaKerning']
  measurement['kanaKerning'] = None
  font = measurement['canvasFont']
  size = fontSizeRe.search(font)
  start = 0 if size is None else size.end()
  families = None if size is None else (familyRe.findall(font[start:]) or None)
  lists = 1 if families is None else len(families)
  own = None
  for i in range(lists):
    list_ = font if i == 0 else font[:start] + ','.join(families[i:])
    measurement['kanaFont'] = list_
    context = getWholeRunContext(measurement)
    if not _context_takes_font_kerning(context):
      break
    kernedMetrics = context.measureText(KANA_PROBE)
    if not _has_ink_bounds(kernedMetrics):
      break
    kerned = kernedMetrics['width']
    context.fontKerning = 'none'
    unkerned = context.measureText(KANA_PROBE)
    context.fontKerning = 'auto'
    if own is None:
      own = unkerned
    elif not sameInk(own, unkerned):
      break
    if kerned == unkerned['width']:
      continue
    if i > 0:
      pairs = ''.join(chr(code) + '\u3002' for code in range(0x3041, 0x3097))
      shorter = context.measureText(pairs)['width']
      measurement['kanaFont'] = font
      ownContext = getWholeRunContext(measurement)
      ownKerned = ownContext.measureText(pairs)['width']
      ownContext.fontKerning = 'none'
      ownUnkerned = ownContext.measureText(pairs)['width']
      ownContext.fontKerning = 'auto'
      if ownKerned == ownUnkerned or abs(shorter - ownKerned) > ownKerned / 0x400000:
        break
      measurement['kanaFont'] = list_
    measurement['kanaKerning'] = [float('nan')] * (KANA_COUNT * KANA_COUNT)
    break
  if measurement['kanaKerning'] is None:
    measurement['kanaFont'] = font
  return measurement['kanaKerning']


def getKanaKerning(text, start, at, measurement, kernings):
  text_string = _as_string(text)
  second = _char_code_at(text_string, at)
  if second < 0x3041 or second > 0x30ff:
    return 0
  first = _char_code_at(text_string, at - 1)
  if first < 0x3041 or first > 0x30ff:
    return 0
  if at > start:
    if not isCanvasWordLetter(second):
      return 0
    k = at - 1
    code = first
    while 0x3041 <= code <= 0x30ff and not isCanvasWordLetter(code):
      if k == start:
        return 0
      k -= 1
      code = _char_code_at(text_string, k)
    if code >= 0x2e80 and not isCanvasWordLetter(code):
      return 0
  index = (first - 0x3041) * KANA_COUNT + second - 0x3041
  kerning = kernings[index]
  if isinstance(kerning, float) and math.isnan(kerning):
    kerning = measureKanaKerning(text_string.slice(at - 1, at + 1), measurement)
    kernings[index] = kerning
  return kerning


def measureKanaKerning(pair, measurement):
  pairString = _as_string(pair)
  pairWidth = getWholeRunContext(measurement).measureText(_plain(pairString))['width']
  kerning = (pairWidth -
             getSegmentMetrics(pairString.slice(0, 1), measurement)['width'] -
             getSegmentMetrics(pairString.slice(1, 2), measurement)['width'])
  return 0 if abs(kerning) <= pairWidth / 0x400000 else kerning


def getTextWidth(text, measurement, emojiCorrection):
  return getCorrectedSegmentWidth(
    text, getSegmentMetrics(text, measurement), measurement, emojiCorrection)


def getLayoutEngine(userAgent):
  if userAgent is None:
    userAgent = ''
  elif not isinstance(userAgent, str):
    userAgent = _plain(_as_string(userAgent))
  if 'Firefox/' in userAgent:
    return 'gecko'
  if 'AppleWebKit/537.36' in userAgent:
    if 'Chrome/' in userAgent or 'Chromium/' in userAgent:
      return 'blink'
    return None
  if 'AppleWebKit/' in userAgent:
    return 'webkit'
  return None


def getEngineProfile():
  global cachedEngineProfile
  if cachedEngineProfile is None:
    cachedEngineProfile = buildEngineProfile()
  return cachedEngineProfile


def _names_generic_families_by_language(engine, platform):
  if engine != 'webkit':
    return False
  # `platform` is navigator.platform. None stands for a stand-in navigator without
  # one, which is Cocoa; '' is an explicitly empty platform (not Cocoa).
  if platform is None:
    return True
  return re.match(r'^(?:Linux|Win32|Haiku|$)', platform) is None


def buildEngineProfile():
  engine = 'blink' if _configured_engine is None else _configured_engine
  platform = _configured_platform
  return {
    'lineBreakScan': engine,
    'graphemeTable': ('apple/char' if engine == 'webkit' else
                      'gecko/char' if engine == 'gecko' else 'chromium/char'),
    'lineFitEpsilon': 1 / 64 if engine == 'webkit' else 0.005,
    'cutWordFit': 'reshaped-lines' if engine == 'blink' else 'segment-prefixes',
    'prefixFitMinWidth': 0 if engine == 'webkit' else 80,
    'cutWordKeepsLigatures': engine == 'gecko',
    'measureTextWithFollowingSpace': engine == 'webkit',
    'kernsAcrossCanvasWords': engine == 'blink',
    'letterSpaceDiscretionaryHyphen': engine != 'blink',
    'letterSpacingInAppUnits': engine == 'gecko',
    'canvasLetterSpacingDropsLigatures': engine != 'webkit',
    'unspacedCursive': ('run' if engine == 'blink' else
                        'cluster' if engine == 'gecko' else 'none'),
    'letterSpacesGlyphs': engine == 'webkit',
    'unfitHyphenRetreat': ('reduced-width' if engine == 'blink' else
                           'full-width' if engine == 'gecko' else 'full-width-or-first'),
    'hyphenFromPrimaryFont': engine != 'gecko',
    'letterSpaceTabStops': engine != 'webkit',
    'letterSpaceTabs': engine == 'webkit',
    'tabMinimumCharacter': '0' if engine == 'gecko' else ' ',
    'tabsInAppUnits': engine == 'gecko',
    'hangTabs': engine != 'gecko',
    'zeroWidthGlueTakesLine': engine != 'gecko',
    'hidesControlCharacters': engine == 'gecko',
    'hanKerning': engine == 'blink',
    'hangsIdeographicSpace': engine != 'webkit',
    'laysOutUnderDefaultLocale': engine == 'blink',
    'namesGenericFamiliesByLanguage': _names_generic_families_by_language(engine, platform),
    'hardBreakItemRetreat': ('item' if engine == 'blink' else
                             'fit' if engine == 'webkit' else 'last-grapheme'),
    'paddedOpeningFit': ('start' if engine == 'blink' else
                         'placed' if engine == 'webkit' else 'both'),
    'emptyAtomicAlwaysFits': engine == 'gecko',
    'zeroWidthSpaceStaysAfterAtomic': engine == 'gecko',
    'hangsSpacesPerTextFrame': engine == 'gecko',
    'testsHyphenBeforeAtomic': engine != 'webkit',
    'transformsSegmentBreaksAcrossItems': engine == 'blink',
  }


def set_engine_profile(engine=None, platform=None):
  global _configured_engine, _configured_platform, cachedEngineProfile, measureState
  if engine is not None and engine not in ('blink', 'webkit', 'gecko'):
    raise ValueError("engine must be 'blink', 'webkit', 'gecko', or None")
  if platform is not None and not isinstance(platform, str):
    raise ValueError('platform must be a string or None')
  _configured_engine = engine
  _configured_platform = platform
  cachedEngineProfile = None
  # The profile can change how text is measured; drop the state and its caches,
  # but keep the singleton context, where demos register their fonts.
  measureState = None


def parseFontSize(font):
  match = parseFontSizeRe.search(font)
  if match:
    return float(match.group(1))
  return 16.0


def textMayContainEmoji(text):
  return _maybe_emoji(text)


def readEmojiWidth(font):
  # There is no DOM in Python. Upstream's no-document path never reads a box.
  return math.nan


def readWidthIn(parent, span):
  return math.nan


def getEmojiCorrection(font, measurement):
  correction = measurement['emojiCorrection']
  if correction is not None:
    return correction
  measurement['emojiWidth'] = getContext(measurement).measureText('\U0001F600')['width']
  # Python has no document: upstream's no-document path keeps the correction 0.
  measurement['emojiCorrection'] = 0
  return 0


def getEmojiGlyphs(text, measurement):
  width = getSegmentMetrics(text, measurement)['width']
  emojiWidth = measurement['emojiWidth']
  if emojiWidth == 0:
    return 0
  glyphs = _js_round(width / emojiWidth)
  if abs(width - glyphs * emojiWidth) <= width * CANVAS_WIDTH_ROUNDING:
    return glyphs
  return 0


def countEmojiGlyphs(text, measurement):
  textString = _as_string(text)
  ends = [0] * textString.length
  graphemeCount = findGraphemeEnds(
    getEngineProfile()['graphemeTable'], textString, 0, textString.length, ends)
  count = 0
  i = 0
  start = 0
  while i < graphemeCount:
    grapheme = _plain(textString.slice(start, ends[i]))
    if _emoji_grapheme(grapheme):
      for stretch in _emoji_stretches(grapheme):
        count += getEmojiGlyphs(stretch, measurement)
    start = ends[i]
    i += 1
  return count


def getCorrectedSegmentWidth(seg, metrics, measurement, emojiCorrection):
  if emojiCorrection == 0:
    return metrics['width']
  if metrics['emojiCount'] < 0:
    metrics['emojiCount'] = countEmojiGlyphs(seg, measurement)
  return metrics['width'] - metrics['emojiCount'] * emojiCorrection


def getSegmentFit(seg, metrics, measurement, emojiCorrection, mode, followingSpaceWidth=None):
  fit = metrics['fit']
  if fit is not None and fit['mode'] == mode:
    return fit
  profile = getEngineProfile()
  segString = _as_string(seg)
  ends = [0] * segString.length
  count = findGraphemeEnds(profile['graphemeTable'], segString, 0, segString.length, ends)
  if count <= 1:
    metrics['fit'] = {'mode': mode, 'advances': None, 'lineStartExtras': None}
    return metrics['fit']
  advances = None
  lineStartExtras = None
  # Whether each advance is of a grapheme measured after the one before it alone.
  pairs = False
  if mode == 'reshaped-lines':
    width = (getCorrectedSegmentWidth(segString, metrics, measurement, emojiCorrection) -
             (followingSpaceWidth if followingSpaceWidth is not None else 0))
    alone = measureFitAdvances(
      segString, ends, count, 'sum-graphemes', metrics, measurement, emojiCorrection,
      followingSpaceWidth)
    advances = alone
    if not addUpTo(alone, width):
      advances = measureFitAdvances(
        segString, ends, count, 'pair-context', metrics, measurement, emojiCorrection,
        followingSpaceWidth)
      pairs = count > MAX_PREFIX_FIT_GRAPHEMES or addUpTo(advances, width)
      if not pairs:
        advances = measureFitAdvances(
          segString, ends, count, 'segment-prefixes', metrics, measurement, emojiCorrection,
          followingSpaceWidth)
      lineStartExtras = [0]
      for i in range(1, count):
        lineStartExtras.append(alone[i] - advances[i])
  else:
    # Past MAX_PREFIX_FIT_GRAPHEMES, prefixes give way to pairs.
    prefixes = mode == 'segment-prefixes' and count <= MAX_PREFIX_FIT_GRAPHEMES
    pairs = mode != 'sum-graphemes' and not prefixes
    advances = measureFitAdvances(
      segString, ends, count, 'pair-context' if pairs else mode, metrics, measurement,
      emojiCorrection, followingSpaceWidth)
    if prefixes and profile['cutWordKeepsLigatures']:
      countLigaturesOnFirstLetter(segString, ends, advances, measurement, emojiCorrection)
  if (profile['kernsAcrossCanvasWords'] and
      measurement.get('kanaKerning', _UNDEFINED) is not None and
      kanaPairRe.search(_plain(segString))):
    kernings = getFontKanaKerning(measurement)
    if kernings is not None:
      for g in range(1, count):
        kerning = getKanaKerning(
          segString,
          ends[g - 2] if pairs and g > 1 else 0,
          ends[g - 1],
          measurement,
          kernings,
        )
        if kerning > 0:
          advances[g - 1] = advances[g - 1] + kerning
        elif kerning < 0:
          advances[g] = advances[g] + kerning
          if lineStartExtras is None:
            lineStartExtras = zeros(count)
          lineStartExtras[g] = lineStartExtras[g] - kerning
  metrics['fit'] = {'mode': mode, 'advances': advances, 'lineStartExtras': lineStartExtras}
  return metrics['fit']


def countLigaturesOnFirstLetter(seg, ends, advances, measurement, emojiCorrection):
  # Text measured under letter spacing has no optional ligature, and a context that
  # can't turn them off can't be asked.
  if not measurement['state']['shapesLetterSpaced'] or measurement['letterSpacing'] != '0px':
    return
  first = 0
  for i in range(1, len(advances)):
    start = ends[i - 1]
    alone = getTextWidth(seg.slice(start, ends[i]), measurement, emojiCorrection)
    if (_js_round((advances[i] - alone) * 60) != 0 and
        isLigature(seg.slice(0 if i == 1 else ends[i - 2], ends[i]), measurement)):
      advances[first] = advances[first] + advances[i]
      advances[i] = 0
    else:
      first = i


def isLigature(pair, measurement):
  if not measurement['state']['takesLetterSpacing']:
    return False
  ligature = measurement['ligaturePairs'].get(pair)
  if ligature is None:
    context = getContext(measurement)
    width = getSegmentMetrics(pair, measurement)['width']
    context.letterSpacing = LETTER_SPACED_SHAPING
    ligature = context.measureText(_plain(pair))['width'] != width
    context.letterSpacing = '0px'
    measurement['ligaturePairs'][pair] = ligature
  return ligature


def addUpTo(advances, width):
  total = 0
  for advance in advances:
    total += advance
  return abs(total - width) <= width * WORD_SUM_ROUNDING


def measureFitAdvances(seg, ends, count, from_, metrics, measurement, emojiCorrection,
                       followingSpaceWidth):
  prefixes = from_ == 'segment-prefixes'
  pairs = from_ == 'pair-context'
  advances = []
  previousStart = 0
  previousWidth = 0
  i = 0
  start = 0
  while i < count:
    end = ends[i]
    if prefixes:
      # The whole segment is the last prefix; with a following space it was
      # measured together with that space.
      if followingSpaceWidth is not None and i == count - 1:
        width = (getCorrectedSegmentWidth(seg, metrics, measurement, emojiCorrection) -
                 followingSpaceWidth)
      else:
        width = getTextWidth(seg.slice(0, end), measurement, emojiCorrection)
      advances.append(width - previousWidth)
      previousWidth = width
    else:
      width = getTextWidth(seg.slice(start, end), measurement, emojiCorrection)
      if pairs and i > 0:
        advances.append(
          getTextWidth(seg.slice(previousStart, end), measurement, emojiCorrection) -
          previousWidth)
      else:
        advances.append(width)
      previousStart = start
      previousWidth = width
    start = ends[i]
    i += 1
  if followingSpaceWidth is not None and not prefixes:
    advances[count - 1] = (
      advances[count - 1] + metrics['width'] -
      getSegmentMetrics(seg, measurement)['width'] - followingSpaceWidth)
  return advances


def getFontMeasurement(font, language, letterSpaced):
  global measureState
  if measureState is None or measureState['language'] != language:
    measureState = createMeasureState(language)
  state = measureState
  shaped = letterSpaced and state['shapesLetterSpaced']
  fonts = state['letterSpacedFonts'] if shaped else state['fonts']
  # The first measurement after a lookup sets the font again, the same string too.
  state['font'] = ''
  measurement = fonts.get(font)
  if measurement is None:
    canvasFont = font if state['genericFamilies'] is None else getCanvasFont(
      font, state['genericFamilies'])
    if not contextTakesFont(state['context'], canvasFont):
      raise ValueError(
        'font must be a font string Canvas takes, a size in px then a family, such as '
        '16px Inter, not "%s"' % (font,))
    measurement = {
      'state': state,
      'canvasFont': canvasFont,
      'letterSpacing': LETTER_SPACED_SHAPING if shaped else '0px',
      'metrics': {},
      'followingSpaceMetrics': {},
      'measuredKana': False,
      'kanaFont': canvasFont,
      'emojiCorrection': None,
      'emojiWidth': 0,
      'hyphenText': None,
      'spaceWidth': None,
      'ligaturePairs': {},
      'glyphCounts': {},
    }
    fonts[font] = measurement
  return measurement


def contextTakesFont(context, font):
  try:
    context.font = '1px serif'
    context.font = font
    if context.font != '1px serif':
      return True
    context.font = '2px serif'
    context.font = font
    return context.font != '2px serif'
  except Exception:
    # A Context that raises on an unparseable font is the Python equivalent of a
    # Canvas that ignores it.
    return False


def getContext(measurement):
  state = measurement['state']
  context = state['context']
  if state['font'] != measurement['canvasFont']:
    context.font = measurement['canvasFont']
    state['font'] = measurement['canvasFont']
    if state['wholeRunContext'] is context:
      state['wholeRunFont'] = measurement['canvasFont']
  if state['takesLetterSpacing'] and state['letterSpacing'] != measurement['letterSpacing']:
    context.letterSpacing = measurement['letterSpacing']
    state['letterSpacing'] = measurement['letterSpacing']
  return context


def createContext(language):
  context = getMeasureContext()
  if language is not None and hasattr(context, 'lang'):
    context.lang = language
  return context


def createMeasureState(language):
  context = createContext(language)
  profile = getEngineProfile()
  takesLetterSpacing = _context_takes_letter_spacing(context)
  return {
    'language': language,
    'context': context,
    'font': '',
    'letterSpacing': '0px',
    'wholeRunContext': None,
    'wholeRunFont': '',
    'genericFamilies': (
      getWebKitGenericFamilies(language, context)
      if language is not None and profile['namesGenericFamiliesByLanguage'] else None),
    'takesLetterSpacing': takesLetterSpacing,
    'shapesLetterSpaced': takesLetterSpacing and profile['canvasLetterSpacingDropsLigatures'],
    'fonts': {},
    'letterSpacedFonts': {},
    'segments': 0,
  }


def clearMeasurementCaches():
  if measureState is None:
    return
  measureState['fonts'].clear()
  measureState['letterSpacedFonts'].clear()
  measureState['segments'] = 0


# --- Python backend and engine selection -------------------------------------------

# A canvas Context is made once and used for every measurement, so a demo that
# registers fonts on getMeasureContext() keeps them.
measureContext = None


def getMeasureContext():
  global measureContext
  if measureContext is not None:
    return measureContext
  context = get_context()
  if isinstance(context, type) or (callable(context) and not hasattr(context, 'measureText')):
    context = context()
  measureContext = context
  return measureContext


def resetMeasurementBackend():
  global measureContext, measureState
  measureContext = None
  measureState = None


# Engine profile selection. Python has no navigator: the configured engine and
# platform stand in for navigator.userAgent and navigator.platform.
_configured_engine = None
_configured_platform = None
cachedEngineProfile = None
measureState = None
