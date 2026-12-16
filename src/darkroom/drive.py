"""The drive engine: the exam as data, executed against a black box.

A drive script is a declarative step sequence per scenario. The engine
boots the system under test via the adapter's ``serve`` command (fresh
process per scenario — hermetic state), executes the steps, and captures
every exchange through the existing producers, so a drive run yields an
ordinary evidence manifest. The tenant contains no harness: the engine
is this package, the scripts are operator-side data.

Step kinds:
    http     request via the HTTP transcript producer; ``expect`` checks
             (status / status_in / body_contains / body_lacks), ``save``
             extracts dot-path values from the JSON response body
    command  run an argv/string via the command transcript producer
    keygen   Ed25519 pairs (requires the ``crypto`` extra)
    assert   a simple equality/inequality over interpolated values,
             captured as log evidence
    wait     sleep
    container  stop/start/pause/unpause a declared service (container
             mode only) — failure injection, captured as log evidence
    goto     navigate a real browser page (requires the ``playwright``
             extra + an installed browser); action captured as log
             evidence, ``expect`` adds title_contains / body_contains /
             url_contains / selector_visible over the live page, the two
             absence forms (body_lacks / selector_absent, which do not
             wait and need a settling expectation beside them), and the
             geometric invariants (no_page_overflow / within_viewport /
             nothing_clipped / no_overlap / min_gap / max_lines) over
             its layout, and ``save`` reads a value off the page
             (``<selector> >> text`` / ``>> attr:<name>`` / ``>> count``)
             into the namespace an http ``save`` writes
    click    click a selector on the current page
    fill     fill form fields ({selector = value} table)
    screenshot  capture the current page via the screenshot producer

A scenario containing browser steps gets one browser session (fresh
per scenario, like the server): pages navigate against ``{base_url}``.
An http step with ``session = "browser"`` sends that session's cookies,
acting as whoever the browser signed in; ``follow_redirects = false``
records a 3xx itself (status, Location) instead of what it led to.

The ``[browser]`` table also carries ``push`` — the Push API stub
(``pushstub``), which lets a notifying tenant be driven without a
product-side bridge, and publishes ``{push.endpoint}``,
``{push.p256dh}``, ``{push.auth}``, and ``{push.private}``.

The geometric expectations are opt-in per step and browser-only: they
assert where things are rather than what a page says, which is a fact
the harness can measure instead of a judgment it has to buy. They are
only as meaningful as the width they run at, so a scenario asserting
layout declares ``[browser] viewport``. Enforcement stays narrow;
*capture* is broad — every screenshot step also records a geometry
survey as ordinary log evidence, asserting nothing, so there is data on
what these checks would say about pages nobody considers broken
(``[browser] geometry`` tunes or silences it).

Interpolation: ``{name}`` from saved values, ``{base_url}``,
``{keys.<n>.public}``, and the call form ``{sign(keys.<n>, <var>)}``.
A step whose ``expect`` fails stops its scenario (later steps skipped);
evidence captured before the check is kept — a failing scenario is still
judgeable, which is the point. Its expectations are answered before its
``save`` extractions, so a refused request reports as the refusal it was
and not as a path missing from the error body.

What a ``save`` reads follows from the kind of step it sits on, which is
why both forms keep their own address syntax: an http step has a JSON
body and addresses it with ``$.``, a browser step has a rendered page and
addresses it with a selector. Saved values share one namespace whatever
read them, so the ``assert`` step compares a figure off a page with one
out of a response without knowing which was which.
"""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

if sys.version_info >= (3, 11):
    pass
else:  # pragma: no cover - exercised only on 3.10
    pass

from darkroom.adapter import ProjectAdapter
from darkroom.capture import EvidenceCapture
from darkroom.environ import scrubbed_environment
from darkroom.producers.http import REDACTED_HEADERS
from darkroom.pushstub import drive_values as push_drive_values
from darkroom.pushstub import resolve_options as resolve_push_options


class DriveError(Exception):
    pass


@dataclass
class StepResult:
    """What became of one step.

    ``status`` is three-valued because a run that continues past a failure
    produces steps that genuinely could not mean anything -- a request needing
    an id the failed step never saved, a click on a page a failed navigation
    never reached. Reporting those as failures would hand a builder a cascade
    of consequences dressed up as separate defects, which is worse than
    reporting nothing: it spends an iteration on four symptoms of one cause.
    """

    name: str
    kind: str
    ok: bool
    detail: str = ""
    status: str = ""  # "passed" | "failed" | "skipped"
    skipped_because: str = ""

    def __post_init__(self) -> None:
        if not self.status:
            self.status = "passed" if self.ok else "failed"

    @property
    def skipped(self) -> bool:
        return self.status == "skipped"


