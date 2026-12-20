"""What a reader is shown when a table's heading is set over several lines.

A column heading in a prospectus is routinely printed over two or three lines.
Read one printed line at a time, the fragments fall into the wrong columns:
the stub period's year is orphaned while the full year's "2026" sits directly
above the stub's figures. Every period mismatch measured on the Tonbo
prospectus had that shape, so these tests pin the stitching that fixes it.

The gate is unaffected either way -- it works from the coordinates, not from
this text -- so what is tested here is what the model is shown, nothing more.
"""

from __future__ import annotations

import pytest

from backend.services.parser.layout import as_rows
from backend.services.parser.pdf_parser import Page, Word


def word(text: str, x0: float, y: float, width: float = 8.0) -> Word:
    return Word(text=text, x0=x0, y0=y, x1=x0 + width * len(text),
                y1=y + 9.0, block=0, line=0, idx=0)


def box(text: str, x0: float, x1: float, y: float) -> Word:
    """A word at the exact box it occupies, as the prospectus prints it."""
    return Word(text=text, x0=x0, y0=y, x1=x1, y1=y + 9.0,
                block=0, line=0, idx=0)


def page(words: list[Word]) -> Page:
    return Page(number=1, width=600, height=800,
                text="\n".join(w.text for w in words), words=words)


class TestAHeadingSetOverTwoLines:
    """The shape that produced every period mismatch we measured."""

    @staticmethod
    def build() -> Page:
        """The heading of the restated results table, at its printed boxes.

        Particulars   For the period        For the year ended March 31,
                      ended June 30,        2026      2025
                      2026
        Revenue               360.08    3,626.48  4,690.80
        """
        return page([
            box("Particulars", 77.4, 120.5, 100),
            box("For the period", 313.9, 369.2, 100),
            box("For the year ended March 31,", 394.1, 508.2, 100),
            box("ended June 30,", 312.9, 370.2, 112),
            box("2026", 394.0, 412.1, 112),
            box("2025", 442.3, 460.3, 112),
            box("2026", 332.6, 350.6, 124),
            box("Revenue", 77.4, 128.8, 140),
            box("360.08", 348.8, 373.5, 140),
            box("3,626.48", 390.2, 421.8, 140),
            box("4,690.80", 438.5, 470.0, 140),
        ])

    def test_the_heading_becomes_one_row(self):
        lines = as_rows(self.build()).splitlines()
        # Three printed heading lines collapse into one.
        assert len(lines) == 2, lines

    def test_each_period_sits_over_its_own_figures(self):
        head, data = as_rows(self.build()).splitlines()
        headings = [h.strip() for h in head.split("|")]
        figures = [f.strip() for f in data.split("|")]
        assert len(headings) == len(figures), (headings, figures)
        paired = dict(zip(figures, headings))
        # The stub column: its year was orphaned on a line of its own.
        assert "June 30" in paired["360.08"]
        # The full years. Before stitching, 3,626.48 was read against the
        # bare "2026" that belongs to the stub's heading line.
        assert "March 31" in paired["3,626.48"] and "2026" in paired["3,626.48"]
        assert "2025" in paired["4,690.80"]

    def test_the_stub_year_is_not_offered_as_the_full_year(self):
        head = as_rows(self.build()).splitlines()[0]
        cells = [c.strip() for c in head.split("|")]
        # The cell above 3,626.48 must not be the bare year that sat there
        # before, which is what made the reader take the stub figure.
        assert cells[2] != "2026"


class TestWhatIsLeftAlone:
    """Stitching must not reach into prose, or into a page with no table."""

    def test_prose_above_a_table_stays_on_its_own_line(self):
        sentence = page([
            box("Our", 77.4, 94.0, 60), box("revenue", 96.2, 139.9, 60),
            box("grew", 142.2, 167.0, 60), box("sharply.", 169.3, 212.0, 60),
            box("Particulars", 77.4, 120.5, 100),
            box("2026", 394.0, 412.1, 100), box("2025", 442.3, 460.3, 100),
            box("Revenue", 77.4, 128.8, 120),
            box("3,626.48", 390.2, 421.8, 120),
            box("4,690.80", 438.5, 470.0, 120),
        ])
        lines = as_rows(sentence).splitlines()
        assert lines[0].startswith("Our revenue grew sharply.")
        assert "Revenue" not in lines[0]

    def test_a_page_with_no_figures_is_unchanged(self):
        prose = page([word("The", 70, 60), word("offer", 100, 60),
                      word("opens", 150, 60)])
        assert as_rows(prose).splitlines() == ["The offer opens"]

    def test_a_wide_page_falls_back_to_the_stored_text(self):
        wide = page([word("left", 10, 60), word("right", 1200, 60)])
        assert as_rows(wide) == wide.text

    def test_a_single_stray_figure_does_not_make_a_table(self):
        one = page([word("Note", 70, 60), word("1.23", 400, 60)])
        assert as_rows(one).splitlines() == ["Note | 1.23"]


class TestTheRealProspectus:
    """The two tables whose misread columns we measured, read for real."""

    @staticmethod
    def rows(printed: int) -> list[str]:
        from backend.services.parser.pdf_parser import (
            build_page_labels, invert_labels, load)
        rhp = ("data/sources/02_Public_Input_Data/"
               "Tonbo imaging India limited RHP.pdf")
        import pathlib
        if not pathlib.Path(rhp).exists():
            pytest.skip("the prospectus is not in this checkout")
        doc = load(rhp)
        pdf = invert_labels(build_page_labels(doc)).get(printed, printed)
        return as_rows(doc.page(pdf)).splitlines()

    def test_the_restated_results_name_all_four_periods(self):
        head = next(r for r in self.rows(89) if r.startswith("Particulars"))
        for year in ("2026", "2025", "2024"):
            assert f"March 31, {year}" in head, head
        assert "June 30, 2026" in head

    def test_profit_after_tax_lines_up_with_the_full_year(self):
        rows = self.rows(89)
        head = next(r for r in rows if r.startswith("Particulars"))
        row = next(r for r in rows if "Restated Profit for the year" in r)
        headings = [h.strip() for h in head.split("|")]
        figures = [f.strip() for f in row.split("|")]
        assert len(headings) == len(figures)
        # 508.80 is FY2026; (177.37) is the three-month stub. The reader took
        # the stub for FY2026 until the heading was stitched.
        assert "March 31, 2026" in headings[figures.index("508.80")]
        assert "June 30, 2026" in headings[figures.index("(177.37)")]

    def test_customer_concentration_keeps_its_two_level_heading(self):
        rows = self.rows(24)
        head = next(r for r in rows if r.startswith("Particulars"))
        row = next(r for r in rows if r.startswith("Largest"))
        headings = [h.strip() for h in head.split("|")]
        figures = [f.strip() for f in row.split("|")]
        assert len(headings) == len(figures), (len(headings), len(figures))
        # 13.78 is the FY2026 percentage; 54.74 is the stub's percentage.
        fy26 = headings[figures.index("13.78")]
        assert "Fiscal 2026" in fy26 and "percentage" in fy26
        assert "June 30, 2026" in headings[figures.index("54.74")]
