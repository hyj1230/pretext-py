import re
from functools import lru_cache


# CSS font shorthand, shared by the built-in backend and the example custom
# backend. ParsedFont instances returned by get_parsed_font() are cached and
# shared; treat them as read-only.
FONT_SHORTHAND_RE = re.compile(r'''(?ix)
    ^\s*
    (normal|italic|oblique)?\s*               # style
    (normal|bold|bolder|lighter|[1-9]00?)?\s* # weight
    (\d+(?:\.\d+)?)(px|pt)?\s*                # size
    (?:\/\s*\S+\s*)?                          # line-height (ignored)
    (.+)                                      # family
    \s*$
''')
WEIGHT_MAP = {
    "normal": 400,
    "bold": 700,
    "bolder": 700,
    "lighter": 300,
}


class ParsedFont:
    """Parsed CSS font shorthand."""

    def __init__(self, font_str):
        self.font_str = font_str.strip()
        match = FONT_SHORTHAND_RE.match(self.font_str)
        if not match:
            raise ValueError(f"无法解析 font 字符串: {self.font_str!r}")

        self.style = (match.group(1) or "normal").lower()
        self.weight_str = (match.group(2) or "normal").lower()
        self.size_px = float(match.group(3))
        self.families = [
            family.strip().strip("'\"")
            for family in match.group(5).split(",")
            if family.strip()
        ]
        self.weight = WEIGHT_MAP.get(
            self.weight_str,
            int(self.weight_str) if self.weight_str.isdigit() else 400,
        )

    @property
    def is_bold(self):
        return self.weight >= 700

    @property
    def is_oblique(self):
        return self.style in ("italic", "oblique")


@lru_cache(maxsize=256)
def get_parsed_font(font_str):
    """Return a shared, cached ParsedFont for a CSS font string."""
    return ParsedFont(font_str)
