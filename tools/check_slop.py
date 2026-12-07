"""Fails the slop a script can tell for certain in a Godot game: emoji, filler and build words
in the text the game's data shows, and colours copied from a template palette.

docs/slop.md is the full page. Everything that needs judgement is read by an agent in the
slop review that page describes, not here: whether a cue, a colour or a line is motivated;
text that code builds and shows; hype, praise and eyebrows; looping UI and effect stacks;
comments, test names and docs. This docstring is the source of truth for the rules; change
the two together.

Rule      Reads
--------  -------------------------------------------------------------------------------
emoji     every string and comment in a .gd (the tests folder too), scene text,
          translations, config/name and config/description in project.godot. Pictographs:
          the emoji blocks, and the emoji in U+2300-23FF (hourglass, watch, media keys) and
          U+2600-27BF (gear, heart, warning, swords, sun, U+2705, U+274C). Other symbols
          there pass, and these with or without U+FE0F after them: card suits, chess
          pieces, U+2713/U+2714 check marks, U+2715-2718 crosses, music notes, rating
          stars, die faces, ballot boxes, sex signs, circled digits, key symbols, arrows,
          mahjong tiles, flag letters
filler    scene text, translations, config/name: a whole string that is a stock name
          (Label, Button2, New Label, Placeholder, My Game, Game Title, New Game Project,
          Text here); anywhere in it, lorem ipsum, TODO, FIXME, TBD, a bracketed blank of
          two or more words (`[Insert name]`; `[Enter] Confirm` passes). "Untitled" passes:
          it is the default name of a new save or level
leak      scene text, translations, config/name: res:// and user:// paths,
          file names ending .tscn/.tres/.gd/.gdshader (`dos...tres` passes), and the
          words GDScript, gdUnit4, DevTools,
          RefCounted, sample game. Godot, seed, tick, rng and autoload pass
palette   .gd, .tscn, .tres outside the tests folder: a colour within one step per channel
          of a template palette (tools/ci/slop_look.py). Not read in a .tscn or .tres: the
          stops of a Gradient (they colour a texture) and the colours of a
          StandardMaterial3D or ORMMaterial3D (lit and shaded, not flat)
mark      a slop-ok mark whose reason is under three words

Scene text: in .tscn and .tres, `text`, `tooltip_text`, `placeholder_text`, `title`,
`dialog_text`, `ok_button_text`, `cancel_button_text`, `item_N/text` and
`popup/item_N/text`. Translations: .po msgid and msgstr; the cells of a translation .csv
other than the header row and the key column, read only when its .import says
`importer="csv_translation"`. BBCode tags, the image path in `[img]...[/img]`, `%d`-style
and `{name}` placeholders are removed before filler and leak run.

Files: the project's authored .gd, .tscn, .tres, .csv and .po (kit.json `source`), without
addons/ and tools/ even when named; under kit.json `tests.root` only .gd, for emoji.
project.godot on a default run, or when named. A UTF-8 byte order mark is skipped.

Exceptions:

- `# slop-ok: <reason>` in a .gd exempts its own line from every rule; a mark alone on its
  line also the next line. The reason is three words or more and names the event, state or
  owner decision. The ok line counts the marks used; `--marks` lists them.
- tools/ci/slop_allowlist.txt (optional, the owner's file): `path | rule | reason` per line,
  `path` a file or a folder ending in `/`, `#` starts a comment. It exempts that one rule
  in those files, and is the only exception for .tscn, .tres, .csv, .po and project.godot.
  The mark rule cannot be listed. On a full run an entry with no finding of its rule left
  fails: remove it.

    uv run python tools/check_slop.py                   # the project
    uv run python tools/check_slop.py scripts/ui        # these files or folders
    uv run python tools/check_slop.py --root ../other   # another project
    uv run python tools/check_slop.py --marks           # list each mark used

Exit 0 with no finding; 1 on a finding, a stale allowlist entry, a file that cannot be
scanned, or no file to scan; 2 on a bad path, --root, allowlist or kit.json. File content
never gives 2.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "ci"))
import gate_support  # noqa: E402
import kit_config  # noqa: E402
import slop_look  # noqa: E402

ALLOWLIST = "tools/ci/slop_allowlist.txt"
DOCS_PAGE = "docs/slop.md"
PROJECT = "project.godot"
CODE_SUFFIXES = (".gd", ".tscn", ".tres", ".csv", ".po")
NOT_GAME = ("addons/", "tools/")
RULES = ("emoji", "filler", "leak", "palette", "mark")

# -- text rules -------------------------------------------------------------------------

Span = tuple[int, int]  # first and last code point


def _spans(table: str) -> tuple[Span, ...]:
    """`2600-2604 260E` (hex code points and ranges) as spans."""
    out: list[Span] = []
    for item in table.split():
        first, _, last = item.partition("-")
        out.append((int(first, 16), int(last or first, 16)))
    return tuple(out)


# The emoji blocks; the code points with Unicode's Emoji property in Miscellaneous
# Technical (U+2300-23FF), Miscellaneous Symbols (U+2600-26FF) and Dingbats
# (U+2700-27BF); two stars; the keycap mark; the emoji presentation selector (U+FE0F);
# the boxed letters and ideographs, the coloured circles and squares and the two large
# squares agents set as status icons.
# The rest of those blocks has no emoji form: the corpus run found Pixelorama setting
# U+26F6 and U+271B as text in its status bar.
PICTOGRAPHS: tuple[Span, ...] = _spans(
    "1F300-1F64F 1F680-1F6FF 1F900-1F9FF 1FA70-1FAFF "
    "231A-231B 2328 23CF 23E9-23F3 23F8-23FA "
    "2600-2604 260E 2611 2614-2615 2618 261D 2620 2622-2623 2626 262A 262E-262F 2638-263A "
    "2640 2642 2648-2653 265F-2660 2663 2665-2666 2668 267B 267E-267F 2692-2697 2699 "
    "269B-269C 26A0-26A1 26A7 26AA-26AB 26B0-26B1 26BD-26BE 26C4-26C5 26C8 26CE-26CF 26D1 "
    "26D3-26D4 26E9-26EA 26F0-26F5 26F7-26FA 26FD "
    "2702 2705 2708-270D 270F 2712 2714 2716 271D 2721 2728 2733-2734 2744 2747 274C 274E "
    "2753-2755 2757 2763-2764 2795-2797 27A1 27B0 27BF "
    "2B50 2B55 20E3 FE0F "
    "1F170-1F171 1F17E-1F17F 1F18E 1F191-1F19A 1F201-1F202 1F21A 1F22F 1F232-1F23A "
    "1F250-1F251 1F7E0-1F7EB 1F7F0 2B1B-2B1C"
)
# Symbols in those blocks that fonts carry as text and games set as text.
TEXT_SYMBOLS: tuple[Span, ...] = (
    (0x2605, 0x2606),  # rating stars
    (0x2610, 0x2612),  # ballot boxes
    (0x2640, 0x2640),  # sex signs, as in a creature's name
    (0x2642, 0x2642),
    (0x2654, 0x265F),  # chess pieces
    (0x2660, 0x2667),  # card suits
    (0x2669, 0x266F),  # music notes, flat, natural, sharp
    (0x2680, 0x2685),  # die faces
    (0x2713, 0x2718),  # check marks and ballot crosses
    (0x2776, 0x2794),  # circled digits, then an arrow
    (0x2798, 0x27AF),  # arrows (U+2795-2797 are emoji maths signs)
    (0x27B1, 0x27BE),  # arrows (U+27B0 and U+27BF are emoji loops)
)
# U+FE0F after one of these is dropped: an emoji picker types a suit as U+2665 U+FE0F.
SELECTOR_BASES: tuple[Span, ...] = (
    *TEXT_SYMBOLS,
    (0x2190, 0x21FF),  # arrows
    (0x2300, 0x23FF),  # technical symbols; an emoji among them still fails on its own
    (0x2934, 0x2935),
    (0x2B05, 0x2B07),
    (0x1F000, 0x1F02B),  # mahjong tiles; U+1F004 is an emoji alone and with the selector
    (0x1F1E6, 0x1F1FF),  # flag letters
)


def _without(spans: Iterable[Span], holes: Iterable[Span]) -> list[Span]:
    """`spans` with every code point of `holes` taken out."""
    out: list[Span] = []
    ordered = sorted(holes)
    for first, last in spans:
        cut = first
        for hole_first, hole_last in ordered:
            if hole_last < cut or hole_first > last:
                continue
            if hole_first > cut:
                out.append((cut, hole_first - 1))
            cut = max(cut, hole_last + 1)
        if cut <= last:
            out.append((cut, last))
    return out


def _char_class(spans: Iterable[Span]) -> str:
    """A regex character class of `spans`, written without non-ASCII source text."""
    parts = (
        re.escape(chr(first)) + ("" if first == last else "-" + re.escape(chr(last)))
        for first, last in spans
    )
    return "[" + "".join(parts) + "]"


EMOJI = re.compile(_char_class(_without(PICTOGRAPHS, TEXT_SYMBOLS)))
SELECTOR = re.compile("(" + _char_class(SELECTOR_BASES) + ")" + chr(0xFE0F))
SURROGATES = re.compile(_char_class(((0xD800, 0xDFFF),)))
BBCODE = re.compile(
    r"\[/?(b|i|u|s|code|p|center|left|right|fill|indent|url|hint|img|font|font_size|"
    r"opentype_features|lang|color|bgcolor|fgcolor|outline_size|outline_color|table|cell|"
    r"ul|ol|lb|rb|lrm|rlm|wave|tornado|shake|fade|rainbow|pulse|dropcap|char|hr|br)"
    r"(=[^\]]*|\s[^\]]*)?\]"
)
# The path between [img] tags is the picture's source: the player sees the picture.
BBCODE_IMAGE = re.compile(r"\[img(=[^\]]*|\s[^\]]*)?\][^\[]*\[/img\]")
PLACEHOLDERS = re.compile(r"%[-+ 0#]*\d*(?:\.\d+)?[sdifvxXoc%]|\{[^{}]*\}")
TRAILING_DIGITS = re.compile(r"\d+$")
FILLER_WORDS = frozenset(
    (
        "label",
        "button",
        "new label",
        "checkbox",
        "check box",
        "checkbutton",
        "placeholder",
        "game title",
        "my game",
        "new game project",
        "text here",
        "lorem ipsum",
    )
)
FILLER = (
    re.compile(r"(?i)lorem ipsum"),
    re.compile(r"\b(TODO|FIXME|TBD)\b"),
    re.compile(r"(?i)\[(insert|enter|add|your)\s+[a-z]+(\s+[a-z]+)*\]"),
)
LEAK = re.compile(
    r"(?i)\b(res|user)://|\w\.(tscn|tres|gd|gdshader)\b"
    r"|\b(gdscript|gdunit4?|devtools|refcounted|sample game)\b"
)

MESSAGES = {
    "emoji": "{0} in {1}. Draw the icon as a texture in the game's style, or use a word",
    "filler": '"{0}". Write the final words',
    "leak": '"{0}" in player text. Talk about the player\'s task, not how the game was built',
    "mark": (
        "slop-ok needs a reason of three words or more that names the event, state or "
        "owner decision"
    ),
}
MARK_WORDS = 3

Hit = tuple[str, str]  # (rule, message)


def _show(text: str, limit: int = 60) -> str:
    """`text` on one line, cut to `limit` characters."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def _message(rule: str, *values: str) -> str:
    return MESSAGES[rule].format(*values)


