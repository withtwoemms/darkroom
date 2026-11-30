"""Geometric expectations (drive-scripts 1.9): where things are, not what a page says.

The defect these exist for is a page that passes every content check and
is visibly broken — a button rendered on top of a heading, a date cut off
by its column. Overlap and clipping are facts, so they are computed here
rather than bought from a judge; the point of these tests is that the
facts are *pinned*, because a geometric check whose semantics drift is
worse than none.

Measurement needs a real browser (that half is exercised in
tests/integration/test_browser_geometry.py). The verdicts do not: the
engine measures in the page and decides in Python over plain boxes, so
every rule below — the 1px tolerance, the viewport bound being the
viewport's width but the document's height, the clipping-ancestor
containment, the pairwise overlap, and a vacuous selector being a
failure rather than a pass — is tested directly.
"""

import pytest

from darkroom.drive import (
    GEOMETRIC_EXPECTATIONS,
    DriveError,
    _clipped,
    _evaluate_expect,
    _evaluate_geometry,
    _outside_viewport,
    _overlapping,
    _page_overflows,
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
    `evaluate` that answers either the page metrics or the element boxes."""

    def __init__(self, boxes=(), metrics=None, settles_after=0):
        self.boxes = list(boxes)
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
