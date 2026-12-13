"""Reading a value off a rendered page (drive-scripts 1.13).

#176: `save` reached only an http step's JSON body, so a claim about how
two rendered things compare to each other — which names no value, and so
leaves a build free to distinguish them however it likes — could not be
written in the exposure's own vocabulary at all. It was either a literal
the exposure had to know in advance, or a shell fragment in a command
step that `audit` and the `.surfaces` cross-check cannot see.
"""

import pytest

from darkroom.drive import (
    Context,
    DriveError,
    _read_page,
    _run_browser_step,
    _save_from_page,
    page_address,
)


class _Element:
    def __init__(self, text=None, attrs=None, attached=True):
        self._text, self._attrs, self._attached = text, attrs or {}, attached

    def wait_for(self, state, timeout):
        if not self._attached:
            raise RuntimeError(f"waiting for {state} timed out")

    def text_content(self):
        return self._text

    def get_attribute(self, name):
        return self._attrs.get(name)


class _Locator:
    def __init__(self, elements):
        self._elements = elements

    def count(self):
        return len(self._elements)

    @property
    def first(self):
        if not self._elements:
            return _Element(attached=False)
        return self._elements[0]


class _Page:
    """The slice of a Playwright page a page save touches."""

    def __init__(self, elements=None):
        self._elements = elements or {}
        self.asked: list[str] = []

    def locator(self, selector):
        self.asked.append(selector)
        return _Locator(self._elements.get(selector, []))

    def click(self, selector):
        self.asked.append(f"click {selector}")

    def wait_for_timeout(self, ms):
        pass


ROWS = {
    "[data-row='1']": [
        _Element(text="\n  Pickup\n  times\n", attrs={"data-note": "n-1"})
    ],
    "[data-row='2']": [_Element(text="Pickup times", attrs={"data-note": "n-2"})],
    "[data-row]": [_Element(), _Element()],
}


class TestTheAddress:
    def test_the_three_reads_are_split_off_the_selector(self):
        assert page_address("[data-row] >> text") == ("[data-row]", "text", "")
        assert page_address("[data-row] >> count") == ("[data-row]", "count", "")
        assert page_address("[data-row] >> attr:data-note") == (
            "[data-row]",
            "attr",
            "data-note",
        )

    def test_a_chained_selector_keeps_its_own_chain(self):
        """Split from the right: `>>` is Playwright's own engine-chaining
        operator, so only the last one can be the read."""
        selector, read, _ = page_address("css=li >> text=Pickup >> attr:data-note")
        assert selector == "css=li >> text=Pickup"
        assert read == "attr"

    def test_an_address_with_no_read_names_the_three(self):
        with pytest.raises(DriveError, match="names no read") as caught:
            page_address("[data-row]")
        assert "attr:<name>" in str(caught.value) and "count" in str(caught.value)

    def test_an_unknown_read_is_not_invented(self):
        with pytest.raises(DriveError, match="not something a page offers"):
            page_address("[data-row] >> innerHTML")

    def test_an_empty_attribute_name_is_not_a_read(self):
        with pytest.raises(DriveError, match="not something a page offers"):
            page_address("[data-row] >> attr:")

    def test_a_body_path_is_sent_to_the_http_step(self):
        with pytest.raises(DriveError, match="has no response body"):
            page_address("$.notes[0].id")


class TestReadingTheValue:
    def test_text_is_what_a_reader_sees_not_how_the_markup_is_indented(self):
        value, witness = _read_page(_Page(ROWS), "[data-row='1'] >> text", "s", "row")
        assert value == "Pickup times"
        assert witness == {
            "selector": "[data-row='1']",
            "read": "text",
            "value": "Pickup times",
        }

    def test_an_attribute_is_read_verbatim_and_named_in_the_witness(self):
        value, witness = _read_page(
            _Page(ROWS), "[data-row='1'] >> attr:data-note", "s", "note"
        )
        assert value == "n-1"
        assert witness["read"] == "attr:data-note"

    def test_a_count_is_the_number_matched(self):
        value, _ = _read_page(_Page(ROWS), "[data-row] >> count", "s", "rows")
        assert value == "2"

    def test_nothing_matching_names_the_selector_and_the_variable(self):
        with pytest.raises(DriveError, match="nothing matches '\\[data-gone\\]'") as e:
            _read_page(_Page(ROWS), "[data-gone] >> text", "read_the_page", "total")
        assert "{total}" in str(e.value)

    def test_a_missing_attribute_is_not_an_empty_value(self):
        """An absent attribute read as "" would make a comparison against
        another absent one hold, which is the vacuous pass the whole
        feature exists to avoid."""
        with pytest.raises(DriveError, match="carries no 'data-token' attribute"):
            _read_page(_Page(ROWS), "[data-row='1'] >> attr:data-token", "s", "token")


