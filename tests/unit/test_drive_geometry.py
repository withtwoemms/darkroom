"""Geometric expectations (drive-scripts 1.9, 1.10): where things are, not
what a page says.

The defect these exist for is a page that passes every content check and
is visibly broken — a button rendered on top of a heading, a date cut off
by its column. Overlap and clipping are facts, so they are computed here
rather than bought from a judge; the point of these tests is that the
facts are *pinned*, because a geometric check whose semantics drift is
worse than none.

1.10's additions exist because measurement showed the first four caught
neither crowding defect that prompted them: the heading's box ended where
the button's began, so nothing intersected. ``min_gap`` is "these must not
touch" rather than "these must not intersect", and its pair rule — the
separation of a pair is the *larger* of its two axis gaps — is the rule
most worth pinning here, since the other choice fires on every row of
anything ever laid out.

Measurement needs a real browser (that half is exercised in
tests/integration/test_browser_geometry.py). The verdicts do not: the
engine measures in the page and decides in Python over plain boxes, so
every rule below — the 1px tolerance, the viewport bound being the
viewport's width but the document's height, the clipping-ancestor
containment, the pairwise overlap, the pair separation, line boxes
counted from client rects, and a vacuous selector being a failure rather
than a pass — is tested directly.
"""

import pytest

from darkroom.drive import (
    _LINE_RECTS_JS,
    GEOMETRIC_EXPECTATIONS,
    DriveError,
    _clipped,
    _closest,
    _evaluate_expect,
    _evaluate_geometry,
    _line_boxes,
    _outside_viewport,
    _overlapping,
    _page_overflows,
    _separation,
    _survey_mode,
    _survey_of,
    _surveys_geometry,
    _too_close,
    _too_many_lines,
)


def _box(what, left, top, right, bottom, clip=None):
    """A measured element, as the page script hands it over: document
    coordinates for the viewport check, viewport coordinates for clipping."""
    return {
        "what": what,
        "left": left,
        "top": top,
        "right": right,
        "bottom": bottom,
        "view_left": left,
        "view_top": top,
        "view_right": right,
        "view_bottom": bottom,
        "clip": clip,
    }


def _clip(what, left, top, right, bottom):
    return {"what": what, "left": left, "top": top, "right": right, "bottom": bottom}


PHONE = {"scroll_width": 390, "inner_width": 390, "doc_height": 1200}


class TestPageOverflow:
    def test_a_document_wider_than_the_viewport_fails(self):
        failures = _page_overflows({"scroll_width": 420, "inner_width": 390})
        assert failures == ["the document is 420px wide in a 390px viewport (30px over)"]

    def test_fits_exactly(self):
        assert _page_overflows({"scroll_width": 390, "inner_width": 390}) == []

    def test_subpixel_rounding_is_tolerated(self):
        assert _page_overflows({"scroll_width": 390.6, "inner_width": 390}) == []
        assert _page_overflows({"scroll_width": 391.4, "inner_width": 390}) != []


class TestWithinViewport:
    def test_a_box_inside_the_fold_passes(self):
        assert _outside_viewport([_box("main", 0, 0, 390, 600)], PHONE) == []

    def test_off_the_side_fails(self):
        failures = _outside_viewport([_box("button#save", 300, 10, 440, 50)], PHONE)
        assert failures == ["button#save is 50px past the right edge of 390px"]

    def test_negative_left_fails(self):
        failures = _outside_viewport([_box("nav", -12, 10, 300, 50)], PHONE)
        assert "12px past the left edge" in failures[0]

    def test_below_the_fold_is_reachable_but_below_the_document_is_not(self):
        # the vertical bound is the scrollable document, not the visible
        # fold: scrolling reaches an element 900px down, nothing brings
        # back one past the end of the document
        assert _outside_viewport([_box("footer", 0, 900, 390, 1100)], PHONE) == []
        failures = _outside_viewport([_box("footer", 0, 1100, 390, 1260)], PHONE)
        assert "60px below the document's 1200px" in failures[0]

    def test_one_pixel_over_is_tolerated(self):
        assert _outside_viewport([_box("x", -0.5, 0, 390.7, 10)], PHONE) == []

    def test_every_offender_is_named(self):
        failures = _outside_viewport(
            [_box("a[0]", 0, 0, 500, 10), _box("b[1]", -5, 0, 10, 10)], PHONE
        )
        assert len(failures) == 2