def emoji_hit(text: str, where: str) -> Hit | None:
    """The first pictographic code point in `text`, named in ASCII."""
    found = EMOJI.search(SELECTOR.sub(lambda match: match.group(1), text))
    if found is None:
        return None
    return "emoji", _message("emoji", f"U+{ord(found.group(0)):04X}", where)


def normalise(text: str) -> str:
    """`text` without BBCode tags, the image path inside `[img]...[/img]`, and format
    placeholders."""
    return PLACEHOLDERS.sub("", BBCODE.sub("", BBCODE_IMAGE.sub("", text)))


def shown_text(value: str, whole: bool = True) -> list[Hit]:
    """The rules that fire on text the game's data shows. `whole`: the value is all of a
    shown string, so a stock name (`Label`) counts; config/description is not shown, so
    only emoji runs on it."""
    hits: list[Hit] = []
    emoji = emoji_hit(value, "player text")
    if emoji is not None:
        hits.append(emoji)
    if not whole:
        return hits
    text = normalise(value)
    stripped = text.strip()
    filler = next((m.group(0) for p in FILLER if (m := p.search(text))), None)
    if TRAILING_DIGITS.sub("", stripped).strip().lower() in FILLER_WORDS:
        filler = stripped
    if filler is not None:
        hits.append(("filler", _message("filler", _show(filler))))
    if leak := LEAK.search(text):
        hits.append(("leak", _message("leak", leak.group(0))))
    return hits


