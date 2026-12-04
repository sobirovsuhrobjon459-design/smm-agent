import numpy as np
import pytest

from agent import images

PNG = b"\x89PNG\r\n\x1a\n"


def test_quiz_card_renders_png_even_with_bad_latex():
    png = images.quiz_card(r"Hisoblang: $\dfrac{1}{2} + \badcommand{x}$ va $\sqrt{16}$",
                           ["$1$", "$2$", r"$\frac{3}{4}$", "Javob yo'q"], "Kasrlar", "Brend", "@kanal")
    assert png.startswith(PNG) and len(png) > 10_000


def test_quiz_card_needs_four_options():
    with pytest.raises(images.RenderError):
        images.quiz_card("savol", ["1", "2"])


def test_formula_and_graph_cards_render():
    assert images.formula_card("Formulalar", [r"$a^{2}-b^{2}=(a-b)(a+b)$"]).startswith(PNG)
    png = images.graph_card("Grafik", [{"expr": "x^2 - 4x + 3", "label": "$y=x^{2}-4x+3$"},
                                       {"expr": "1/x", "label": "giperbola"}], -4, 4)
    assert png.startswith(PNG)


def test_safe_text_converts_unparseable_math_to_plain():
    out = images.safe_text(r"Hisoblang \frac{1}{2} va $\badcmd{x}+\pi$, narxi 5$")
    assert "badcmd" not in out and "\\frac" not in out and "(1)/(2)" in out and out.endswith(r"5\$")


@pytest.mark.parametrize("expr", ["__import__('os')", "open('x')", "x.__class__", "exec(1)", "lambda: 1", "a" * 200])
def test_compile_expr_rejects_unsafe(expr):
    with pytest.raises(images.RenderError):
        images.compile_expr(expr)


def test_compile_expr_handles_implicit_multiplication_and_powers():
    f = images.compile_expr("y = 2x^2 - 3(x+1)")
    assert np.allclose(f(np.array([0.0, 1.0, 2.0])), [-3, -4, -1])
    assert np.allclose(images.compile_expr("5")(np.zeros(3)), [5, 5, 5])


def test_graph_without_valid_functions_raises():
    with pytest.raises(images.RenderError):
        images.graph_card("x", [{"expr": "foo(x)", "label": ""}])


@pytest.mark.parametrize("name", list(images.THEMES))
def test_every_theme_renders_all_cards(name):
    assert images.quiz_card("$x^{2}=4$ bo'lsa, x?", ["$2$", "$-2$", r"$\pm 2$", "0"], "Tenglama",
                            theme_name=name).startswith(PNG)
    assert images.formula_card("F", ["$a+b$"], theme_name=name).startswith(PNG)
    assert images.graph_card("G", [{"expr": "x", "label": "y=x"}], theme_name=name).startswith(PNG)


def test_unknown_theme_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("CARD_THEME", "yoq-bunday")
    assert images.theme() is images.THEMES[images.DEFAULT_THEME]


def test_cards_are_vertical_9x16():
    import struct
    for png in (images.quiz_card("savol", ["1", "2", "3", "4"]),
                images.formula_card("F", ["$a+b$"]),
                images.graph_card("G", [{"expr": "x", "label": "y=x"}])):
        assert struct.unpack(">II", png[16:24]) == (1080, 1920)
