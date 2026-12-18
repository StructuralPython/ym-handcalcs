"""
Tests for ym_handcalcs.ReportLabRenderer, run through the full HandCalcs
pipeline (source -> parser -> HcSequence -> ReportLabRenderer -> complete()).

- Contract: ``complete()`` returns ``{"stylesheet": StyleSheet1, "story": [...]}``
  and every style the story uses is in the stylesheet.
- Golden files (regenerate with ``HANDCALCS_UPDATE_GOLDEN=1 uv run pytest
  tests/test_reportlab_renderer.py`` and review the diff):
  ``reportlab_demo.txt`` is a text dump of the demo story (flowable kind,
  style, depth, markup); ``reportlab_layouts.txt`` is the layout every demo calc
  line chooses at 252 pt and 504 pt (see ``CalcLine``).
- Build tests: the demo builds to a PDF at several frame widths, which catches
  paragraph markup that ReportLab cannot parse.
- Focused tests: escaping, break ranking, collection elision and the overflow
  ladder.

The DejaVu fonts are ymprint's bundled faces, registered in ``conftest.py``.
"""
import io
import os
import pathlib
import re

import pytest

pytest.importorskip("reportlab")

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import StyleSheet1
from reportlab.platypus import (
    Flowable, HRFlowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
)

from handcalcs import HandCalcs
from ym_handcalcs import (
    DEFAULT_THEME, Fonts, FontFamily, Palette, ReportLabRenderer, build_pdf,
)
from ym_handcalcs.breaking import NBSP, elide_collections, ranked_breaks, with_breaks
from ym_handcalcs.flowables import BreakingParagraph, CalcBlock, CalcLine, Chip, DepthGuides, ParamGrid
from ym_handcalcs.flowables import inline_matrices
from ym_handcalcs.markers import MATRIX_CLOSE, MATRIX_OPEN, Fraction

GOLDEN_DIR = pathlib.Path(__file__).parent / "golden"
UPDATE_GOLDEN = os.environ.get("HANDCALCS_UPDATE_GOLDEN") == "1"
WIDTHS = (252, 504)



def render(source: str, **kwargs) -> dict:
    return HandCalcs(renderer=ReportLabRenderer(**kwargs))(source)


def demo(**kwargs) -> dict:
    return HandCalcs(renderer=ReportLabRenderer(**kwargs)).demo()


def build(story: list, width: float = 252) -> None:
    """Lay ``story`` out in a ``width``-point frame (fills in every CalcLine.layout)."""
    margin = (letter[0] - width) / 2
    doc = SimpleDocTemplate(io.BytesIO(), pagesize=letter, leftMargin=margin, rightMargin=margin)
    doc.build(list(story))


def leaves(story: list, depth: int = 0):
    """``(depth, flowable)`` for every leaf flowable, through groups and depth wrappers."""
    for flowable in story:
        if isinstance(flowable, KeepTogether):
            yield from leaves(flowable._content, depth)
        elif isinstance(flowable, DepthGuides):
            yield from leaves([flowable.content], flowable.depth)
        elif isinstance(flowable, CalcBlock):
            yield from leaves(flowable.lines, depth)
        else:
            yield depth, flowable


def spell(markup: str, matrices: dict | None) -> str:
    """
    ``markup`` with its tokens spelled out: a fraction as ``frac(num, den)`` (or
    ``floor(...)``), a matrix inline. Token ids depend on test order, so goldens
    never show them.
    """
    def token(match: re.Match) -> str:
        value = (matrices or {})[match.group(1)]
        if isinstance(value, Fraction):
            name = "floor" if value.floor else "frac"
            return f"{name}({spell(value.numerator, matrices)}, {spell(value.denominator, matrices)})"
        return inline_matrices(match.group(0), matrices)

    return re.sub(rf"{MATRIX_OPEN}(\d+){MATRIX_CLOSE}", token, markup)


def describe(depth: int, flowable: Flowable) -> str:
    pad = "  " * depth
    clean = lambda text: str(text).replace(NBSP, "~")
    if isinstance(flowable, CalcLine):
        comment = f" | {clean(flowable.comment)}" if flowable.comment else ""
        grid = " [-m]" if flowable.forced_grid else ""
        columns = (clean(spell(col, flowable.matrices)) for col in flowable.columns)
        return f"{pad}CalcLine{grid}: {' = '.join(columns)}{comment}"
    if isinstance(flowable, ParamGrid):
        cells = "; ".join(" ".join(clean(part) for part in cell if part) for cell in flowable.cells)
        return f"{pad}ParamGrid(cols={flowable.cols}): {cells}"
    if isinstance(flowable, BreakingParagraph):
        return f"{pad}Header: {clean(flowable.markup)}"
    if isinstance(flowable, Chip):
        return f"{pad}Chip: {clean(flowable.paragraph.text)}"
    if isinstance(flowable, Paragraph):
        return f"{pad}Paragraph[{flowable.style.name}]: {clean(flowable.text)}"
    if isinstance(flowable, HRFlowable):
        return f"{pad}Rule"
    if isinstance(flowable, Spacer):
        return f"{pad}Spacer"
    return f"{pad}{type(flowable).__name__}"


def dump(story: list) -> str:
    return "\n".join(describe(depth, flowable) for depth, flowable in leaves(story)) + "\n"


def layouts(width: float) -> str:
    story = demo()["story"]
    build(story, width)
    lines = [
        f"{flowable.layout:<24} {flowable.columns[0]}"
        for _, flowable in leaves(story) if isinstance(flowable, CalcLine)
    ]
    return f"# frame width {width} pt\n" + "\n".join(lines) + "\n"


def check_golden(name: str, actual: str) -> None:
    path = GOLDEN_DIR / name
    if UPDATE_GOLDEN:
        path.write_text(actual)
    assert path.exists(), f"missing golden file {path}; run with HANDCALCS_UPDATE_GOLDEN=1"
    assert actual == path.read_text()


# -- contract ---------------------------------------------------------------

def test_complete_returns_stylesheet_and_flat_story():
    result = demo()
    assert set(result) == {"stylesheet", "story"}
    assert isinstance(result["stylesheet"], StyleSheet1)
    assert isinstance(result["story"], list)
    assert all(isinstance(flowable, Flowable) for flowable in result["story"])


def test_every_paragraph_style_is_in_the_stylesheet():
    result = demo()
    sheet = result["stylesheet"]
    names = set()
    for _, flowable in leaves(result["story"]):
        if isinstance(flowable, (Paragraph, BreakingParagraph)):
            names.add(flowable.style.name)
        elif isinstance(flowable, CalcLine):
            names.update(style.name for style in flowable.styles.values())
    assert names
    for name in names:
        assert name in sheet, name


def test_stylesheet_has_aliases_and_table_styles():
    sheet = demo()["stylesheet"]
    assert sheet["hc-calc"] is sheet["hcCalc"]
    assert sheet["hcParams"].getCommands()
    assert sheet["hcCalcGrid"].getCommands()


def test_renderer_is_registered_by_name():
    from handcalcs.renderers import get_renderer

    assert get_renderer("reportlab") is ReportLabRenderer


