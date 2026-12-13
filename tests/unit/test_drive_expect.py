"""Expectation witnesses (drive-scripts 1.4) and the raw http body."""

import pytest

from darkroom.drive import (
    DriveError,
    _evaluate_browser_expect,
    _evaluate_expect,
    _http_request_body,
)


class TestExpectWitness:
    def test_records_what_it_found(self):
        transcript = {"response": {"status": 201, "body": '{"id": 7}'}}
        detail, found = _evaluate_expect(
            {"status": 201, "body_contains": '"id"'}, transcript
        )
        assert detail is None
        assert found == {"status": 201, "body_contains": True}

    def test_failure_detail_and_found_agree(self):
        transcript = {"response": {"status": 404, "body": "nope"}}
        detail, found = _evaluate_expect({"status": 200}, transcript)
        assert detail == "expected status 200, got 404"
        assert found == {"status": 404}

    def test_command_exit_code_is_recorded(self):
        transcript = {"exit_code": 1, "stdout": "x"}
        detail, found = _evaluate_expect({"exit_code": 0}, transcript)
        assert detail is not None
        assert found == {"exit_code": 1}

    def test_body_miss_is_recorded_false(self):
        transcript = {"response": {"status": 200, "body": "hello"}}
        detail, found = _evaluate_expect({"body_contains": "bye"}, transcript)
        assert "does not contain" in detail
        assert found == {"body_contains": False}


class _Page:
    """The slice of a Playwright page the browser evaluator touches."""

    def __init__(
        self, title="t", url="http://x/a", content="<b>hi</b>", visible=True, matches=1
    ):
        self._title, self.url, self._content, self._visible = title, url, content, visible
        self._matches = matches

    def title(self):
        return self._title

    def content(self):
        return self._content

    def wait_for_timeout(self, ms):
        pass

    def locator(self, selector):
        page = self

        class _First:
            def wait_for(self, state, timeout):
                if not page._visible:
                    raise RuntimeError("not visible")

        class _Locator:
            first = _First()

            def count(self):
                return page._matches

        return _Locator()


class TestBrowserExpectWitness:
    def test_records_title_url_body_and_selector(self):
        page = _Page(title="relay", url="http://x/me", content='<div data-note-id="1">')
        detail, found = _evaluate_browser_expect(
            {
                "title_contains": "rel",
                "url_contains": "/me",
                "body_contains": 'data-note-id="1"',
                "selector_visible": "#x",
            },
            page,
            200,
        )
        assert detail is None
        assert found == {
            "title": "relay",
            "url": "http://x/me",
            "body_contains": True,
            "selector_visible": True,
        }

    def test_missing_selector_is_recorded_false(self):
        detail, found = _evaluate_browser_expect(
            {"selector_visible": "#gone"}, _Page(visible=False), None
        )
        assert "not visible" in detail
        assert found == {"selector_visible": False}

    def test_status_mismatch_stops_early(self):
        detail, found = _evaluate_browser_expect(
            {"status": 200, "title_contains": "x"}, _Page(), 500
        )
        assert detail == "expected status 200, got 500"
        assert found == {"status": 500}

    def test_a_probe_mid_navigation_is_not_yet_not_failure(self):
        # a click that triggers a redirect: page.content() and page.title()
        # raise while the navigation is between start and commit, then the
        # destination settles and the expectation is met
        class _Navigating(_Page):
            def __init__(self):
                super().__init__(title="Relay Notes", content="try again")
                self.polls = 0

            def _mid_navigation(self):
                self.polls += 1
                if self.polls <= 2:
                    raise RuntimeError(
                        "Page.content: Unable to retrieve content because the "
                        "page is navigating and changing the content."
                    )

            def content(self):
                self._mid_navigation()
                return self._content

            def title(self):
                self._mid_navigation()
                return self._title

        page = _Navigating()
        detail, found = _evaluate_browser_expect(
            {"body_contains": "try again", "selector_visible": "#x"}, page, None
        )
        assert detail is None
        assert found == {"body_contains": True, "selector_visible": True}

        page = _Navigating()
        detail, found = _evaluate_browser_expect({"title_contains": "Relay"}, page, None)
        assert detail is None and found == {"title": "Relay Notes"}