@dataclass
class ScenarioResult:
    scenario: str
    steps: list[StepResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Green means every step passed.

        A skipped step is not a pass. Continuing past a failure changes what
        gets reported, never what gates -- otherwise this buys builder
        throughput by weakening the thing the whole engine exists to be.
        """
        return all(s.status == "passed" for s in self.steps)

    @property
    def failed(self) -> list[StepResult]:
        return [s for s in self.steps if s.status == "failed"]

    @property
    def skipped(self) -> list[StepResult]:
        return [s for s in self.steps if s.status == "skipped"]


@dataclass
class DriveReport:
    results: list[ScenarioResult] = field(default_factory=list)
    selection: str = "all"  # how the scenarios were chosen, named in the harness log

    @property
    def ok(self) -> bool:
        return bool(self.results) and all(r.ok for r in self.results)


# --- interpolation --------------------------------------------------------

_SIGN_CALL = re.compile(r"\{sign\(\s*([A-Za-z0-9_.]+)\s*,\s*([A-Za-z0-9_.]+)\s*\)\}")
_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_.]+)\}")


class Context:
    def __init__(self, values: dict[str, str] | None = None):
        self.values: dict[str, str] = dict(values or {})
        self.private_keys: dict[str, object] = {}
        # Which steps passed, so a step may declare `requires` for a
        # dependency the engine cannot infer from placeholders or page state.
        self.passed_steps: set[str] = set()

    def interpolate(self, text: str) -> str:
        # {{ and }} are literal-brace escapes, so shell fragments like
        # curl's %{http_code} can be written %{{http_code}} — resolved
        # after placeholder substitution
        text = text.replace("{{", "\x00").replace("}}", "\x01")

        def _sign(match: re.Match) -> str:
            key_ref, var = match.group(1), match.group(2)
            private = self.private_keys.get(key_ref)
            if private is None:
                raise DriveError(f"no key '{key_ref}' generated before sign()")
            payload = self.lookup(var).encode()
            import base64

            return base64.b64encode(private.sign(payload)).decode()

        text = _SIGN_CALL.sub(_sign, text)

        def _value(match: re.Match) -> str:
            return self.lookup(match.group(1))

        text = _PLACEHOLDER.sub(_value, text)
        return text.replace("\x00", "{").replace("\x01", "}")

    def lookup(self, name: str) -> str:
        if name not in self.values:
            raise DriveError(f"unknown placeholder '{{{name}}}'")
        return self.values[name]

    def interpolate_json(self, value):
        if isinstance(value, str):
            return self.interpolate(value)
        if isinstance(value, dict):
            return {k: self.interpolate_json(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.interpolate_json(v) for v in value]
        return value


def _placeholders_in(value) -> set[str]:
    """Every ``{name}`` a step would need resolved, anywhere in its fields."""
    found: set[str] = set()
    if isinstance(value, str):
        text = value.replace("{{", "\x00").replace("}}", "\x01")
        found.update(_PLACEHOLDER.findall(text))
    elif isinstance(value, dict):
        for item in value.values():
            found |= _placeholders_in(item)
    elif isinstance(value, list):
        for item in value:
            found |= _placeholders_in(item)
    return found


def _saves_of(step: dict) -> set[str]:
    return set((step.get("save") or {}).keys()) | set(
        (step.get("save_headers") or {}).keys()
    )


def _why_this_cannot_run(
    step: dict, ctx: Context, browser_lost: bool, produced_by: dict[str, str]
) -> str:
    """Why continuing to this step would produce a misleading failure.

    Returns a reason to skip, or "" to run it. Only two dependencies are
    inferable from what the engine already holds, and both are real:

    A step that interpolates a value no earlier step managed to save has
    nothing to act on -- running it reports an unknown placeholder, which
    reads as an authoring defect rather than as the consequence of the
    failure above it.

    A browser step after a failed navigation acts on whatever page happened
    to be loaded, so its expectations fail for the wrong reason. A failed
    click or fill does not lose the page, so those do not poison what
    follows; only navigation does, and the next successful goto clears it.

    Anything the engine cannot infer is the author's to declare with
    ``requires``.
    """
    wanted = _placeholders_in({k: v for k, v in step.items() if k != "name"})
    missing = sorted(
        name for name in wanted if name not in ctx.values and name in produced_by
    )
    if missing:
        owners = sorted({produced_by[name] for name in missing})
        return "needs " + ", ".join(f"{{{m}}}" for m in missing) + " from " + ", ".join(owners)

    if browser_lost and step.get("kind") in BROWSER_STEP_KINDS and step.get("kind") != "goto":
        return "the page a failed navigation never reached"

    for required in step.get("requires", []) or []:
        if required not in ctx.passed_steps:
            return f"declared to require {required}, which did not pass"

    return ""


_PATH_SEGMENT = re.compile(r"^([^\[\]]*)((?:\[-?\d+\])*)$")


def _dot_path(payload, path: str):
    """Walk ``$.field.sub`` into a JSON body; a segment may carry array
    indexes, ``$.items[0].id`` or ``$.receipts[-1].who`` (drive-scripts 1.7)."""
    if not path.startswith("$."):
        page_form = (
            " -- that addresses a rendered page, which only a browser step has"
            if ">>" in path
            else ""
        )
        raise DriveError(
            f"save paths use '$.field.sub' form, got '{path}'{page_form}"
        )
    current = payload
    for segment in path[2:].split("."):
        match = _PATH_SEGMENT.match(segment)
        if match is None:
            raise DriveError(f"path '{path}' has a malformed segment '{segment}'")
        key, indexes = match.group(1), match.group(2)
        if key:
            if not isinstance(current, dict) or key not in current:
                raise DriveError(f"path '{path}' not found in response body")
            current = current[key]
        for index in re.findall(r"\[(-?\d+)\]", indexes):
            position = int(index)
            if not isinstance(current, list) or not -len(current) <= position < len(current):
                raise DriveError(f"path '{path}' not found in response body")
            current = current[position]
    return current


# --- step execution -------------------------------------------------------

def _evaluate_expect(expect: dict, transcript: dict) -> tuple[str | None, dict]:
    """Evaluate expectations over a transcript: (failure detail or None,
    what was found for each checked key). The found table is the witness —
    an enforced check the judge cannot see is not evidence."""
    if "selector_absent" in expect:
        raise DriveError(
            "selector_absent needs a live page: give it to a browser step "
            "(goto, click, fill, screenshot). A transcript has no selectors, "
            "so body_lacks is the absence an http or command step can assert"
        )
    misapplied = [key for key in GEOMETRIC_EXPECTATIONS if key in expect]
    if misapplied:
        # geometry needs a live page to measure; silently ignoring the key
        # would be the vacuous pass the spec forbids, so refuse loudly
        raise DriveError(
            f"{sorted(misapplied)} are geometric expectations and need a live "
            "page: give them to a browser step (goto, click, fill, screenshot)"
        )
    misplaced = [key for key in HEADER_EXPECTATIONS if key in expect]
    if misplaced and "response" not in transcript:
        # a command's stdout is not a response: there is no envelope to
        # read, and silently finding nothing would fail for the wrong
        # reason -- as location_contains does on a command step today
        raise DriveError(
            f"{sorted(misplaced)} read a response envelope, and an http step "
            "is the only kind that has one: a command's stdout is not a "
            "response. Ask the http step that made the request, or match a "
            "dumped header with body_contains"
        )
    response = transcript.get("response", transcript)
    status = response.get("status", transcript.get("exit_code"))
    found: dict = {}
    if "status" in expect or "status_in" in expect:
        found["status"] = status
    if "status" in expect and status != expect["status"]:
        return f"expected status {expect['status']}, got {status}", found
    if "status_in" in expect and status not in expect["status_in"]:
        return f"expected status in {expect['status_in']}, got {status}", found
    if "exit_code" in expect:
        found["exit_code"] = transcript.get("exit_code")
        if transcript.get("exit_code") != expect["exit_code"]:
            return (
                f"expected exit_code {expect['exit_code']}, got {transcript.get('exit_code')}",
                found,
            )
    detail = _evaluate_headers(expect, response.get("headers", {}), found)
    if detail is not None:
        return detail, found
    if "body_contains" in expect:
        body = response.get("body", transcript.get("stdout", ""))
        found["body_contains"] = expect["body_contains"] in body
        if not found["body_contains"]:
            return f"body does not contain '{expect['body_contains']}'", found
    if "body_lacks" in expect:
        body = response.get("body", transcript.get("stdout", ""))
        needle = expect["body_lacks"]
        absent = needle not in body
        # the needle travels in the witness: an absence whose record does
        # not say what was searched for is an absence of evidence
        found["body_lacks"] = {"needle": needle, "absent": absent}
        if not absent:
            return f"body contains '{needle}', which it must not", found
    if "location_contains" in expect:
        location = _header(response.get("headers", {}), "location")
        found["location"] = location
        if location is None or expect["location_contains"] not in location:
            return (
                f"expected Location containing '{expect['location_contains']}', "
                f"got {location!r}",
                found,
            )
    return None, found


def _header(headers: dict, name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return None


def _refuse_redacted(name: str, what: str) -> None:
    """A redacted header carries a credential, and the transcript holds
    ``[REDACTED]`` in its place, so a claim about its value would be a
    claim about the redaction. Refused by name rather than compared, so
    the failure says what is wrong instead of reporting a mismatch
    against a placeholder."""
    if str(name).lower() in REDACTED_HEADERS:
        raise DriveError(
            f"'{name}' is redacted in every transcript, so {what}: "
            "credentials must never develop into evidence. Assert what the "
            "header causes instead -- the request it lets through, or the "
            "one it does not"
        )


def _evaluate_headers(expect: dict, headers: dict, found: dict) -> str | None:
    """Assert response headers, exactly (``headers``) or by substring
    (``headers_contain``). Names match case-insensitively, which is the
    only casing rule HTTP guarantees; a list-valued header is usually
    asked about one element at a time, which is what the substring form
    is for.

    The witness carries each name's value, so the assertion is a
    value-witness rather than a green step name -- a judge reading the
    record sees what the header said, not merely that something was
    checked."""
    for key in HEADER_EXPECTATIONS:
        if key not in expect:
            continue
        exact = key == "headers"
        witness: dict = {}
        detail: str | None = None
        for name, wanted in expect[key].items():
            _refuse_redacted(name, "it cannot be asserted")
            value = _header(headers, str(name).lower())
            held = value is not None and (
                value == wanted if exact else str(wanted) in value
            )
            witness[str(name).lower()] = {"value": value, "held": held}
            if not held and detail is None:
                detail = (
                    f"expected header '{name}' to "
                    + (f"equal '{wanted}'" if exact else f"contain '{wanted}'")
                    + (f", got {value!r}" if value is not None else ", which is absent")
                )
        found[key] = witness
        if detail is not None:
            return detail
    return None


def _check_expect(expect: dict, transcript: dict) -> str | None:
    """Return a failure detail, or None if all expectations hold."""
    return _evaluate_expect(expect, transcript)[0]


def _log_expect_witness(
    capture: EvidenceCapture, name: str, expect: dict, found: dict, detail: str | None
) -> None:
    """Record what an expectation checked and found (drive-scripts 1.4)."""
    if not expect:
        return
    capture.log(f"{name}.expect", {"expect": expect, "found": found, "ok": detail is None})


def _http_request_body(step: dict, ctx: Context, headers: dict) -> str | None:
    """`json` is serialized (and typed); `body` is sent verbatim, untyped —
    the raw-bytes seam that exact-payload scenarios (webhook HMACs) need."""
    if "json" in step and "body" in step:
        raise DriveError(f"step '{step.get('name')}': give json or body, not both")
    if "json" in step:
        headers.setdefault("Content-Type", "application/json")
        return json.dumps(ctx.interpolate_json(step["json"]))
    if "body" in step:
        return ctx.interpolate(str(step["body"]))
    return None


def _browser_cookie_header(session, url: str) -> str | None:
    """The browser's cookies for ``url``, as one Cookie header — how an http
    step acts as whoever the browser signed in (drive-scripts 1.5)."""
    cookies = session.context.cookies([url])
    if not cookies:
        return None
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def _run_http_step(
    step: dict, ctx: Context, capture: EvidenceCapture, browser=None
) -> tuple[dict, str | None]:
    url = ctx.interpolate(step["url"])
    method = step.get("method", "GET")
    headers = ctx.interpolate_json(step.get("headers", {}))
    body = _http_request_body(step, ctx, headers)
    if step.get("session") == "browser":
        if browser is None:
            raise DriveError(
                f"http step '{step['name']}' asks for the browser session, "
                "but the scenario has no browser"
            )
        if not any(name.lower() == "cookie" for name in headers):
            cookie = _browser_cookie_header(browser, url)
            if cookie is not None:
                headers["Cookie"] = cookie
    elif "session" in step:
        raise DriveError(
            f"http step '{step['name']}': session must be \"browser\" if given"
        )
    path = capture.http(
        step["name"],
        url,
        method=method,
        headers=headers,
        body=body,
        follow_redirects=bool(step.get("follow_redirects", True)),
    )
    transcript = json.loads(Path(path).read_text())

    expect = ctx.interpolate_json(step.get("expect", {}))
    detail, found = _evaluate_expect(expect, transcript)
    _log_expect_witness(capture, step["name"], expect, found, detail)
    if detail is not None:
        # The step's own expectation is what its author wrote down to be told
        # about, so it is answered first. Saving ahead of it reported a
        # refused request as a bad path -- a 400 whose error body has no
        # `$.[0].id` in it fails the save, and the operator is told their
        # path is wrong about a request that never succeeded. A value
        # extracted from a response the author did not ask for is not worth
        # having either: a later step that needed it is skipped naming this
        # step, which is the true cause.
        return transcript, detail

    for var, save_path in step.get("save", {}).items():
        try:
            payload = json.loads(transcript["response"]["body"])
        except (ValueError, KeyError):
            raise DriveError(
                f"step '{step['name']}': cannot save from a non-JSON response"
            ) from None
        ctx.values[var] = str(_dot_path(payload, save_path))
    # The envelope is addressed by its own table rather than by a `$.`
    # path: `$.` means the response body everywhere in the engine, and a
    # path root that sometimes meant the body and sometimes the envelope
    # would be the one syntax an author cannot read off the page.
    for var, name in step.get("save_headers", {}).items():
        _refuse_redacted(name, f"step '{step['name']}' cannot save it")
        value = _header(transcript["response"]["headers"], str(name).lower())
        if value is None:
            raise DriveError(
                f"step '{step['name']}': the response carries no '{name}' header"
            )
        ctx.values[var] = value
    return transcript, detail


def _run_command_step(
    step: dict, ctx: Context, capture: EvidenceCapture
) -> tuple[dict, str | None]:
    raw = step.get("argv", step.get("cmd"))
    if raw is None:
        raise DriveError(f"command step '{step['name']}' needs argv or cmd")
    if isinstance(raw, list):
        argv = [ctx.interpolate(a) for a in raw]
    else:
        argv = ["/bin/sh", "-c", ctx.interpolate(raw)]
    path = capture.command(step["name"], argv)
    transcript = json.loads(Path(path).read_text())
    expect = ctx.interpolate_json(step.get("expect", {}))
    detail, found = _evaluate_expect(expect, transcript)
    _log_expect_witness(capture, step["name"], expect, found, detail)
    return transcript, detail


def _run_keygen_step(step: dict, ctx: Context) -> None:
    try:
        import base64

        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
        )
        from cryptography.hazmat.primitives.serialization import (
            Encoding,
            PublicFormat,
        )
    except ImportError:
        raise DriveError(
            "keygen steps need the crypto extra: pip install 'darkroom-ai[crypto]'"
        ) from None
    for name in step.get("names", []):
        private = Ed25519PrivateKey.generate()
        public = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        ctx.private_keys[f"keys.{name}"] = private
        ctx.values[f"keys.{name}.public"] = base64.b64encode(public).decode()


def _run_assert_step(step: dict, ctx: Context, capture: EvidenceCapture) -> str | None:
    expression = step["that"]
    resolved = ctx.interpolate(expression)
    if "!=" in resolved:
        left, _, right = resolved.partition("!=")
        ok = left.strip() != right.strip()
    elif "==" in resolved:
        left, _, right = resolved.partition("==")
        ok = left.strip() == right.strip()
    else:
        raise DriveError(f"assert step '{step['name']}' needs == or !=")
    capture.log(step["name"], {"assert": expression, "resolved": resolved, "ok": ok})
    return None if ok else f"assertion failed: {resolved}"


# --- browser steps --------------------------------------------------------

BROWSER_STEP_KINDS = ("goto", "click", "fill", "screenshot")


class _BrowserSession:
    """One live browser per scenario — the visual counterpart of _Server.

    With ``record_dir`` set, the context records a screencast; ``stop``
    then returns the finalized video path for evidence registration.
    ``viewport`` sizes the page (phone-width criteria); ``webauthn``
    attaches a CDP virtual authenticator (platform, user-verifying,
    presence auto-simulated) so passkey flows run headlessly; ``prf``
    (default on) gives it the PRF extension, so a passkey can also
    yield per-salt secrets — off, it models an authenticator without
    it, for exams of the fallback road. ``push`` (a configuration from
    :func:`darkroom.pushstub.resolve_options`) installs the Push API
    stub on every document, the same bargain as the authenticator:
    the exam supplies the platform piece the product would otherwise
    need a bridge for. ``geometry`` is the survey mode the scenario's
    browser steps record under (see :func:`_survey_mode`).
    """

    def __init__(
        self,
        record_dir: Path | None = None,
        viewport: dict | None = None,
        webauthn: bool = False,
        prf: bool = True,
        push: dict | None = None,
        geometry: str = "screenshot",
        timeout_ms: float = 10_000,
    ):
        self.geometry = geometry
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise DriveError(
                "browser steps need the playwright extra: "
                "pip install 'darkroom-ai[playwright]' "
                "(then: playwright install chromium)"
            ) from None
        self._playwright = sync_playwright().start()
        try:
            self.browser = self._playwright.chromium.launch(headless=True)
        except Exception as exc:
            self._playwright.stop()
            raise DriveError(
                f"could not launch chromium ({str(exc).splitlines()[0]}); "
                "run: playwright install chromium"
            ) from None
        options: dict = {"record_video_dir": str(record_dir)} if record_dir else {}
        if viewport:
            options["viewport"] = {
                "width": int(viewport.get("width", 1280)),
                "height": int(viewport.get("height", 720)),
            }
        self.context = self.browser.new_context(**options)
        if push:
            # before any page script on every document in the context,
            # so a page reaching for the Push API on load finds it
            from .pushstub import init_script

            self.context.add_init_script(init_script(push))
        self.page = self.context.new_page()
        self.page.set_default_timeout(timeout_ms)
        if webauthn:
            cdp = self.context.new_cdp_session(self.page)
            cdp.send("WebAuthn.enable")
            options = {
                "protocol": "ctap2",
                "transport": "internal",
                "hasResidentKey": True,
                "hasUserVerification": True,
                "isUserVerified": True,
                "automaticPresenceSimulation": True,
            }
            if prf:
                # the PRF extension rides CTAP 2.1's hmac-secret
                options["ctap2Version"] = "ctap2_1"
                options["hasPrf"] = True
            cdp.send("WebAuthn.addVirtualAuthenticator", {"options": options})

    def stop(self) -> Path | None:
        """Tear down; returns the screencast path when recording."""
        video = None
        try:
            video = self.page.video
        except Exception:
            pass
        path: Path | None = None
        try:
            self.context.close()  # finalizes any recording
            if video is not None:
                path = Path(video.path())
        except Exception:
            path = None
        for closing in (self.browser.close, self._playwright.stop):
            try:
                closing()
            except Exception:
                pass
        return path


_EXPECT_WAIT_MS = 5_000


def _wait_until(page, probe) -> bool:
    """Poll a zero-arg probe until true or the shared deadline passes. A
    probe that raises — ``page.content()`` or ``page.title()`` while a
    navigation is between start and commit — counts as not yet, never as
    failure: the redirect a click triggers is what the expectation is
    waiting for."""
    deadline = time.monotonic() + _EXPECT_WAIT_MS / 1000
    while True:
        try:
            if probe():
                return True
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return False
        page.wait_for_timeout(200)


def _settled(read, fallback=""):
    """Read a page property for the witness; mid-navigation, the fallback."""
    try:
        return read()
    except Exception:
        return fallback


# --- geometric expectations (drive-scripts 1.9, 1.10) --------------------
#
# What a page *says* and where anything *is* are different claims, and
# until 1.9 an exposure could only make the first: a gate stayed green on
# a page whose button rendered on top of its heading. Overlap is a fact,
# legibility is a judgment -- so the facts move into the harness, which
# already has the page open in a real browser and can measure, and the
# judgments stay with the judge reading a screenshot.
#
# 1.9 shipped four of these and measurement then showed that the two
# defects which prompted them -- a button crowding a heading, a table
# header flush against the next column -- were *adjacent*, never
# intersecting, so no intersection test could see either. "These must not
# touch" is a different assertion from "these must not intersect", and
# 1.10 adds it (min_gap) alongside a line count (max_lines) for a value
# that has to fit on one line.
#
# Measurement happens in the page (geometry needs the live layout);
# the verdict happens here, in plain functions over boxes, so the rules
# are testable without a browser. Every comparison carries a 1px
# tolerance: subpixel layout rounds, and a check that fires on 0.5px is
# noise, not a defect.

GEOMETRIC_EXPECTATIONS: tuple[str, ...] = (
    "no_page_overflow",
    "within_viewport",
    "nothing_clipped",
    "no_overlap",
    "min_gap",
    "max_lines",
)

#: Expectations that read the response envelope rather than its body.
#: Only an http transcript has one: a command's stdout is not a response,
#: and a browser step records a page rather than the exchange that
#: delivered it. Header names match case-insensitively, the only casing
#: rule HTTP guarantees.
HEADER_EXPECTATIONS: tuple[str, ...] = ("headers", "headers_contain")

#: Expectations that assert something is *not* there. They do not wait:
#: nothing can be waited for to not happen without picking a duration, and
#: whatever duration were picked would become the floor on every run using
#: one. They are evaluated last instead, after the step's other
#: expectations have settled the page.
ABSENCE_EXPECTATIONS: tuple[str, ...] = ("selector_absent", "body_lacks")

#: Expectations that settle a browser page by waiting for it: a step whose
#: only claim is an absence has nothing to settle it, and would pass on a
#: page that had not finished loading. Geometry counts, since it waits for
#: the document's fonts and for the selector to resolve.
SETTLING_EXPECTATIONS: tuple[str, ...] = (
    "title_contains",
    "url_contains",
    "body_contains",
    "selector_visible",
    *GEOMETRIC_EXPECTATIONS,
)

#: The reads a browser ``save`` can make of what its selector matches.
PAGE_READS: tuple[str, ...] = ("text", "attr:<name>", "count")


def page_address(address: str) -> tuple[str, str, str]:
    """Split a browser ``save`` address — ``<selector> >> <read>`` — into
    its selector, its read, and the attribute the read names (empty for
    ``text`` and ``count``).

    The read is named rather than defaulted to text: an element's text and
    its ``data-`` attribute are different values that look alike on a
    rendered page, and a claim that silently read the wrong one of the two
    would be a gate nobody thinks to doubt. Split from the right, so a
    chained selector keeps its own ``>>`` and only the last one is read as
    the read.
    """
    if address.strip().startswith("$."):
        raise DriveError(
            f"save address '{address}' is a response-body path, and a browser "
            "step has no response body: address the page as "
            "'<selector> >> <read>', or ask the http step that fetched it"
        )
    selector, separator, read = address.rpartition(">>")
    selector, read = selector.strip(), read.strip()
    if not separator or not selector:
        raise DriveError(
            f"save address '{address}' names no read: a browser save is "
            f"'<selector> >> <read>', one of {', '.join(PAGE_READS)}"
        )
    if read in ("text", "count"):
        return selector, read, ""
    if read.startswith("attr:") and read[len("attr:"):]:
        return selector, "attr", read[len("attr:"):]
    raise DriveError(
        f"save address '{address}' reads '{read}', which is not something a "
        f"page offers: {', '.join(PAGE_READS)}"
    )


_GEOMETRY_TOLERANCE = 1.0

# The settling rule, and the reason these are repeatable across widths:
# every measurement waits for the document's fonts first. A web font swap
# moves every text box on the page, so a gap or a line count read
# mid-swap is a measurement of a page that never existed -- which is the
# likeliest explanation for a screenshot showing a collision the boxes
# deny. Bounded at 1s, because a font that never arrives must not hang a
# run, and followed by the ordinary poll to the shared deadline.
_FONTS_SETTLED = """
  try {
    if (document.fonts && document.fonts.status !== 'loaded') {
      await Promise.race([
        document.fonts.ready,
        new Promise((resolve) => setTimeout(resolve, 1000)),
      ]);
    }
  } catch (e) { /* no Font Loading API here: nothing to wait for */ }
"""

# Shared page-side readers. ``boxOf`` is one element's border box in
# document coordinates (left/top/right/bottom) and in viewport
# coordinates (view_*), plus the padding box of its nearest clipping
# ancestor; an element with no layout box (display:none, zero-sized) has
# no geometry to assert and reads as null. ``lineRectsOf`` is one rect
# per rendered text fragment, which is how line boxes are counted.
_GEOMETRY_HELPERS = """
  const CLIPS = ['hidden', 'auto', 'scroll'];
  const name = (el, i) => {
    const id = el.id ? '#' + el.id : '';
    const tag = el.tagName.toLowerCase();
    return i === null ? tag + id : tag + id + '[' + i + ']';
  };
  const clipOf = (el) => {
    for (let a = el.parentElement; a; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (CLIPS.includes(s.overflowX) || CLIPS.includes(s.overflowY)) {
        const ar = a.getBoundingClientRect();
        const left = ar.left + a.clientLeft;
        const top = ar.top + a.clientTop;
        return {
          what: name(a, null),
          left: left,
          top: top,
          right: left + a.clientWidth,
          bottom: top + a.clientHeight,
        };
      }
    }
    return null;
  };
  const boxOf = (el, i) => {
    if (!el.getClientRects().length) return null;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return null;
    return {
      what: name(el, i),
      left: r.left + window.scrollX,
      top: r.top + window.scrollY,
      right: r.right + window.scrollX,
      bottom: r.bottom + window.scrollY,
      view_left: r.left,
      view_top: r.top,
      view_right: r.right,
      view_bottom: r.bottom,
      clip: clipOf(el),
    };
  };
  const lineRectsOf = (el) => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const rects = [];
    for (const r of range.getClientRects()) {
      if (r.width <= 0 || r.height <= 0) continue;
      rects.push({ top: r.top, bottom: r.bottom, left: r.left, right: r.right });
    }
    return rects;
  };