def test_renderer_builds_on_base_renderer_only():
    # The ReportLab renderer must not inherit from another output renderer:
    # changes to their markup would otherwise leak into the PDF.
    from handcalcs.renderers import BaseRenderer

    assert ReportLabRenderer.__bases__ == (BaseRenderer,)


SHARED_RENDERER_MODULES = {"handcalcs.renderers.base", "handcalcs.renderers.identifiers"}


def test_no_module_imports_another_handcalcs_renderer():
    # Only the BaseRenderer API (handcalcs.renderers.base), the shared identifier
    # parser (handcalcs.renderers.identifiers) and the parser nodes may be
    # imported, so the HTML, LaTeX, Markdown and plain-text renderers can change
    # freely.
    import ast
    import ym_handcalcs

    package = pathlib.Path(ym_handcalcs.__file__).parent
    for path in package.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            for module in modules:
                if module.startswith("handcalcs.renderers"):
                    assert module in SHARED_RENDERER_MODULES, f"{path.name} imports {module}"


def test_missing_fonts_raise_a_helpful_error():
    fonts = Fonts(sans=FontFamily("NoSuchFont", "NoSuchFont-B", "NoSuchFont-I", "NoSuchFont-BI"))
    with pytest.raises(ValueError, match="ensure_dejavu_registered"):
        ReportLabRenderer(fonts=fonts)


# -- theme colour ---------------------------------------------------------------

def test_default_palette_is_derived_from_the_default_theme():
    assert Palette() == Palette.from_theme(DEFAULT_THEME)


@pytest.mark.parametrize("theme", ["#A2461C", "1d4e89", colors.HexColor("#3A2A5C")])
def test_theme_palette_tints_the_theme(theme):
    palette = Palette.from_theme(theme)
    accent = colors.HexColor(palette.accent)

    def lightness(hex_color):
        c = colors.HexColor(hex_color)
        return (max(c.red, c.green, c.blue) + min(c.red, c.green, c.blue)) / 2

    assert palette.accent.startswith("#") and len(palette.accent) == 7
    # Text is darker than the backgrounds, and backgrounds are near-white tints.
    assert lightness(palette.ink) < lightness(palette.muted) < lightness(palette.rule)
    for token in ("accent_soft", "highlight", "code_bg", "zebra"):
        assert lightness(getattr(palette, token)) > 0.9
    assert lightness(palette.rule) > lightness(palette.accent)
    assert len(set(palette.guides)) == 3
    assert accent.hexval() == colors.HexColor(Palette.from_theme(palette.accent).accent).hexval()


def test_grey_theme_gives_grey_palette():
    palette = Palette.from_theme("#333333")
    for value in (palette.ink, palette.muted, palette.code_bg, *palette.guides):
        r, g, b = value[1:3], value[3:5], value[5:7]
        assert r == g == b, value


@pytest.mark.parametrize("bad", ["#12345", "#GG0000", "teal"])
def test_bad_theme_colour_is_rejected(bad):
    with pytest.raises(ValueError, match="RRGGBB"):
        Palette.from_theme(bad)


def test_renderer_theme_color_sets_the_palette():
    renderer = ReportLabRenderer(theme_color="#A2461C")
    assert renderer.palette == Palette.from_theme("#A2461C")
    result = render("x = 1\n# Heading\n", theme_color="#A2461C")
    assert result["stylesheet"]["hcH1"].textColor.hexval() == colors.HexColor("#A2461C").hexval()


def test_renderer_rejects_palette_and_theme_color_together():
    with pytest.raises(ValueError, match="not both"):
        ReportLabRenderer(palette=Palette(), theme_color="#A2461C")


def test_build_pdf_accepts_theme_color(tmp_path):
    result = demo(theme_color="#A2461C")
    assert build_pdf(result, tmp_path / "copper.pdf", theme_color="#A2461C").exists()


# -- golden -------------------------------------------------------------------

def test_demo_story_matches_golden():
    check_golden("reportlab_demo.txt", dump(demo()["story"]))


def test_demo_layouts_match_golden():
    check_golden("reportlab_layouts.txt", "".join(layouts(width) for width in WIDTHS))


@pytest.mark.parametrize("width", [
    pytest.param(
        252,
        marks=pytest.mark.xfail(
            strict=True,
            reason="the long M_u line shrinks in a half-width column: its value column is "
            "narrowed by the run's shared target column, and stack keeps that column",
        ),
    ),
    504,
])
def test_no_demo_line_shrinks_or_overflows(width):
    story = demo()["story"]
    build(story, width)
    bad = [
        (flowable.layout, flowable.columns[0])
        for _, flowable in leaves(story)
        if isinstance(flowable, CalcLine) and flowable.layout.startswith(("shrink", "overflow"))
    ]
    assert bad == []


# -- building -------------------------------------------------------------------

@pytest.mark.parametrize("width", [160, 252, 504])
def test_demo_builds(width):
    build(demo()["story"], width)


def test_build_pdf_writes_bookmarks(tmp_path):
    pdf = build_pdf(demo(), tmp_path / "demo.pdf", title="Demo", frame_width=252)
    data = pdf.read_bytes()
    assert data.startswith(b"%PDF")
    assert b"/Outlines" in data


def test_heading_outline_keys_are_unique_across_renders():
    keys = []
    for _ in range(2):
        for _, flowable in leaves(render("## A\n## B\nx = 1")["story"]):
            if hasattr(flowable, "hc_outline"):
                keys.append(flowable.hc_outline[0])
    assert len(keys) == 4 and len(set(keys)) == 4


def test_nested_blocks_carry_their_depth():
    source = "a = 1\nif a > 0:\n    if a < 2:\n        b = a + 1\n"
    found = [(depth, type(flowable).__name__) for depth, flowable in leaves(render(source)["story"])]
    assert found == [(0, "CalcLine"), (0, "BreakingParagraph"), (1, "BreakingParagraph"), (2, "CalcLine")]


# -- escaping -------------------------------------------------------------------

def test_user_text_is_escaped():
    source = (
        "## R&D <notes>\n"
        "# Prose with <angle> & ampersand and `code`\n"
        'label = "a<b & c" # note: x<y & z\n'
    )
    story = render(source)["story"]
    text = dump(story)
    assert "R&amp;D &lt;notes&gt;" in text
    assert "Prose with &lt;angle&gt; &amp; ampersand" in text
    assert "a&lt;b &amp; c" in text
    assert "x&lt;y &amp; z" in text
    build(story)


def test_object_values_are_escaped():
    # A value's str() can contain markup characters; unescaped, ReportLab's
    # paragraph parser rejects it (or treats it as a tag).
    source = (
        "class Thing:\n"
        "    def __str__(self):\n"
        "        return '<Thing & co>'\n"
        "t = Thing()\n"
    )
    story = render(source)["story"]
    assert "t = Thing() = &lt;Thing &amp; co&gt;" in dump(story)
    build(story)


def test_backticks_in_prose_become_code():
    text = dump(render("# use `math.pi` here\nx = 1")["story"])
    assert '<font name="DejaVuSansMono">math.pi</font>' in text