# -- GDScript ---------------------------------------------------------------------------

ESCAPE = re.compile(r"\\(u[0-9a-fA-F]{4}|U[0-9a-fA-F]{6}|.)", re.DOTALL)
SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0"}
GD_MARK = re.compile(r"slop-ok:\s*(.*)$")


def _unescape(body: str) -> str:
    """GDScript escapes read as Godot reads them: a UTF-16 surrogate pair joined into one
    character, a lone surrogate as U+FFFD, and an escape past U+10FFFF kept as written."""

    def one(match: re.Match[str]) -> str:
        code = match.group(1)
        if code[0] in "uU" and len(code) > 1:
            point = int(code[1:], 16)
            return match.group(0) if point > sys.maxunicode else chr(point)
        return SIMPLE_ESCAPES.get(code, code)

    text = ESCAPE.sub(one, body)
    if SURROGATES.search(text):
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return text


@dataclass
class GdParts:
    """One .gd split for the rules: its string literals and comments as (line, text), and
    the lines whose comment stands alone (no code before it)."""

    literals: list[tuple[int, str]] = field(default_factory=list)
    comments: list[tuple[int, str]] = field(default_factory=list)
    alone: set[int] = field(default_factory=set)


def split_gd(text: str) -> GdParts:
    parts = GdParts()
    lines = slop_look.Lines(text)
    for match in slop_look.LEXEME.finditer(text):
        start = match.start()
        line = lines.at(start)
        raw = match.group(0)
        if match.group("comment"):
            parts.comments.append((line, raw))
            if not text[text.rfind("\n", 0, start) + 1 : start].strip():
                parts.alone.add(line)
            continue
        quote = 3 if match.group("triple") else 1
        body = raw[quote:-quote]
        before = text[start - 1] if start else ""
        word_ends = start < 2 or not (text[start - 2].isalnum() or text[start - 2] == "_")
        is_raw = before in ("r", "R") and word_ends
        # One entry per line of a multi-line string: a finding and its mark share a line.
        for offset, piece in enumerate(body.split("\n")):
            parts.literals.append((line + offset, piece if is_raw else _unescape(piece)))
    return parts