"""

# the page's own extent: width against the viewport, height against the
# scrollable document -- an element below the fold is reachable by
# scrolling, one off the side is not
_PAGE_METRICS_JS = (
    "async () => {"
    + _FONTS_SETTLED
    + """
  return {
    scroll_width: document.documentElement.scrollWidth,
    inner_width: window.innerWidth,
    doc_height: Math.max(document.documentElement.scrollHeight, window.innerHeight),
  };
}"""
)

# every rendered element matching the selector, as ``boxOf`` reads it
_ELEMENT_BOXES_JS = (
    "async (selector) => {"
    + _FONTS_SETTLED
    + _GEOMETRY_HELPERS
    + """
  const out = [];
  document.querySelectorAll(selector).forEach((el, i) => {
    const box = boxOf(el, i);
    if (box) out.push(box);
  });
  return out;
}"""
)

# every rendered element matching the selector, with the client rects of
# its text content: how much text it holds and where each fragment of it
# landed, which is what a line count is counted from
_LINE_RECTS_JS = (
    "async (selector) => {"
    + _FONTS_SETTLED
    + _GEOMETRY_HELPERS
    + """
  const out = [];
  document.querySelectorAll(selector).forEach((el, i) => {
    if (!boxOf(el, i)) return;
    out.push({
      what: name(el, i),
      text: (el.textContent || '').trim().length,
      rects: lineRectsOf(el),
    });
  });
  return out;
}"""
)


def _px(value: float) -> str:
    return f"{round(float(value), 1):g}"


def _page_overflows(metrics: dict) -> list[str]:
    """``scrollWidth <= innerWidth + 1``: the weakest of the four, and the
    one that costs nothing — flex and grid shrink rather than overflow, so
    a page can be badly broken with nothing here to see."""
    scroll = float(metrics["scroll_width"])
    inner = float(metrics["inner_width"])
    if scroll <= inner + _GEOMETRY_TOLERANCE:
        return []
    return [
        f"the document is {_px(scroll)}px wide in a {_px(inner)}px viewport "
        f"({_px(scroll - inner)}px over)"
    ]


def _outside_viewport(boxes: list[dict], metrics: dict) -> list[str]:
    """Every box fully inside the viewport's width and the document's
    height. Horizontally the bound is ``innerWidth``, because nothing
    brings an element back from off the side; vertically it is the
    scrollable document, because scrolling reaches below the fold."""
    tol = _GEOMETRY_TOLERANCE
    inner = float(metrics["inner_width"])
    height = float(metrics["doc_height"])
    failures = []
    for box in boxes:
        over = []
        if box["left"] < -tol:
            over.append(f"{_px(-box['left'])}px past the left edge")
        if box["right"] > inner + tol:
            over.append(f"{_px(box['right'] - inner)}px past the right edge of {_px(inner)}px")
        if box["top"] < -tol:
            over.append(f"{_px(-box['top'])}px above the document")
        if box["bottom"] > height + tol:
            over.append(f"{_px(box['bottom'] - height)}px below the document's {_px(height)}px")
        if over:
            failures.append(f"{box['what']} is " + " and ".join(over))
    return failures


def _clipped(boxes: list[dict]) -> list[str]:
    """Every box inside the padding box of its nearest clipping ancestor
    (the closest ancestor whose computed ``overflow-x`` or ``overflow-y``
    is hidden, auto, or scroll). No clipping ancestor, nothing to cut the
    element off: the check passes."""
    tol = _GEOMETRY_TOLERANCE
    failures = []
    for box in boxes:
        clip = box.get("clip")
        if not clip:
            continue
        cut = []
        if box["view_left"] < clip["left"] - tol:
            cut.append(f"{_px(clip['left'] - box['view_left'])}px off its left")
        if box["view_right"] > clip["right"] + tol:
            cut.append(f"{_px(box['view_right'] - clip['right'])}px off its right")
        if box["view_top"] < clip["top"] - tol:
            cut.append(f"{_px(clip['top'] - box['view_top'])}px off its top")
        if box["view_bottom"] > clip["bottom"] + tol:
            cut.append(f"{_px(box['view_bottom'] - clip['bottom'])}px off its bottom")
        if cut:
            failures.append(
                f"{box['what']} has " + " and ".join(cut) + f" cut by {clip['what']}"
            )
    return failures


def _overlapping(boxes: list[dict]) -> list[str]:
    """No two of the matched boxes intersect by more than 1px on both
    axes. Targeted by construction: a global form would be worthless,
    since every child overlaps its parent by definition. The selector is
    the author saying which things must not collide."""
    tol = _GEOMETRY_TOLERANCE
    failures = []
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            across = min(first["right"], second["right"]) - max(first["left"], second["left"])
            down = min(first["bottom"], second["bottom"]) - max(first["top"], second["top"])
            if across > tol and down > tol:
                failures.append(
                    f"{first['what']} and {second['what']} overlap by "
                    f"{_px(across)}x{_px(down)}px"
                )
    return failures


def _separation(first: dict, second: dict) -> tuple[float, str]:
    """How far apart two boxes read, and on which axis.

    The separation of a pair is the **larger** of its two axis gaps.
    Boxes side by side are separated by the gutter between them even
    though they share a band of y; stacked boxes by the gutter above and
    below even though they share a band of x. A diagonal pair is
    separated by whichever gutter is wider, because one clear channel of
    whitespace is what makes two boxes read as two things -- taking the
    smaller would demand a vertical gutter from everything laid out in a
    row, which fires on every layout there is.

    A negative value is an intersection: closer than touching. Its
    magnitude is the *smaller* of the two overlaps, which is how far the
    pair is from being apart at all rather than how deep the collision
    runs at its worst. So ``no_overlap`` is exactly the ``px = 0`` case
    of this measure, and ``min_gap`` is the same family with the
    threshold moved off zero.
    """
    across = max(second["left"] - first["right"], first["left"] - second["right"])
    down = max(second["top"] - first["bottom"], first["top"] - second["bottom"])
    return (across, "horizontally") if across >= down else (down, "vertically")


def _how_close(first: dict, second: dict, gap: float, axis: str) -> str:
    how = f"{_px(gap)}px apart {axis}" if gap >= 0 else f"overlapping by {_px(-gap)}px"
    return f"{first['what']} and {second['what']} are {how}"


def _too_close(boxes: list[dict], px: float) -> list[str]:
    """No two of the matched boxes come within ``px`` of each other
    (drive-scripts 1.10). This is the check the crowding defects needed:
    a heading whose box ends where a button's begins passes every
    intersection test and is the defect anyway."""
    failures = []
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            gap, axis = _separation(first, second)
            if gap < px - _GEOMETRY_TOLERANCE:
                failures.append(
                    f"{_how_close(first, second, gap, axis)}, closer than the "
                    f"{_px(px)}px asked for"
                )
    return failures


def _closest(boxes: list[dict]) -> str:
    """The tightest pair among the matched boxes, for the witness: a
    measurement a judge can read beats a verdict it has to trust."""
    best: tuple[float, str] | None = None
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            gap, axis = _separation(first, second)
            if best is None or gap < best[0]:
                best = (gap, _how_close(first, second, gap, axis))
    return "" if best is None else best[1]


def _line_boxes(rects: list[dict]) -> int:
    """How many line boxes a set of text client rects occupies.

    ``Range.getClientRects()`` over an element's contents yields a rect
    per rendered text fragment, so one line holding two inline spans
    yields two rects; rects are grouped into lines by vertical overlap --
    a rect joins a line when it shares more than half its height with it.
    Dividing the element's height by its line-height would be cheaper and
    wrong: it reads padding, borders, and a tall inline image as text
    lines. Grouping errs toward *fewer* lines when a tall inline straddles
    two of them, which is the right direction for a check whose first duty
    is not to cry wolf.
    """
    bands: list[list[float]] = []
    for rect in sorted(rects, key=lambda r: (float(r["top"]), float(r["left"]))):
        top, bottom = float(rect["top"]), float(rect["bottom"])
        height = max(bottom - top, 1.0)
        for band in bands:
            shared = min(bottom, band[1]) - max(top, band[0])
            if shared > min(height, max(band[1] - band[0], 1.0)) / 2:
                band[0] = min(band[0], top)
                band[1] = max(band[1], bottom)
                break
        else:
            bands.append([top, bottom])
    return len(bands)


def _too_many_lines(elements: list[dict], limit: int) -> list[str]:
    """Each matching element's rendered text occupies at most ``limit``
    line boxes (drive-scripts 1.10).

    An element with **no text** is a failure, not a pass. "This value fits
    on one line" is a claim about nothing when the selector names a
    wrapper the text does not live in, and the honest answer to a claim
    about nothing is the one a vacuous selector already gets.
    """
    failures = []
    for element in elements:
        if not element.get("text"):
            failures.append(
                f"{element['what']} has no text, so there are no lines to count"
            )
            continue
        count = _line_boxes(element.get("rects") or [])
        if count > limit:
            failures.append(
                f"{element['what']} renders on {count} lines, more than the "
                f"{limit} asked for"
            )
    return failures


def _geometry_selector(key: str, value) -> str:
    if not isinstance(value, str) or not value.strip():
        extra = (
            " — a global form is not offered: every child overlaps its parent, "
            "so page-wide overlap is noise. Name the things that must not "
            'collide (no_overlap = ".page-header > *")'
            if key == "no_overlap"
            else ""
        )
        raise DriveError(f"'{key}' takes a selector, got {value!r}{extra}")
    return value


def _geometry_target(key: str, value, unit: str) -> tuple[str, float]:
    """``min_gap`` and ``max_lines`` each need two values, so they take a
    table: ``min_gap = { selector = ".page-header > *", px = 8 }``.

    The selector stays in the value position every other geometric key
    puts it in, and the number carries the name of its unit -- the
    precedent is ``[browser] viewport = { width, height }``, which is the
    other option in this vocabulary that needs more than one value. There
    is deliberately no default threshold: 8px rather than 4px is a house
    style this project does not have, and the number is the whole claim.
    """
    if not isinstance(value, dict):
        raise DriveError(
            f"'{key}' takes a table, got {value!r} — "
            f'{key} = {{ selector = "...", {unit} = ... }}'
        )
    selector = value.get("selector")
    if not isinstance(selector, str) or not selector.strip():
        raise DriveError(f"'{key}' needs a selector, got {selector!r}")
    unexpected = [name for name in value if name not in ("selector", unit)]
    if unexpected:
        raise DriveError(
            f"'{key}' takes selector and {unit}, not {sorted(unexpected)}"
        )
    threshold = value.get(unit)
    ok = not isinstance(threshold, bool) and isinstance(threshold, (int, float))
    if unit == "lines":
        ok = ok and isinstance(threshold, int)
    if not ok or threshold <= 0:
        extra = (
            " — the zero case is no_overlap"
            if unit == "px"
            else " — a whole number of lines"
        )
        raise DriveError(
            f"'{key}' needs a positive '{unit}', got {threshold!r}{extra}"
        )
    return selector, float(threshold) if unit == "px" else int(threshold)


_PAIRWISE_EXPECTATIONS = ("no_overlap", "min_gap")


def _nothing_to_compare(key: str, selector: str, boxes: list) -> str:
    """The vacuous-pass guard. A selector that matches nothing passes
    vacuously, and a vacuous pass is the one thing an expectation must
    never be; a pairwise check over a single element is vacuous the same
    way, since there is no pair to measure."""
    if not boxes:
        return f"selector '{selector}' matched no rendered element"
    if len(boxes) < 2 and key in _PAIRWISE_EXPECTATIONS:
        return (
            f"selector '{selector}' matched one rendered element, and {key} "
            "compares pairs: name at least two things"
        )
    return ""


def _measure_geometry(page, key: str, value) -> tuple[list[str], dict]:
    """One measurement of one invariant: (failures, witness)."""
    if key == "no_page_overflow":
        metrics = page.evaluate(_PAGE_METRICS_JS)
        return _page_overflows(metrics), {
            "scroll_width": metrics["scroll_width"],
            "inner_width": metrics["inner_width"],
        }
    if key == "max_lines":
        selector, limit = _geometry_target(key, value, "lines")
        elements = page.evaluate(_LINE_RECTS_JS, selector)
        witness: dict = {
            "selector": selector,
            "lines": limit,
            "matched": len(elements),
        }
        if not elements:
            return [f"selector '{selector}' matched no rendered element"], witness
        counted = [_line_boxes(e.get("rects") or []) for e in elements]
        witness["most_lines"] = max(counted)
        return _too_many_lines(elements, limit), witness
    if key == "min_gap":
        selector, px = _geometry_target(key, value, "px")
        boxes = page.evaluate(_ELEMENT_BOXES_JS, selector)
        witness = {"selector": selector, "px": px, "matched": len(boxes)}
        vacuous = _nothing_to_compare(key, selector, boxes)
        if vacuous:
            return [vacuous], witness
        witness["closest"] = _closest(boxes)
        return _too_close(boxes, px), witness
    selector = _geometry_selector(key, value)
    boxes = page.evaluate(_ELEMENT_BOXES_JS, selector)
    witness = {"selector": selector, "matched": len(boxes)}
    vacuous = _nothing_to_compare(key, selector, boxes)
    if vacuous:
        return [vacuous], witness
    if key == "within_viewport":
        metrics = page.evaluate(_PAGE_METRICS_JS)
        witness["viewport_width"] = metrics["inner_width"]
        witness["document_height"] = metrics["doc_height"]
        return _outside_viewport(boxes, metrics), witness
    if key == "nothing_clipped":
        witness["with_clipping_ancestor"] = sum(1 for b in boxes if b.get("clip"))
        return _clipped(boxes), witness
    return _overlapping(boxes), witness


def _settle_geometry(page, key: str, value) -> tuple[list[str], dict]:
    """Measure until the invariant holds or the shared deadline passes.
    Layout settles asynchronously like everything else on a page: a click
    that reflows the header is what the expectation is waiting for."""
    deadline = time.monotonic() + _EXPECT_WAIT_MS / 1000
    while True:
        try:
            failures, witness = _measure_geometry(page, key, value)
        except DriveError:
            raise
        except Exception as exc:
            failures = [f"could not measure: {str(exc).splitlines()[0]}"]
            witness = {}
        if not failures or time.monotonic() >= deadline:
            return failures, witness
        page.wait_for_timeout(200)


def _evaluate_geometry(expect: dict, page) -> tuple[str | None, dict]:
    """The geometric half of a browser step's expectations: (failure detail
    or None, what was measured). The witness carries the measurements, not
    only the verdict — a number a judge can read beats a boolean."""
    found: dict = {}
    for key in GEOMETRIC_EXPECTATIONS:
        if key not in expect:
            continue
        value = expect[key]
        if key == "no_page_overflow" and not value:
            continue  # asked for nothing; `= true` is how the check is asked for
        failures, witness = _settle_geometry(page, key, value)
        found[key] = {**witness, "ok": not failures}
        if failures:
            shown = failures[:3]
            if len(failures) > len(shown):
                shown.append(f"and {len(failures) - len(shown)} more")
            return f"{key}: " + "; ".join(shown), found
    return None, found


# --- the geometry survey (drive-scripts 1.10) ----------------------------
#
# Capture broadly, enforce narrowly. The expectations above are opt-in,
# which is right for *enforcement*: default-on would re-mean every
# existing gate, and a dependency bump moving a box two pixels would flip
# a green scenario red with no authoring change. But opt-in alone leaves
# no data on how often these would fire on pages nobody considers broken,
# which is exactly what the default-on decision is waiting on. So the
# engine records geometry as evidence without asserting anything.
#
# What it records is a *summary*, not the element tree. Dumping every box
# on a real page is hundreds of kilobytes per step of numbers no judge
# will read, and the two things the survey is for -- false-positive data,
# and handing the judge measurements instead of pixels to infer from --
# are both better served by the aggregates plus a handful of named
# examples. The counts are literally what the enforced checks would say,
# computed by the same verdict functions, so "would nothing_clipped fire
# here" is answered rather than estimated.

_SURVEY_SELECTORS: tuple[str, ...] = (
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "li", "th", "td", "time", "label",
    "button", "a", "input", "select", "textarea", "summary",
    '[role="button"]',
)
_SURVEY_SELECTOR = ", ".join(_SURVEY_SELECTORS)

# bounds, so the survey stays cheap enough to be on by default: one
# evaluate, a capped element count, line counting only on short text (a
# paragraph is meant to wrap; a heading, a cell, a button label is not),
# and a handful of examples in the record
_SURVEY_ELEMENTS = 200
_SURVEY_LINES = 60
_SURVEY_TEXT = 120
_SURVEY_SHOWN = 5

# the candidate thresholds a later default-on decision would pick from:
# how many pairs on this page sit under each one
_SURVEY_GAPS = (1, 4, 8, 16)

_SURVEY_JS = (
    "async (opts) => {"
    + _FONTS_SETTLED
    + _GEOMETRY_HELPERS
    + """
  const out = [];
  const nodes = document.querySelectorAll(opts.selector);
  let lined = 0;
  let capped = false;
  for (let i = 0; i < nodes.length; i++) {
    if (out.length >= opts.elements) { capped = true; break; }
    const box = boxOf(nodes[i], i);
    if (!box) continue;
    const text = (nodes[i].textContent || '').trim();
    box.text = text.length;
    if (text.length > 0 && text.length <= opts.text && lined < opts.lines) {
      box.rects = lineRectsOf(nodes[i]);
      lined += 1;
    }
    out.push(box);
  }
  return {
    viewport: { width: window.innerWidth, height: window.innerHeight },
    document: {
      scroll_width: document.documentElement.scrollWidth,
      height: Math.max(document.documentElement.scrollHeight, window.innerHeight),
    },
    boxes: out,
    capped: capped,
  };
}"""
)


def _contains(outer: dict, inner: dict) -> bool:
    tol = _GEOMETRY_TOLERANCE
    return (
        outer["left"] <= inner["left"] + tol
        and outer["top"] <= inner["top"] + tol
        and outer["right"] >= inner["right"] - tol
        and outer["bottom"] >= inner["bottom"] - tol
    )


def _crowding_pairs(boxes: list[dict]):
    """Every pair whose separation says something about crowding. Pairs
    where one box contains the other are left out: that is nesting -- a
    label inside its button, a cell inside its row -- and nesting is how
    layout works, so counting it would drown the survey's numbers in
    negative gaps that mean nothing.

    The enforced ``min_gap`` keeps those pairs on purpose. There an author
    named the set, and a set naming both a parent and its child is an
    authoring mistake worth hearing about; here nobody named anything.
    """
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            if _contains(first, second) or _contains(second, first):
                continue
            gap, axis = _separation(first, second)
            yield gap, axis, first, second


def _survey_of(raw: dict) -> dict:
    """Summarize one measured page. Asserts nothing: this is evidence."""
    boxes = [b for b in (raw.get("boxes") or []) if "left" in b]
    viewport = raw.get("viewport") or {}
    document = raw.get("document") or {}
    metrics = {
        "scroll_width": document.get("scroll_width", 0),
        "inner_width": viewport.get("width", 0),
        "doc_height": document.get("height", 0),
    }
    overflow = _page_overflows(metrics)
    outside = _outside_viewport(boxes, metrics)
    clipped = _clipped(boxes)

    overlapping: list[str] = []
    tightest: list[tuple[float, str]] = []
    under = {str(threshold): 0 for threshold in _SURVEY_GAPS}
    pairs = 0
    for gap, axis, first, second in _crowding_pairs(boxes):
        pairs += 1
        for threshold in _SURVEY_GAPS:
            if gap < threshold - _GEOMETRY_TOLERANCE:
                under[str(threshold)] += 1
        how = _how_close(first, second, gap, axis)
        if gap < -_GEOMETRY_TOLERANCE:
            overlapping.append(how)
        tightest.append((gap, how))
    tightest.sort(key=lambda entry: entry[0])

    counted = [
        (box["what"], _line_boxes(box["rects"]))
        for box in boxes
        if box.get("rects") is not None
    ]
    wrapping = [(what, lines) for what, lines in counted if lines > 1]

    return {
        "viewport": {
            "width": viewport.get("width"),
            "height": viewport.get("height"),
        },
        "document": {
            "scroll_width": document.get("scroll_width"),
            "height": document.get("height"),
        },
        "page_overflow": {"ok": not overflow, "detail": overflow[0] if overflow else ""},
        "selectors": _SURVEY_SELECTOR,
        "measured": len(boxes),
        "capped": bool(raw.get("capped")),
        "outside_viewport": {
            "count": len(outside),
            "examples": outside[:_SURVEY_SHOWN],
        },
        "clipped": {"count": len(clipped), "examples": clipped[:_SURVEY_SHOWN]},
        "overlapping": {
            "count": len(overlapping),
            "examples": overlapping[:_SURVEY_SHOWN],
        },
        "gaps": {
            "pairs": pairs,
            "under": under,
            "closest": [how for _, how in tightest[:_SURVEY_SHOWN]],
        },
        "lines": {
            "measured": len(counted),
            "wrapping": len(wrapping),
            "examples": [
                f"{what} renders on {lines} lines"
                for what, lines in wrapping[:_SURVEY_SHOWN]
            ],
        },
    }


def _geometry_survey(page) -> dict:
    return _survey_of(
        page.evaluate(
            _SURVEY_JS,
            {
                "selector": _SURVEY_SELECTOR,
                "elements": _SURVEY_ELEMENTS,
                "lines": _SURVEY_LINES,
                "text": _SURVEY_TEXT,
            },
        )
    )


def _survey_mode(value) -> str:
    """``[browser] geometry``: ``true`` (the default) surveys every
    ``screenshot`` step, ``"all"`` surveys every browser step, ``false``
    surveys none.

    The default is screenshot steps rather than every browser step, and
    that is a narrowing of what the issue asked for. A screenshot step is
    the one whose whole purpose is "here is the page, look at it", and the
    survey is that same moment in numbers -- the measurements a judge
    would otherwise infer from the pixels beside it. A ``goto`` followed
    by a ``click`` and a ``fill`` would survey nearly the same page three
    more times, tripling the cost and diluting the manifest with
    near-duplicate records, for data the screenshot step already carries.
    ``"all"`` is there for the case that wants the reflow a click caused.
    """
    if value is None or value is True:
        return "screenshot"
    if value is False:
        return "off"
    if isinstance(value, str) and value.strip().lower() == "all":
        return "all"
    raise DriveError(
        f'[browser] geometry takes true, false, or "all", got {value!r}'
    )


def _surveys_geometry(kind: str, mode: str) -> bool:
    if mode == "off":
        return False
    return mode == "all" or kind == "screenshot"


def _log_geometry_survey(capture: EvidenceCapture, name: str, page) -> None:
    """Evidence, not a gate. A survey that cannot be taken is recorded as
    such; it must never be able to fail a step, or it stops being free."""
    try:
        survey = _geometry_survey(page)
    except Exception as exc:
        survey = {"error": str(exc).splitlines()[0]}
    capture.log(f"{name}.geometry", survey)


def _evaluate_browser_expect(
    expect: dict, page, status: int | None
) -> tuple[str | None, dict]:
    """Browser expectations wait (bounded) — pages settle asynchronously,
    and navigations triggered by page script land after the click returns.
    Returns (failure detail or None, what was found): the found table is
    the witness, so a settled check is evidence and not merely a gate."""
    misplaced = [key for key in HEADER_EXPECTATIONS if key in expect]
    if misplaced:
        raise DriveError(
            f"{sorted(misplaced)} read a response envelope, and a browser step "
            "records the page rather than the exchange that delivered it: a "
            "navigation's headers are not captured. Ask an http step for the "
            "same URL"
        )
    found: dict = {}
    if "status" in expect:
        found["status"] = status
        if status != expect["status"]:
            return f"expected status {expect['status']}, got {status}", found
    if "title_contains" in expect:
        needle = expect["title_contains"]
        ok = _wait_until(page, lambda: needle in page.title())
        found["title"] = _settled(page.title)
        if not ok:
            return f"title '{found['title']}' does not contain '{needle}'", found
    if "url_contains" in expect:
        needle = expect["url_contains"]
        ok = _wait_until(page, lambda: needle in page.url)
        found["url"] = page.url
        if not ok:
            return f"url '{page.url}' does not contain '{needle}'", found
    if "body_contains" in expect:
        needle = expect["body_contains"]
        found["body_contains"] = _wait_until(page, lambda: needle in page.content())
        if not found["body_contains"]:
            return f"page body does not contain '{needle}'", found
    if "selector_visible" in expect:
        selector = expect["selector_visible"]
        try:
            page.locator(selector).first.wait_for(
                state="visible", timeout=_EXPECT_WAIT_MS
            )
            found["selector_visible"] = True
        except Exception:
            found["selector_visible"] = False
            return f"selector '{selector}' is not visible", found
    detail, geometry = _evaluate_geometry(expect, page)
    found.update(geometry)
    if detail is not None:
        return detail, found
    # Last, and only now: the page has been settled by whatever waited
    # above, so an absence is being asserted of a page that finished
    # rendering rather than of one that had not started.
    return _evaluate_absence(expect, page, found)


def _evaluate_absence(expect: dict, page, found: dict) -> tuple[str | None, dict]:
    """Assert that something is not there — checked once, with no wait.

    A browser step whose only claim is an absence is refused rather than
    passed: there is nothing in it to settle the page, and an absence
    assertion that passes on a page which had not finished loading is a
    gate that proves nothing.
    """
    claimed = [key for key in ABSENCE_EXPECTATIONS if key in expect]
    if not claimed:
        return None, found
    if not any(key in expect for key in SETTLING_EXPECTATIONS):
        raise DriveError(
            f"{sorted(claimed)} assert absence and do not wait, so this step "
            "needs an expectation that settles the page first — a "
            "selector_visible on the container the thing is absent from, or a "
            "body_contains. Without one the absence is asserted of a page "
            "that may not have rendered yet, and passes vacuously"
        )
    if "body_lacks" in expect:
        needle = expect["body_lacks"]
        absent = needle not in _settled(page.content)
        found["body_lacks"] = {"needle": needle, "absent": absent}
        if not absent:
            return f"page body contains '{needle}', which it must not", found
    if "selector_absent" in expect:
        selector = expect["selector_absent"]
        try:
            matched = page.locator(selector).count()
        except Exception as exc:
            found["selector_absent"] = {
                "selector": selector, "error": str(exc).splitlines()[0]
            }
            return f"selector '{selector}' could not be counted", found
        found["selector_absent"] = {"selector": selector, "matched": matched}
        if matched:
            # the DOM, not visibility: an element rendered and hidden is a
            # different claim, and a gate that accepted it would pass on a
            # row one CSS rule away from being on the page
            return (
                f"selector '{selector}' matches {matched} element(s), and must "
                "match none",
                found,
            )
    return None, found


def _check_browser_expect(expect: dict, page, status: int | None) -> str | None:
    return _evaluate_browser_expect(expect, page, status)[0]


def _read_page(page, address: str, step_name: str, var: str) -> tuple[str, dict]:
    """One value off the live page, with the witness behind it: a saved
    value whose record did not say which selector produced it would be a
    number in a log with nothing to check it against."""
    selector, read, attr = page_address(address)
    label = f"attr:{attr}" if read == "attr" else read
    locator = page.locator(selector)
    if read == "count":
        # count does not wait; the refusal in _save_from_page is what keeps
        # it from counting a page that had not rendered
        value = str(locator.count())
        return value, {"selector": selector, "read": label, "value": value}
    first = locator.first
    try:
        first.wait_for(state="attached", timeout=_EXPECT_WAIT_MS)
    except Exception:
        raise DriveError(
            f"step '{step_name}': nothing matches '{selector}', so there is no "
            f"value for {{{var}}} to carry"
        ) from None
    if read == "text":
        # whitespace collapsed, not merely trimmed: markup indentation is
        # not something a reader sees, and two rows from one template that
        # sit at different nesting depths would otherwise "differ" by the
        # one thing the claim is not about
        value = " ".join((first.text_content() or "").split())
    else:
        raw = first.get_attribute(attr)
        if raw is None:
            raise DriveError(
                f"step '{step_name}': '{selector}' carries no '{attr}' "
                f"attribute, so there is no value for {{{var}}} to carry"
            )
        value = raw
    return value, {"selector": selector, "read": label, "value": value}


def _save_from_page(step: dict, ctx: Context, page, expect: dict) -> dict:
    """Place values read off the page into the namespace an http ``save``
    writes, so the ``assert`` step compares them with no new expectation.

    What this makes writable is the *relational* claim — two rendered
    things that must differ, or must agree — which names no value, so a
    build stays free to distinguish them however it likes. Written any
    other way the claim either prescribes a literal the exposure had to
    know in advance, or moves into a command step, where audit cannot see
    it and the witness is a shell fragment.
    """
    saved: dict = {}
    name = step.get("name", "?")
    for var, raw_address in step.get("save", {}).items():
        address = ctx.interpolate(str(raw_address))
        _, read, _ = page_address(address)
        if read == "count" and not any(key in expect for key in SETTLING_EXPECTATIONS):
            raise DriveError(
                f"step '{name}' counts '{address}' and a count does not wait, "
                "so this step needs an expectation that settles the page "
                "first — a selector_visible on the container, a "
                "body_contains, or a url_contains. Without one the count is "
                "of a page that may not have rendered, and zero is a number "
                "an assertion compares as happily as any other"
            )
        value, witness = _read_page(page, address, name, var)
        ctx.values[var] = value
        saved[var] = witness
    return saved


def _run_browser_step(
    step: dict, kind: str, ctx: Context, capture: EvidenceCapture, session
) -> str | None:
    if session is None:
        raise DriveError(f"browser step '{step.get('name')}' has no browser session")
    page = session.page
    status: int | None = None
    try:
        if kind == "goto":
            url = ctx.interpolate(step["url"])
            response = page.goto(url)
            status = response.status if response is not None else None
            capture.log(
                step.get("name", "goto"),
                {"action": "goto", "url": url, "status": status},
            )
        elif kind == "click":
            selector = ctx.interpolate(step["selector"])
            page.click(selector)
            capture.log(
                step.get("name", "click"),
                {"action": "click", "selector": selector},
            )
        elif kind == "fill":
            fields = {
                ctx.interpolate(sel): ctx.interpolate(str(value))
                for sel, value in step.get("fields", {}).items()
            }
            if not fields:
                raise DriveError(
                    f"fill step '{step.get('name')}' needs a fields table"
                )
            for selector, value in fields.items():
                page.fill(selector, value)
            capture.log(
                step.get("name", "fill"),
                {"action": "fill", "fields": fields},
            )
        elif kind == "screenshot":
            capture.screenshot(
                page,
                step.get("name", "screenshot"),
                full_page=bool(step.get("full_page", False)),
            )
        expect = ctx.interpolate_json(step.get("expect", {}))
        detail, found = _evaluate_browser_expect(expect, page, status)
        _log_expect_witness(capture, step.get("name", kind), expect, found, detail)
        # The #137 ordering, and here it is also what settles the page: a
        # read taken before the step's own expectations held would be of a
        # page the author had not yet been told was wrong.
        if detail is None and step.get("save"):
            capture.log(
                f"{step.get('name', kind)}.saved",
                _save_from_page(step, ctx, page, expect),
            )
        # after the expectations, so the survey records the page as it
        # settled -- the same page the expectations were measured against
        if _surveys_geometry(kind, getattr(session, "geometry", "screenshot")):
            _log_geometry_survey(capture, step.get("name", kind), page)
        return detail
    except DriveError:
        raise
    except Exception as exc:  # a browser failure is a step failure, judgeable
        return f"{kind} failed: {str(exc).splitlines()[0]}"


# --- server lifecycle -----------------------------------------------------

def _free_port() -> int:
    """A port nothing listens on. Under a worker pool each worker draws
    from its own thousand-port band (``DARKROOM_WORKER``), so two workers
    picking at the same instant can never be handed the same number."""
    worker = os.environ.get("DARKROOM_WORKER")
    if worker is None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
    import random

    low = 20000 + (int(worker) % 40) * 1000
    for _ in range(200):
        port = random.randint(low, low + 999)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise DriveError(f"no free port in {low}-{low + 999} for worker {worker}")


def _wait_healthy(base_url: str, timeout: float = 30.0) -> None:
    # an app that runs migrations at import against a service the engine
    # only TCP-probed can take longer than the old 15s to answer its first
    # request on a loaded machine; the bound stays, the budget doubles
    import urllib.error
    import urllib.request

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(base_url + "/", timeout=1)
            return
        except urllib.error.HTTPError:
            return  # any HTTP response means the server is up
        except (urllib.error.URLError, OSError):
            time.sleep(0.15)
    raise DriveError(f"server never became healthy at {base_url}")


def _wait_tcp(host: str, port: int, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return
        except OSError:
            time.sleep(0.25)
    raise DriveError(f"service on {host}:{port} never accepted a connection")


def _wait_http(url: str, timeout: float = 90.0) -> None:
    """Poll until the URL answers any HTTP response — a service that has
    opened its port but is still starting closes the connection instead.
    The bound is generous because it only ever costs time on failure: a
    JVM store on a loaded machine has taken a minute to serve its first
    request."""
    import urllib.error
    import urllib.request

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except urllib.error.HTTPError:
            return
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)
    raise DriveError(f"service at {url} never answered an HTTP request")


def _listeners(port: int) -> list[int]:
    """PIDs listening on a TCP port (lsof; an absent lsof lists nothing)."""
    try:
        result = subprocess.run(
            ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    pids = []
    for line in result.stdout.split():
        try:
            pid = int(line)
        except ValueError:
            continue
        if pid != os.getpid():
            pids.append(pid)
    return pids


def _sweep_port(port: int) -> list[int]:
    """Kill whatever still listens on a scenario's port after its server
    tree was signalled, and return the PIDs swept. The port was handed
    out by the engine for this scenario alone, so a listener on it is
    this scenario's leftover — typically an app an exposure restarted
    outside the engine's process group."""
    # the common case — the group stop freed the port — must cost nothing;
    # lsof scans every process on the host and takes seconds on macOS
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(("127.0.0.1", port)) != 0:
            return []
    swept = []
    for pid in _listeners(port):
        try:
            os.kill(pid, signal.SIGKILL)
            swept.append(pid)
        except (ProcessLookupError, PermissionError):
            pass
    return swept