def test_families_map_their_bold_and_italic_faces():
    # Registering a TTF maps every style to that one face, which used to read as
    # "already mapped", so <b> and <i> never changed the font outside ymprint.
    from reportlab.lib.fonts import tt2ps
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    from ym_handcalcs.fonts import FontFamily, Fonts, register_families

    known = Fonts().sans
    names = FontFamily("HcTestSans", "HcTestSans-B", "HcTestSans-I", "HcTestSans-BI")
    for name, face in zip(names.faces, known.faces):
        pdfmetrics.registerFont(TTFont(name, pdfmetrics.getFont(face).face.filename))
    assert tt2ps(names.regular, 1, 0) == names.regular  # The self-mapping.
    register_families(Fonts(sans=names))
    assert tt2ps(names.regular, 1, 0) == names.bold
    assert tt2ps(names.regular, 0, 1) == names.italic
    assert tt2ps(names.regular, 1, 1) == names.bold_italic


def test_markdown_in_comment_lines():
    # A run of comment lines is read as one: emphasis may span the line break.
    source = "# Use **strong** and *emphasis*, *over\n# two* lines\nx = 1\n"
    story = render(source)["story"]
    text = dump(story)
    assert "Use <b>strong</b> and <i>emphasis</i>, <i>over two</i> lines" in text
    build(story)


def test_markdown_links_in_prose():
    text = dump(render("# See [the code](https://example.com/a?b=1&c=2)\nx = 1\n")["story"])
    assert '<link href="https://example.com/a?b=1&amp;c=2"><u>the code</u></link>' in text


def test_comment_text_that_looks_like_blocks_stays_as_written():
    # Only inline Markdown: no lists, headings, quotes or raw HTML.
    story = render("# 1. Loads - dead\nx = 1\n# > a <b>quote</b>\ny = 2\n")["story"]
    text = dump(story)
    assert "1. Loads - dead" in text
    assert "&gt; a &lt;b&gt;quote&lt;/b&gt;" in text
    build(story)


def test_arithmetic_in_comments_is_not_emphasis():
    text = dump(render("# M = w*L**2/8 for a_b_c\nx = 1\n")["story"])
    assert "M = w*L**2/8 for a_b_c" in text


def test_markdown_in_inline_comments_and_headings():
    story = render("## The `M_f` **check**\nx = 1  # see *Table 2* and **Cl. 9**\n")["story"]
    text = dump(story)
    # Headings set code in the bold monospaced face.
    assert '<font name="DejaVuSansMono-Bold">M_f</font> <b>check</b>' in text
    # Inline comments are italic: their emphasis is upright.
    assert "see </i>Table 2<i> and <b>Cl. 9</b>" in text
    build(story)


# -- powers ----------------------------------------------------------------------

def test_every_exponent_is_a_superscript():
    source = "a = 2\nb = 3\nc = -1.5\nd = a**b + a**(b + 1) + (a**b)**2 + a**b**2 + c**2\n"
    story = render(source)["story"]
    text = dump(story)
    assert (
        "d = a<sup>b</sup> + a<sup>b~+~1</sup> + (a<sup>b</sup>)<sup>2</sup>"
        " + a<sup>b<sup>2</sup></sup> + c<sup>2</sup>"
    ) in text
    # A negative value substituted into the base is bracketed.
    assert "(-1.5)<sup>2</sup>" in text
    build(story)


def test_a_substituted_sum_is_bracketed():
    # A complex value with both parts is a sum (handcalcs#224): bracketed as a
    # power's base, a factor and a negated operand.
    text = dump(render("z = 3+4j\na = z**2\nb = 2 * z\nc = -z\n")["story"])
    assert "(3+4j)<sup>2</sup>" in text
    assert "2 · (3+4j)" in text
    assert "-(3+4j)" in text


# -- boxed results ----------------------------------------------------------------

def test_boxed_result_is_drawn_in_a_box(monkeypatch):
    from ym_handcalcs import flowables

    story = render("a = 2\nb = 3 * a  # hc: --boxed\n")["story"]
    marks = f'<onDraw name="{flowables.BOX_CALLBACK}" label='
    assert f'{marks}"open"/>6{marks}"close #' in dump(story)
    # Drawing calls the callback at both marks; the closing one draws the box.
    labels = []
    draw_box = flowables.draw_box
    monkeypatch.setattr(flowables, "draw_box", lambda c, k, label: (labels.append(label), draw_box(c, k, label)))
    build(story)
    assert [label.split()[0] for label in labels] == ["open", "close"]


def test_boxed_cells_split_across_pages():
    # A table split over a page break keeps drawing boxes: its parts are BoxTables.
    from ym_handcalcs.flowables import BoxTable

    rows = "".join(f"p_{i} = {i}\n" for i in range(40))
    story = render(f"# hc: -g -c 1 --boxed\n{rows}")["story"]
    grid = next(f for _, f in leaves(story) if isinstance(f, ParamGrid))
    grid.wrap(300, 1000)
    parts = grid.split(300, 120)
    assert len(parts) == 2 and all(isinstance(part, BoxTable) for part in parts)
    build(story)


# -- maths modules ---------------------------------------------------------------

def test_math_prefix_is_dropped_from_function_calls():
    text = dump(render("import math\nx = 4\ny = math.sqrt(x) + math.sin(x)\n")["story"])
    assert "y = √(x) + sin(x) = √(4) + sin(4)" in text
    assert "math." not in text.split("Chip: import math", 1)[1]


def test_aliased_math_module_is_recognised():
    text = dump(render("import math as m\nx = 4\ny = m.sqrt(x)\n")["story"])
    assert "y = √(x) = √(4) = 2" in text


def test_math_constants_show_as_symbols_in_the_symbolic_column():
    text = dump(render("import math\ny = math.pi * math.e\nz = math.inf\n")["story"])
    assert "y = π · e = 3.1416 · 2.7183" in text
    # The value of math.inf is formatted as ∞ too, so there is no separate numeric column.
    assert "z = ∞\n" in text


def test_numpy_prefix_is_dropped_only_for_maths_functions():
    import math, types
    np = types.ModuleType("numpy")
    np.sqrt, np.hypot, np.pi = math.sqrt, math.hypot, math.pi
    np.linspace = lambda *args: [0]
    renderer = ReportLabRenderer()
    source = "y = np.sqrt(x) + np.hypot(x, x)\nz = np.pi * 2\nw = np.linspace(0, 1)\n"
    names = {"np": np, "x": 4, "y": 4 + math.hypot(4, 4), "z": 2 * math.pi, "w": [0]}
    text = dump(HandCalcs(renderer)(source, names)["story"])
    assert "y = √(x) + hypot(x, x)" in text
    assert "z = π · 2" in text
    assert "w = np.linspace(0, 1)" in text


def test_other_namespaces_keep_their_prefix():
    text = dump(render("class Beam:\n    e = 3\nbeam = Beam()\nw = beam.e * 2\n")["story"])
    assert "w = beam.e · 2" in text


# -- breaking --------------------------------------------------------------------