# -- resources, translations, project.godot ---------------------------------------------

RESOURCE_TEXT = re.compile(
    r"^(text|tooltip_text|placeholder_text|title|dialog_text|ok_button_text"
    r"|cancel_button_text|(?:popup/)?item_\d+/text)\s*=\s*\"((?:\\.|[^\"\\])*)\"",
    re.MULTILINE,
)
RESOURCE_ESCAPES = {'\\"': '"', "\\\\": "\\", "\\n": "\n"}
RESOURCE_ESCAPE = re.compile(r'\\["\\n]')
# A Gradient's stops colour a texture; a 3D material's colours are lit and shaded. The
# corpus run found a marble gradient stop on #212529 and a bullet emission on #007bff.
UNREAD_COLOURS = frozenset(("Gradient", "StandardMaterial3D", "ORMMaterial3D"))
SECTION_HEADER = re.compile(r'^\[(\w+)(?:[^\]\n]*?\btype="(\w+)")?')
PO_LINE = re.compile(r'^(msgctxt|msgid|msgid_plural|msgstr(?:\[\d+\])?)\s+"(.*)"\s*$')
PO_MORE = re.compile(r'^"(.*)"\s*$')
CSV_IMPORTER = 'importer="csv_translation"'
CSV_DELIMITER = re.compile(r"^delimiter=(\d+)", re.MULTILINE)
CSV_DELIMITERS = {"0": ",", "1": ";", "2": "\t"}
SECTION = re.compile(r"^\[([^\]]+)\]", re.MULTILINE)
PROJECT_TEXT = re.compile(r'^config/(name|description)\s*=\s*"((?:\\.|[^"\\])*)"', re.MULTILINE)