COLIMA_SOCKET_MARK = "/.colima/"
RYUK_SOCKET_OVERRIDE = "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE"
VM_DOCKER_SOCKET = "/var/run/docker.sock"


def docker_host_setting() -> str:
    """The docker host testcontainers will use: ``DOCKER_HOST``, else
    ``docker.host`` from ``~/.testcontainers.properties``, else empty."""
    host = os.environ.get("DOCKER_HOST", "")
    if host:
        return host
    properties = Path.home() / ".testcontainers.properties"
    try:
        for line in properties.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == "docker.host":
                return value.strip()
    except OSError:
        pass
    return ""


def colima_socket_override_needed() -> bool:
    """Under colima the host's docker socket lives at ``~/.colima/…``, a
    path that does not exist inside the VM — so Ryuk, which mounts the
    socket by that path, fails to start (``mkdir …/docker.sock: operation
    not supported``) and takes every service boot down with it. The fix
    is one environment variable naming the socket as the VM sees it."""
    if os.environ.get(RYUK_SOCKET_OVERRIDE):
        return False
    if os.environ.get("TESTCONTAINERS_RYUK_DISABLED", "").lower() in ("1", "true", "yes"):
        return False
    return COLIMA_SOCKET_MARK in docker_host_setting()


def prepare_container_runtime() -> bool:
    """Set the colima socket override when it is needed and unset. Called
    before the first container of a run; returns whether it acted."""
    if not colima_socket_override_needed():
        return False
    os.environ[RYUK_SOCKET_OVERRIDE] = VM_DOCKER_SOCKET
    return True