def test_breaks_rank_top_level_operators_first():
    markup = "(a + b · c) / (2 · d)"
    assert with_breaks(markup, 0).replace(NBSP, "~") == "(a~+~b~·~c)~/~(2~·~d)"
    assert with_breaks(markup, 2).replace(NBSP, "~") == "(a~+~b~·~c) /~(2~·~d)"
    assert with_breaks(markup, 4).replace(NBSP, "~") == "(a +~b~·~c) /~(2~·~d)"
    assert with_breaks(markup, 5).replace(NBSP, "~") == "(a +~b ·~c) /~(2 ·~d)"


def test_breaks_never_split_tags_or_follow_an_operator():
    markup = '<font color="#123456">x</font> + y'
    ranks = ranked_breaks(markup)
    assert all(markup[idx] == " " for idx in ranks)
    assert list(ranks.values()) == [1, None]


def test_collection_commas_break_after_the_comma():
    assert with_breaks("[1, 2, 3]", 4).replace(NBSP, "~") == "[1, 2, 3]"
    assert with_breaks("[1, 2, 3]", 3).replace(NBSP, "~") == "[1,~2,~3]"


def test_elide_collections():
    long = "[" + ", ".join(str(n) for n in range(20)) + "]"
    assert elide_collections(long) == "[0, 1, 2, …, 17, 18, 19]"
    assert elide_collections("[1, 2, 3]") == "[1, 2, 3]"


# -- the layout ladder -------------------------------------------------------------

def calc_line(columns, comment=None, forced_grid=False, **kwargs):
    return ReportLabRenderer(**kwargs).calc_line(columns, comment, forced_grid)


def test_short_line_stays_on_one_line():
    line = calc_line(["x", "a + b", "1 + 2", "3"])
    line.wrap(400, 1000)
    assert line.layout == "line"


def test_comment_stays_on_the_last_row_of_a_line_too_long_for_it():
    comment = '<font color="#6B7785"><i>(a fairly long explanatory comment)</i></font>'
    line = calc_line(["x", "a + b", "1 + 2", "3"], comment)
    line.wrap(130, 1000)
    assert line.layout == "grid"
    last_value = line._table._cellvalues[-1][2]
    assert last_value[0].text.endswith(comment)


def test_forced_grid_skips_the_one_line_layouts():
    line = calc_line(["x", "a + b", "1 + 2", "3"], forced_grid=True)
    line.wrap(400, 1000)
    assert line.layout == "grid"


def test_hc_m_command_forces_a_grid():
    story = render("a = 1\n# hc: -m\nb = a + 1\n")["story"]
    build(story, 504)
    forced = [f for _, f in leaves(story) if isinstance(f, CalcLine) and f.forced_grid]
    assert len(forced) == 1 and forced[0].layout == "grid"


def test_long_line_wraps_at_top_level_operators():
    sym = " + ".join(f"term{n} · factor{n}" for n in range(8))
    line = calc_line(["x", sym, "1", "2"])
    line.wrap(220, 1000)
    assert line.layout == "grid:break1"


def test_layout_never_drops_the_numeric_row():
    # The numeric column is one unbreakable token wider than the value column;
    # the line shrinks or overflows rather than losing it. Dropping it is a
    # per-line author choice (`# hc: mode="no_num"`), not a renderer setting.
    columns = ["x", "a · b", "123456789012345678901234", "1.2e+35"]
    line = calc_line(columns)
    line.wrap(130, 1000)
    assert "no-num" not in line.layout
    assert len(line.columns) == 4
    with pytest.raises(TypeError):
        ReportLabRenderer(drop_numeric_when_narrow=True)


def test_mode_no_num_drops_the_numeric_row():
    story = render("a = 2\nb = 3\nc = a + b  # hc: mode='no_num'\n")["story"]
    calc_lines = [f for _, f in leaves(story) if isinstance(f, CalcLine)]
    assert len(calc_lines[-1].columns) == 3


def test_unfittable_line_shrinks_then_overflows():
    line = calc_line(["x", "a", "123456789012", "123456789012"])
    line.wrap(105, 1000)
    assert line.layout.startswith("shrink:")
    line.wrap(60, 1000)
    assert line.layout.startswith("overflow:")


def test_short_grid_is_not_split_across_pages():
    line = calc_line(["x", "a + b", "1 + 2", "3"], forced_grid=True)
    line.wrap(400, 1000)
    assert line.split(400, 10) == []


def test_params_grid_steps_down_columns_to_fit():
    story = render("# hc: -h\nalpha_1 = 1 # first\nbeta_2 = 2 # second\ngamma_3 = 3 # third\n")["story"]
    grid = next(f for _, f in leaves(story) if isinstance(f, ParamGrid))
    grid.wrap(500, 1000)
    wide = grid.cols_used
    grid.wrap(150, 1000)
    assert wide == 3 and grid.cols_used == 1


def grid_rows(grid, width):
    """The identifiers in each row of ``grid`` laid out at ``width``."""
    grid.wrap(width, 1000)
    return [[cell[0] for cell in row] for row in grid.groups(grid.cols_used)]


def test_params_grid_keeps_the_source_rows():
    story = render("a = 1; b = 2; c = 3; d = 4\ne = 5;\nf = 6; g = 7\n")["story"]
    grid = next(f for _, f in leaves(story) if isinstance(f, ParamGrid))
    assert grid_rows(grid, 500) == [["a", "b", "c", "d"], ["e"], ["f", "g"]]
    # Too narrow: each long row splits in place; the rows stay apart.
    assert grid_rows(grid, 120) == [["a", "b"], ["c", "d"], ["e"], ["f", "g"]]


def test_uniform_params_grid_reflows_as_a_whole():
    story = render("# hc: -g\na = 1\nb = 2\nc = 3\nd = 4\n")["story"]
    grid = next(f for _, f in leaves(story) if isinstance(f, ParamGrid))
    assert grid_rows(grid, 500) == [["a", "b", "c"], ["d"]]
    assert grid_rows(grid, 120) == [["a", "b"], ["c", "d"]]


# --- CalcBlock: runs of calc lines aligned on "=" ----------------------------

def blocks(story: list) -> list[CalcBlock]:
    found = []
    for flowable in story:
        while isinstance(flowable, DepthGuides):
            flowable = flowable.content
        if isinstance(flowable, KeepTogether):
            found.extend(blocks(flowable._content))
        elif isinstance(flowable, CalcBlock):
            found.append(flowable)
    return found


def test_consecutive_calc_lines_form_one_block():
    story = render("a = 1\nlong_name = 2\nc = a + long_name\n")["story"]
    (block,) = blocks(story)
    assert len(block.lines) == 3


def test_block_lines_share_the_target_column():
    story = render("a = 1\nlong_name = 2\nc = a + long_name\n")["story"]
    (block,) = blocks(story)
    table = block.build_table(300)
    widest = max(line.target_width() for line in block.lines)
    assert table._argW[0] == widest
    assert all(line.layout == "line" for line in block.lines)


def test_a_very_wide_target_stacks_instead_of_widening_the_column():
    source = "a = 1\n" + "b" * 30 + " = a + 1\nc = a + 2\n"
    (block,) = blocks(render(source)["story"])
    table = block.build_table(252)
    assert table._argW[0] < 252 * CalcBlock.max_target
    assert block.lines[1].layout == "stack"