class TestSavingFromThePage:
    def test_two_rows_reach_the_namespace_assert_compares(self):
        """The relational claim #176 is about: the exposure names no value,
        and the build stays free to distinguish the rows however it likes."""
        ctx = Context()
        step = {
            "name": "read_both_rows",
            "save": {
                "row_a": "[data-row='1'] >> attr:data-note",
                "row_b": "[data-row='2'] >> attr:data-note",
            },
        }
        saved = _save_from_page(step, ctx, _Page(ROWS), {})
        assert ctx.values == {"row_a": "n-1", "row_b": "n-2"}
        assert set(saved) == {"row_a", "row_b"}

    def test_an_address_is_interpolated_like_any_other(self):
        ctx = Context({"n": "1"})
        step = {"name": "read", "save": {"row": "[data-row='{n}'] >> text"}}
        _save_from_page(step, ctx, _Page(ROWS), {})
        assert ctx.values["row"] == "Pickup times"

    def test_a_count_needs_something_that_settled_the_page(self):
        step = {"name": "count_the_rows", "save": {"rows": "[data-row] >> count"}}
        with pytest.raises(DriveError, match="a count does not wait"):
            _save_from_page(step, Context(), _Page(ROWS), {})

    def test_a_count_beside_a_settling_expectation_is_allowed(self):
        ctx = Context()
        step = {"name": "count_the_rows", "save": {"rows": "[data-row] >> count"}}
        _save_from_page(step, ctx, _Page(ROWS), {"selector_visible": "[data-rows]"})
        assert ctx.values["rows"] == "2"

    def test_a_text_read_needs_nothing_of_the_kind(self):
        """A text or attribute read waits for its element and refuses when
        none arrives, so it cannot pass vacuously the way a count can."""
        ctx = Context()
        step = {"name": "read", "save": {"row": "[data-row='1'] >> text"}}
        _save_from_page(step, ctx, _Page(ROWS), {})
        assert ctx.values["row"] == "Pickup times"


class _Capture:
    def __init__(self):
        self.logged: dict[str, dict] = {}

    def log(self, step, data):
        self.logged[step] = data

    def screenshot(self, page, name, full_page=False):
        pass


class _Session:
    geometry = "screenshot"

    def __init__(self, page):
        self.page = page


class TestThroughTheStep:
    def test_the_saved_values_are_their_own_record(self):
        ctx, capture = Context(), _Capture()
        step = {
            "name": "read_the_rows",
            "selector": "[data-row='1']",
            "expect": {"selector_visible": "[data-row='1']"},
            "save": {"row_a": "[data-row='1'] >> attr:data-note"},
        }
        page = _Page(ROWS)
        detail = _run_browser_step(step, "click", ctx, capture, _Session(page))
        assert detail is None
        assert capture.logged["read_the_rows.saved"]["row_a"]["value"] == "n-1"

    def test_a_failed_expectation_saves_nothing(self):
        """The #137 ordering, and here it is also what settles the page."""
        ctx, capture = Context(), _Capture()
        step = {
            "name": "read_the_rows",
            "selector": "[data-row='1']",
            "expect": {"selector_visible": "[data-gone]"},
            "save": {"row_a": "[data-row='1'] >> attr:data-note"},
        }
        detail = _run_browser_step(step, "click", ctx, capture, _Session(_Page(ROWS)))
        assert detail is not None
        assert ctx.values == {}
        assert "read_the_rows.saved" not in capture.logged
