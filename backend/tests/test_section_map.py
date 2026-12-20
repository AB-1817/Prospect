"""The contents page is read before anything else can be routed.

A section missing from the map takes its whole page range out of reach: no
field can be routed into pages the map does not know exist. These tests work
on contents-page text directly, so they need no prospectus on disk and run on
a clone of this repository with no documents in it -- which is the point, as
they guard the cheapest and most easily broken step in the pipeline.
"""

from backend.services.parser.section_map import _collect


class TestAWrappedContentsEntry:
    """A long title wraps, and which way it wraps is a typesetting accident.

    Both ways appear in real offer documents, and an entry read by only one
    of the two rules goes missing entirely -- taking its whole section out of
    the map, so no field can be routed into it. These need no prospectus on
    disk, which is the point: they are the cheapest guard there is.
    """

    def test_the_page_number_may_sit_under_the_title(self):
        """Atomberg: the title fills its line, the dots follow on the next."""
        toc = ("FINANCIAL INDEBTEDNESS ................... 439\n"
               "MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION\n"
               " ................................................ 441\n"
               "SECTION VI: LEGAL AND OTHER INFORMATION ......... 483\n")
        found = dict(_collect(toc))
        assert found["MANAGEMENT'S DISCUSSION AND ANALYSIS OF "
                     "FINANCIAL CONDITION"] == 441
        assert found["SECTION VI: LEGAL AND OTHER INFORMATION"] == 483

    def test_the_title_may_be_split_across_two_lines(self):
        """Tonbo: the head sits alone, the tail carries the page number."""
        toc = ("MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION\n"
               "AND RESULTS OF OPERATIONS ....................... 405\n")
        found = dict(_collect(toc))
        assert found["MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL "
                     "CONDITION AND RESULTS OF OPERATIONS"] == 405

    def test_a_stray_line_of_dots_invents_no_section(self):
        """With nothing above it to finish, a tail line is not an entry."""
        assert _collect(" ........................... 441\n") == []

    def test_the_contents_heading_is_never_glued_to_a_tail(self):
        toc = "TABLE OF CONTENTS\n ........................... 441\n"
        assert _collect(toc) == []