def resource_texts(text: str) -> list[tuple[int, str]]:
    """(line, value) of each shown text property in a .tscn or .tres."""
    lines = slop_look.Lines(text)
    return [
        (
            lines.at(m.start()),
            RESOURCE_ESCAPE.sub(lambda e: RESOURCE_ESCAPES[e.group(0)], m.group(2)),
        )
        for m in RESOURCE_TEXT.finditer(text)
    ]


def unread_colour_lines(text: str) -> set[int]:
    """The lines of a .tscn or .tres inside a resource whose colours the palette rule
    does not read (UNREAD_COLOURS)."""
    out: set[int] = set()
    file_type = ""
    current = ""
    for number, line in enumerate(text.splitlines(), 1):
        header = SECTION_HEADER.match(line)
        if header:
            kind, kind_type = header.group(1), header.group(2) or ""
            if kind == "gd_resource":
                file_type, current = kind_type, ""
            else:
                current = file_type if kind == "resource" else kind_type
        elif current in UNREAD_COLOURS:
            out.add(number)
    return out


def po_texts(text: str) -> list[tuple[int, str]]:
    """(line, value) of each msgid and msgstr in a .po, the header entry left out."""
    entries: list[tuple[int, str, str]] = []  # (line, keyword, value)
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if found := PO_LINE.match(line):
            entries.append((number, found.group(1), _unescape(found.group(2))))
        elif (more := PO_MORE.match(line)) and entries:
            first, keyword, value = entries[-1]
            entries[-1] = (first, keyword, value + _unescape(more.group(1)))
    out: list[tuple[int, str]] = []
    header = False
    for number, keyword, value in entries:
        if keyword == "msgid":
            header = value == ""
        if keyword == "msgctxt" or header:
            continue
        out.append((number, value))
    return out


def csv_texts(text: str, delimiter: str = ",") -> list[tuple[int, str]]:
    """(line, cell) of a translation .csv, without the header row and the key column."""
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    out: list[tuple[int, str]] = []
    start = 1
    for row_number, row in enumerate(reader):
        if row_number > 0:
            out.extend((start, cell) for cell in row[1:])
        start = reader.line_num + 1
    return out


def _section_of(text: str, offset: int) -> str:
    name = ""
    for header in SECTION.finditer(text, 0, offset):
        name = header.group(1)
    return name


def project_texts(text: str) -> list[tuple[int, str, bool]]:
    """(line, value, shown) of [application] config/name (the window title: shown) and
    config/description (not shown)."""
    lines = slop_look.Lines(text)
    return [
        (lines.at(m.start()), _unescape(m.group(2)), m.group(1) == "name")
        for m in PROJECT_TEXT.finditer(text)
        if _section_of(text, m.start()) == "application"
    ]


# -- the run ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def text(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


@dataclass
class FileScan:
    """The findings and slop-ok marks of one file, before marks and the allowlist."""

    path: str
    hits: list[tuple[int, str, str]] = field(default_factory=list)
    marks: dict[int, str] = field(default_factory=dict)
    alone: set[int] = field(default_factory=set)  # marks with no code before them

    def add(self, line: int, hit: Hit | None) -> None:
        if hit is not None:
            self.hits.append((line, *hit))


def _read(path: Path) -> str:
    """The text of `path`; a UTF-8 byte order mark, which Godot accepts, left out."""
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _under(rel: str, folder: str) -> bool:
    return rel.lower().startswith(folder.lower().rstrip("/") + "/")


def scan_gd(scan: FileScan, text: str, test: bool) -> None:
    parts = split_gd(text)
    for line, comment in parts.comments:
        if found := GD_MARK.search(comment):
            scan.marks[line] = found.group(1).strip()
            if line in parts.alone:
                scan.alone.add(line)
        scan.add(line, emoji_hit(comment, "a comment"))
    for line, value in parts.literals:
        scan.add(line, emoji_hit(value, "a string"))
    if not test:
        for line, message in slop_look.palette(text, ".gd"):
            scan.add(line, ("palette", message))