class TestNothingClipped:
    def test_no_clipping_ancestor_passes(self):
        assert _clipped([_box("span", 0, 0, 2000, 10, clip=None)]) == []

    def test_inside_the_padding_box_passes(self):
        column = _clip("td#when", 100, 200, 236, 240)
        assert _clipped([_box("time", 104, 204, 230, 224, clip=column)]) == []

    def test_cut_off_on_the_right_fails(self):
        column = _clip("td#when", 100, 200, 236, 240)
        failures = _clipped([_box("time", 104, 204, 260, 224, clip=column)])
        assert failures == ["time has 24px off its right cut by td#when"]

    def test_cut_off_vertically_fails(self):
        box = _clip("div#pane", 0, 0, 390, 100)
        failures = _clipped([_box("p", 0, -10, 390, 140, clip=box)])
        assert "10px off its top" in failures[0] and "40px off its bottom" in failures[0]

    def test_one_pixel_out_is_tolerated(self):
        box = _clip("div#pane", 0, 0, 390, 100)
        assert _clipped([_box("p", -0.4, 0, 390.6, 100.9, clip=box)]) == []


class TestNoOverlap:
    def test_boxes_side_by_side_pass(self):
        boxes = [_box("h1[0]", 0, 0, 200, 40), _box("button[1]", 210, 0, 390, 40)]
        assert _overlapping(boxes) == []

    def test_a_button_on_top_of_a_heading_fails(self):
        boxes = [_box("h1[0]", 0, 0, 200, 40), _box("button#save[1]", 120, 10, 300, 48)]
        assert _overlapping(boxes) == ["h1[0] and button#save[1] overlap by 80x30px"]

    def test_touching_edges_pass(self):
        # a one-pixel kiss is rounding, not a collision; this is the case
        # that keeps the check from firing on every adjacent table cell
        boxes = [_box("a[0]", 0, 0, 200, 40), _box("b[1]", 199.5, 0, 390, 40)]
        assert _overlapping(boxes) == []

    def test_overlap_on_one_axis_only_passes(self):
        # stacked rows share a column of x and no y: not a collision
        boxes = [_box("a[0]", 0, 0, 200, 40), _box("b[1]", 0, 60, 200, 100)]
        assert _overlapping(boxes) == []

    def test_every_pair_is_considered(self):
        boxes = [
            _box("a[0]", 0, 0, 100, 100),
            _box("b[1]", 50, 50, 150, 150),
            _box("c[2]", 60, 60, 160, 160),
        ]
        assert len(_overlapping(boxes)) == 3


class _GeometryPage:
    """The slice of a Playwright page the geometry evaluator touches: one
    `evaluate` that answers the page metrics, the element boxes, or the
    text rects a line count is counted from."""

    def __init__(self, boxes=(), metrics=None, settles_after=0, texts=()):
        self.boxes = list(boxes)
        self.texts = list(texts)
        self.metrics = metrics or dict(PHONE)
        self.settles_after = settles_after
        self.reads = 0
        self.waits = 0

    def evaluate(self, script, arg=None):
        if arg is None:
            return dict(self.metrics)
        self.reads += 1
        if self.reads <= self.settles_after:
            return []  # the page has not laid the element out yet
        if script is _LINE_RECTS_JS:
            return [dict(t) for t in self.texts]
        return [dict(b) for b in self.boxes]

    def wait_for_timeout(self, ms):
        self.waits += 1


