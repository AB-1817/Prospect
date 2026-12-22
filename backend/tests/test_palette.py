"""The interface has to be readable, and readable is a measurement.

A reviewer reads run ids, timestamps, page citations and captions off these
screens all day, and those are exactly the things a designer sets in the
quietest colour available. When that colour is chosen by eye on one monitor
it can land far below the threshold at which text is legible at all: the
token this file exists to guard was once #D1CDC7 on a #F3F0EE canvas, a
contrast ratio of 1.40 against the 4.5 that normal text requires, used in
58 places.

WCAG 2.1 puts normal text at 4.5:1 and large or bold text at 3:1. These
tests read the real stylesheet rather than a copy of its values, so a token
edited in the CSS is checked as edited, and a palette change that quietly
makes something unreadable fails here instead of in front of a reader.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).resolve().parents[2]
       / "frontend" / "src" / "index.css")

#: WCAG 2.1 AA, normal text.
AA_NORMAL = 4.5

#: WCAG 2.1 AA, user interface components and graphical objects.
AA_UI = 3.0

#: Tokens the app sets text in, as `text-<name>` utility classes.
TEXT_TOKENS = ("ink", "charcoal", "granite", "slate", "taupe")

#: The surfaces that text is set on.
SURFACES = ("canvas", "paper", "raised")


def _channel(value: int) -> float:
    """One sRGB channel, linearised. WCAG 2.1 relative luminance, step 1."""
    c = value / 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_colour: str) -> float:
    """Relative luminance of an #rrggbb colour."""
    text = hex_colour.lstrip("#")
    r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    return (0.2126 * _channel(r)
            + 0.7152 * _channel(g)
            + 0.0722 * _channel(b))


def contrast(one: str, other: str) -> float:
    """The WCAG contrast ratio between two colours, from 1 to 21."""
    first, second = luminance(one), luminance(other)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def _palette(block: str) -> dict[str, str]:
    """Every `--color-<name>: #rrggbb` declaration in one block of CSS."""
    return {name: value for name, value in
            re.findall(r"--color-([a-z0-9-]+):\s*(#[0-9A-Fa-f]{6})", block)}


def _themes() -> dict[str, dict[str, str]]:
    """The light and dark palettes, read from the stylesheet as it ships."""
    css = CSS.read_text(encoding="utf-8")
    dark_at = css.index('[data-theme="dark"]')
    return {"light": _palette(css[:dark_at]),
            "dark": _palette(css[dark_at:])}


THEMES = _themes()

CASES = [(theme, token, surface)
         for theme in THEMES
         for token in TEXT_TOKENS
         for surface in SURFACES]


class TestEveryTextColourIsReadable:
    """Each text token, on each surface, in each theme."""

    def test_the_stylesheet_is_where_this_says_it_is(self):
        assert CSS.exists(), f"no stylesheet at {CSS}"

    @pytest.mark.parametrize("theme", sorted(THEMES))
    def test_the_theme_defines_every_token_this_checks(self, theme):
        missing = [name for name in TEXT_TOKENS + SURFACES
                   if name not in THEMES[theme]]
        assert not missing, (
            f"the {theme} palette no longer defines {missing}. Either the "
            f"token was renamed, in which case update TEXT_TOKENS here, or "
            f"it was dropped and something still refers to it.")

    @pytest.mark.parametrize("theme,token,surface", CASES)
    def test_normal_text_meets_AA(self, theme, token, surface):
        palette = THEMES[theme]
        ratio = contrast(palette[token], palette[surface])
        assert ratio >= AA_NORMAL, (
            f"{theme}: text-{token} ({palette[token]}) on {surface} "
            f"({palette[surface]}) is {ratio:.2f}:1, under the {AA_NORMAL}:1 "
            f"that normal text needs. Darken it in light mode or lighten it "
            f"in dark mode; do not lower this threshold.")


class TestTheQuietStepStaysQuiet:
    """Readable is the floor. The hierarchy still has to read as one."""

    @pytest.mark.parametrize("theme", sorted(THEMES))
    def test_taupe_is_dimmer_than_granite(self, theme):
        palette = THEMES[theme]
        on = palette["canvas"]
        quiet, loud = (contrast(palette["taupe"], on),
                       contrast(palette["granite"], on))
        assert quiet < loud, (
            f"{theme}: taupe now reads at {quiet:.2f}:1 and granite at "
            f"{loud:.2f}:1. Taupe is the quietest step in the ramp; if it "
            f"outranks granite the two are doing the same job.")

    @pytest.mark.parametrize("theme", sorted(THEMES))
    def test_ink_is_the_loudest(self, theme):
        palette = THEMES[theme]
        on = palette["canvas"]
        others = {name: contrast(palette[name], on)
                  for name in TEXT_TOKENS if name != "ink"}
        ink = contrast(palette["ink"], on)
        louder = {n: f"{r:.2f}" for n, r in others.items() if r > ink}
        assert not louder, (
            f"{theme}: ink reads at {ink:.2f}:1 and these read louder: "
            f"{louder}. Ink is the primary text colour.")


class TestBordersAndFills:
    """Not text, so a lower bar, but still a bar."""

    @pytest.mark.parametrize("theme", sorted(THEMES))
    def test_the_dark_outline_button_border_is_visible(self, theme):
        """LandingPage's "darkOutline": an outline button on an inverted band.

        It carries no fill of its own and sets its label in `canvas`, so the
        surface behind it is the inverted one, which is `ink` in both themes.
        The border is `canvas` for the same reason the label is: both have to
        stand off that surface. It was `taupe`, which is a text colour on a
        normal surface and had no business describing a boundary on an
        inverted one.
        """
        palette = THEMES[theme]
        ratio = contrast(palette["canvas"], palette["ink"])
        assert ratio >= AA_UI, (
            f"{theme}: the darkOutline button's border ({palette['canvas']}) "
            f"on the inverted band behind it ({palette['ink']}) is "
            f"{ratio:.2f}:1, under the {AA_UI}:1 a boundary needs.")