def test_nested_calc_lines_form_their_own_block():
    source = "x = 1\nif x > 0:\n    y = x + 1\n    z = y + 1\nw = 2\n"
    story = render(source)["story"]
    depths = [(depth, len(f.lines)) for depth, f in block_leaves(story)]
    assert (1, 2) in depths


def block_leaves(story: list, depth: int = 0):
    for flowable in story:
        if isinstance(flowable, KeepTogether):
            yield from block_leaves(flowable._content, depth)
        elif isinstance(flowable, DepthGuides):
            yield from block_leaves([flowable.content], flowable.depth)
        elif isinstance(flowable, CalcBlock):
            yield depth, flowable


def test_long_block_splits_between_lines():
    source = "".join(f"v{n} = {n}\n" for n in range(12))
    (block,) = blocks(render(source)["story"])
    _, height = block.wrap(252, 1000)
    parts = block.split(252, height / 3)
    assert len(parts) == 2 and all(isinstance(p, CalcBlock) for p in parts)
    assert sum(len(p.lines) for p in parts) == 12
    assert 1 <= len(parts[0].lines) < 12


def test_split_never_returns_the_whole_block():
    source = "".join(f"v{n} = {n}\n" for n in range(12))
    (block,) = blocks(render(source)["story"])
    _, height = block.wrap(252, 1000)
    parts = block.split(252, height + 5)
    assert parts and len(parts[0].lines) < 12


def rule_rows(table) -> list[tuple[int, int]]:
    return [(r0, r1) for cmd, (_, r0), (_, r1), *_ in table._linecmds if cmd == "LINEBEFORE"]


def test_rule_marks_only_multirow_lines():
    source = "a = 1\nb = 2\nc = a + b  # hc: -m\nd = a * b\n"
    (block,) = blocks(render(source)["story"])
    table = block.build_table(400)
    first, end = block.spans[2]
    assert rule_rows(table) == [(first, end - 1)]


def test_rules_never_cover_gap_rows():
    source = "x1 = 1 + 2  # hc: -m\nx2 = 3 + 4  # hc: -m\ny = 5\n"
    (block,) = blocks(render(source)["story"])
    table = block.build_table(400)
    line_rows = {row for first, end in block.spans for row in range(first, end)}
    gap_rows = set(range(len(table._cellvalues))) - line_rows
    assert gap_rows, "lines are separated by spacer rows"
    ruled = rule_rows(table)
    assert len(ruled) == 2
    assert all(row not in gap_rows for r0, r1 in ruled for row in range(r0, r1 + 1))


def test_stacked_target_span_follows_the_gap_row():
    source = "a = 1\n" + "b" * 30 + " = a + 1\n"
    (block,) = blocks(render(source)["story"])
    table = block.build_table(252)
    first, _ = block.spans[1]
    spans = [(r0, r1) for cmd, (_, r0), (_, r1), *_ in table._spanCmds if cmd == "SPAN"]
    assert spans == [(first, first)] and first > block.spans[0][1]


def twelve_lines() -> CalcBlock:
    (block,) = blocks(render("".join(f"v{n} = {n}\n" for n in range(12)))["story"])
    return block


def test_split_breaks_before_a_gap_when_the_next_line_does_not_fit():
    block = twelve_lines()
    block.wrap(252, 1000)
    heights = block._table._rowHeights
    _, end3 = block.spans[2]
    first4, end4 = block.spans[3]
    # Room for three lines plus the gap above the fourth, but not the fourth.
    avail = sum(heights[:end3]) + sum(heights[end3:first4]) + 1
    head, tail = block.split(252, avail)
    assert len(head.lines) == 3 and len(tail.lines) == 9


def test_split_parts_start_without_a_gap_and_keep_the_target_column():
    source = "a = 1\n" + "".join(f"v{n} = {n}\n" for n in range(10)) + "long_target_name = 2\n"
    (block,) = blocks(render(source)["story"])
    _, height = block.wrap(252, 1000)
    head, tail = block.split(252, height / 2)
    for part in (head, tail):
        table = part.build_table(252)
        assert part.spans[0][0] == 0
        assert table._argW[0] == block.id_width(252)
    assert head.id_width(252) > max(line.target_width() for line in head.lines)


def test_tall_first_line_splits_off_instead_of_raising():
    # A forced grid with one row per value, first in a multi-line run. With
    # nothing fitting, the old split returned [] forever (a LayoutError).
    tall = " + ".join(f"term{n}" for n in range(6))
    tall_line = calc_line(["x"] + [tall] * 8, forced_grid=True)
    block = CalcBlock([tall_line, calc_line(["y", "1"])])
    parts = block.split(252, 30)
    assert len(parts) == 2 and parts[0].lines == [tall_line]
    _, tall_height = parts[0].wrap(252, 1000)
    rows = parts[0].split(252, tall_height / 2)
    assert len(rows) == 2 and all(isinstance(r, Table) for r in rows)


def test_row_split_keeps_the_rule_on_both_halves():
    tall = " + ".join(f"term{n}" for n in range(6))
    line = calc_line(["x"] + [tall] * 8, forced_grid=True)
    block = CalcBlock([line])
    _, height = block.wrap(252, 1000)
    halves = block.split(252, height / 2)
    assert len(halves) == 2
    for half in halves:
        half.wrap(252, 1000)
        assert any(cmd == "LINEBEFORE" for cmd, *_ in half._linecmds)


# -- identifiers and lookups (handcalcs' shared identifier rules) ----------------

def test_identifier_accents_primes_and_star():
    text = dump(render("x_hat = 1\ny_dot = 2\nz_ddot = 3\nM_star = 4\nf_prime = 5\nq_bar = 6\n")["story"])
    for symbol in ("x̂ = 1", "ẏ = 2", "z̈ = 3", "M<sup>*</sup> = 4", "f′ = 5", "q̅ = 6"):
        assert f"CalcLine: {symbol}\n" in text


def test_identifier_subscripts_are_siblings_and_greek_prefixes_are_letters():
    text = dump(render("N_pl_Rd = 1\nDeltaH = 2\na__b = 3\nc___d = 4\n")["story"])
    assert "CalcLine: N<sub>pl,Rd</sub> = 1\n" in text
    assert "CalcLine: ΔH = 2\n" in text
    assert "CalcLine: a b = 3\n" in text
    assert "CalcLine: c_d = 4\n" in text


def test_index_and_key_lookups_are_subscripts():
    source = "xs = [10, 20]\nloads = {'dead': 5}\nc = xs[0] + loads['dead']\n"
    text = dump(render(source)["story"])
    assert "CalcLine: c = xs<sub>0</sub> + loads<sub>dead</sub> = 10 + 5 = " in text


def test_a_computed_index_is_shown_in_brackets():
    text = dump(render("xs = [10, 20]\ni = 0\nc = xs[i + 1]\n")["story"])
    assert "xs[i + 1]" in text