class TestAbsence:
    """#140: every expectation asserted that something *is* so, and the sharp
    half of a great many scenarios is a negative — a refusal that stored
    nothing, a revoked session that can no longer read the thing."""

    def test_a_transcript_body_can_be_required_to_lack_something(self):
        transcript = {"response": {"status": 200, "body": "two rows"}}
        detail, found = _evaluate_expect(
            {"status": 200, "body_lacks": "nobody@example.test"}, transcript
        )
        assert detail is None
        # the needle travels in the witness: an absence whose record does
        # not say what was looked for is an absence of evidence
        assert found["body_lacks"] == {
            "needle": "nobody@example.test", "absent": True
        }

    def test_a_present_needle_fails_and_is_recorded(self):
        transcript = {"response": {"status": 200, "body": "nobody@example.test"}}
        detail, found = _evaluate_expect(
            {"body_lacks": "nobody@example.test"}, transcript
        )
        assert "which it must not" in detail
        assert found["body_lacks"]["absent"] is False

    def test_command_stdout_is_the_body_too(self):
        detail, _ = _evaluate_expect(
            {"body_lacks": "Traceback"}, {"exit_code": 0, "stdout": "Traceback (most"}
        )
        assert detail is not None

    def test_selector_absent_needs_a_live_page(self):
        with pytest.raises(DriveError, match="selector_absent needs a live page"):
            _evaluate_expect({"selector_absent": "#x"}, {"response": {"status": 200}})

    def test_a_selector_matching_nothing_is_absent(self):
        page = _Page(content="<ul id='rows'></ul>", matches=0)
        detail, found = _evaluate_browser_expect(
            {"selector_visible": "#rows", "selector_absent": "#rows li"}, page, None
        )
        assert detail is None
        assert found["selector_absent"] == {"selector": "#rows li", "matched": 0}

    def test_a_selector_that_matches_fails_with_its_count(self):
        page = _Page(matches=2)
        detail, found = _evaluate_browser_expect(
            {"selector_visible": "#rows", "selector_absent": "#rows li"}, page, None
        )
        assert "matches 2 element(s)" in detail
        assert found["selector_absent"]["matched"] == 2

    def test_absence_alone_is_refused_rather_than_passed(self):
        # nothing in the step settles the page, so the absence would be
        # asserted of a page that may not have rendered -- a vacuous pass,
        # which is the one outcome an absence assertion must not have
        with pytest.raises(DriveError, match="settles the page first"):
            _evaluate_browser_expect({"selector_absent": "#rows li"}, _Page(), None)
        with pytest.raises(DriveError, match="settles the page first"):
            _evaluate_browser_expect({"body_lacks": "Traceback"}, _Page(), None)

    def test_a_settling_expectation_of_any_kind_is_enough(self):
        page = _Page(content="<b>hi</b>", matches=0)
        for settling in ({"body_contains": "hi"}, {"url_contains": "/a"}):
            detail, _ = _evaluate_browser_expect(
                {**settling, "selector_absent": "#gone"}, page, None
            )
            assert detail is None

    def test_a_page_body_can_be_required_to_lack_something(self):
        page = _Page(content="<pre>Traceback (most recent call last)</pre>")
        detail, found = _evaluate_browser_expect(
            {"selector_visible": "pre", "body_lacks": "Traceback"}, page, None
        )
        assert "which it must not" in detail
        assert found["body_lacks"]["absent"] is False

    def test_an_earlier_failure_is_not_overtaken_by_the_absence(self):
        # the positives settle the page; if one of them failed there is
        # nothing settled to assert an absence of
        page = _Page(title="other", matches=0)
        detail, found = _evaluate_browser_expect(
            {"title_contains": "expected", "selector_absent": "#gone"}, page, None
        )
        assert "does not contain" in detail
        assert "selector_absent" not in found


