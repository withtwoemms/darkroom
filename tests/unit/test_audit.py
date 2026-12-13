"""The witnessability audit: static rubric-vs-drive cross-checks."""

import textwrap

from darkroom.audit import audit, has_errors, producible_kinds
from darkroom.cli import main
from darkroom.vault import FilesystemVault

RUBRIC_NEEDS_LOG = """
feature_id = "expiry"
version = "1"
scenario = "expiry"

[[criterion]]
id = "expires"
points = 10
description = "d"
evidence = ["http_transcript", "log"]
"""

DRIVE_HTTP_ONLY = """
scenario = "expiry"

[[step]]
name = "poll"
kind = "http"
url = "{base_url}/x"
"""

DRIVE_WITH_ASSERT = DRIVE_HTTP_ONLY + """
[[step]]
name = "transition"
kind = "assert"
that = "{a} == {a}"
"""


def _proof(where, rubric_text, exposure_text, scenario="expiry"):
    folder = where / scenario
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "exposure.toml").write_text(textwrap.dedent(exposure_text))
    (folder / "rubric.toml").write_text(textwrap.dedent(rubric_text))
    return folder


def _vault(tmp_path, rubric_text, exposure_text):
    """A vault whose proofs hold one scenario; returns (vault, proofs dir)."""
    proofs = tmp_path / "proofs"
    _proof(proofs, rubric_text, exposure_text)
    vault = FilesystemVault(tmp_path / "vault", proofs=proofs)
    vault.initialize()
    return vault, proofs


class TestAudit:
    def test_unproducible_kind_is_an_error(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_NEEDS_LOG, DRIVE_HTTP_ONLY))
        assert has_errors(findings)
        assert "['log']" in findings[0].message

    def test_assert_step_makes_log_witnessable(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_NEEDS_LOG, DRIVE_WITH_ASSERT))
        assert findings == []

    def test_record_flag_produces_video(self):
        assert "video" in producible_kinds({"record": True, "step": []})
        assert producible_kinds({"step": [{"kind": "wait"}]}) == set()

    def test_browser_steps_produce_log_and_screenshot(self):
        kinds = producible_kinds(
            {"step": [{"kind": "goto"}, {"kind": "screenshot"}]}
        )
        assert kinds == {"log", "screenshot"}


class TestAuditCli:
    def test_cli_reports_and_exits_nonzero(self, tmp_path, capsys, monkeypatch):
        root = tmp_path / "tenant"
        root.mkdir()
        (root / "darkroom.toml").write_text('[project]\nname = "press"\n')
        home = tmp_path / "home"
        monkeypatch.setenv("DARKROOM_HOME", str(home))
        project = home / "projects" / "press"
        _proof(project / "proofs", RUBRIC_NEEDS_LOG, DRIVE_HTTP_ONLY)
        (project / "operator.toml").write_text('[judge]\nmodel = "m"\n')
        monkeypatch.chdir(root)

        assert main(["audit"]) == 1
        out = capsys.readouterr().out
        assert "expiry:" in out and "  error:" in out
        assert "audit: 1 error(s)" in out and "by code:" in out

    def test_cli_clean_vault_exits_zero(self, tmp_path, capsys, monkeypatch):
        root = tmp_path / "tenant"
        root.mkdir()
        (root / "darkroom.toml").write_text('[project]\nname = "press"\n')
        home = tmp_path / "home"
        monkeypatch.setenv("DARKROOM_HOME", str(home))
        project = home / "projects" / "press"
        _proof(project / "proofs", RUBRIC_NEEDS_LOG, DRIVE_WITH_ASSERT)
        (project / "operator.toml").write_text('[judge]\nmodel = "m"\n')
        monkeypatch.chdir(root)

        assert main(["audit"]) == 0
        assert "every criterion is witnessable" in capsys.readouterr().out


RUBRIC_CITES = """
feature_id = "expiry"
version = "1"
scenario = "expiry"

[[criterion]]
id = "expires"
points = 10
description = "d"
evidence = ["log"]
witnesses = ["transition"]
"""

DRIVE_GOTO_BARE = """
scenario = "expiry"

[[step]]
name = "transition"
kind = "goto"
url = "{base_url}/x"
"""

DRIVE_GOTO_EXPECT = DRIVE_GOTO_BARE + """expect = { body_contains = "x" }
"""