class TestGeometryEvaluation:
    def test_a_passing_check_witnesses_its_measurements(self):
        page = _GeometryPage(metrics={"scroll_width": 390, "inner_width": 390})
        detail, found = _evaluate_geometry({"no_page_overflow": True}, page)
        assert detail is None
        assert found == {
            "no_page_overflow": {"scroll_width": 390, "inner_width": 390, "ok": True}
        }

    def test_a_failing_check_names_the_key_and_the_measurement(self):
        page = _GeometryPage(
            boxes=[_box("h1[0]", 0, 0, 200, 40), _box("button[1]", 100, 0, 300, 40)]
        )
        detail, found = _evaluate_geometry({"no_overlap": ".page-header > *"}, page)
        assert detail == "no_overlap: h1[0] and button[1] overlap by 100x40px"
        assert found["no_overlap"] == {
            "selector": ".page-header > *",
            "matched": 2,
            "ok": False,
        }

    def test_a_selector_matching_nothing_fails_rather_than_passing_vacuously(self):
        page = _GeometryPage(boxes=[])
        detail, found = _evaluate_geometry({"within_viewport": "#gone"}, page)
        assert detail == "within_viewport: selector '#gone' matched no rendered element"
        assert found["within_viewport"]["matched"] == 0

    def test_the_check_waits_for_the_layout_to_settle(self):
        page = _GeometryPage(boxes=[_box("main", 0, 0, 390, 600)], settles_after=2)
        detail, _ = _evaluate_geometry({"within_viewport": "main"}, page)
        assert detail is None
        assert page.waits == 2

    def test_a_clipping_witness_counts_the_ancestors_it_looked_at(self):
        column = _clip("td", 0, 0, 136, 40)
        page = _GeometryPage(boxes=[_box("time", 0, 0, 100, 20, clip=column)])
        detail, found = _evaluate_geometry({"nothing_clipped": "[data-when]"}, page)
        assert detail is None
        assert found["nothing_clipped"]["with_clipping_ancestor"] == 1

    def test_no_page_overflow_false_asks_for_nothing(self):
        page = _GeometryPage(metrics={"scroll_width": 999, "inner_width": 390})
        assert _evaluate_geometry({"no_page_overflow": False}, page) == (None, {})

    def test_the_first_failing_invariant_stops_the_step(self):
        page = _GeometryPage(
            boxes=[_box("x", 0, 0, 500, 40)],
            metrics={"scroll_width": 500, "inner_width": 390, "doc_height": 800},
        )
        detail, found = _evaluate_geometry(
            {"no_page_overflow": True, "within_viewport": "x"}, page
        )
        assert detail.startswith("no_page_overflow:")
        assert "within_viewport" not in found

    def test_a_selector_check_given_a_boolean_is_an_error(self):
        # the global form the issue sketched: refused, with the reason,
        # because every child overlaps its parent
        with pytest.raises(DriveError, match="global form is not offered"):
            _evaluate_geometry({"no_overlap": True}, _GeometryPage())
        with pytest.raises(DriveError, match="takes a selector"):
            _evaluate_geometry({"nothing_clipped": ""}, _GeometryPage())


def _text(what, lines, text=12):
    """An element as the page hands it over for a line count: one client
    rect per rendered text fragment."""
    return {
        "what": what,
        "text": text,
        "rects": [
            {"top": 20 * n, "bottom": 20 * n + 16, "left": 0, "right": 100}
            for n in range(lines)
        ],
    }


class TestSeparation:
    """The pair rule, which is the whole of min_gap's meaning."""

    def test_side_by_side_boxes_are_separated_horizontally(self):
        # they share every pixel of y; the gutter between them is the
        # separation, and reading it off the y axis instead would call
        # every row in existence crowded
        first = _box("h1", 0, 0, 180, 40)
        second = _box("button", 200, 8, 300, 32)
        assert _separation(first, second) == (20, "horizontally")

    def test_stacked_boxes_are_separated_vertically(self):
        first = _box("h1", 0, 0, 390, 40)
        second = _box("p", 0, 52, 390, 80)
        assert _separation(first, second) == (12, "vertically")

    def test_a_diagonal_pair_is_separated_by_the_wider_gutter(self):
        # one clear channel of whitespace is what makes two boxes read as
        # two things, so the larger gap wins
        first = _box("a", 0, 0, 100, 40)
        second = _box("b", 140, 44, 240, 80)
        assert _separation(first, second) == (40, "horizontally")

    def test_an_intersection_is_a_negative_separation(self):
        # they overlap 80px across and 30px down, and the separation is
        # the larger of the two gaps — which is how far the pair is from
        # being apart at all, not how deep the collision is at its worst
        first = _box("h1", 0, 0, 200, 40)
        second = _box("button", 120, 10, 300, 48)
        gap, axis = _separation(first, second)
        assert (gap, axis) == (-30, "vertically")

    def test_the_real_defect_the_four_checks_missed(self):
        # the measurement from the issue: the heading's box ends at 181
        # and the button's begins at 181, so nothing intersects
        heading = _box("h1", 32, 0, 181, 40)
        button = _box("button", 181, 4, 288, 36)
        assert _overlapping([heading, button]) == []
        assert _separation(heading, button) == (0, "horizontally")


