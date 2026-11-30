"""Geometric expectations against a real chromium (skipped without one).

The verdict functions are unit-tested over plain boxes; what needs a
browser is the measurement — the page script that reads border boxes,
walks up to the nearest clipping ancestor, counts line boxes from client
rects, and reports what the layout actually did. So the first part of
this module poses each invariant against a page built to break it and a
page built to satisfy it, at a declared phone width.

Then the part that matters at least as much: pages nobody considers
broken. A modal painted over the page, a badge nested on a card corner,
a carousel whose slides sit outside the visible pane, a control below the
fold — these legitimately intersect, overflow, or sit outside something,
and a check that cries wolf on them gets switched off, after which it
protects nothing. Those fixtures also show what *would* fail, because the
difference is always the set the author named.

The last part drives exposures end to end against a tenant serving a page
whose button sits on top of its heading: the defect that motivated these
checks passes every content expectation, and the point is that the step
fails and says by how many pixels, with the measurements landing in the
evidence as an ordinary expectation witness — and that every screenshot
step records a geometry survey whether or not anything was asserted.
"""

import json
import textwrap
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from darkroom.adapter import loads_adapter  # noqa: E402
from darkroom.drive import _evaluate_geometry, _geometry_survey, drive  # noqa: E402
from darkroom.manifest import load_manifest  # noqa: E402


def _chromium_available() -> bool:
    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _chromium_available(), reason="no chromium for playwright"
)


@pytest.fixture()
def phone():
    """A page at phone width — the unit these claims are made in."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        yield page
        browser.close()


@pytest.fixture(params=[(390, 844), (1280, 800)], ids=["phone", "desktop"])
def either_width(request):
    """The same page at phone and at desktop width. The acceptance asks
    for geometry that is repeatable at both, and the settling rule (fonts
    first, then poll to the deadline) is what makes it so."""
    from playwright.sync_api import sync_playwright

    width, height = request.param
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context(
            viewport={"width": width, "height": height}
        ).new_page()
        yield page
        browser.close()


def _check(page, body, expect):
    page.set_content("<!doctype html><meta charset=utf-8>" + body)
    return _evaluate_geometry(expect, page)


class TestMeasuredOnARealPage:
    def test_page_overflow(self, phone):
        detail, found = _check(
            phone, "<div style='width:420px'>wide</div>", {"no_page_overflow": True}
        )
        # the body's own 8px margins ride along; the measurement is the
        # document's, not the div's
        assert "wide in a 390px viewport" in detail
        assert found["no_page_overflow"]["inner_width"] == 390

        detail, found = _check(
            phone, "<div style='width:300px'>ok</div>", {"no_page_overflow": True}
        )
        assert detail is None and found["no_page_overflow"]["ok"] is True

    def test_within_viewport_counts_off_the_side_and_not_below_the_fold(self, phone):
        off_the_side = """
        <div style='position:absolute;left:300px;width:200px;height:40px'
             data-control>reachable?</div>
        """
        detail, _ = _check(phone, off_the_side, {"within_viewport": "[data-control]"})
        assert "past the right edge of 390px" in detail

        below_the_fold = """
        <div style='height:2000px'></div>
        <button data-control style='width:120px'>save</button>
        """
        detail, found = _check(phone, below_the_fold, {"within_viewport": "[data-control]"})
        assert detail is None, detail
        assert found["within_viewport"]["document_height"] > 844

    def test_nothing_clipped_sees_the_overflow_hidden_ancestor(self, phone):
        narrow_column = """
        <div id=when style='width:136px;overflow:hidden;white-space:nowrap'>
          <time data-when>Wednesday 26 November 2026</time>
        </div>
        """
        detail, found = _check(phone, narrow_column, {"nothing_clipped": "[data-when]"})
        assert "cut by div#when" in detail
        assert found["nothing_clipped"]["with_clipping_ancestor"] == 1

        # the same content with room, and the same content with no
        # clipping ancestor at all: both pass
        detail, _ = _check(
            phone,
            narrow_column.replace("width:136px", "width:380px"),
            {"nothing_clipped": "[data-when]"},
        )
        assert detail is None, detail
        detail, found = _check(
            phone,
            narrow_column.replace("overflow:hidden;", ""),
            {"nothing_clipped": "[data-when]"},
        )
        assert detail is None and found["nothing_clipped"]["with_clipping_ancestor"] == 0

    def test_no_overlap_catches_a_button_on_top_of_a_heading(self, phone):
        collided = """
        <header class=page-header style='position:relative;height:60px'>
          <h1 style='margin:0'>Invoices</h1>
          <button style='position:absolute;left:0;top:0'>Pay</button>
        </header>
        """
        detail, found = _check(phone, collided, {"no_overlap": ".page-header > *"})
        assert detail.startswith("no_overlap: h1[0] and button[1] overlap by")
        assert found["no_overlap"]["matched"] == 2

        # the same header laid out as a row: the heading no longer spans
        # the width the button sits in, and nothing collides
        laid_out = """
        <header class=page-header
                style='display:flex;justify-content:space-between;align-items:center'>
          <h1 style='margin:0'>Invoices</h1>
          <button>Pay</button>
        </header>
        """
        detail, _ = _check(phone, laid_out, {"no_overlap": ".page-header > *"})
        assert detail is None, detail

    def test_a_table_row_of_adjacent_cells_does_not_read_as_a_collision(self, phone):
        # the check would be worthless if touching boxes collided
        detail, found = _check(
            phone,
            "<table style='width:100%'><tr><td>Work</td><td>Cost</td><td>When</td></tr></table>",
            {"no_overlap": "td"},
        )
        assert detail is None, detail
        assert found["no_overlap"]["matched"] == 3

    def test_a_hidden_element_has_no_geometry_and_a_typo_fails(self, phone):
        detail, found = _check(
            phone,
            "<div style='display:none' data-x>hidden</div>",
            {"no_overlap": "[data-x]"},
        )
        assert "matched no rendered element" in detail and found["no_overlap"]["matched"] == 0


# the real fixture from the issue: a heading box ending at x=181 and a
# button box beginning at x=181. Exactly adjacent, so no intersection
# test can see it, which is the whole reason min_gap exists.
CROWDED_HEADER = """
<style>body { margin: 0 }</style>
<header class=page-header style='display:flex;padding-left:32px'>
  <h1 style='margin:0;width:149px;font-size:20px'>Addresses</h1>
  <button style='flex:0 0 107px'>Add address</button>