class TestWitnessCitations:
    def test_cited_assert_is_a_witness(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_CITES, DRIVE_WITH_ASSERT))
        assert findings == []

    def test_missing_cited_step_is_an_error(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_CITES, DRIVE_HTTP_ONLY))
        assert has_errors(findings)
        assert "witness 'transition'" in findings[-1].message

    def test_bare_goto_cannot_be_a_witness(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_CITES, DRIVE_GOTO_BARE))
        assert has_errors(findings)
        assert "leaves no record" in findings[-1].message

    def test_goto_with_expect_is_a_witness(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_CITES, DRIVE_GOTO_EXPECT))
        assert findings == []

    def test_expect_makes_log_producible(self):
        assert "log" in producible_kinds(
            {"step": [{"kind": "http", "expect": {"status": 200}}]}
        )


DRIVE_GEOMETRY_ON_HTTP = """
scenario = "expiry"

[[step]]
name = "transition"
kind = "assert"
that = "{a} == {a}"

[[step]]
name = "read_page"
kind = "http"
url = "{base_url}/x"
expect = { status = 200, no_overlap = "td" }
"""

DRIVE_GEOMETRY_ON_BROWSER = """
scenario = "expiry"

[[step]]
name = "transition"
kind = "goto"
url = "{base_url}/x"
expect = { no_overlap = ".page-header > *", no_page_overflow = true }
"""


class TestAbsenceWithoutSettle:
    """#140: the absence forms do not wait, so a browser step with nothing
    to settle the page asserts an absence of a page that had not rendered —
    and passes. The engine refuses it; the audit says so for free."""

    def _script(self, expect: dict) -> dict:
        return {"step": [{"name": "the_list", "kind": "screenshot", "expect": expect}]}

    def test_absence_alone_is_an_error(self):
        from darkroom.audit import _absence_without_settle

        findings = _absence_without_settle(
            "expiry", self._script({"selector_absent": "#notes li"})
        )
        assert len(findings) == 1
        assert findings[0].code == "absence-without-settle"
        assert findings[0].severity == "error"
        assert "['selector_absent']" in findings[0].message

    def test_a_settling_expectation_beside_it_is_fine(self):
        from darkroom.audit import _absence_without_settle

        assert _absence_without_settle(
            "expiry",
            self._script({"selector_visible": "#notes", "selector_absent": "#notes li"}),
        ) == []

    def test_a_transcript_step_is_not_asked_to_settle_anything(self):
        from darkroom.audit import _absence_without_settle

        script = {
            "step": [
                {"name": "read", "kind": "http", "expect": {"body_lacks": "Traceback"}}
            ]
        }
        assert _absence_without_settle("expiry", script) == []


class TestHeaderClaims:
    """Headers (drive-scripts 1.12) are read off a response envelope, and
    only an http step has one. Both refusals cost a run to learn at the
    step; the audit says so before a container boots."""

    def _findings(self, script):
        from darkroom.audit import _header_findings

        return _header_findings("quote_intake", script)

    def test_a_header_claim_on_a_command_step_is_an_error(self):
        findings = self._findings(
            {
                "step": [
                    {
                        "name": "permission_names_the_storefront",
                        "kind": "command",
                        "expect": {"headers": {"access-control-allow-origin": "x"}},
                    }
                ]
            }
        )
        assert [f.code for f in findings] == ["headers-off-response"]
        assert "(command)" in findings[0].message
        assert "['headers']" in findings[0].message

    def test_a_header_claim_on_an_http_step_is_fine(self):
        assert (
            self._findings(
                {
                    "step": [
                        {
                            "name": "permission_names_the_storefront",
                            "kind": "http",
                            "expect": {
                                "headers_contain": {
                                    "access-control-allow-methods": "POST"
                                }
                            },
                        }
                    ]
                }
            )
            == []
        )

    def test_an_http_step_is_the_default_kind(self):
        """`kind` is omitted far more often than it is written, and a
        default read as non-http would refuse every real header claim."""
        assert (
            self._findings(
                {
                    "step": [
                        {"name": "read", "expect": {"headers": {"etag": '"n-7"'}}}
                    ]
                }
            )
            == []
        )

    def test_a_redacted_header_is_named_before_the_run(self):
        findings = self._findings(
            {
                "step": [
                    {
                        "name": "the_session_is_safe",
                        "kind": "http",
                        "expect": {"headers_contain": {"Set-Cookie": "HttpOnly"}},
                    }
                ]
            }
        )
        assert [f.code for f in findings] == ["header-redacted"]
        assert "'Set-Cookie'" in findings[0].message

    def test_a_redacted_header_is_named_in_a_save_too(self):
        findings = self._findings(
            {
                "step": [
                    {
                        "name": "sign_in",
                        "kind": "http",
                        "save_headers": {"session": "set-cookie"},
                    }
                ]
            }
        )
        assert [f.code for f in findings] == ["header-redacted"]

    def test_save_headers_off_an_http_step_is_an_error(self):
        findings = self._findings(
            {
                "step": [
                    {
                        "name": "dump_them",
                        "kind": "command",
                        "save_headers": {"tag": "etag"},
                    }
                ]
            }
        )
        assert [f.code for f in findings] == ["headers-off-response"]
        assert "save_headers" in findings[0].message