class TestMinGap:
    def test_adjacent_boxes_fail(self):
        heading = _box("h1[0]", 32, 0, 181, 40)
        button = _box("button#pay[1]", 181, 4, 288, 36)
        assert _too_close([heading, button], 8) == [
            "h1[0] and button#pay[1] are 0px apart horizontally, "
            "closer than the 8px asked for"
        ]

    def test_a_real_gutter_passes(self):
        boxes = [_box("a[0]", 0, 0, 100, 40), _box("b[1]", 112, 0, 200, 40)]
        assert _too_close(boxes, 8) == []

    def test_a_table_row_of_flush_cells_fails(self):
        # the other defect: a header flush against the next column, which
        # an overlap check must pass and a gap check must not
        cells = [
            _box("th[0]", 0, 0, 130, 24),
            _box("th[1]", 130, 0, 260, 24),
            _box("th[2]", 260, 0, 390, 24),
        ]
        assert _overlapping(cells) == []
        assert len(_too_close(cells, 8)) == 2  # adjacent pairs only

    def test_an_intersection_fails_too(self):
        boxes = [_box("h1[0]", 0, 0, 200, 40), _box("button[1]", 120, 10, 300, 48)]
        assert _too_close(boxes, 8) == [
            "h1[0] and button[1] are overlapping by 30px, "
            "closer than the 8px asked for"
        ]

    def test_no_overlap_is_the_zero_case(self):
        # the family is one measure with a threshold: px = 0 is exactly
        # "must not intersect"
        touching = [_box("a", 0, 0, 200, 40), _box("b", 200, 0, 390, 40)]
        colliding = [_box("a", 0, 0, 200, 40), _box("b", 120, 0, 390, 40)]
        assert _too_close(touching, 0) == [] and _overlapping(touching) == []
        assert _too_close(colliding, 0) and _overlapping(colliding)

    def test_subpixel_shortfall_is_tolerated(self):
        boxes = [_box("a", 0, 0, 100, 40), _box("b", 107.4, 0, 200, 40)]
        assert _too_close(boxes, 8) == []
        tighter = [_box("a", 0, 0, 100, 40), _box("b", 106.5, 0, 200, 40)]
        assert _too_close(tighter, 8) != []

    def test_the_witness_names_the_tightest_pair(self):
        boxes = [
            _box("a[0]", 0, 0, 100, 40),
            _box("b[1]", 140, 0, 200, 40),
            _box("c[2]", 202, 0, 300, 40),
        ]
        assert _closest(boxes) == "b[1] and c[2] are 2px apart horizontally"


class TestLineBoxes:
    def test_one_rect_is_one_line(self):
        assert _line_boxes([{"top": 0, "bottom": 16, "left": 0, "right": 90}]) == 1

    def test_two_fragments_on_one_line_are_one_line(self):
        # getClientRects yields a rect per text fragment, so a line
        # holding two inline spans yields two rects
        rects = [
            {"top": 0, "bottom": 16, "left": 0, "right": 40},
            {"top": 0, "bottom": 16, "left": 44, "right": 90},
        ]
        assert _line_boxes(rects) == 1

    def test_a_wrap_is_two_lines(self):
        rects = [
            {"top": 0, "bottom": 16, "left": 0, "right": 130},
            {"top": 18, "bottom": 34, "left": 0, "right": 60},
        ]
        assert _line_boxes(rects) == 2

    def test_a_half_height_overlap_still_reads_as_one_line(self):
        # a superscript or a smaller inline sits inside its line's band
        rects = [
            {"top": 0, "bottom": 16, "left": 0, "right": 40},
            {"top": 2, "bottom": 10, "left": 44, "right": 60},
        ]
        assert _line_boxes(rects) == 1

    def test_no_rects_is_no_lines(self):
        assert _line_boxes([]) == 0