</header>
"""


class TestMinGapOnARealPage:
    def test_the_crowding_defect_no_overlap_could_not_see(self, phone):
        detail, found = _check(phone, CROWDED_HEADER, {"no_overlap": ".page-header > *"})
        assert detail is None, "adjacent boxes do not intersect; that was the problem"

        detail, found = _check(
            phone,
            CROWDED_HEADER,
            {"min_gap": {"selector": ".page-header > *", "px": 8}},
        )
        assert detail == (
            "min_gap: h1[0] and button[1] are 0px apart horizontally, "
            "closer than the 8px asked for"
        )
        assert found["min_gap"]["closest"] == (
            "h1[0] and button[1] are 0px apart horizontally"
        )

    def test_the_same_header_with_a_gutter_passes(self, either_width):
        detail, _ = _check(
            either_width,
            CROWDED_HEADER.replace("display:flex;", "display:flex;gap:16px;"),
            {"min_gap": {"selector": ".page-header > *", "px": 8}},
        )
        assert detail is None, detail

    def test_flush_table_headers_fail_what_an_overlap_check_must_pass(self, phone):
        flush = """
        <table style='width:100%;border-collapse:collapse'>
          <tr><th style='padding:0'>Work</th><th style='padding:0'>Cost</th>
              <th style='padding:0'>When</th></tr>
        </table>
        """
        detail, _ = _check(phone, flush, {"no_overlap": "th"})
        assert detail is None, "an overlap check must pass touching cells"
        detail, found = _check(phone, flush, {"min_gap": {"selector": "th", "px": 8}})
        assert "0px apart horizontally" in detail
        assert found["min_gap"]["matched"] == 3

    def test_stacked_rows_with_room_pass(self, phone):
        stacked = """
        <ul style='list-style:none;margin:0;padding:0'>
          <li class=row style='height:40px;margin-bottom:12px'>one</li>
          <li class=row style='height:40px'>two</li>
        </ul>
        """
        detail, found = _check(
            phone, stacked, {"min_gap": {"selector": ".row", "px": 8}}
        )
        assert detail is None, detail
        assert "12px apart vertically" in found["min_gap"]["closest"]


class TestMaxLinesOnARealPage:
    def test_a_date_required_to_fit_one_line_and_wrapping_fails(self, phone):
        narrow = """
        <div style='width:136px'><time data-when>Wednesday 26 November 2026</time></div>
        """
        detail, found = _check(
            phone, narrow, {"max_lines": {"selector": "[data-when]", "lines": 1}}
        )
        assert detail.startswith("max_lines: time[0] renders on ")
        assert found["max_lines"]["most_lines"] > 1

        # the same value in a column wide enough to hold it
        detail, found = _check(
            phone,
            narrow.replace("width:136px", "width:380px"),
            {"max_lines": {"selector": "[data-when]", "lines": 1}},
        )
        assert detail is None, detail
        assert found["max_lines"]["most_lines"] == 1

    def test_inline_children_on_one_line_are_one_line(self, phone):
        # Range.getClientRects yields a rect per fragment, so a naive
        # count of rects would call this two lines
        detail, found = _check(
            phone,
            "<p data-x style='width:380px'><b>Due</b> <span>today</span></p>",
            {"max_lines": {"selector": "[data-x]", "lines": 1}},
        )
        assert detail is None, detail
        assert found["max_lines"]["most_lines"] == 1

    def test_a_paragraph_allowed_to_wrap_passes(self, phone):
        long_text = "a note about the enlarger " * 6
        detail, _ = _check(
            phone,
            f"<p data-note style='width:380px'>{long_text}</p>",
            {"max_lines": {"selector": "[data-note]", "lines": 4}},
        )
        assert detail is None, detail

    def test_an_element_with_no_text_fails_rather_than_passing(self, phone):
        detail, _ = _check(
            phone,
            "<div data-amount style='width:80px;height:20px'></div>",
            {"max_lines": {"selector": "[data-amount]", "lines": 1}},
        )
        assert detail == "max_lines: div[0] has no text, so there are no lines to count"


MODAL_OVER_THE_PAGE = """
<style>body { margin: 0 } .card { height: 80px; margin: 12px; background: #eee }</style>
<main>
  <div class=card>Invoice 1</div>
  <div class=card>Invoice 2</div>
</main>
<div class=modal role=dialog
     style='position:fixed;left:20px;top:40px;right:20px;height:200px;background:#fff'>
  <h2 style='margin:0'>Pay invoice</h2>
  <button style='margin-top:16px'>Confirm</button>
</div>
"""

BADGE_ON_A_CARD = """
<style>body { margin: 0 }</style>
<ul style='list-style:none;margin:0;padding:0'>
  <li class=card style='position:relative;height:72px;margin-bottom:16px'>Order 1
    <span class=badge style='position:absolute;top:4px;right:4px'>new</span></li>
  <li class=card style='position:relative;height:72px'>Order 2</li>
</ul>
"""

CAROUSEL = """
<style>body { margin: 0 } .slide { flex: 0 0 320px; height: 120px }</style>
<div class=carousel style='width:320px;height:120px;overflow:hidden'>
  <div class=track style='display:flex;width:960px'>
    <div class=slide data-showing>One</div>
    <div class=slide>Two</div>
    <div class=slide>Three</div>
  </div>
</div>
"""

SCROLL_REACHABLE_CONTROL = """
<style>body { margin: 0 }</style>
<div style='height:2400px'>a long page</div>
<button data-control style='width:140px'>Save</button>
"""


class TestLegitimateLayoutsDoNotFail:
    """The other half of the acceptance. Each fixture is a layout someone
    built on purpose, and each assertion is the one an author would write
    about it. The second half of each test shows what *would* fail — in
    every case a selector naming a set whose members were never meant to
    be apart, which is the authoring mistake to document rather than a
    reason to loosen the check."""

    def test_a_modal_painted_over_the_page_does_not_fail(self, either_width):
        for expect in (
            {"no_overlap": ".card"},
            {"min_gap": {"selector": ".card", "px": 8}},
            {"within_viewport": ".modal"},
            {"nothing_clipped": ".modal"},
            {"no_overlap": ".modal > *"},
        ):
            detail, _ = _check(either_width, MODAL_OVER_THE_PAGE, expect)
            assert detail is None, f"{expect} fired on an intentional modal: {detail}"

        # a selector that names both the overlay and what it covers does
        # fail, because that set really does collide
        detail, _ = _check(
            either_width, MODAL_OVER_THE_PAGE, {"no_overlap": ".card, .modal"}
        )
        assert detail is not None

    def test_a_badge_nested_on_a_card_corner_does_not_fail(self, either_width):
        for expect in (
            {"no_overlap": ".card"},
            {"min_gap": {"selector": ".card", "px": 8}},
            {"nothing_clipped": ".badge"},
            {"within_viewport": ".badge"},
            {"max_lines": {"selector": ".badge", "lines": 1}},
        ):
            detail, _ = _check(either_width, BADGE_ON_A_CARD, expect)
            assert detail is None, f"{expect} fired on a nested badge: {detail}"

        # containment is kept in the measurement on purpose: a set naming
        # a card and the badge inside it is an authoring mistake
        detail, _ = _check(
            either_width, BADGE_ON_A_CARD, {"no_overlap": ".card, .badge"}
        )
        assert detail is not None

    def test_a_carousel_with_slides_outside_the_pane_does_not_fail(self, phone):
        for expect in (
            {"no_page_overflow": True},
            {"within_viewport": ".carousel"},
            {"nothing_clipped": "[data-showing]"},
            {"no_overlap": ".slide"},
            {"min_gap": {"selector": ".slide", "px": 1}},
        ):
            detail, _ = _check(phone, CAROUSEL, expect)
            assert detail is None, f"{expect} fired on a carousel: {detail}"

        # the documented caveat: a selector naming every slide, including
        # the ones parked outside the pane, reads them as clipped — which
        # is what "cut off right now" means
        detail, _ = _check(phone, CAROUSEL, {"nothing_clipped": ".slide"})
        assert "cut by div" in detail

    def test_a_control_below_the_fold_passes(self, either_width):
        for expect in (
            {"within_viewport": "[data-control]"},
            {"nothing_clipped": "[data-control]"},
            {"no_page_overflow": True},
            {"max_lines": {"selector": "[data-control]", "lines": 1}},
        ):
            detail, _ = _check(either_width, SCROLL_REACHABLE_CONTROL, expect)
            assert detail is None, f"{expect} fired on a scroll-reachable control"

        # off the *side* is a different story: nothing brings it back
        detail, _ = _check(
            either_width,
            SCROLL_REACHABLE_CONTROL.replace(
                "width:140px", "width:140px;position:absolute;left:4000px"
            ),
            {"within_viewport": "[data-control]"},
        )
        assert "past the right edge" in detail


class TestSettling:
    def test_a_late_reflow_is_waited_for(self, phone):
        # the acceptance asks for repeatability under late layout: the
        # checks poll to the shared deadline, so the layout a script
        # applies 400ms after load is the one measured
        late = CROWDED_HEADER + """
        <script>
          setTimeout(function () {
            document.querySelector('.page-header').style.gap = '16px';
          }, 400);
        </script>
        """
        detail, _ = _check(
            phone, late, {"min_gap": {"selector": ".page-header > *", "px": 8}}
        )
        assert detail is None, detail

    def test_the_same_page_measures_the_same_at_either_width(self, either_width):
        detail, found = _check(
            either_width,
            BADGE_ON_A_CARD,
            {"min_gap": {"selector": ".card", "px": 8}},
        )
        assert detail is None
        assert "16px apart vertically" in found["min_gap"]["closest"]


class TestTheSurveyOnARealPage:
    def test_it_measures_without_asserting(self, phone):
        phone.set_content(
            "<!doctype html><meta charset=utf-8>"
            "<style>body { margin: 0 }</style>"
            "<div style='display:flex'><button>Edit</button><button>Delete</button></div>"
            "<div style='width:136px'><time>Wednesday 26 November 2026</time></div>"
        )
        survey = _geometry_survey(phone)
        assert survey["viewport"]["width"] == 390
        assert survey["measured"] >= 3
        assert survey["capped"] is False
        # the two flush buttons: a pair under every candidate threshold
        assert survey["gaps"]["under"]["8"] >= 1
        assert "0px apart horizontally" in survey["gaps"]["closest"][0]
        # and the wrapped date, counted but not complained about
        assert survey["lines"]["wrapping"] >= 1
        assert "boxes" not in survey

    def test_a_page_with_nothing_to_measure_is_still_a_survey(self, phone):
        phone.set_content("<!doctype html><meta charset=utf-8><div></div>")
        survey = _geometry_survey(phone)
        assert survey["measured"] == 0
        assert survey["gaps"]["pairs"] == 0
        assert survey["page_overflow"]["ok"] is True


APP_PY = """
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PAGE = '''<!doctype html>
<title>Invoices</title>
<header class="page-header" style="position:relative;height:56px">
  <h1 id="title" style="margin:0;font-size:20px">Invoices</h1>
  <button id="pay" style="position:absolute;left:4px;top:4px">Pay</button>
</header>
<main data-invoices><p data-amount>$42.00</p></main>
'''

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""


@pytest.fixture()
def tenant(tmp_path):
    root = tmp_path / "tenant"
    root.mkdir()
    (root / "app.py").write_text(textwrap.dedent(APP_PY))
    import sys as _sys

    adapter = loads_adapter(
        textwrap.dedent(f"""
        [project]
        name = "billing"

        [commands]
        serve = "{_sys.executable} app.py {{port}}"

        [evidence]
        dir = "evidence"
        """),
        root=root,
    )
    proofs = tmp_path / "proofs"
    proofs.mkdir()
    return adapter, proofs


def _exposure(proofs, scenario, text):
    folder = proofs / scenario
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "exposure.toml").write_text(textwrap.dedent(text))