def test_cube_roots_and_factorials():
    text = dump(render("import math\na = 27\nb = math.cbrt(a)\nc = math.factorial(4)\nn = 3\nd = math.factorial(n + 1)\n")["story"])
    assert "CalcLine: b = ∛(a) = ∛(27) = " in text
    assert "CalcLine: c = 4! = " in text
    assert "CalcLine: d = (n + 1)! = (3 + 1)! = " in text


def test_strings_are_shown_in_curly_quotes_and_escaped():
    text = dump(render("s = 'a<b'\nt = s\n")["story"])
    assert "CalcLine: s = “a&lt;b”\n" in text
    assert "CalcLine: t = s = " in text and "“a&lt;b”" in text.split("CalcLine: t = s = ")[1]


# -- comment commands and files ------------------------------------------------

def pdf_pages(path) -> list[str]:
    from pypdf import PdfReader

    return [page.extract_text() for page in PdfReader(path).pages]


@pytest.mark.parametrize("source", [
    "a = 1\n# hc: --pagebreak\nb = 2\n",
    "a = 1\nb = 2\n# hc: --pagebreak\nc = 3\nd = 4\n",
    "a = 1\nif a > 0:\n    b = 2\n    # hc: --pagebreak\n    c = 3\n",
])
def test_pagebreak_starts_a_new_page(source, tmp_path):
    result = render(source)
    assert any(isinstance(f, PageBreak) for _, f in leaves(result["story"]))
    pages = pdf_pages(build_pdf(result, tmp_path / "out.pdf"))
    assert len(pages) == 2


def test_check_marks_pass_and_fail():
    text = dump(render("a = 2\nb = 3\nok = a < b  # hc: --check\nbad = a > b  # hc: --check\n")["story"])
    assert '<font color="#1A7F37"><b>✓</b></font>' in text.split("ok = ")[1].split("\n")[0]
    assert '<font color="#CF222E"><b>✗</b></font>' in text.split("bad = ")[1].split("\n")[0]


def test_destination_writes_a_pdf(tmp_path):
    path = HandCalcs(renderer=ReportLabRenderer())("a = 2\nb = a * 3\n", destination=tmp_path / "calcs.pdf")
    assert path == tmp_path / "calcs.pdf"
    assert "b = a · 3 = 2 · 3 = 6" in " ".join(pdf_pages(path)[0].split())


def test_decorator_destination_writes_a_pdf(tmp_path):
    from handcalcs import handcalc

    @handcalc(renderer=ReportLabRenderer(), destination=tmp_path / "beam.pdf")
    def beam(w, L):
        M = w * L**2 / 8
        return M

    assert beam(5, 6) == (22.5, tmp_path / "beam.pdf")
    # The stacked fraction reads numerator, then denominator.
    assert "M = w · L2 8 = 5 · 62 8 = 22.5" in " ".join(pdf_pages(tmp_path / "beam.pdf")[0].split())


# -- showing and hiding (handcalcs' render_node gate) ------------------------------

def shown(source: str) -> list[str]:
    """The target, heading or header of every leaf the source shows."""
    texts = []
    for _, flowable in leaves(render(source)["story"]):
        if isinstance(flowable, CalcLine):
            texts.append(flowable.columns[0])
        elif isinstance(flowable, ParamGrid):
            texts.extend(cell[0] for cell in flowable.cells)
        elif isinstance(flowable, (Paragraph, BreakingParagraph)):
            texts.append(describe(0, flowable))
    return texts


CONDITIONAL = (
    "w = {w}\nM_f = w * 6**2 / 8\n# hc: -s M_f > 0\n## Flexure\nZ_req = M_f / 350\n"
    "# hc: -s\nR = w * 3\n"
)


def test_a_false_show_condition_hides_the_section():
    assert shown(CONDITIONAL.format(w=0)) == ["w", "M<sub>f</sub>", "R"]


def test_a_true_show_condition_shows_the_section():
    texts = shown(CONDITIONAL.format(w=2))
    assert texts[:2] == ["w", "M<sub>f</sub>"]
    assert any("Flexure" in text for text in texts)
    assert texts[-2:] == ["Z<sub>req</sub>", "R"]


def test_an_inline_ignore_condition_uses_the_line_value():
    assert shown("a = 2\nb = a - 2  # hc: -i b == 0\nc = a + 1  # hc: -i c == 0\n") == ["a", "c"]


def test_a_hidden_section_hides_headings_comments_and_block_headers():
    source = (
        "# hc: -i\n## Setup\n# A comment\nx = 1\nif x > 0:\n    y = 2\n"
        "z = 3  # hc: -s\n# hc: -s\nq = 4\n"
    )
    assert shown(source) == ["z", "q"]


def test_hidden_by_default_shows_only_marked_lines():
    from handcalcs import get_option, set_option

    before = get_option("hidden_by_default")
    set_option("hidden_by_default", True)
    try:
        assert shown("b = 3\nh = 6\nA = b * h  # hc: -s\n") == ["A"]
    finally:
        set_option("hidden_by_default", before)


@pytest.mark.parametrize("source, values", [
    ("a = 2\nb = 3\nc = a * b + \\\n    b\n", ["a · b +<br/>  b", "2 · 3 +<br/>  3", "9"]),
    ("a = 2\nb = 3\nc = a * b \\\n    - b  # net\n", ["a · b<br/>  - b", "2 · 3<br/>  - 3", "3"]),
])
def test_line_continuations_continue_the_value_on_an_indented_line(source, values):
    lines = [f for _, f in leaves(render(source)["story"]) if isinstance(f, CalcLine)]
    assert lines[-1].columns == ["c", *values]
    assert lines[-1].forced_grid


def test_a_continued_calc_keeps_its_comment():
    lines = [f for _, f in leaves(render("a = 2\nb = 3\nc = a * b \\\n    - b  # net\n")["story"]) if isinstance(f, CalcLine)]
    assert "(net)" in lines[-1].comment


# -- matrices --------------------------------------------------------------------

from ym_handcalcs.flowables import MathRow, Matrix, inline_matrices, matrix_segments
from ym_handcalcs.markers import MATRIX_CLOSE, MATRIX_OPEN


def matrix_cells(story):
    """The value cells (built at 504 pt) of every calc line in ``story``."""
    build(story, 504)
    for _, line in leaves(story):
        if isinstance(line, CalcLine):
            _, cells, _ = line.choose(504, line.target_width())
            yield from (row[2] for row in cells)


def test_a_2d_array_is_drawn_as_a_matrix():
    pytest.importorskip("numpy")
    renderer = ReportLabRenderer()
    story = HandCalcs(renderer=renderer)("import numpy as np\nA = np.array([[1, 2], [3, 4]])\n")["story"]
    assert list(renderer.matrices.values()) == [[["1", "2"], ["3", "4"]]]
    rows = [cell for cell in matrix_cells(story) if isinstance(cell, MathRow)]
    assert len(rows) == 1
    assert [type(part) for part in rows[0].parts] == [Paragraph, Matrix]


