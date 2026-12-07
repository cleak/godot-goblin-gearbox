"""The palette rule of the `slop` gate (tools/check_slop.py), as pure functions.

Nothing here prints, reads a file or exits: the caller hands in text and gets back data.

- `palette(text, suffix)`: colour literals that copy a template palette
  (`TEMPLATE_PALETTES`), within 1 per channel. In a .gd: hex strings in `Color("...")`,
  `Color.html("...")` and `Color.from_string("...", ...)`, and `Color(r, g, b[, a])`
  whose first three arguments are number literals in 0..1. In a .tscn or .tres:
  `Color(r, g, b, a)` and each group of four in `PackedColorArray(...)`. Text is not a
  colour: a call inside a string literal or a comment is skipped. A number colour
  whose three channels all sit on a 0.05 grid is never flagged: it is a round value
  someone typed. Alpha is ignored. Not seen: `Color8`, named constants (`Color.RED`),
  colours built at run time, shader `vec3` and `vec4`, themes stored as other types,
  and images.
- `LEXEME`: GDScript strings and comments; `Lines`: the line number of an offset.
"""

from __future__ import annotations

import bisect
import re


def _words(text: str) -> tuple[str, ...]:
    return tuple(text.split())


# Family -> hex (lowercase, no #). tools/tests/test_slop_look.py keeps out an entry near a
# 0.05-grid colour or a CSS named colour, a pure primary, and one too light or too dark to
# be a choice. Removed by those tests: flat-ui 7f8c8d and material ff9800 (grid colours).
TEMPLATE_PALETTES: dict[str, tuple[str, ...]] = {
    "tailwind": _words(
        "818cf8 6366f1 4f46e5 a78bfa 8b5cf6 7c3aed c084fc a855f7 9333ea e879f9 d946ef "
        "c026d3 f472b6 ec4899 db2777 22d3ee 06b6d4 0ea5e9 0f172a 1e293b 1e1b4b 111827 1f2937"
    ),
    "flat-ui": _words(
        "1abc9c 16a085 2ecc71 27ae60 3498db 2980b9 9b59b6 8e44ad 34495e 2c3e50 f1c40f "
        "f39c12 e67e22 d35400 e74c3c c0392b bdc3c7 95a5a6"
    ),
    "flatuicolors": _words(
        "2f3542 57606f 747d8c a4b0be ced6e0 ff4757 2ed573 ffa502 3742fa 5352ed 70a1ff "
        "7bed9f eccc68 ff6b81 ffd32a"
    ),
    "material": _words(
        "2196f3 f44336 4caf50 9c27b0 3f51b5 e91e63 009688 673ab7 00bcd4 ffeb3b ff5722 795548 607d8b"
    ),
    "bootstrap": _words(
        "007bff 28a745 dc3545 ffc107 17a2b8 6c757d 343a40 0d6efd 198754 0dcaf0 212529"
    ),
    "synthwave": _words("ff2a6d 05d9e8 d1f7ff 01012b"),
}

# GDScript lexing, as tools/check_typed_ternaries.py does it.
TRIPLE = r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\''
SINGLE = r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
LEXEME = re.compile(rf"(?P<triple>{TRIPLE})|(?P<single>{SINGLE})|(?P<comment>#[^\n]*)")

NUM = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
GD_HEX = re.compile(r"\bColor(?:\.html|\.from_string)?\s*\(\s*([\"'])#?([0-9A-Fa-f]+)\1\s*[,)]")
GD_NUMERIC = re.compile(rf"\bColor\s*\(\s*({NUM})\s*,\s*({NUM})\s*,\s*({NUM})\s*[,)]")
RES_COLOR = re.compile(rf"\bColor\(\s*({NUM})\s*,\s*({NUM})\s*,\s*({NUM})\s*,\s*{NUM}\s*\)")
RES_PACKED = re.compile(r"\bPackedColorArray\(([^)]*)\)")
NUMBER = re.compile(NUM)
# A .tscn or .tres string (it may span lines; `&"..."` and `^"..."` too) or `;` comment.
RES_TEXT = re.compile(r'"(?:\\.|[^"\\])*"|(?m:^[ \t]*;[^\n]*)')


# -- lexing ---------------------------------------------------------------------------


def _header_view(text: str) -> str:
    """`text` with multi-line strings and comments blanked (line count kept) and
    one-line strings left in place, so the hex string of `Color("...")` stays readable."""

    def keep(match: re.Match[str]) -> str:
        if match.group("triple"):
            return "\n" * match.group(0).count("\n")
        if match.group("comment"):
            return ""
        return match.group(0)

    return LEXEME.sub(keep, text)


def _code_view(text: str) -> str:
    """`text` with every string literal turned into `""` and comments removed. Newlines
    inside strings are kept, so line numbers still count."""

    def blank(match: re.Match[str]) -> str:
        if match.group("comment"):
            return ""
        return '""' + "\n" * match.group(0).count("\n")

    return LEXEME.sub(blank, text)


