"""tools/ci/slop_look.py: template colours."""

from __future__ import annotations

import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import slop_look as look  # noqa: E402

# CSS Color Module 4 named colours: name, then hex, in pairs.
CSS_TABLE = """
aliceblue f0f8ff antiquewhite faebd7 aqua 00ffff aquamarine 7fffd4 azure f0ffff beige f5f5dc
bisque ffe4c4 black 000000 blanchedalmond ffebcd blue 0000ff blueviolet 8a2be2 brown a52a2a
burlywood deb887 cadetblue 5f9ea0 chartreuse 7fff00 chocolate d2691e coral ff7f50
cornflowerblue 6495ed cornsilk fff8dc crimson dc143c cyan 00ffff darkblue 00008b
darkcyan 008b8b darkgoldenrod b8860b darkgray a9a9a9 darkgreen 006400 darkgrey a9a9a9
darkkhaki bdb76b darkmagenta 8b008b darkolivegreen 556b2f darkorange ff8c00
darkorchid 9932cc darkred 8b0000 darksalmon e9967a darkseagreen 8fbc8f darkslateblue 483d8b
darkslategray 2f4f4f darkslategrey 2f4f4f darkturquoise 00ced1 darkviolet 9400d3
deeppink ff1493 deepskyblue 00bfff dimgray 696969 dimgrey 696969 dodgerblue 1e90ff
firebrick b22222 floralwhite fffaf0 forestgreen 228b22 fuchsia ff00ff gainsboro dcdcdc
ghostwhite f8f8ff gold ffd700 goldenrod daa520 gray 808080 green 008000 greenyellow adff2f
grey 808080 honeydew f0fff0 hotpink ff69b4 indianred cd5c5c indigo 4b0082 ivory fffff0
khaki f0e68c lavender e6e6fa lavenderblush fff0f5 lawngreen 7cfc00 lemonchiffon fffacd
lightblue add8e6 lightcoral f08080 lightcyan e0ffff lightgoldenrodyellow fafad2
lightgray d3d3d3 lightgreen 90ee90 lightgrey d3d3d3 lightpink ffb6c1 lightsalmon ffa07a
lightseagreen 20b2aa lightskyblue 87cefa lightslategray 778899 lightslategrey 778899
lightsteelblue b0c4de lightyellow ffffe0 lime 00ff00 limegreen 32cd32 linen faf0e6
magenta ff00ff maroon 800000 mediumaquamarine 66cdaa mediumblue 0000cd mediumorchid ba55d3
mediumpurple 9370db mediumseagreen 3cb371 mediumslateblue 7b68ee mediumspringgreen 00fa9a
mediumturquoise 48d1cc mediumvioletred c71585 midnightblue 191970 mintcream f5fffa
mistyrose ffe4e1 moccasin ffe4b5 navajowhite ffdead navy 000080 oldlace fdf5e6 olive 808000
olivedrab 6b8e23 orange ffa500 orangered ff4500 orchid da70d6 palegoldenrod eee8aa
palegreen 98fb98 paleturquoise afeeee palevioletred db7093 papayawhip ffefd5
peachpuff ffdab9 peru cd853f pink ffc0cb plum dda0dd powderblue b0e0e6 purple 800080
rebeccapurple 663399 red ff0000 rosybrown bc8f8f royalblue 4169e1 saddlebrown 8b4513
salmon fa8072 sandybrown f4a460 seagreen 2e8b57 seashell fff5ee sienna a0522d silver c0c0c0
skyblue 87ceeb slateblue 6a5acd slategray 708090 slategrey 708090 snow fffafa
springgreen 00ff7f steelblue 4682b4 tan d2b48c teal 008080 thistle d8bfd8 tomato ff6347
turquoise 40e0d0 violet ee82ee wheat f5deb3 white ffffff whitesmoke f5f5f5 yellow ffff00
yellowgreen 9acd32
"""
CSS_NAMED_COLOURS: dict[str, str] = dict(
    zip(CSS_TABLE.split()[::2], CSS_TABLE.split()[1::2], strict=True)
)
GRID_CHANNELS = [round(k * 12.75) for k in range(21)]


def _near(a: tuple[int, int, int], b: tuple[int, int, int]) -> bool:
    return max(abs(x - y) for x, y in zip(a, b, strict=True)) <= 1


def _entries() -> list[tuple[str, tuple[int, int, int]]]:
    return [(entry, rgb) for _, entry, rgb in look.ENTRIES]


# -- palette -----------------------------------------------------------------------------


def _hits(text: str, suffix: str = ".gd") -> list[int]:
    return [line for line, _ in look.palette(text, suffix)]


def test_palette_hex_strings_match() -> None:
    text = "\n".join(
        [
            'const A: Color = Color("2f3542")',
            'const B: Color = Color("#2F3542FF")',
            'const C: Color = Color.html("#2f3643")',
            'const D: Color = Color.from_string("2f3542", Color.BLACK)',
            "const E: Color = Color('#2f3542')",
        ]
    )
    assert _hits(text) == [1, 2, 3, 4, 5]