class TestGeometryThroughTheEngine:
    def test_a_collision_fails_a_step_every_content_check_passes(self, tenant, monkeypatch):
        adapter, proofs = tenant
        monkeypatch.delenv("EVIDENCE_MODE", raising=False)
        monkeypatch.delenv("EVIDENCE_DIR", raising=False)
        _exposure(
            proofs,
            "invoices_read_on_a_phone",
            """
            scenario = "invoices_read_on_a_phone"

            [browser]
            viewport = { width = 390, height = 844 }

            [[step]]
            name = "open_invoices"
            kind = "goto"
            url = "{base_url}/"
            expect = { status = 200, selector_visible = "#pay", no_page_overflow = true }

            [[step]]
            name = "the_header_reads_as_one_row"
            kind = "screenshot"
            expect = { no_overlap = ".page-header > *", nothing_clipped = "[data-amount]" }
            """,
        )
        report = drive(adapter, proofs, containers_mode="off")

        steps = {s.name: s for r in report.results for s in r.steps}
        # the content expectations on the first step are all satisfied:
        # the page says what it should, and the defect is where things are
        assert steps["open_invoices"].ok, steps["open_invoices"].detail
        collided = steps["the_header_reads_as_one_row"]
        assert not collided.ok
        assert collided.detail.startswith(
            "no_overlap: h1#title[0] and button#pay[1] overlap by"
        )
        assert not report.ok

        manifest_path = next(
            adapter.resolve(adapter.evidence_dir).glob("runs/*/manifest.json")
        )
        manifest = load_manifest(manifest_path)
        witness = next(
            i
            for i in manifest.scenarios[0].items
            if i.step == "the_header_reads_as_one_row.expect"
        )
        record = json.loads((manifest_path.parent / witness.path).read_text())
        checked = record.get("data", record)
        assert checked["ok"] is False
        assert checked["found"]["no_overlap"]["matched"] == 2
        assert checked["expect"]["no_overlap"] == ".page-header > *"
        # the screenshot is still there: a failing scenario stays judgeable
        assert any(i.kind == "screenshot" for i in manifest.scenarios[0].items)

    def test_a_screenshot_step_surveys_without_being_asked_to(self, tenant, monkeypatch):
        adapter, proofs = tenant
        monkeypatch.delenv("EVIDENCE_MODE", raising=False)
        monkeypatch.delenv("EVIDENCE_DIR", raising=False)
        _exposure(
            proofs,
            "invoices_on_record",
            """
            scenario = "invoices_on_record"

            [browser]
            viewport = { width = 390, height = 844 }

            [[step]]
            name = "open_invoices"
            kind = "goto"
            url = "{base_url}/"
            expect = { status = 200 }

            [[step]]
            name = "the_page_as_captured"
            kind = "screenshot"
            """,
        )
        report = drive(adapter, proofs, containers_mode="off")
        # the exposure asserts no geometry at all, and the scenario is green
        assert report.ok, [s.detail for r in report.results for s in r.steps]

        manifest_path = next(
            adapter.resolve(adapter.evidence_dir).glob("runs/*/manifest.json")
        )
        manifest = load_manifest(manifest_path)
        steps = [i.step for i in manifest.scenarios[0].items]
        # the screenshot step is surveyed; the goto step is not
        assert "the_page_as_captured.geometry" in steps
        assert "open_invoices.geometry" not in steps
        item = next(i for i in manifest.scenarios[0].items if i.step.endswith(".geometry"))
        record = json.loads((manifest_path.parent / item.path).read_text())
        survey = record.get("data", record)
        assert survey["viewport"] == {"width": 390, "height": 844}
        assert survey["measured"] >= 2
        assert set(survey["gaps"]["under"]) == {"1", "4", "8", "16"}
        # evidence, not a check: no verdict rides along
        assert "ok" not in survey

    def test_the_survey_can_be_turned_off_or_widened(self, tenant, monkeypatch):
        adapter, proofs = tenant
        monkeypatch.delenv("EVIDENCE_MODE", raising=False)
        monkeypatch.delenv("EVIDENCE_DIR", raising=False)
        _exposure(
            proofs,
            "quiet",
            """
            scenario = "quiet"

            [browser]
            geometry = false

            [[step]]
            name = "open_invoices"
            kind = "goto"
            url = "{base_url}/"

            [[step]]
            name = "shot"
            kind = "screenshot"
            """,
        )
        _exposure(
            proofs,
            "every_step",
            """
            scenario = "every_step"

            [browser]
            geometry = "all"

            [[step]]
            name = "open_invoices"
            kind = "goto"
            url = "{base_url}/"
            """,
        )
        report = drive(adapter, proofs, containers_mode="off")
        assert report.ok, [s.detail for r in report.results for s in r.steps]
        manifest_path = next(
            adapter.resolve(adapter.evidence_dir).glob("runs/*/manifest.json")
        )
        manifest = load_manifest(manifest_path)
        surveyed = {
            scenario.scenario: [i.step for i in scenario.items if ".geometry" in i.step]
            for scenario in manifest.scenarios
        }
        assert surveyed["quiet"] == []
        assert surveyed["every_step"] == ["open_invoices.geometry"]

    def test_geometry_on_an_http_step_fails_the_step_loudly(self, tenant, monkeypatch):
        adapter, proofs = tenant
        monkeypatch.delenv("EVIDENCE_MODE", raising=False)
        monkeypatch.delenv("EVIDENCE_DIR", raising=False)
        _exposure(
            proofs,
            "misapplied",
            """
            scenario = "misapplied"

            [[step]]
            name = "read_invoices"
            kind = "http"
            url = "{base_url}/"
            expect = { status = 200, no_overlap = "td" }
            """,
        )
        report = drive(adapter, proofs, containers_mode="off")
        step = report.results[0].steps[-1]
        assert not step.ok
        assert "need a live page" in step.detail


def test_the_example_exposures_still_pass_the_audit():
    """The shipped example is the house template; a geometry finding in it
    would mean the audit's rule disagrees with the documented one."""
    from darkroom.audit import _geometry_findings
    from darkroom.backdrops import load_backdrops
    from darkroom.proof import exposure, load_proof, proof_dirs

    example = Path(__file__).parent.parent.parent / "examples" / "relay-service"
    scripts = []
    for proofs in ("proofs", "proofs-ui"):
        backdrops = load_backdrops(example / proofs / "backdrops.toml")
        for folder in proof_dirs(example / proofs):
            scripts.append(exposure(load_proof(folder), backdrops))
    assert len(scripts) == 7
    assert [f for s in scripts for f in _geometry_findings(s["scenario"], s)] == []