POSTGRES_EXAM_COMMAND = [
    "postgres", "-c", "fsync=off", "-c", "synchronous_commit=off", "-c", "full_page_writes=off",
]

# postgres identifiers are 63 bytes; S3 bucket names 63 characters
_NAME_LIMIT = 63


def _run_stamp(run_id: str) -> str:
    return re.sub(r"\D", "", run_id or "")[-6:] or "0"


def database_name(scenario: str, run_id: str) -> str:
    """``<scenario>_<run stamp>`` as a Postgres identifier: lowercase,
    word characters, a letter first, within the length limit."""
    stamp = _run_stamp(run_id)
    base = re.sub(r"[^a-z0-9_]", "_", scenario.lower())
    if not base or not base[0].isalpha():
        base = "s_" + base
    return f"{base[: _NAME_LIMIT - 1 - len(stamp)]}_{stamp}"


def bucket_name(scenario: str, run_id: str) -> str:
    """``<scenario>-<run stamp>`` as an S3-safe name: lowercase, letters,
    digits and dashes, within the length limit."""
    stamp = _run_stamp(run_id)
    base = re.sub(r"[^a-z0-9-]", "-", scenario.lower()).strip("-")
    if not base or not base[0].isalnum():
        base = "s-" + base
    return f"{base[: _NAME_LIMIT - 1 - len(stamp)]}-{stamp}"


