"""Drive-scripts 1.5: unfollowed redirects, Location witnesses, and http
steps that borrow the browser's session."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import darkroom.run as run_module
from darkroom.capture import EvidenceCapture
from darkroom.drive import Context, DriveError, _evaluate_expect, _run_http_step
from darkroom.producer import CaptureContext
from darkroom.producers.http import HTTPTranscriptProducer
from darkroom.run import EvidenceRun


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _respond(self, status, body: bytes, headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/locked":
            self._respond(303, b"", {"Location": "/signin?next=/locked"})
        elif self.path.startswith("/signin"):
            self._respond(200, b"sign in here")
        elif self.path == "/whoami":
            cookie = self.headers.get("Cookie", "")
            self._respond(200, json.dumps({"cookie": cookie}).encode())
        elif self.path == "/notes":
            self._respond(200, json.dumps([{"id": "note-1"}]).encode())
        elif self.path == "/refused":
            self._respond(400, json.dumps({"code": "NOTE102"}).encode())
        elif self.path == "/empty":
            self._respond(200, b"")
        elif self.path == "/cached":
            self._respond(
                200,
                b"a note",
                {"ETag": '"n-7"', "Cache-Control": "max-age=600"},
            )
        elif self.path == "/signed-in":
            self._respond(200, b"welcome", {"Set-Cookie": "sid=secret; HttpOnly"})
        else:
            self._respond(404, b"")

    def do_OPTIONS(self):
        self._respond(
            204,
            b"",
            {
                "Access-Control-Allow-Origin": "https://relay.example",
                "Access-Control-Allow-Methods": "GET, POST",
                "Access-Control-Allow-Headers": "content-type",
            },
        )


@pytest.fixture(scope="module")
def server_url():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def _transcript(tmp_path, url, **kwargs):
    ctx = CaptureContext(scenario="s", step="step", run_dir=tmp_path, step_count=1)
    item = HTTPTranscriptProducer().capture(ctx, url=url, **kwargs)
    return json.loads((tmp_path / item.path).read_text())


class TestFollowRedirects:
    def test_followed_by_default(self, tmp_path, server_url):
        transcript = _transcript(tmp_path, f"{server_url}/locked")
        assert transcript["response"]["status"] == 200
        assert transcript["request"]["follow_redirects"] is True

    def test_unfollowed_records_the_3xx_and_location(self, tmp_path, server_url):
        transcript = _transcript(
            tmp_path, f"{server_url}/locked", follow_redirects=False
        )
        assert transcript["response"]["status"] == 303
        assert transcript["response"]["headers"]["Location"] == "/signin?next=/locked"
        assert transcript["request"]["follow_redirects"] is False


class TestLocationWitness:
    def test_location_is_found_and_matched(self):
        transcript = {"response": {"status": 303, "headers": {"location": "/signin"}}}
        detail, found = _evaluate_expect(
            {"status": 303, "location_contains": "/signin"}, transcript
        )
        assert detail is None
        assert found == {"status": 303, "location": "/signin"}

    def test_missing_location_fails_with_none_recorded(self):
        transcript = {"response": {"status": 200, "headers": {}}}
        detail, found = _evaluate_expect({"location_contains": "/signin"}, transcript)
        assert "got None" in detail
        assert found == {"location": None}


class _FakeContext:
    def __init__(self, cookies):
        self._cookies = cookies
        self.asked = []

    def cookies(self, urls):
        self.asked.append(urls)
        return self._cookies


class _FakeBrowser:
    def __init__(self, cookies):
        self.context = _FakeContext(cookies)


@pytest.fixture
def capture(monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_MODE", "1")
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path))
    run_module._current_run = EvidenceRun(run_id="seams")
    try:
        yield EvidenceCapture("seams")
    finally:
        run_module._current_run = None


class TestBrowserSession:
    def test_sends_the_browser_cookies(self, capture, server_url):
        browser = _FakeBrowser(
            [{"name": "session", "value": "abc"}, {"name": "theme", "value": "ember"}]
        )
        step = {"name": "whoami", "url": f"{server_url}/whoami", "session": "browser"}
        transcript, failure = _run_http_step(step, Context(), capture, browser)
        assert failure is None
        assert json.loads(transcript["response"]["body"])["cookie"] == (
            "session=abc; theme=ember"
        )
        assert browser.context.asked == [[f"{server_url}/whoami"]]

    def test_explicit_cookie_header_wins(self, capture, server_url):
        browser = _FakeBrowser([{"name": "session", "value": "abc"}])
        step = {
            "name": "whoami",
            "url": f"{server_url}/whoami",
            "session": "browser",
            "headers": {"Cookie": "session=mine"},
        }
        transcript, _ = _run_http_step(step, Context(), capture, browser)
        assert json.loads(transcript["response"]["body"])["cookie"] == "session=mine"

    def test_no_browser_is_an_authoring_error(self, capture, server_url):
        step = {"name": "whoami", "url": f"{server_url}/whoami", "session": "browser"}
        with pytest.raises(DriveError, match="no browser"):
            _run_http_step(step, Context(), capture, None)

    def test_unknown_session_is_refused(self, capture, server_url):
        step = {"name": "whoami", "url": f"{server_url}/whoami", "session": "other"}
        with pytest.raises(DriveError, match='must be "browser"'):
            _run_http_step(step, Context(), capture, _FakeBrowser([]))

    def test_unfollowed_redirect_through_the_step(self, capture, server_url):
        step = {
            "name": "locked",
            "url": f"{server_url}/locked",
            "follow_redirects": False,
            "expect": {"status": 303, "location_contains": "/signin"},
        }
        _, failure = _run_http_step(step, Context(), capture, None)
        assert failure is None


class TestExpectationsAreAnsweredBeforeSaves:
    """#137: a refused request reported as a bad JSONPath, because `save`
    resolved before `expect`. The author wrote the expectation down to be
    told about it."""

    def test_a_refusal_reports_the_status_not_the_path(self, capture, server_url):
        step = {
            "name": "file_a_note",
            "url": f"{server_url}/refused",
            "expect": {"status": 201},
            "save": {"note_id": "$.[0].id"},
        }
        _, failure = _run_http_step(step, Context(), capture, None)
        assert "201" in failure and "400" in failure
        assert "$.[0].id" not in failure

    def test_a_refusal_leaves_nothing_saved(self, capture, server_url):
        step = {
            "name": "file_a_note",
            "url": f"{server_url}/refused",
            "expect": {"status": 201},
            "save": {"note_id": "$.code"},
        }
        ctx = Context()
        _, failure = _run_http_step(step, ctx, capture, None)
        assert failure is not None
        assert "note_id" not in ctx.values

    def test_a_bodyless_refusal_is_not_a_non_json_response_error(
        self, capture, server_url
    ):
        """The shape #139 ran into: a save against a response that has no
        body at all raised before the status it declared was ever read."""
        step = {
            "name": "ask_what_is_allowed",
            "url": f"{server_url}/empty",
            "expect": {"status": 201},
            "save": {"note_id": "$.id"},
        }
        _, failure = _run_http_step(step, Context(), capture, None)
        assert "201" in failure and "200" in failure

    def test_a_met_expectation_still_saves(self, capture, server_url):
        step = {
            "name": "file_a_note",
            "url": f"{server_url}/notes",
            "expect": {"status": 200},
            "save": {"note_id": "$.[0].id"},
        }
        ctx = Context()
        _, failure = _run_http_step(step, ctx, capture, None)
        assert failure is None
        assert ctx.values["note_id"] == "note-1"

    def test_a_bad_path_against_a_wanted_response_still_raises(
        self, capture, server_url
    ):
        step = {
            "name": "file_a_note",
            "url": f"{server_url}/notes",
            "expect": {"status": 200},
            "save": {"note_id": "$.[0].archived_at"},
        }
        with pytest.raises(DriveError, match="not found in response body"):
            _run_http_step(step, Context(), capture, None)


class TestHeaderClaimsThroughTheStep:
    """#139 end to end: the claim a CORS preflight is actually about, and
    an envelope value a later step can use."""

    def test_the_preflight_claim_holds_against_a_real_response(
        self, capture, server_url
    ):
        """Before this, the only gateable thing was the status -- and 204
        is an implementation detail a builder spent two iterations
        producing, for a gate that said nothing about whether a browser
        would send the request."""
        step = {
            "name": "permission_names_the_storefront",
            "url": f"{server_url}/anything",
            "method": "OPTIONS",
            "expect": {
                "status_in": [200, 204],
                "headers": {
                    "access-control-allow-origin": "https://relay.example"
                },
                "headers_contain": {"access-control-allow-methods": "POST"},
            },
        }
        _, failure = _run_http_step(step, Context(), capture, None)
        assert failure is None

    def test_a_wildcard_origin_is_caught(self, capture, server_url):
        step = {
            "name": "permission_names_the_storefront",
            "url": f"{server_url}/anything",
            "method": "OPTIONS",
            "expect": {"headers": {"access-control-allow-origin": "*"}},
        }
        _, failure = _run_http_step(step, Context(), capture, None)
        assert "https://relay.example" in failure

    def test_a_header_reaches_a_later_step(self, capture, server_url):
        step = {
            "name": "read_a_note",
            "url": f"{server_url}/cached",
            "expect": {"status": 200},
            "save_headers": {"note_etag": "etag"},
        }
        ctx = Context()
        _, failure = _run_http_step(step, ctx, capture, None)
        assert failure is None
        assert ctx.values["note_etag"] == '"n-7"'

    def test_a_failed_expectation_saves_no_header_either(self, capture, server_url):
        """The #137 ordering holds for the envelope table too."""
        step = {
            "name": "read_a_note",
            "url": f"{server_url}/cached",
            "expect": {"status": 404},
            "save_headers": {"note_etag": "etag"},
        }
        ctx = Context()
        _, failure = _run_http_step(step, ctx, capture, None)
        assert failure is not None
        assert "note_etag" not in ctx.values

    def test_an_absent_header_names_itself(self, capture, server_url):
        step = {
            "name": "read_a_note",
            "url": f"{server_url}/notes",
            "expect": {"status": 200},
            "save_headers": {"note_etag": "etag"},
        }
        with pytest.raises(DriveError, match="carries no 'etag' header"):
            _run_http_step(step, Context(), capture, None)

    def test_a_credential_is_never_carried_into_a_later_step(
        self, capture, server_url
    ):
        """A saved value is interpolated into later commands, which are
        themselves captured as evidence -- so saving a redacted header
        would reintroduce the credential the transcript took out."""
        step = {
            "name": "sign_in",
            "url": f"{server_url}/signed-in",
            "expect": {"status": 200},
            "save_headers": {"session": "set-cookie"},
        }
        ctx = Context()
        with pytest.raises(DriveError, match="redacted in every transcript"):
            _run_http_step(step, ctx, capture, None)
        assert "session" not in ctx.values