def scan_code(path: Path, config: kit_config.KitConfig) -> FileScan | None:
    """The findings in one .gd, .tscn, .tres, .csv or .po; None for a file not read."""
    rel = gate_support.relative(path, config)
    suffix = path.suffix.lower()
    test = _under(rel, config.test_root)
    if test and suffix != ".gd":
        return None
    if suffix == ".csv":
        settings = path.with_name(path.name + ".import")
        if not settings.is_file() or CSV_IMPORTER not in _read(settings):
            return None
    text = _read(path)
    scan = FileScan(rel)
    if suffix == ".gd":
        scan_gd(scan, text, test)
        return scan
    if suffix in (".tscn", ".tres"):
        texts = resource_texts(text)
        unread = unread_colour_lines(text)
        for line, message in slop_look.palette(text, suffix):
            if line not in unread:
                scan.add(line, ("palette", message))
    elif suffix == ".po":
        texts = po_texts(text)
    else:
        settings_text = _read(path.with_name(path.name + ".import"))
        chosen = CSV_DELIMITER.search(settings_text)
        delimiter = CSV_DELIMITERS.get(chosen.group(1), ",") if chosen else ","
        texts = csv_texts(text, delimiter)
    for line, value in texts:
        for hit in shown_text(value):
            scan.add(line, hit)
    return scan


def scan_project_file(path: Path, config: kit_config.KitConfig) -> FileScan:
    scan = FileScan(gate_support.relative(path, config))
    for line, value, shown in project_texts(_read(path)):
        for hit in shown_text(value, whole=shown):
            scan.add(line, hit)
    return scan


def apply_marks(scan: FileScan) -> tuple[list[Finding], list[tuple[int, str]]]:
    """The findings a valid mark does not exempt, plus a `mark` finding for each mark
    whose reason is too short; and the (line, reason) of each mark that exempted one.
    A mark covers its own line; one alone on its line covers the next line too."""
    valid = {
        line: reason for line, reason in scan.marks.items() if len(reason.split()) >= MARK_WORDS
    }
    above = {line + 1: line for line in valid if line in scan.alone}
    used: set[int] = set()
    out: list[Finding] = []
    for line, rule, message in scan.hits:
        mark = line if line in valid else above.get(line)
        if mark is not None:
            used.add(mark)
            continue
        out.append(Finding(scan.path, line, rule, message))
    for line in scan.marks:
        if line not in valid:
            out.append(Finding(scan.path, line, "mark", _message("mark")))
    return out, sorted((line, valid[line]) for line in used)


def load_allowlist(path: Path) -> list[tuple[str, str, str]]:
    """`path | rule | reason` lines as (path, rule, reason). Raises ValueError for a line
    without two `|`, an empty path or reason, or a rule that is not one of RULES."""
    entries: list[tuple[str, str, str]] = []
    if not path.is_file():
        return entries
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|", 2)]
        if len(parts) != 3 or not parts[0] or not parts[2]:
            raise ValueError(f"{path.name}: entry needs `path | rule | reason`: {raw!r}")
        name, rule, reason = parts
        if rule == "mark":
            raise ValueError(f"{path.name}: the mark rule cannot be listed: {raw!r}")
        if rule not in RULES:
            raise ValueError(f"{path.name}: unknown rule {rule!r}: {raw!r}")
        key = name.replace("\\", "/")
        while key.startswith("./"):
            key = key[2:]
        entries.append((key, rule, reason))
    return entries


def _covers(key: str, rel: str) -> bool:
    """Whether allowlist `key` names `rel`, a finding's path, in any letter case: the one
    rule both for what an entry hides and for whether it is stale."""
    key, rel = key.lower(), rel.lower()
    return rel == key or (key.endswith("/") and rel.startswith(key))


def _project_file(config: kit_config.KitConfig, paths: list[str]) -> Path | None:
    path = config.root / PROJECT
    if not path.is_file():
        return None
    if not paths:
        return path
    named = (kit_config.project_path(name, config.root).resolve() for name in paths)
    return path if any(target == path.resolve() for target in named) else None