class TestHeaderExpectations:
    """#139 (drive-scripts 1.12): the engine captured every response header
    and could assert none of them, so a CORS preflight -- whose whole
    decision is in the headers -- could only be gated on its status code."""

    PREFLIGHT = {
        "response": {
            "status": 204,
            "headers": {
                "Access-Control-Allow-Origin": "https://relay.example",
                "Access-Control-Allow-Methods": "GET, POST",
                "Cache-Control": "max-age=600",
            },
            "body": "",
        }
    }

    def test_an_exact_header_holds_and_the_value_is_the_witness(self):
        detail, found = _evaluate_expect(
            {"headers": {"access-control-allow-origin": "https://relay.example"}},
            self.PREFLIGHT,
        )
        assert detail is None
        assert found["headers"]["access-control-allow-origin"] == {
            "value": "https://relay.example",
            "held": True,
        }

    def test_a_mismatch_reports_what_the_header_said(self):
        detail, found = _evaluate_expect(
            {"headers": {"access-control-allow-origin": "*"}}, self.PREFLIGHT
        )
        assert "to equal '*'" in detail
        assert "https://relay.example" in detail
        assert found["headers"]["access-control-allow-origin"]["held"] is False

    def test_the_substring_form_asks_about_one_element_of_a_list(self):
        detail, _ = _evaluate_expect(
            {"headers_contain": {"access-control-allow-methods": "POST"}},
            self.PREFLIGHT,
        )
        assert detail is None

    def test_an_exact_claim_on_a_list_valued_header_is_not_the_same_claim(self):
        """Why both forms exist: the exact form compares the whole value."""
        detail, _ = _evaluate_expect(
            {"headers": {"access-control-allow-methods": "POST"}}, self.PREFLIGHT
        )
        assert detail is not None

    def test_the_name_matches_whatever_the_server_capitalized(self):
        detail, _ = _evaluate_expect(
            {"headers_contain": {"CACHE-control": "max-age"}}, self.PREFLIGHT
        )
        assert detail is None

    def test_an_absent_header_says_absent_rather_than_mismatched(self):
        detail, found = _evaluate_expect(
            {"headers_contain": {"etag": "abc"}}, self.PREFLIGHT
        )
        assert "which is absent" in detail
        assert found["headers_contain"]["etag"] == {"value": None, "held": False}

    def test_every_asked_name_reaches_the_witness_even_after_a_failure(self):
        detail, found = _evaluate_expect(
            {
                "headers": {
                    "access-control-allow-origin": "*",
                    "cache-control": "max-age=600",
                }
            },
            self.PREFLIGHT,
        )
        assert detail is not None
        assert set(found["headers"]) == {
            "access-control-allow-origin",
            "cache-control",
        }

    def test_a_redacted_header_is_refused_by_name(self):
        """The one claim #139 names that this cannot deliver: set-cookie is
        [REDACTED] in every transcript, so asserting HttpOnly would be
        asserting something about the redaction."""
        with pytest.raises(DriveError, match="redacted in every transcript"):
            _evaluate_expect(
                {"headers_contain": {"Set-Cookie": "HttpOnly"}}, self.PREFLIGHT
            )

    def test_a_command_transcript_has_no_envelope_to_read(self):
        with pytest.raises(DriveError, match="only kind that has one"):
            _evaluate_expect(
                {"headers": {"etag": "x"}}, {"exit_code": 0, "stdout": "etag: x"}
            )

    def test_the_status_is_still_answered_first(self):
        """A header claim does not displace the status the author wrote
        down: #139's own cost was a gate pinned to a status code, and the
        fix must not invert the diagnosis."""
        detail, _ = _evaluate_expect(
            {"status": 200, "headers": {"cache-control": "max-age=600"}},
            self.PREFLIGHT,
        )
        assert detail == "expected status 200, got 204"


class TestHeadersAreNotABrowserClaim:
    def test_a_browser_step_is_sent_to_the_http_step(self):
        with pytest.raises(DriveError, match="navigation's headers are not captured"):
            _evaluate_browser_expect(
                {"headers": {"etag": "x"}}, _Page(), 200
            )


class _Ctx:
    def interpolate(self, s):
        return s.replace("{n}", "42")

    def interpolate_json(self, v):
        return v


class TestHttpBody:
    def test_raw_body_is_verbatim_and_untyped(self):
        headers = {}
        assert _http_request_body({"body": "t={n}.raw"}, _Ctx(), headers) == "t=42.raw"
        assert "Content-Type" not in headers

    def test_json_body_is_serialized_and_typed(self):
        headers = {}
        assert _http_request_body({"json": {"a": 1}}, _Ctx(), headers) == '{"a": 1}'
        assert headers["Content-Type"] == "application/json"

    def test_no_body_when_neither_given(self):
        assert _http_request_body({"name": "s"}, _Ctx(), {}) is None

    def test_both_is_an_error(self):
        with pytest.raises(DriveError, match="json or body, not both"):
            _http_request_body({"name": "s", "json": {}, "body": "x"}, _Ctx(), {})