class TestMaxLines:
    def test_a_value_that_fits_passes(self):
        assert _too_many_lines([_text("time[0]", 1)], 1) == []

    def test_a_wrapped_value_fails(self):
        assert _too_many_lines([_text("time[0]", 2)], 1) == [
            "time[0] renders on 2 lines, more than the 1 asked for"
        ]

    def test_a_paragraph_allowed_three_lines_taking_two_passes(self):
        assert _too_many_lines([_text("p[0]", 2)], 3) == []

    def test_an_element_with_no_text_is_a_failure_not_a_pass(self):
        # the selector named a wrapper the text does not live in, and
        # "this fits on one line" is then a claim about nothing
        assert _too_many_lines([_text("div[0]", 0, text=0)], 1) == [
            "div[0] has no text, so there are no lines to count"
        ]

    def test_every_offender_is_named(self):
        elements = [_text("time[0]", 2), _text("time[1]", 1), _text("time[2]", 3)]
        assert len(_too_many_lines(elements, 1)) == 2


class TestTheTableValuedForms:
    def test_min_gap_measures_and_witnesses(self):
        page = _GeometryPage(
            boxes=[_box("h1[0]", 32, 0, 181, 40), _box("button[1]", 181, 4, 288, 36)]
        )
        detail, found = _evaluate_geometry(
            {"min_gap": {"selector": ".page-header > *", "px": 8}}, page
        )
        assert detail == (
            "min_gap: h1[0] and button[1] are 0px apart horizontally, "
            "closer than the 8px asked for"
        )
        assert found["min_gap"] == {
            "selector": ".page-header > *",
            "px": 8.0,
            "matched": 2,
            "closest": "h1[0] and button[1] are 0px apart horizontally",
            "ok": False,
        }

    def test_max_lines_measures_and_witnesses(self):
        page = _GeometryPage(texts=[_text("time[0]", 2)])
        detail, found = _evaluate_geometry(
            {"max_lines": {"selector": "td[data-due] time", "lines": 1}}, page
        )
        assert detail == (
            "max_lines: time[0] renders on 2 lines, more than the 1 asked for"
        )
        assert found["max_lines"]["most_lines"] == 2

    def test_a_pairwise_check_over_one_element_has_no_pair_to_measure(self):
        page = _GeometryPage(boxes=[_box("h1[0]", 0, 0, 100, 40)])
        detail, _ = _evaluate_geometry(
            {"min_gap": {"selector": ".only", "px": 8}}, page
        )
        assert "compares pairs" in detail
        detail, _ = _evaluate_geometry({"no_overlap": ".only"}, page)
        assert "compares pairs" in detail

    def test_a_missing_threshold_is_refused_with_the_form(self):
        page = _GeometryPage()
        with pytest.raises(DriveError, match="needs a positive 'px'"):
            _evaluate_geometry({"min_gap": {"selector": ".x"}}, page)
        with pytest.raises(DriveError, match="the zero case is no_overlap"):
            _evaluate_geometry({"min_gap": {"selector": ".x", "px": 0}}, page)
        with pytest.raises(DriveError, match="takes a table"):
            _evaluate_geometry({"min_gap": ".x"}, page)
        with pytest.raises(DriveError, match="needs a selector"):
            _evaluate_geometry({"max_lines": {"lines": 1}}, page)
        with pytest.raises(DriveError, match="a whole number of lines"):
            _evaluate_geometry({"max_lines": {"selector": "h1", "lines": 1.5}}, page)

    def test_a_misspelled_field_is_refused_rather_than_ignored(self):
        with pytest.raises(DriveError, match=r"\['pixels'\]"):
            _evaluate_geometry(
                {"min_gap": {"selector": ".x", "pixels": 8}}, _GeometryPage()
            )