def test_palette_message_names_family_and_entry() -> None:
    [(line, message)] = look.palette('var c: Color = Color("2f3643")\n', ".gd")
    assert line == 1
    assert message == (
        "#2f3643 is the flatuicolors template colour #2f3542. "
        "Pick this game's own colour and name it for its role"
    )


def test_palette_two_off_does_not_match() -> None:
    # 0x44 is two away from the entry's 0x42: past the tolerance of 1.
    assert _hits('var c: Color = Color("2f3644")\n') == []


def test_palette_three_digit_hex_is_expanded() -> None:
    # 0xff4 expands to ffff44; no entry is near it. 0x111 -> 111111 is not near 111827.
    assert _hits('var a: Color = Color("ff4")\nvar b: Color = Color("111")\n') == []


def test_palette_numeric_gd_colour() -> None:
    text = "var c: Color = Color(0.184314, 0.207843, 0.258824)\n"
    assert _hits(text) == [1]


def test_palette_resource_colour() -> None:
    text = (
        '[sub_resource type="StyleBoxFlat" id="1"]\n'
        "bg_color = Color(0.184314, 0.207843, 0.258824, 1)\n"
    )
    assert _hits(text, ".tscn") == [2]
    assert _hits(text, ".tres") == [2]


def test_palette_packed_color_array_groups() -> None:
    text = (
        "[resource]\n"
        "colors = PackedColorArray(0.5, 0.55, 0.55, 1, "
        "0.184314, 0.207843, 0.258824, 1, 0.1, 0.12, 0.9, 1)\n"
        "other = PackedColorArray(0.184314, 0.207843, 0.258824, 1)\n"
    )
    assert _hits(text, ".tres") == [2, 3]


def test_palette_grid_values_never_match() -> None:
    text = "var a: Color = Color(1.0, 0.6, 0.0)\nvar b: Color = Color(0.5, 0.55, 0.55, 1)\n"
    assert _hits(text) == []
    assert _hits("x = Color(1, 0.6, 0, 1)\n", ".tscn") == []


def test_palette_css_named_colour_does_not_match() -> None:
    assert _hits('var c: Color = Color("ff6347")\n') == []


def test_palette_ignores_comments_strings_and_other_files() -> None:
    text = "\n".join(
        [
            '# var c: Color = Color("2f3542")',
            'var c: Color = Color("ffffff")  # was Color("2f3542")',
            "var s: String = 'Color(0.184314, 0.207843, 0.258824)'",
            "var d: Color = Color8(47, 53, 66)",
            'var e: Color = Color("2f354")',
            "var help: String = 'Color(\"2f3542\")'",
            "var tip: String = \"use Color.html('#2f3542') here\"",
        ]
    )
    assert _hits(text) == []
    # A real call after a string on the same line is still read.
    assert _hits("var s := 'x'; var c := Color(\"2f3542\")\n") == [1]
    assert look.palette('Color("2f3542")', ".gdshader") == []
    assert look.palette("vec3(0.184314, 0.207843, 0.258824)", ".gdshader") == []


def test_palette_resource_text_and_comments_are_not_colours() -> None:
    scene = "\n".join(
        [
            "[gd_scene format=3]",
            "; Color(0.184314, 0.207843, 0.258824, 1)",
            '[node name="Help" type="Label"]',
            'text = "Color(0.184314, 0.207843, 0.258824, 1)',
            'and \\"PackedColorArray(0.184314, 0.207843, 0.258824, 1)\\""',
            "modulate = Color(0.184314, 0.207843, 0.258824, 1)",
        ]
    )
    assert _hits(scene, ".tscn") == [6]


def test_palette_is_off_the_round_grid() -> None:
    near_grid = [
        entry
        for entry, rgb in _entries()
        if all(min(abs(c - g) for g in GRID_CHANNELS) <= 1 for c in rgb)
    ]
    assert near_grid == []


def test_palette_has_no_css_named_colour() -> None:
    assert len(CSS_NAMED_COLOURS) == 148
    named = {name: look._rgb(value) for name, value in CSS_NAMED_COLOURS.items()}
    clashes = [
        (entry, name) for entry, rgb in _entries() for name, css in named.items() if _near(rgb, css)
    ]
    assert clashes == []


def test_palette_has_no_primary_or_extreme() -> None:
    extreme = [
        entry
        for entry, rgb in _entries()
        if sorted(rgb) == [0, 0, 255] or min(rgb) >= 0xE0 or max(rgb) <= 0x20
    ]
    assert extreme == []


def test_palette_lines_count_on_a_long_file() -> None:
    text = "".join(f"var a{i} := {i}\n" for i in range(3000)) + 'const C := Color("6366f1")\n'
    text += (
        "".join(f"var b{i} := {i}\n" for i in range(3000)) + "const D := Color(0.388, 0.4, 0.945)\n"
    )
    assert [line for line, _ in look.palette(text, ".gd")] == [3001, 6002]
    scene = "".join(f'[node name="N{i}" type="Node"]\n' for i in range(5000))
    scene += "modulate = Color(0.388, 0.4, 0.945, 1)\n"
    assert [line for line, _ in look.palette(scene, ".tscn")] == [5001]