class TestGeometricExpectations:
    """Geometry (drive-scripts 1.9) needs a live page. The engine refuses
    it on an http or command step, which costs a run to learn; the audit
    says so for free, before the run."""

    def test_geometry_on_an_http_step_is_an_error(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_CITES, DRIVE_GEOMETRY_ON_HTTP))
        assert has_errors(findings)
        finding = findings[-1]
        assert finding.code == "geometry-off-page"
        assert "'read_page' (http)" in finding.message
        assert "['no_overlap']" in finding.message

    def test_geometry_on_a_browser_step_is_fine(self, tmp_path):
        findings = audit(*_vault(tmp_path, RUBRIC_CITES, DRIVE_GEOMETRY_ON_BROWSER))
        assert findings == []

    def test_the_1_10_keys_are_caught_the_same_way(self, tmp_path):
        from darkroom.audit import _geometry_findings

        script = {
            "step": [
                {
                    "name": "read_page",
                    "kind": "http",
                    "expect": {
                        "min_gap": {"selector": ".page-header > *", "px": 8},
                        "max_lines": {"selector": "time", "lines": 1},
                    },
                }
            ]
        }
        findings = _geometry_findings("expiry", script)
        assert len(findings) == 1
        assert findings[0].code == "geometry-off-page"
        assert "['max_lines', 'min_gap']" in findings[0].message

    def test_an_exposure_without_a_rubric_is_still_checked(self, tmp_path):
        # the finding is a defect in the exposure alone, so it does not
        # wait for a sealed rubric to be reported
        from darkroom.audit import _geometry_findings

        script = {
            "step": [
                {"name": "run_it", "kind": "command", "expect": {"within_viewport": "#x"}}
            ]
        }
        findings = _geometry_findings("unsealed", script)
        assert len(findings) == 1 and findings[0].severity == "error"


class TestPageSaves:
    """A browser `save` (drive-scripts 1.13) addresses a rendered page by
    selector, an http `save` addresses a JSON body by `$.` path. Each form
    on the other kind of step is refused at the step, a run late."""

    def _findings(self, script):
        from darkroom.audit import _page_save_findings

        return _page_save_findings("a_link_to_us_looks_like_us", script)

    def test_a_page_address_on_an_http_step_is_an_error(self):
        findings = self._findings(
            {
                "step": [
                    {
                        "name": "read_the_note",
                        "kind": "http",
                        "save": {"row": "[data-row] >> text"},
                    }
                ]
            }
        )
        assert [f.code for f in findings] == ["page-save-off-browser"]
        assert "$.field.sub" in findings[0].message

    def test_a_body_path_on_a_browser_step_is_an_error(self):
        findings = self._findings(
            {
                "step": [
                    {
                        "name": "read_the_page",
                        "kind": "goto",
                        "url": "{base_url}/notes",
                        "save": {"row": "$.notes[0].id"},
                    }
                ]
            }
        )
        assert [f.code for f in findings] == ["page-save-off-browser"]
        assert "no response body" in findings[0].message

    def test_an_address_naming_no_read_is_an_error(self):
        findings = self._findings(
            {
                "step": [
                    {"name": "read", "kind": "click", "save": {"row": "[data-row]"}}
                ]
            }
        )
        assert [f.code for f in findings] == ["page-save-malformed"]
        assert "attr:<name>" in findings[0].message

    def test_an_http_save_is_still_the_common_case(self):
        assert (
            self._findings(
                {"step": [{"name": "file", "save": {"note_id": "$.[0].id"}}]}
            )
            == []
        )

    def test_a_counted_save_with_nothing_to_settle_the_page_is_an_error(self):
        findings = self._findings(
            {
                "step": [
                    {
                        "name": "count_the_rows",
                        "kind": "goto",
                        "url": "{base_url}/notes",
                        "save": {"rows": "[data-row] >> count"},
                    }
                ]
            }
        )
        assert [f.code for f in findings] == ["count-without-settle"]

    def test_a_counted_save_beside_a_settling_expectation_is_fine(self):
        assert (
            self._findings(
                {
                    "step": [
                        {
                            "name": "count_the_rows",
                            "kind": "goto",
                            "url": "{base_url}/notes",
                            "expect": {"selector_visible": "[data-rows]"},
                            "save": {"rows": "[data-row] >> count"},
                        }
                    ]
                }
            )
            == []
        )