class TestTheSurvey:
    """Capture broadly, enforce narrowly: the survey asserts nothing, so
    what is tested is that it *measures* — and that it stays a summary."""

    def _raw(self, boxes, **over):
        raw = {
            "viewport": {"width": 390, "height": 844},
            "document": {"scroll_width": 390, "height": 1200},
            "boxes": boxes,
            "capped": False,
        }
        raw.update(over)
        return raw

    def test_it_counts_what_the_checks_would_say(self):
        boxes = [
            dict(_box("h1[0]", 32, 0, 181, 40), text=8),
            dict(_box("button[1]", 181, 4, 288, 36), text=3),
            dict(_box("a[2]", 0, 60, 500, 90), text=4),
        ]
        survey = _survey_of(self._raw(boxes))
        assert survey["measured"] == 3
        assert survey["outside_viewport"]["count"] == 1
        assert "past the right edge" in survey["outside_viewport"]["examples"][0]
        assert survey["overlapping"]["count"] == 0
        assert survey["gaps"]["closest"][0] == (
            "h1[0] and button[1] are 0px apart horizontally"
        )

    def test_the_gap_histogram_is_the_false_positive_instrument(self):
        # how many pairs sit under each candidate threshold is the datum a
        # default-on decision needs, and nothing was asserted to get it
        boxes = [
            _box("a[0]", 0, 0, 100, 40),
            _box("b[1]", 102, 0, 200, 40),
            _box("c[2]", 300, 0, 390, 40),
        ]
        survey = _survey_of(self._raw(boxes))
        assert survey["gaps"]["pairs"] == 3
        assert survey["gaps"]["under"] == {"1": 0, "4": 1, "8": 1, "16": 1}

    def test_nesting_is_left_out_so_the_numbers_mean_crowding(self):
        # nobody named this set, so a badge inside its card would
        # otherwise swamp every count with negative gaps
        card = _box("li[0]", 0, 0, 200, 120)
        badge = _box("span[1]", 170, 4, 196, 24)
        survey = _survey_of(self._raw([card, badge]))
        assert survey["gaps"]["pairs"] == 0
        assert survey["overlapping"]["count"] == 0

    def test_it_counts_lines_without_asserting_any_limit(self):
        boxes = [
            dict(_box("time[0]", 0, 0, 130, 40), text=26, rects=_text("x", 2)["rects"]),
            dict(_box("h1[1]", 0, 60, 300, 100), text=8, rects=_text("x", 1)["rects"]),
        ]
        survey = _survey_of(self._raw(boxes))
        assert survey["lines"] == {
            "measured": 2,
            "wrapping": 1,
            "examples": ["time[0] renders on 2 lines"],
        }

    def test_it_stays_a_summary(self):
        # a real page's whole element tree is hundreds of kilobytes of
        # numbers no judge reads; the record carries counts and at most
        # five named examples
        boxes = [_box(f"li[{n}]", 0, n * 10, 100, n * 10 + 8) for n in range(40)]
        survey = _survey_of(self._raw(boxes))
        assert len(survey["gaps"]["closest"]) == 5
        assert survey["measured"] == 40
        assert "boxes" not in survey

    def test_a_page_wider_than_its_viewport_is_recorded(self):
        survey = _survey_of(
            self._raw([], document={"scroll_width": 460, "height": 900})
        )
        assert survey["page_overflow"]["ok"] is False
        assert "460px wide in a 390px viewport" in survey["page_overflow"]["detail"]


class TestSurveyReach:
    def test_screenshot_steps_are_surveyed_by_default(self):
        assert _survey_mode(None) == "screenshot"
        assert _surveys_geometry("screenshot", "screenshot")
        assert not _surveys_geometry("goto", "screenshot")

    def test_all_surveys_every_browser_step(self):
        assert _survey_mode("all") == "all"
        assert _surveys_geometry("click", "all")

    def test_false_surveys_nothing(self):
        assert _survey_mode(False) == "off"
        assert not _surveys_geometry("screenshot", "off")

    def test_anything_else_is_refused_with_the_choices(self):
        with pytest.raises(DriveError, match='takes true, false, or "all"'):
            _survey_mode("screenshots")


class TestNonBrowserStepsRefuse:
    @pytest.mark.parametrize("key", GEOMETRIC_EXPECTATIONS)
    def test_geometry_on_an_http_or_command_step_is_a_failure(self, key):
        # the alternative is a key the engine quietly ignores, which is the
        # vacuous pass the spec forbids; `darkroom audit` catches the same
        # mistake before a run is spent on it
        with pytest.raises(DriveError, match="need a live page"):
            _evaluate_expect({key: "x"}, {"response": {"status": 200, "body": "hi"}})

    def test_ordinary_expectations_are_untouched(self):
        detail, found = _evaluate_expect(
            {"status": 200}, {"response": {"status": 200, "body": "hi"}}
        )
        assert detail is None and found == {"status": 200}