def test_a_large_matrix_is_elided():
    pytest.importorskip("numpy")
    renderer = ReportLabRenderer()
    HandCalcs(renderer=renderer)("import numpy as np\nD = np.arange(144).reshape(12, 12)\n")
    (rows,) = renderer.matrices.values()
    assert len(rows) == 7 and rows[3][0] == "⋮" and rows[0][3] == "⋯"


@pytest.mark.parametrize("width", [504, 252])
def test_matrices_build_into_a_pdf(width, tmp_path):
    pytest.importorskip("numpy")
    source = (
        "import numpy as np\nA = np.array([[1, 2], [3, 4]])\nB = np.array([[5, 6], [7, 8]])\n"
        "C = A @ B  # product\nD = np.arange(144).reshape(12, 12)\n"
    )
    result = render(source)
    text = " ".join(" ".join(pdf_pages(build_pdf(result, tmp_path / "m.pdf", frame_width=width))).split())
    assert "19 22" in text and "43 50" in text and "143" in text


def test_matrix_segments_rebalance_the_tags_around_a_matrix():
    token = f"{MATRIX_OPEN}7{MATRIX_CLOSE}"
    pieces = matrix_segments(f'x = <font color="#000000"><b>{token}</b></font> (note)')
    assert pieces == [
        ("text", 'x = <font color="#000000"><b></b></font>'),
        ("matrix", "7", '<font color="#000000"><b>', "</b></font>"),
        ("text", '<font color="#000000"><b></b></font> (note)'),
    ]


def test_matrices_are_written_inline_where_they_cannot_be_drawn():
    token = f"{MATRIX_OPEN}1{MATRIX_CLOSE}"
    assert inline_matrices(f"A = {token}", {"1": [["1", "2"], ["3", "4"]]}) == "A = [[1, 2], [3, 4]]"


# -- fractions --------------------------------------------------------------------

from ym_handcalcs.flowables import Bracket, FractionFlowable, Raised, inline_fractions, leading_superscript, text_axis


def calc_lines(story: list) -> list[CalcLine]:
    return [flowable for _, flowable in leaves(story) if isinstance(flowable, CalcLine)]


def last_line(source: str, **kwargs) -> CalcLine:
    return calc_lines(render(source, **kwargs)["story"])[-1]


def spelled(line: CalcLine) -> list[str]:
    return [spell(col, line.matrices) for col in line.columns]


def value_row(line: CalcLine, width: float = 504) -> MathRow:
    _, cells, _ = line.choose(width, 40)
    return next(row[2] for row in cells if isinstance(row[2], MathRow))


def test_a_division_is_a_stacked_fraction():
    line = last_line("a = 3\nb = 4\nx = (a + b) / 2\n")
    # The bar groups the numerator: no brackets around the sum.
    assert spelled(line) == ["x", "frac(a + b, 2)", "frac(3 + 4, 2)", "3.5"]


def test_a_fraction_repeated_in_the_next_column_is_dropped():
    # A literal division reads the same symbolically and with its numbers in:
    # the stacked fraction is shown once (each fraction is its own token, so the
    # columns are compared with the tokens written out).
    assert spelled(last_line("x = 3 / 4\n")) == ["x", "frac(3, 4)", "0.75"]
    assert spelled(last_line("y = (1 / 2) / 4\n")) == ["y", "frac(frac(1, 2), 4)", "0.125"]


@pytest.mark.parametrize("source, target", [
    ("a = 3\nb = 4\na / b\n", "a / b"),
    ("a = 3\nb = 4\na / b > 0.5\n", "a / b &gt; 0.5"),
    ("a = 3\nb = 4\n(a + b) / b <= 2 # hc: --check\n", "(a + b) / b &le; 2"),
])
def test_a_fraction_in_the_target_is_written_inline(source, target):
    # The target cell is a plain paragraph: a fraction token there would be drawn
    # as its raw characters (tofu), so it is written inline.
    line = last_line(source)
    for width in WIDTHS:
        _, cells, _ = line.choose(width, 120)
        first = cells[0][0]
        assert MATRIX_OPEN not in first.text and MATRIX_CLOSE not in first.text
        assert first.text.replace(NBSP, " ") == target


def test_different_fractions_are_both_kept():
    assert spelled(last_line("a = 3\nb = 4\nx = a / b\n")) == ["x", "frac(a, b)", "frac(3, 4)", "0.75"]


def test_fractions_inline_writes_a_slash():
    line = last_line("a = 3\nb = 4\nx = (a + b) / 2\n", fractions="inline")
    assert line.columns[:2] == ["x", "(a + b) / 2"]


def test_fractions_must_be_stacked_or_inline():
    with pytest.raises(ValueError, match="fractions must be one of stacked, inline"):
        ReportLabRenderer(fractions="tall")


def test_a_division_in_an_exponent_stays_inline():
    line = last_line("a = 3\nb = 4\nw = 2 ** (a / b)\n")
    assert spelled(line)[1] == "2<sup>a~/~b</sup>".replace("~", NBSP)


def test_nested_fractions():
    line = last_line("a = 3\nb = 4\nc = 2\ny = a / (b / c + 1)\n")
    assert spelled(line)[1] == "frac(a, frac(b, c) + 1)"


def test_floor_division_is_a_fraction_between_floor_brackets():
    line = last_line("a = 7\nb = 2\nn = a // b\n")
    assert spelled(line)[1] == "floor(a, b)"
    row = value_row(line)
    texts = [part.text if isinstance(part, Paragraph) else type(part).__name__ for part in row.parts]
    assert texts[:3] == ["⌊", "FractionFlowable", "⌋"]
    assert inline_fractions(line.columns[1], line.matrices) == "a // b"


def test_fractions_are_written_inline_with_the_brackets_they_need():
    fraction = Fraction("a + b", "c · d", numerator_brackets=True, denominator_brackets=True)
    token = f"{MATRIX_OPEN}1{MATRIX_CLOSE}"
    assert inline_matrices(f"x = {token}", {"1": fraction}) == "x = (a + b) / (c · d)"


