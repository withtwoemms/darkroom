"""Geometric expectations against a real chromium (skipped without one).

The verdict functions are unit-tested over plain boxes; what needs a
browser is the measurement — the page script that reads border boxes,
walks up to the nearest clipping ancestor, and reports what the layout
actually did. So the first half of this module poses each of the four
invariants against a page built to break it and a page built to satisfy
it, at a declared phone width.

The second half drives one exposure end to end against a tenant serving
a page whose button sits on top of its heading: the defect that motivated
these checks passes every content expectation, and the point is that the
step now fails and says by how many pixels, with the measurements landing
in the evidence as an ordinary expectation witness.
"""

import json
import textwrap
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from darkroom.adapter import loads_adapter  # noqa: E402
from darkroom.drive import _evaluate_geometry, drive  # noqa: E402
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