def _game_code(files: Iterable[Path], config: kit_config.KitConfig) -> list[Path]:
    return [
        path
        for path in files
        if not gate_support.relative(path, config).lower().startswith(NOT_GAME)
    ]


@dataclass
class Result:
    files: int
    findings: list[Finding]
    stale: list[tuple[str, str]]
    marks: list[tuple[str, int, str]]
    errors: list[str] = field(default_factory=list)


def run(config: kit_config.KitConfig, paths: list[str]) -> Result | None:
    """Scan the project, or `paths`. None when there is no file to scan. Raises
    ValueError for a bad path or allowlist; a file whose content cannot be scanned is
    an error in the Result instead, so content never looks like a usage error."""
    code = _game_code(gate_support.gather(config, paths, CODE_SUFFIXES), config)
    allowlist = load_allowlist(config.root / ALLOWLIST)
    jobs: list[tuple[Path, Callable[[], FileScan | None]]] = [
        (path, lambda path=path: scan_code(path, config)) for path in code
    ]
    project_file = _project_file(config, paths)
    if project_file is not None:
        jobs.append((project_file, lambda: scan_project_file(project_file, config)))
    scans: list[FileScan] = []
    errors: list[str] = []
    for path, job in jobs:
        try:
            scan = job()
        except (OSError, ValueError, csv.Error) as error:
            errors.append(f"{gate_support.relative(path, config)}: cannot scan: {error}")
            continue
        if scan is not None:
            scans.append(scan)
    if not scans and not errors:
        return None
    findings: list[Finding] = []
    marks: list[tuple[str, int, str]] = []
    for scan in scans:
        kept, used = apply_marks(scan)
        findings.extend(kept)
        marks.extend((scan.path, line, reason) for line, reason in used)
    stale: list[tuple[str, str]] = []
    if not paths:
        for key, rule, _ in allowlist:
            if not any(f.rule == rule and _covers(key, f.path) for f in findings):
                stale.append((key, rule))
    findings = [
        f
        for f in findings
        if not any(rule == f.rule and _covers(key, f.path) for key, rule, _ in allowlist)
    ]
    findings.sort(key=lambda f: (f.path, f.line, f.rule, f.message))
    marks.sort()
    return Result(len(scans), findings, stale, marks, errors)


def report(result: Result, show_marks: bool, out: Callable[[str], None] = print) -> int:
    for finding in result.findings:
        out(finding.text())
    for key, rule in result.stale:
        out(f"{ALLOWLIST}: stale entry (no {rule} finding left), remove it: {key} | {rule}")
    for error in result.errors:
        out(error)
    if show_marks:
        for path, line, reason in result.marks:
            out(f"{path}:{line}: mark: {reason}")
    if result.findings:
        out(f"{len(result.findings)} finding(s). Each rule and its fix: {DOCS_PAGE}")
    elif result.stale or result.errors:
        out(f"slop: FAIL ({result.files} files)")
    else:
        out(f"slop: ok ({result.files} files, {len(result.marks)} marks)")
    return 1 if result.findings or result.stale or result.errors else 0


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    gate_support.plain_output()
    parser = argparse.ArgumentParser(
        description="Fail emoji, filler, build words and template colours in a Godot game."
    )
    parser.add_argument("paths", nargs="*", help="files or folders (default: the project)")
    parser.add_argument("--root", help="the project folder (default: this repository)")
    parser.add_argument("--marks", action="store_true", help="list each slop-ok mark used")
    args = parser.parse_args(argv)
    try:
        if args.root is not None:
            root = Path(args.root)
            if not root.is_dir():
                raise ValueError(f"--root is not a folder: {root}")
        config = kit_config.load(root)
        result = run(config, args.paths)
    except (OSError, ValueError) as error:  # OSError: an allowlist that cannot be read
        print(error, file=sys.stderr)
        return 2
    if result is None:
        print("slop: no file to scan", file=sys.stderr)
        return 1
    return report(result, args.marks)


if __name__ == "__main__":
    sys.exit(main())