# -- palette ----------------------------------------------------------------------------


def _rgb(hex_text: str) -> tuple[int, int, int]:
    return int(hex_text[0:2], 16), int(hex_text[2:4], 16), int(hex_text[4:6], 16)


ENTRIES: tuple[tuple[str, str, tuple[int, int, int]], ...] = tuple(
    (family, entry, _rgb(entry))
    for family, entries in TEMPLATE_PALETTES.items()
    for entry in entries
)


def template_match(rgb: tuple[int, int, int]) -> tuple[str, str] | None:
    """(family, entry) of the closest template colour within 1 per channel, or None."""
    best: tuple[int, str, str] | None = None
    for family, entry, channels in ENTRIES:
        distance = max(abs(a - b) for a, b in zip(rgb, channels, strict=True))
        if distance <= 1 and (best is None or distance < best[0]):
            best = (distance, family, entry)
    return None if best is None else (best[1], best[2])


def _on_grid(value: float) -> bool:
    return abs(value * 20 - round(value * 20)) < 1e-6


def _hex_rgb(digits: str) -> tuple[int, int, int] | None:
    """RGB of a 3, 6 or 8 digit hex colour (8 is RRGGBBAA), or None for another length."""
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    if len(digits) not in (6, 8):
        return None
    return _rgb(digits.lower())


def _number_rgb(values: tuple[str, ...]) -> tuple[int, int, int] | None:
    """RGB of three number literals, or None when one is outside 0..1 or all three sit
    on the 0.05 grid."""
    floats = [float(value) for value in values]
    if any(not 0.0 <= value <= 1.0 for value in floats):
        return None
    if all(_on_grid(value) for value in floats):
        return None
    red, green, blue = (round(value * 255) for value in floats)
    return red, green, blue


class Lines:
    """1-based line numbers of offsets in one text: the line starts found once, then a
    binary search per offset. Counting from the start for each match is quadratic."""

    def __init__(self, text: str) -> None:
        self.starts = [0]
        start = text.find("\n")
        while start >= 0:
            self.starts.append(start + 1)
            start = text.find("\n", start + 1)

    def at(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset)


def _finding(rgb: tuple[int, int, int] | None) -> str | None:
    if rgb is None:
        return None
    found = template_match(rgb)
    if found is None:
        return None
    family, entry = found
    shown = "".join(f"{channel:02x}" for channel in rgb)
    return (
        f"#{shown} is the {family} template colour #{entry}. "
        "Pick this game's own colour and name it for its role"
    )


def _gd_colours(text: str) -> list[tuple[int, tuple[int, int, int] | None]]:
    out: list[tuple[int, tuple[int, int, int] | None]] = []
    with_strings = _header_view(text)
    lines = Lines(with_strings)
    # Only one-line strings are left in this view. A call that starts inside one is text,
    # as in 'Color("2f3542")': it is not a colour.
    strings = [match.span() for match in LEXEME.finditer(with_strings)]
    starts = [start for start, _ in strings]
    for match in GD_HEX.finditer(with_strings):
        before = bisect.bisect_right(starts, match.start()) - 1
        if before >= 0 and match.start() < strings[before][1]:
            continue
        out.append((lines.at(match.start()), _hex_rgb(match.group(2))))
    code = _code_view(text)
    lines = Lines(code)
    for match in GD_NUMERIC.finditer(code):
        out.append((lines.at(match.start()), _number_rgb(match.groups())))
    return out


def _resource_colours(text: str) -> list[tuple[int, tuple[int, int, int] | None]]:
    out: list[tuple[int, tuple[int, int, int] | None]] = []
    # Strings and comments blanked, newlines kept: a Label's text "Color(0.18, ...)" is text.
    text = RES_TEXT.sub(lambda match: '""' + "\n" * match.group(0).count("\n"), text)
    lines = Lines(text)
    for match in RES_COLOR.finditer(text):
        out.append((lines.at(match.start()), _number_rgb(match.groups())))
    for match in RES_PACKED.finditer(text):
        numbers = list(NUMBER.finditer(match.group(1)))
        for start in range(0, len(numbers) - 3, 4):
            group = tuple(number.group(0) for number in numbers[start : start + 3])
            offset = match.start(1) + numbers[start].start()
            out.append((lines.at(offset), _number_rgb(group)))
    return out


def palette(text: str, suffix: str) -> list[tuple[int, str]]:
    """(line, message) for each colour literal that copies a template palette entry.
    `suffix` is ".gd", ".tscn" or ".tres"; any other returns []."""
    if suffix == ".gd":
        colours = _gd_colours(text)
    elif suffix in (".tscn", ".tres"):
        colours = _resource_colours(text)
    else:
        return []
    hits: list[tuple[int, str]] = []
    for line, rgb in colours:
        message = _finding(rgb)
        if message is not None:
            hits.append((line, message))
    return sorted(hits, key=lambda hit: hit[0])