def _docker_exec(container_id: str, argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "exec", container_id, *argv], capture_output=True, text=True
    )


class ServicePool:
    """The run's services, started once, from which every scenario draws
    its own namespace: a database created and dropped around it on a
    service that declares ``fresh = "database"``, a unique name on one
    that declares ``fresh = "name"``, and the shared address on one that
    declares neither. Plain data, so a worker process holds a copy and
    asks the same containers for its own names.
    """

    def __init__(
        self,
        specs: list[dict],
        namespaces: dict[str, dict],
        container_ids: dict[str, str | None],
        digests: dict[str, str] | None = None,
    ):
        self.specs = specs
        self.namespaces = namespaces
        self.container_ids = container_ids
        self.digests = dict(digests or {})
        self._created: dict[str, list[tuple[str, str]]] = {}

    def to_dict(self) -> dict:
        return {
            "specs": self.specs, "namespaces": self.namespaces,
            "container_ids": self.container_ids, "digests": self.digests,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ServicePool:
        return cls(
            data["specs"], data["namespaces"], data["container_ids"], data.get("digests")
        )

    def _sql(
        self, service: str, user: str, statement: str, attempts: int = 1
    ) -> subprocess.CompletedProcess:
        container_id = self.container_ids.get(service)
        if not container_id:
            raise DriveError(f"service '{service}' has no container to create a database in")
        argv = ["psql", "-U", user, "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", statement]
        result = None
        for attempt in range(attempts):
            result = _docker_exec(container_id, argv)
            if result.returncode == 0:
                return result
            if attempt + 1 < attempts:
                time.sleep(0.5)  # the server may still be coming up
        return result

    def namespace_for(self, scenario: str, run_id: str) -> dict[str, SimpleNamespace]:
        """The scenario's view of every service: host and port always;
        ``database`` or ``name`` where the service declares ``fresh``."""
        spaces: dict[str, SimpleNamespace] = {}
        created: list[tuple[str, str]] = []
        for spec in self.specs:
            name = spec["name"]
            ns = SimpleNamespace(**self.namespaces[name])
            if spec.get("fresh") == "database":
                database = database_name(scenario, run_id)
                result = self._sql(
                    name, spec.get("user", "postgres"), f'CREATE DATABASE "{database}"', attempts=60
                )
                if result.returncode != 0:
                    for svc, db in created:
                        self._drop(svc, db)
                    raise DriveError(
                        f"could not create database '{database}' on service '{name}': "
                        + (result.stderr or result.stdout).strip()[-400:]
                    )
                created.append((name, database))
                ns.database = database
            elif spec.get("fresh") == "name":
                ns.name = bucket_name(scenario, run_id)
            spaces[name] = ns
        self._created[scenario] = created
        return spaces

    def _drop(self, service: str, database: str) -> None:
        user = next(
            (s.get("user", "postgres") for s in self.specs if s["name"] == service), "postgres"
        )
        result = self._sql(service, user, f'DROP DATABASE "{database}" WITH (FORCE)')
        if result.returncode != 0:  # an older server: no FORCE
            self._sql(service, user, f'DROP DATABASE "{database}"')

    def release(self, scenario: str) -> None:
        for service, database in self._created.pop(scenario, []):
            try:
                self._drop(service, database)
            except DriveError:
                pass


def _opts_out_of_pool(script: dict) -> bool:
    """A scenario that stops or starts a service, or asks for its own, gets
    services of its own as before the pool."""
    if bool((script.get("environment") or {}).get("fresh_services")):
        return True
    return any(s.get("kind") == "container" for s in script.get("step", []))


class _Services:
    """The adapter's declared services beside a process-mode app: a fresh
    Postgres per scenario while ``make serve`` still boots the app itself.
    Each service's mapped host address reaches the serve command as
    ``{name.host}`` / ``{name.port}``, and its image digest is logged with
    the evidence — the same record container mode keeps.
    """

    def __init__(
        self, adapter: ProjectAdapter, container_cls=None, wait=_wait_tcp, ready=_wait_http
    ):
        if container_cls is None:
            try:
                from testcontainers.core.container import DockerContainer as container_cls
            except ImportError:
                raise DriveError(
                    "declared [[environment.services]] need the containers "
                    "extra: pip install 'darkroom-ai[containers]'"
                ) from None
            prepare_container_runtime()
        self.adapter = adapter
        self.containers: dict[str, object] = {}
        self.namespaces: dict[str, SimpleNamespace] = {}
        self.container_ids: dict[str, str | None] = {}
        try:
            for svc in adapter.services:
                container = container_cls(svc.image)
                for key, value in svc.env:
                    container.with_env(key, value)
                if svc.command:
                    container.with_command(list(svc.command))
                elif svc.image.startswith("postgres"):
                    # an exam's database never has to survive a crash: skip
                    # the durability writes, which is most of a scenario's
                    # database time on a laptop
                    container.with_command(POSTGRES_EXAM_COMMAND)
                if svc.port is not None:
                    container.with_exposed_ports(svc.port)
                container.start()
                self.containers[svc.name] = container
                host = container.get_container_host_ip()
                port = None
                if svc.port is not None:
                    port = int(container.get_exposed_port(svc.port))
                    wait(host, port)
                    if svc.ready_path:
                        ready(f"http://{host}:{port}{svc.ready_path}")
                self.namespaces[svc.name] = SimpleNamespace(host=host, port=port)
                wrapped = getattr(container, "_container", None)
                self.container_ids[svc.name] = getattr(wrapped, "id", None)
        except Exception:
            self.stop()
            raise

    def digests(self) -> dict[str, str]:
        return {svc.name: _image_digest(svc.image) for svc in self.adapter.services}

    def pool(self) -> ServicePool:
        """These services as a run-scoped pool scenarios draw namespaces
        from; the pool is plain data, so a worker process can hold it."""
        return ServicePool(
            specs=[
                {
                    "name": svc.name,
                    "fresh": svc.fresh,
                    "user": dict(svc.env).get("POSTGRES_USER", "postgres"),
                }
                for svc in self.adapter.services
            ],
            namespaces={
                name: {"host": ns.host, "port": ns.port} for name, ns in self.namespaces.items()
            },
            container_ids=dict(self.container_ids),
            digests=self.digests(),
        )

    def stop(self) -> None:
        for container in self.containers.values():
            try:
                container.stop()
            except Exception:
                pass
        self.containers = {}


def _serve_env(adapter: ProjectAdapter, port: int, substitutions: dict) -> dict[str, str]:
    """[serve.env] templates resolved the way the serve command is:
    {port}, the serve vars, and declared services' {name.host}/{name.port}."""
    # service namespaces stay objects: format() reads {postgres.host} as
    # an attribute, exactly as the serve command's template does
    values: dict = {"port": str(port)}
    for key, value in substitutions.items():
        if isinstance(value, SimpleNamespace):
            values[str(key)] = SimpleNamespace(
                **{k: ("" if v is None else str(v)) for k, v in vars(value).items()}
            )
        else:
            values[str(key)] = str(value)
    resolved: dict[str, str] = {}
    for name, template in adapter.serve_env:
        try:
            resolved[name] = template.format(**values)
        except (KeyError, AttributeError) as exc:
            missing = exc.args[0] if isinstance(exc, KeyError) else template
            raise DriveError(
                f"[serve.env] {name} needs a value for {{{missing}}}"
            ) from None
    return resolved


class _Server:
    def __init__(
        self,
        adapter: ProjectAdapter,
        extra_vars: dict,
        services: _Services | None = None,
        namespaces: dict[str, SimpleNamespace] | None = None,
    ):
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.services = services
        substitutions = dict(extra_vars)
        if namespaces is not None:
            substitutions.update(namespaces)
        elif services is not None:
            substitutions.update(services.namespaces)
        self.command = adapter.command("serve", port=self.port, **substitutions)
        # [serve.env]: the engine sets the served process's environment
        # directly, so a tenant needs no Makefile hop per knob
        self.env = scrubbed_environment()
        self.env.update(_serve_env(adapter, self.port, substitutions))
        # its own session, so stop() can signal the whole tree: a serve
        # command is usually `make serve` -> `uv run` -> the server, and
        # terminating the shell alone orphaned the server every scenario
        self.process = subprocess.Popen(
            ["/bin/sh", "-c", self.command],
            cwd=adapter.root,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    def _signal_tree(self, sig: int) -> None:
        # only while the leader shell lives: once it has exited (a restart
        # scenario kills its own server tree) the pgid may be gone or, on
        # macOS, recycled by a process we may not signal — neither is ours
        if self.process.poll() is not None:
            return
        try:
            os.killpg(self.process.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def stop(self) -> None:
        self._signal_tree(signal.SIGTERM)
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._signal_tree(signal.SIGKILL)
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        # whatever still listens on the scenario's port is this scenario's
        # — a server an exposure restarted itself (a restart scenario's
        # `nohup uvicorn …`) lives outside the group the engine signalled
        _sweep_port(self.port)
        if self.services is not None:
            self.services.stop()


def resolve_container_mode(mode: str, adapter: ProjectAdapter) -> bool:
    """Whether this drive runs the app in containers.

    ``off``: never. ``required``: containers or refuse — the hardened
    posture (a builder editing the adapter to drop the image cannot
    disable containment). ``auto``: containers when an app image is
    declared and the runtime is available.
    """
    if mode == "off":
        return False
    have_lib = True
    try:
        import testcontainers  # noqa: F401
    except ImportError:
        have_lib = False
    if mode == "required":
        if not adapter.app_image:
            raise DriveError(
                "containers mode is 'required' but the adapter declares no "
                "[environment] app_image"
            )
        if not have_lib:
            raise DriveError(
                "containers mode is 'required' but the containers extra is "
                "missing: pip install 'darkroom-ai[containers]'"
            )
        return True
    return bool(adapter.app_image) and have_lib


def _image_digest(image: str) -> str:
    result = subprocess.run(
        ["docker", "image", "inspect", "--format",
         "{{if .RepoDigests}}{{index .RepoDigests 0}}{{else}}{{.Id}}{{end}}",
         image],
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else "unknown"


class _ContainerEnvironment:
    """App + declared services in fresh containers on a private network."""

    def __init__(self, adapter: ProjectAdapter, serve_vars: dict):
        from testcontainers.core.container import DockerContainer
        from testcontainers.core.network import Network

        prepare_container_runtime()
        self.adapter = adapter
        self.network = Network().create()
        self.containers: dict[str, object] = {}

        substitutions = {str(k): str(v) for k, v in serve_vars.items()}
        for svc in adapter.services:
            container = DockerContainer(svc.image).with_network(self.network)
            container.with_network_aliases(svc.name)
            for key, value in svc.env:
                container.with_env(key, value)
            if svc.command:
                container.with_command(list(svc.command))
            container.start()
            self.containers[svc.name] = container
            substitutions[f"{svc.name}.host"] = svc.name
            if svc.port is not None:
                substitutions[f"{svc.name}.port"] = str(svc.port)

        app = DockerContainer(adapter.app_image).with_network(self.network)
        app.with_network_aliases("app")
        app.with_exposed_ports(adapter.app_port)
        for key, template in adapter.app_env:
            value = template
            for name, sub in substitutions.items():
                value = value.replace("{" + name + "}", sub)
            app.with_env(key, value)
        app.start()
        self.containers["app"] = app
        host = app.get_container_host_ip()
        port = app.get_exposed_port(adapter.app_port)
        self.base_url = f"http://{host}:{port}"

    def digests(self) -> dict[str, str]:
        images = {"app": self.adapter.app_image}
        images.update({svc.name: svc.image for svc in self.adapter.services})
        return {name: _image_digest(image) for name, image in images.items()}

    def container_id(self, name: str) -> str | None:
        container = self.containers.get(name)
        wrapped = getattr(container, "_container", None)
        return getattr(wrapped, "id", None)

    def stop(self) -> None:
        for container in self.containers.values():
            try:
                container.stop()
            except Exception:
                pass
        try:
            self.network.remove()
        except Exception:
            pass


def _run_container_step(
    step: dict, environment, capture: EvidenceCapture
) -> str | None:
    if environment is None:
        raise DriveError(
            f"container step '{step.get('name')}' needs container mode"
        )
    action = step.get("action", "")
    service = step.get("service", "")
    if action not in ("stop", "start", "pause", "unpause"):
        raise DriveError(f"unknown container action '{action}'")
    container_id = environment.container_id(service)
    if container_id is None:
        raise DriveError(f"no container named '{service}' in this scenario")
    result = subprocess.run(
        ["docker", action, container_id], capture_output=True, text=True
    )
    capture.log(
        step.get("name", f"{action}_{service}"),
        {"action": action, "service": service, "ok": result.returncode == 0,
         "stderr": result.stderr.strip()},
    )
    return None if result.returncode == 0 else (
        f"docker {action} {service} failed: {result.stderr.strip()}"
    )


# --- the engine -----------------------------------------------------------

def drive_scenario(
    adapter: ProjectAdapter,
    script: dict,
    containers: bool = False,
    provenance: dict | None = None,
    pool: ServicePool | None = None,
    run_id: str = "",
    all_steps: bool = False,
) -> ScenarioResult:
    """Execute one exposure.

    ``all_steps`` keeps going after a failure, skipping only the steps whose
    dependencies the failure destroyed, so one run reports every unmet
    expectation instead of the first. A campaign needs that: halting means a
    builder learns one fact per iteration, and a scenario with five unbuilt
    steps cannot converge in six iterations at that rate.

    An exposure may set ``halt_on_failure = true`` to opt out, for a scenario
    where continuing is genuinely unsafe -- destructive steps whose cascade
    misleads, an external service that would be hammered. That lives on the
    exposure rather than in operator config because whether continuing is
    safe is a property of the exam, not of who is running it.
    """
    scenario = script["scenario"]
    if script.get("halt_on_failure"):
        all_steps = False
    result = ScenarioResult(scenario=scenario)
    steps = script.get("step", [])
    needs_browser = any(
        s.get("kind") in BROWSER_STEP_KINDS or s.get("session") == "browser"
        for s in steps
    )
    needs_server = (
        any(s.get("kind") == "http" for s in steps)
        or needs_browser
        or (containers and any(s.get("kind") == "container" for s in steps))
    )
    server = None
    environment = None
    browser = None
    capture = None
    drawn_from_pool = False
    pool_digests: dict[str, str] | None = None
    ctx = Context()
    try:
        if needs_server:
            if containers:
                environment = _ContainerEnvironment(
                    adapter, adapter.serve_vars(script.get("serve"))
                )
                ctx.values["base_url"] = environment.base_url
                _wait_healthy(environment.base_url)
            else:
                if pool is not None and not _opts_out_of_pool(script):
                    # the run's services, with this scenario's own namespace
                    namespaces = pool.namespace_for(scenario, run_id)
                    drawn_from_pool = True
                    pool_digests = pool.digests
                    services = None
                else:
                    services = _Services(adapter) if adapter.services else None
                    namespaces = services.namespaces if services is not None else {}
                server = _Server(
                    adapter,
                    adapter.serve_vars(script.get("serve")),
                    services=services,
                    namespaces=namespaces,
                )
                ctx.values["base_url"] = server.base_url
                # a drive that re-boots the app in place (a restart
                # scenario) must address the same services the engine
                # started, so their addresses — and the scenario's own
                # database or name on them — are drive values too
                for svc_name, ns in namespaces.items():
                    for attr, value in vars(ns).items():
                        ctx.values[f"{svc_name}.{attr}"] = "" if value is None else str(value)
                if adapter.browser_options(script.get("browser")).get("webauthn"):
                    # WebAuthn RP IDs must be valid domains — an IP
                    # origin is rejected, so passkey scenarios address
                    # the same server as localhost
                    ctx.values["base_url"] = f"http://localhost:{server.port}"
                _wait_healthy(server.base_url)

        if needs_browser:
            record_dir = None
            if script.get("record"):
                import tempfile

                record_dir = Path(tempfile.mkdtemp(prefix="darkroom-screencast-"))
            browser_options = adapter.browser_options(script.get("browser"))
            # the endpoint resolves against the drive values already
            # placed above, so it can address a declared service; the
            # generated key material becomes {push.*} for later steps
            push = resolve_push_options(
                browser_options.get("push"), ctx.interpolate
            )
            if push is not None:
                ctx.values.update(push_drive_values(push))
            browser = _BrowserSession(
                record_dir=record_dir,
                viewport=browser_options.get("viewport"),
                webauthn=bool(browser_options.get("webauthn")),
                prf=bool(browser_options.get("prf", True)),
                push=push,
                geometry=_survey_mode(browser_options.get("geometry")),
            )

        capture = EvidenceCapture(scenario)
        if provenance and capture.run is not None:
            capture.run.record_provenance(scenario, provenance)
        if environment is not None:
            capture.log("environment", {"images": environment.digests()})
        elif server is not None and server.services is not None:
            capture.log("environment", {"images": server.services.digests()})
        elif pool_digests:
            capture.log("environment", {"images": pool_digests})
        # Which step was supposed to produce each saved value, so a skip can
        # name the cause rather than the symptom.
        produced_by = {
            saved: st.get("name", st.get("kind", "http"))
            for st in script.get("step", [])
            for saved in _saves_of(st)
        }
        browser_lost = False

        for step in script.get("step", []):
            kind = step.get("kind", "http")
            name = step.get("name", kind)

            if all_steps:
                reason = _why_this_cannot_run(step, ctx, browser_lost, produced_by)
                if reason:
                    result.steps.append(
                        StepResult(
                            name, kind, ok=False, status="skipped", skipped_because=reason
                        )
                    )
                    continue

            try:
                if kind == "http":
                    _, failure = _run_http_step(step, ctx, capture, browser)
                elif kind == "command":
                    _, failure = _run_command_step(step, ctx, capture)
                elif kind == "keygen":
                    _run_keygen_step(step, ctx)
                    failure = None
                elif kind == "assert":
                    failure = _run_assert_step(step, ctx, capture)
                elif kind == "container":
                    failure = _run_container_step(step, environment, capture)
                elif kind in BROWSER_STEP_KINDS:
                    failure = _run_browser_step(step, kind, ctx, capture, browser)
                elif kind == "wait":
                    time.sleep(float(step.get("seconds", 1)))
                    failure = None
                else:
                    raise DriveError(f"unknown step kind '{kind}'")
            except DriveError as exc:
                result.steps.append(StepResult(name, kind, ok=False, detail=str(exc)))
                if kind in BROWSER_STEP_KINDS:
                    browser_lost = True
                if not all_steps:
                    break
                continue
            result.steps.append(
                StepResult(name, kind, ok=failure is None, detail=failure or "")
            )
            if failure is None:
                ctx.passed_steps.add(name)
                if kind == "goto":
                    # a successful navigation re-establishes where the
                    # browser is, so later steps are meaningful again
                    browser_lost = False
            else:
                if kind == "goto":
                    browser_lost = True
                if not all_steps:
                    break
    finally:
        if browser is not None:
            screencast = browser.stop()
            if (
                screencast is not None
                and screencast.exists()
                and capture is not None
            ):
                capture.video("screencast", screencast)
        if server is not None:
            server.stop()
        if environment is not None:
            environment.stop()
        if drawn_from_pool and pool is not None:
            pool.release(scenario)
    return result


def backdrops_file(adapter: ProjectAdapter, drives_dir: Path) -> Path | None:
    from darkroom.backdrops import backdrops_for

    return backdrops_for(adapter.name, drives_dir)


# --- the worker pool --------------------------------------------------------
#
# Scenarios are hermetic by construction — a fresh server, services,
# browser and port each — which is exactly what lets them run side by
# side. A worker is a process (spawned, so every platform behaves alike)
# that runs one scenario under the run directory the parent opened and
# hands back the scenario's result and its manifest bundle; the parent
# merges bundles in the original order, so a run made with workers is
# indistinguishable from a serial one except for the clock.


def _bundle_to_dict(bundle) -> dict:
    return {
        "scenario": bundle.scenario,
        "provenance": dict(bundle.provenance),
        "items": [
            {
                "kind": i.kind, "mime": i.mime, "path": i.path.as_posix(),
                "scenario": i.scenario, "step": i.step,
                "captured_at": i.captured_at.isoformat(), "metadata": i.metadata,
            }
            for i in bundle.items
        ],
    }


def _bundle_from_dict(data: dict):
    from datetime import datetime

    from darkroom.model import EvidenceItem, ScenarioBundle

    bundle = ScenarioBundle(
        scenario=data["scenario"], provenance=dict(data.get("provenance") or {})
    )
    for i in data.get("items", []):
        bundle.add(
            EvidenceItem(
                kind=i["kind"], mime=i["mime"], path=Path(i["path"]),
                scenario=i["scenario"],
                step=i["step"], captured_at=datetime.fromisoformat(i["captured_at"]),
                metadata=dict(i.get("metadata") or {}),
            )
        )
    return bundle


def _previous_durations(evidence_dir: Path, current_run_id: str) -> dict[str, float]:
    """Seconds each scenario took in the newest earlier run, from the
    first and last capture it recorded; nothing when no run exists."""
    from datetime import datetime

    runs_dir = Path(evidence_dir) / "runs"
    if not runs_dir.is_dir():
        return {}
    runs = sorted((p for p in runs_dir.iterdir() if p.is_dir()), key=lambda p: p.name)
    for run in reversed(runs):
        if run.name == current_run_id:
            continue
        manifest = run / "manifest.json"
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text())
        except (OSError, ValueError):
            continue
        durations: dict[str, float] = {}
        for bundle in data.get("scenarios", []):
            stamps = sorted(
                i["captured_at"] for i in bundle.get("items", []) if i.get("captured_at")
            )
            if len(stamps) >= 2:
                first, last = datetime.fromisoformat(stamps[0]), datetime.fromisoformat(stamps[-1])
                durations[bundle["scenario"]] = (last - first).total_seconds()
        return durations
    return {}


def schedule(paths: list[Path], durations: dict[str, float]) -> list[Path]:
    """Longest first, so the pool's tail is short; unknown durations
    after known ones, ties by name."""
    return sorted(paths, key=lambda p: (-durations.get(p.name, -1.0), p.name))


def _worker_run(task: tuple) -> tuple:
    """One scenario in a worker process: open the parent's run by id, drive
    the scenario, return (name, result, bundle dict). Never raises — a
    failure of any kind is a failed scenario the parent reports."""
    (
        adapter, path, backdrops_path, containers, run_id, evidence_dir, worker_index,
        pool_data, all_steps,
    ) = task
    pool = ServicePool.from_dict(pool_data) if pool_data is not None else None
    from darkroom import run as run_module
    from darkroom.backdrops import BackdropError, load_backdrops
    from darkroom.proof import ProofError, exposure, load_proof
    from darkroom.proof import provenance as proof_provenance

    name = Path(path).name
    os.environ["EVIDENCE_MODE"] = "1"
    os.environ["EVIDENCE_DIR"] = str(evidence_dir)
    os.environ["DARKROOM_WORKER"] = str(worker_index)
    try:
        run = run_module.start_run(run_id=run_id, project=adapter.name)
        try:
            backdrops = load_backdrops(backdrops_path)
            proof = load_proof(Path(path))
            script = exposure(proof, backdrops)
            provenance = proof_provenance(Path(path), proof)
            result = drive_scenario(
                adapter, script, containers=containers, provenance=provenance,
                pool=pool, run_id=run_id, all_steps=all_steps,
            )
        except (DriveError, ProofError, BackdropError) as exc:
            result = ScenarioResult(
                scenario=name, steps=[StepResult("boot", "serve", ok=False, detail=str(exc))]
            )
        bundle = next((b for b in run._manifest.scenarios if b.scenario == name), None)
        run_module._current_run = None  # the parent writes the manifest
        return name, result, _bundle_to_dict(bundle) if bundle is not None else None
    except BaseException as exc:  # a crashed worker is a failed scenario, not a lost run
        failed = StepResult("boot", "serve", ok=False, detail=f"worker failed: {exc!r}")
        return name, ScenarioResult(scenario=name, steps=[failed]), None


def _drive_pooled(
    adapter, run, scripts, backdrops_path, containers, workers: int,
    pool: ServicePool | None = None, all_steps: bool = False,
) -> DriveReport:
    import multiprocessing

    evidence_dir = run.base_dir
    order = schedule(list(scripts), _previous_durations(evidence_dir, run.run_id))
    pool_data = pool.to_dict() if pool is not None else None
    tasks = [
        (
            adapter, path, backdrops_path, containers, run.run_id, evidence_dir,
            i % workers, pool_data, all_steps,
        )
        for i, path in enumerate(order)
    ]
    outcomes: dict[str, tuple] = {}
    context = multiprocessing.get_context("spawn")
    with context.Pool(processes=workers) as pool:
        for name, result, bundle in pool.imap_unordered(_worker_run, tasks):
            outcomes[name] = (result, bundle)
    report = DriveReport()
    for path in scripts:  # the original order, whatever the pool did
        missing = StepResult("boot", "serve", ok=False, detail="no result from worker")
        result, bundle = outcomes.get(
            path.name, (ScenarioResult(scenario=path.name, steps=[missing]), None)
        )
        report.results.append(result)
        if bundle is not None:
            run._manifest.scenarios.append(_bundle_from_dict(bundle))
    return report


def _any_draws_from_pool(scripts, load) -> bool:
    """Whether starting the run's services pays: at least one scenario
    that boots a server and does not opt out of the pool."""
    for path in scripts:
        try:
            script, _ = load(path)
        except DriveError:
            continue
        steps = script.get("step", [])
        boots = any(
            s.get("kind", "http") == "http" or s.get("kind") in BROWSER_STEP_KINDS
            or s.get("session") == "browser"
            for s in steps
        )
        if boots and not _opts_out_of_pool(script):
            return True
    return False


def select_proofs(
    scripts: list[Path],
    load,
    scenario: str | None = None,
    tags: list[str] | None = None,
    touching: list[str] | None = None,
) -> tuple[list[Path], str]:
    """Narrow the proofs a run will expose, and name the narrowing.

    ``scenario`` keeps the one proof of that name; ``tags`` keeps proofs
    carrying any of the tags (the union); ``touching`` keeps proofs whose
    own steps reach any of the addresses, by the audit's matching rules.
    Given together they intersect: a named scenario must also carry the
    tag and touch the address. ``load`` turns a proof folder into its
    expanded exposure (backdrop steps marked, so they never count as
    touching). Returns the kept folders in their original order and the
    selection as the flags that made it (``all`` when nothing narrowed).
    """
    from darkroom.surfaces import SurfacesError, parse_address, touches

    parts: list[str] = []
    kept = list(scripts)
    if scenario is not None:
        kept = [p for p in kept if p.name == scenario]
        parts.append(f"--scenario {scenario}")
    if tags:
        wanted = {t.strip() for t in tags if t.strip()}
        kept = [p for p in kept if wanted & set(load(p).get("tags", []))]
        parts.extend(f"--tag {t}" for t in tags)
    if touching:
        try:
            addresses = [parse_address(a) for a in touching]
        except SurfacesError as exc:
            raise DriveError(str(exc)) from None
        kept = [p for p in kept if touches(load(p), addresses)]
        parts.extend(f"--touching {_quote(a)}" for a in touching)
    return kept, (" ".join(parts) if parts else "all")


def _quote(address: str) -> str:
    import shlex

    return shlex.quote(address)


def drive(
    adapter: ProjectAdapter,
    drives_dir: Path,
    scenario: str | None = None,
    containers_mode: str = "auto",
    workers: int = 1,
    tags: list[str] | None = None,
    touching: list[str] | None = None,
    all_steps: bool = False,
) -> DriveReport:
    """Run every proof's exposure under an evidence run; returns the report.

    The caller owns run lifecycle policy; this function sets evidence
    mode, starts a run, executes each exposure (fresh server per
    scenario) — serially, or in a pool of ``workers`` processes — and
    ends the run so the manifest is written.

    ``scenario``, ``tags`` and ``touching`` narrow the run (see
    :func:`select_proofs`); the report's ``selection`` names how, and the
    harness log opens with it, so a partial run is never read as the gate.

    ``all_steps`` runs every step and reports every unmet expectation rather
    than stopping at the first. Off by default here, because a gate should
    fail fast; ``auto`` turns it on, because a campaign's limit is how much
    a builder learns per iteration.
    """
    from darkroom.backdrops import BackdropError, load_backdrops
    from darkroom.proof import ProofError, exposure, load_proof, proof_dirs
    from darkroom.proof import provenance as proof_provenance
    from darkroom.run import end_run, start_run

    backdrops_path = backdrops_file(adapter, Path(drives_dir))
    try:
        backdrops = load_backdrops(backdrops_path)
    except BackdropError as exc:
        raise DriveError(str(exc)) from None

    def _load(path: Path) -> tuple[dict, dict]:
        """The runnable script and what the manifest records about it."""
        try:
            proof = load_proof(path)
            return exposure(proof, backdrops), proof_provenance(path, proof)
        except ProofError as exc:
            raise DriveError(str(exc)) from None

    scripts = proof_dirs(drives_dir)
    if not scripts and any(Path(drives_dir).glob("*.drive.toml")):
        raise DriveError(
            f"{drives_dir} holds pre-0.20 drive scripts and no proofs; "
            "run `darkroom migrate` to carry them into proofs/"
        )
    if not scripts:
        raise DriveError(f"no proofs in {drives_dir}")
    scripts, selection = select_proofs(
        scripts, lambda p: _load(p)[0], scenario=scenario, tags=tags, touching=touching
    )
    if not scripts:
        if selection == f"--scenario {scenario}":
            raise DriveError(f"no proofs for scenario {scenario!r} in {drives_dir}")
        raise DriveError(f"no proofs in {drives_dir} match {selection}")

    containers = resolve_container_mode(containers_mode, adapter)
    if containers and adapter.environment_build:
        built = subprocess.run(
            ["/bin/sh", "-c", adapter.environment_build],
            env=scrubbed_environment(),
            cwd=adapter.root, capture_output=True, text=True,
        )
        if built.returncode != 0:
            raise DriveError(
                "environment build failed: "
                + (built.stdout + built.stderr).strip()[-800:]
            )

    saved_env = {
        key: os.environ.get(key) for key in ("EVIDENCE_MODE", "EVIDENCE_DIR")
    }
    os.environ["EVIDENCE_MODE"] = "1"
    os.environ.setdefault(
        "EVIDENCE_DIR", str(adapter.resolve(adapter.evidence_dir))
    )
    run = start_run(project=adapter.name)
    report = DriveReport(selection=selection)
    owner: _Services | None = None
    pool: ServicePool | None = None
    try:
        if adapter.services and not containers and _any_draws_from_pool(scripts, _load):
            # the run's services, started once; each scenario draws its
            # own database or name from them instead of booting its own
            owner = _Services(adapter)
            pool = owner.pool()
        if workers > 1 and len(scripts) > 1:
            report = _drive_pooled(
                adapter, run, scripts, backdrops_path, containers, workers,
                pool=pool, all_steps=all_steps,
            )
            report.selection = selection
        else:
            for path in scripts:
                name = path.name
                try:
                    script, provenance = _load(path)
                    report.results.append(
                        drive_scenario(
                            adapter, script, containers=containers, provenance=provenance,
                            pool=pool, run_id=run.run_id, all_steps=all_steps,
                        )
                    )
                except DriveError as exc:
                    # a scenario that cannot even boot is a failed scenario,
                    # not a failed drive — later scenarios still run, and the
                    # failure detail lands in the harness log for the builder
                    report.results.append(
                        ScenarioResult(
                            scenario=name,
                            steps=[StepResult("boot", "serve", ok=False, detail=str(exc))],
                        )
                    )
    finally:
        if owner is not None:
            owner.stop()
        _write_harness_log(run, report)
        end_run()
        prune_runs(adapter)
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return report


def prune_runs(adapter: ProjectAdapter) -> list[Path]:
    """Keep the newest ``[evidence] keep_runs`` run directories plus every
    run a gate cites; remove the rest. Nothing is pruned unless the
    adapter sets ``keep_runs``. Returns the directories removed."""
    keep = adapter.keep_runs
    if keep is None:
        return []
    runs_dir = adapter.resolve(adapter.evidence_dir) / "runs"
    if not runs_dir.is_dir():
        return []
    cited: set[str] = set()
    from darkroom.homedir import gates_file

    gates = gates_file(adapter)
    try:
        data = json.loads(gates.read_text())
        cited = {str(p.get("run_id")) for p in data.get("peaks", []) if p.get("run_id")}
    except (OSError, ValueError):
        pass
    runs = sorted((p for p in runs_dir.iterdir() if p.is_dir()), key=lambda p: p.name)
    removed = []
    for path in runs[: max(0, len(runs) - keep)]:
        if path.name in cited:
            continue
        import shutil

        shutil.rmtree(path, ignore_errors=True)
        removed.append(path)
    return removed


def _write_harness_log(run, report: DriveReport) -> None:
    """Harness diagnostics beside the manifest — builder-visible by design.

    Step names and failure details are spec-level information (the
    sanitized scenarios already state them); criteria and scores never
    appear here.
    """
    if run is None or not getattr(run, "evidence_mode", False):
        return
    lines = [f"selection: {report.selection}"]
    for result in report.results:
        lines.append(f"scenario {result.scenario}: {'ok' if result.ok else 'FAILED'}")
        for step in result.steps:
            if step.status == "skipped":
                status = f"SKIPPED {step.skipped_because}"
            elif step.ok:
                status = "ok"
            else:
                status = f"FAIL {step.detail}"
            lines.append(f"  {step.name} [{step.kind}] {status}")

        # A summary after the steps, because the point of running them all is
        # that a reader sees every unmet expectation at once rather than
        # scanning for the first FAIL. Skipped steps are listed apart: they
        # are consequences of a failure above, not defects of their own, and
        # a builder that treats them as separate spends an iteration on
        # symptoms.
        failed, skipped = result.failed, result.skipped
        if failed or skipped:
            passed = len(result.steps) - len(failed) - len(skipped)
            lines.append(
                f"  -- {len(result.steps)} steps: {passed} passed, "
                f"{len(failed)} failed, {len(skipped)} skipped"
            )
            for step in failed:
                lines.append(f"  -- failed: {step.name}: {step.detail}")
            for step in skipped:
                lines.append(f"  -- skipped: {step.name}: {step.skipped_because}")
    run.run_dir.mkdir(parents=True, exist_ok=True)
    (run.run_dir / "harness.log").write_text("\n".join(lines) + "\n")