def test_brackets_around_a_fraction_are_stretched():
    line = last_line("a = 3\nb = 5\nc = 2\nz = (a / b) ** 2 + c * (1 + a / c)\n")
    row = value_row(line)
    brackets = [part for part in row.parts if isinstance(part, Bracket)]
    # Two pairs per expression (the line layout holds both the symbolic and numeric one).
    assert [b.char for b in brackets] == ["(", ")"] * (len(brackets) // 2) and len(brackets) in (4, 8)
    row.wrap(1e6, 1e6)
    fraction = next(part for part in row.parts if isinstance(part, FractionFlowable))
    assert all(b.height > fraction.height for b in brackets)


def test_an_exponent_after_a_tall_bracket_is_lifted_to_its_top():
    # (d / 2)**2: the 2 belongs to the stretched bracket, so it sits on the
    # bracket's top, not at plain-text superscript height beside the fraction.
    line = last_line("d = 600\nA = (d / 2)**2 + 1\n")
    row = value_row(line)
    row.wrap(1e6, 1e6)
    exponent = next(part for part in row.parts if isinstance(part, Raised))
    bracket = row.parts[row.raised[row.parts.index(exponent)]]
    assert exponent.paragraph.text == "<sup>2</sup>" and bracket.char == ")"
    assert exponent.lift > 0
    # The exponent's top-of-text line meets the bracket's top.
    text_top = exponent.paragraph.height - text_axis(exponent.paragraph)
    assert exponent.lift + text_top == pytest.approx(bracket.above)
    # The text after the exponent keeps its spaces (`` + 1``).
    after = row.parts[row.parts.index(exponent) + 1]
    assert isinstance(after, Paragraph) and after.text.startswith(NBSP + "+")


def test_an_exponent_without_a_tall_bracket_stays_in_the_text():
    line = last_line("a = 3\nb = 4\nc = (a + b)**2 / 2\n")
    row = value_row(line)
    assert not [part for part in row.parts if isinstance(part, Raised)]


def test_leading_superscript_splits_off_a_balanced_exponent():
    assert leading_superscript("<sup>2</sup> + 1") == ("<sup>2</sup>", " + 1")
    assert leading_superscript("<sup>2<sup>1</sup></sup> = x") == ("<sup>2<sup>1</sup></sup>", " = x")
    # Tags open before the exponent are closed after it and reopened for the rest.
    tags = '<font color="#0b5f66"><b>'
    assert leading_superscript(f"{tags}<sup>2</sup> m</b></font>") == (
        f"{tags}<sup>2</sup></b></font>", f"{tags} m</b></font>"
    )
    assert leading_superscript(" + <sup>2</sup>") is None
    assert leading_superscript("<b>x</b>") is None


def test_brackets_without_a_fraction_inside_stay_text():
    line = last_line("from math import sqrt\nf_c = 35\nv = sqrt(f_c) / 6\n")
    row = value_row(line)
    assert not [part for part in row.parts if isinstance(part, Bracket)]


def test_parts_of_a_row_share_the_maths_axis():
    line = last_line("P = 12.5\nA = 4\nsigma = P / A\n")
    row = value_row(line)
    row.wrap(1e6, 1e6)
    fraction = next(part for part in row.parts if isinstance(part, FractionFlowable))
    text = next(part for part in row.parts if isinstance(part, Paragraph))
    # The bar sits on the axis of the text beside it ...
    y = lambda part: row.axis - (part.axis if part is fraction else text_axis(part))
    assert y(fraction) + fraction.axis == pytest.approx(y(text) + text_axis(text))
    # ... and the row is centred so a table cell centred on it (the target) is too.
    reference = Paragraph("x", text.style)
    reference.wrap(1e6, 1e6)
    assert row.height / 2 - row.axis == pytest.approx(reference.height / 2 - text_axis(reference))


def test_a_line_too_wide_for_stacked_fractions_writes_them_inline():
    terms = " + ".join(["(a + b) / (c + 1)"] * 16)
    line = last_line(f"a = 3\nb = 5\nc = 2\nL = {terms}\n")
    build([line], 252)
    assert ":inline" in line.layout


def test_headers_write_fractions_inline():
    story = render("a = 3\nb = 4\nif a / b < 1:\n    c = 1\n")["story"]
    header = next(f for _, f in leaves(story) if isinstance(f, BreakingParagraph))
    assert "a / b" in header.markup and MATRIX_OPEN not in header.markup


def test_a_boxed_result_beside_fractions_is_boxed(monkeypatch):
    from ym_handcalcs import flowables

    story = render("a = 3\nb = 4\nx = a / b  # hc: --boxed\n")["story"]
    labels = []
    draw_box = flowables.draw_box
    monkeypatch.setattr(flowables, "draw_box", lambda c, k, label: (labels.append(label), draw_box(c, k, label)))
    build(story)
    assert [label.split()[0] for label in labels] == ["open", "close"]


@pytest.mark.parametrize("width", [504, 252])
def test_fractions_build_into_a_pdf(width, tmp_path):
    source = "a = 3\nb = 5\nc = 2\ny = a / (b / c + 1)\nz = (a / b) ** 2\nn = a // c\n"
    result = render(source)
    text = " ".join(" ".join(pdf_pages(build_pdf(result, tmp_path / "f.pdf", frame_width=width))).split())
    assert "0.85714" in text and "0.36" in text


def test_only_the_values_too_wide_for_stacked_fractions_write_them_inline():
    source = (
        "from math import sqrt\na = 5.25\nb = -10.4231\nc = 2\n"
        "x = (-b + sqrt(b**2 - 4 * a * c)) / (2 * a)\n"
    )
    line = last_line(source)
    build([line], 200)
    assert ":mixed" in line.layout
    _, cells, _ = line.choose(200, line.target_width())
    symbolic, numeric = cells[0][2], cells[1][2]
    assert isinstance(symbolic, MathRow) and isinstance(numeric, Paragraph)


@pytest.mark.skipif(
    not hasattr(__import__("handcalcs.renderers.base").renderers.base, "dive_call"),
    reason="handcalcs has no '# hc: --dive' yet",
)
def test_dive_header():
    source = (
        "def grape(kiwi, lemon=2):\n"
        "    melon = kiwi * lemon\n"
        "    return melon\n"
        "apple = 3\n"
        "berry = grape(apple)  # hc: --dive\n"
    )
    story = render(source)["story"]
    header = next(f for _, f in leaves(story) if isinstance(f, BreakingParagraph))
    assert "Calculating" in header.markup
    assert "→" in header.markup and "=2" in header.markup


@pytest.mark.skipif(
    "function" not in __import__("handcalcs.parsing.nodes").parsing.nodes.Name.__dataclass_fields__,
    reason="handcalcs does not mark function names yet",
)
def test_function_names_are_whole():
    story = render("def glulam_mr(b):\n    return b\nM_r = glulam_mr(2)\n")["story"]
    text = " ".join(str(getattr(f, "columns", "")) for _, f in leaves(story))
    assert "glulam_mr(" in text
    assert "glulam<sub>" not in text


DIVE = (
    "def grape(kiwi, lemon=2):\n"
    "    melon = kiwi * lemon\n"
    "    return melon\n"
    "apple = 3\n"
    "berry = grape(apple)  # hc: --dive\n"
)


def _melon_depth(story) -> int:
    return next(
        d for d, f in leaves(story) if "melon" in str(getattr(f, "columns", "")).split("=")[0]
    )


def test_dive_without_its_header_stays_indented():
    story = render("# hc: dive_header = False\n" + DIVE)["story"]
    assert not any(isinstance(f, BreakingParagraph) for _, f in leaves(story))
    assert _melon_depth(story) == 1


def test_dive_dedent_sets_the_body_flush():
    story = render("# hc: dive_header = False; dive_dedent = True\n" + DIVE)["story"]
    assert not any(isinstance(f, BreakingParagraph) for _, f in leaves(story))
    assert _melon_depth(story) == 0


def test_dive_fold():
    source = DIVE.replace("apple = 3\nberry = grape(apple)", "kiwi = 3\nberry = grape(kiwi)")
    story = render("# hc: dive_fold = True\n" + source)["story"]
    header = next(f for _, f in leaves(story) if isinstance(f, BreakingParagraph))
    assert "→" not in header.markup and "=2" in header.markup
