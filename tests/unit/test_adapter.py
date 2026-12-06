"""Unit tests for the project adapter and preflight."""

from pathlib import Path

import pytest

from darkroom.adapter import (
    CAPTURE_COMMAND,
    LEGACY_CAPTURE_COMMAND,
    LEGACY_SPECS_KEY,
    SPECS_KEY,
    find_adapter,
    loads_adapter,
    scenario_key,
)
from darkroom.preflight import preflight

FULL_ADAPTER = """
schema_version = "1.0"

[project]
name = "bookbinder"

[commands]
build = "make build"
capture = "EVIDENCE_MODE=1 pytest -k {scenario}"

[evidence]
dir = "proof"
contract = "evidence-contract.toml"
gates = "gates.json"

[scenarios]
specs = "scenarios/*.feature"

[defaults]
trials = 3
"""


class TestAdapterModel:
    def test_full_document(self, tmp_path):
        adapter = loads_adapter(FULL_ADAPTER, root=tmp_path)
        assert adapter.name == "bookbinder"
        assert adapter.evidence_dir == Path("proof")
        assert adapter.gates_path == Path("gates.json")
        assert adapter.defaults == {"trials": 3}
        assert adapter.resolve(adapter.evidence_dir) == tmp_path / "proof"

    def test_defaults(self, tmp_path):
        adapter = loads_adapter('[project]\nname = "p"', root=tmp_path)
        assert adapter.evidence_dir == Path("evidence")
        assert adapter.contract_path is None
        assert adapter.specs == ""

    def test_missing_name_rejected(self, tmp_path):
        with pytest.raises(ValueError, match="missing"):
            loads_adapter("[commands]\ntest = 'x'", root=tmp_path)

    def test_empty_command_rejected(self, tmp_path):
        with pytest.raises(ValueError, match="non-empty"):
            loads_adapter('[project]\nname = "p"\n[commands]\ntest = ""', root=tmp_path)

    def test_command_substitution(self, tmp_path):
        adapter = loads_adapter(FULL_ADAPTER, root=tmp_path)
        assert (
            adapter.command("capture", scenario="approve_flow")
            == "EVIDENCE_MODE=1 pytest -k approve_flow"
        )

    def test_missing_substitution_named(self, tmp_path):
        adapter = loads_adapter(FULL_ADAPTER, root=tmp_path)
        with pytest.raises(ValueError, match=r"\{scenario\}"):
            adapter.command("capture")

    def test_unknown_command(self, tmp_path):
        adapter = loads_adapter(FULL_ADAPTER, root=tmp_path)
        with pytest.raises(KeyError, match="deploy"):
            adapter.command("deploy")

    def test_find_adapter_walks_up(self, tmp_path):
        (tmp_path / "darkroom.toml").write_text('[project]\nname = "p"')
        nested = tmp_path / "src" / "deep"
        nested.mkdir(parents=True)
        assert find_adapter(nested) == tmp_path / "darkroom.toml"

    def test_find_adapter_none(self, tmp_path):
        assert find_adapter(tmp_path) is None


def _project(tmp_path, adapter_text=FULL_ADAPTER, specs=(), proofs=(), contract=True):
    """A tenant with specs, and proof folders in the home (``DARKROOM_HOME``
    is set per test) named for the scenarios they prove."""
    import os
    import re as _re

    (tmp_path / "darkroom.toml").write_text(adapter_text)
    scenario_dir = tmp_path / "scenarios"
    scenario_dir.mkdir(exist_ok=True)
    for name in specs:
        (scenario_dir / name).write_text("Feature: x")
    project = _re.search(r'name = "([^"]+)"', adapter_text).group(1)
    for scenario in proofs:
        folder = Path(os.environ["DARKROOM_HOME"]) / "projects" / project / "proofs" / scenario
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "exposure.toml").write_text(
            f'scenario = "{scenario}"\n[[step]]\nname = "hit"\nurl = "{{base_url}}/"\n'
            'expect = { status = 200 }\n'
        )
        (folder / "rubric.toml").write_text(
            'version = "1"\n[[criterion]]\nid = "c"\npoints = 1\n'
            'description = "d"\nwitnesses = ["hit"]\n'
        )
    if contract:
        (tmp_path / "evidence-contract.toml").write_text(
            '[[scenario]]\nname = "s"\n[[scenario.requires]]\nkind = "log"'
        )
    return tmp_path / "darkroom.toml"


def _write_gate(adapter_path, *scenarios):
    """Record a peak per scenario in the home's gate file."""
    import json

    from darkroom.adapter import load_adapter
    from darkroom.homedir import gates_file

    path = gates_file(load_adapter(adapter_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "project": "bookbinder",
                "peaks": [
                    {
                        "scenario": name,
                        "score": 100.0,
                        "run_id": "r1",
                        "recorded_at": "2026-01-01T00:00:00",
                        "rubric_version": "1",
                    }
                    for name in scenarios
                ],
            }
        )
    )


class TestWhichSpecsAreInPlay:
    """The key that says which specs a project is authoring against.

    It was ``spec_glob``, which named its mechanism in shell jargon and
    read like a declaration of scope. It is not scope: the proofs in the
    operator home are the suite. This key reports which specs have no
    proof yet, so it may widen the work it names and can never narrow
    what is examined.
    """

    def test_the_declared_pattern_is_read(self, tmp_path):
        adapter = loads_adapter(FULL_ADAPTER, root=tmp_path)
        assert adapter.specs == "scenarios/*.feature"
        assert adapter.specs_key == SPECS_KEY

    def test_the_legacy_name_still_resolves(self, tmp_path):
        text = FULL_ADAPTER.replace(f"{SPECS_KEY} =", f"{LEGACY_SPECS_KEY} =")
        adapter = loads_adapter(text, root=tmp_path)
        assert adapter.specs == "scenarios/*.feature"
        assert adapter.specs_key == LEGACY_SPECS_KEY

    def test_the_current_name_wins_when_both_are_declared(self, tmp_path):
        text = FULL_ADAPTER.replace(
            f'{SPECS_KEY} = "scenarios/*.feature"',
            f'{SPECS_KEY} = "current/*.feature"\n'
            f'{LEGACY_SPECS_KEY} = "legacy/*.feature"',
        )
        adapter = loads_adapter(text, root=tmp_path)
        assert adapter.specs == "current/*.feature"

    def test_neither_declared_is_no_pattern(self, tmp_path):
        adapter = loads_adapter('[project]\nname = "p"', root=tmp_path)
        assert adapter.specs == "" and adapter.specs_key is None
        assert adapter.spec_files() == []


class TestFindingTheSpecThatNamesAScenario:
    """A proof is judged against the spec carrying its name, wherever that
    spec sits. Walking the declared pattern instead let a line in the
    tenant's own config decide how much of the published surface its own
    judging was shown."""

    def _tenant(self, tmp_path, *relative):
        (tmp_path / "darkroom.toml").write_text(FULL_ADAPTER)
        for rel in relative:
            path = tmp_path / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Feature: x\n")
        return loads_adapter(FULL_ADAPTER, root=tmp_path)

    def test_a_spec_outside_the_declared_pattern_is_still_found(self, tmp_path):
        adapter = self._tenant(tmp_path, "scenarios/018-later/arrives.feature")
        assert adapter.spec_files() == []  # the pattern does not reach it
        found = adapter.spec_for("arrives")
        assert found is not None and found.name == "arrives.feature"

    def test_hyphens_and_underscores_pair(self, tmp_path):
        adapter = self._tenant(tmp_path, "scenarios/a-note-is-filed.feature")
        assert adapter.spec_for("a_note_is_filed") is not None

    def test_a_scenario_with_no_spec_is_none(self, tmp_path):
        adapter = self._tenant(tmp_path, "scenarios/one.feature")
        assert adapter.spec_for("another") is None
        assert adapter.spec_for("") is None

    def test_the_pattern_still_decides_what_spec_files_reports(self, tmp_path):
        adapter = self._tenant(
            tmp_path, "scenarios/inside.feature", "elsewhere/outside.feature"
        )
        assert [p.name for p in adapter.spec_files()] == ["inside.feature"]


class TestThePairingKey:
    def test_separators_and_case_do_not_matter(self):
        assert scenario_key("a-note_is.feature") == scenario_key("A_Note-Is")

    def test_only_the_stem_counts(self):
        assert scenario_key("filed.feature") == scenario_key("filed.surfaces")


class TestTheCaptureHook:
    """Which declared command produces the evidence a judge scores.

    It was called `test`, which named the wrong thing: every project
    already has a thing called test and it is the unit suite, so the
    natural mapping is wrong in a way that costs a whole campaign -- the
    suite passes, writes no evidence, and the judge re-scores whatever
    run was already on disk.
    """

    def _adapter(self, tmp_path, commands: str):
        return loads_adapter(
            f'[project]\nname = "p"\n[commands]\n{commands}\n', root=tmp_path
        )

    def test_the_current_name_is_the_hook(self, tmp_path):
        adapter = self._adapter(tmp_path, 'capture = "dk expose -s {scenario}"')
        assert adapter.capture_key == CAPTURE_COMMAND
        assert adapter.capture_command(scenario="x") == "dk expose -s x"

    def test_the_legacy_name_still_resolves(self, tmp_path):
        # a hook that silently stopped being read would reproduce the
        # exact defect the rename exists to prevent
        adapter = self._adapter(tmp_path, 'test = "dk expose -s {scenario}"')
        assert adapter.capture_key == LEGACY_CAPTURE_COMMAND
        assert adapter.capture_command(scenario="y") == "dk expose -s y"

    def test_the_current_name_wins_over_the_legacy_one(self, tmp_path):
        adapter = self._adapter(tmp_path, 'test = "make test"\ncapture = "dk"')
        assert adapter.capture_key == CAPTURE_COMMAND
        assert adapter.capture_template == "dk"

    def test_no_hook_resolves_to_nothing_and_says_so(self, tmp_path):
        adapter = self._adapter(tmp_path, 'build = "make"')
        assert adapter.capture_key is None
        assert adapter.capture_template == ""
        with pytest.raises(KeyError, match="nothing can produce evidence"):
            adapter.capture_command()

    def test_a_placeholder_without_a_value_is_named(self, tmp_path):
        adapter = self._adapter(tmp_path, 'capture = "dk -s {scenario}"')
        with pytest.raises(ValueError, match="scenario"):
            adapter.capture_command()


class TestPreflight:
    def test_wired_project_passes(self, tmp_path):
        adapter = _project(
            tmp_path,
            specs=["staff_login.feature"],
            proofs=["staff_login"],
        )
        result = preflight(adapter)
        assert result.ok, [f.message for f in result.errors]
        assert not result.warnings

    def test_normalized_stem_pairing(self, tmp_path):
        # a dashed spec name pairs with its snake_case proof
        adapter = _project(
            tmp_path,
            specs=["pay-invoices.feature"],
            proofs=["pay_invoices"],
        )
        assert preflight(adapter).ok

    def test_missing_capture_command_is_error(self, tmp_path):
        adapter = _project(
            tmp_path,
            adapter_text='[project]\nname = "p"\n[commands]\nbuild = "make"',
            contract=False,
        )
        result = preflight(adapter)
        assert any(f.code == "missing-command" for f in result.errors)

    def test_the_legacy_hook_name_warns_without_failing(self, tmp_path):
        # honored, so an existing tenant keeps running -- but said out
        # loud, because silence is what let one wire its unit suite here
        result = preflight(
            _project(
                tmp_path,
                adapter_text=FULL_ADAPTER.replace("capture =", "test ="),
                specs=["s.feature"],
                proofs=["s"],
            )
        )
        assert result.ok
        assert [f.code for f in result.warnings] == ["legacy-capture-command"]

    def test_both_names_at_once_says_which_one_runs(self, tmp_path):
        # which hook runs is not something a reader should have to infer
        result = preflight(
            _project(
                tmp_path,
                adapter_text=FULL_ADAPTER.replace(
                    'capture = "EVIDENCE_MODE=1 pytest -k {scenario}"',
                    'test = "make test"\ncapture = "darkroom expose"',
                ),
                specs=["s.feature"],
                proofs=["s"],
            )
        )
        assert result.ok
        finding = next(
            f for f in result.warnings if f.code == "ambiguous-capture-command"
        )
        assert "'capture' is the capture hook" in finding.message
        assert "'test' is ignored" in finding.message

    def test_a_hook_that_captures_nothing_is_an_error(self, tmp_path):
        # well-formed configuration and a hook that produces no evidence
        # are different things, and only the second costs a campaign
        adapter = _project(
            tmp_path,
            adapter_text=FULL_ADAPTER.replace(
                'capture = "EVIDENCE_MODE=1 pytest -k {scenario}"',
                'capture = "true"',
            ),
            specs=["a.feature"],
            proofs=["a"],
        )
        assert preflight(adapter).ok  # static checks are happy
        result = preflight(adapter, run_capture=True)
        assert not result.ok
        assert [f.code for f in result.errors] == ["capture-produced-no-run"]

    def test_a_hook_that_captures_is_accepted(self, tmp_path):
        adapter = _project(
            tmp_path,
            adapter_text=FULL_ADAPTER.replace(
                'capture = "EVIDENCE_MODE=1 pytest -k {scenario}"',
                'capture = "mkdir -p proof/runs/r1/a"',
            ),
            specs=["a.feature"],
            proofs=["a"],
        )
        result = preflight(adapter, run_capture=True)
        assert result.ok, [f.message for f in result.errors]
        assert not result.warnings

    def test_a_hook_that_ignores_its_scenario_is_warned_about(self, tmp_path):
        # a hook capturing the whole suite looks fine by run count alone
        adapter = _project(
            tmp_path,
            adapter_text=FULL_ADAPTER.replace(
                'capture = "EVIDENCE_MODE=1 pytest -k {scenario}"',
                'capture = "mkdir -p proof/runs/r1/something_else"',
            ),
            specs=["a.feature"],
            proofs=["a"],
        )
        result = preflight(adapter, run_capture=True)
        assert result.ok  # a run exists, so this is not fatal
        assert [f.code for f in result.warnings] == ["capture-missing-scenario"]

    def test_the_legacy_specs_key_is_honored_and_said_out_loud(self, tmp_path):
        adapter = _project(
            tmp_path,
            adapter_text=FULL_ADAPTER.replace(
                f"{SPECS_KEY} =", f"{LEGACY_SPECS_KEY} ="
            ),
            specs=["a.feature"],
            proofs=["a"],
        )
        result = preflight(adapter)
        assert result.ok  # honored, so nothing is fatal
        assert "legacy-specs-key" in {f.code for f in result.warnings}

    def test_both_specs_keys_declared_says_which_is_read(self, tmp_path):
        adapter = _project(
            tmp_path,
            adapter_text=FULL_ADAPTER.replace(
                f'{SPECS_KEY} = "scenarios/*.feature"',
                f'{SPECS_KEY} = "scenarios/*.feature"\n'
                f'{LEGACY_SPECS_KEY} = "elsewhere/*.feature"',
            ),
            specs=["a.feature"],
            proofs=["a"],
        )
        result = preflight(adapter)
        assert result.ok
        finding = next(
            f for f in result.warnings if f.code == "ambiguous-specs-key"
        )
        assert SPECS_KEY in finding.message and "ignored" in finding.message

    def test_a_gate_with_no_proof_is_an_error(self, tmp_path, monkeypatch):
        # the ratchet holds a peak nothing will measure again, so nothing
        # can defend it -- the one side of the three that is never progress
        adapter = _project(tmp_path, specs=["a.feature"], proofs=["a"])
        _write_gate(adapter, "a")
        assert preflight(adapter).ok
        _write_gate(adapter, "departed")
        finding = next(
            f for f in preflight(adapter).errors if f.code == "gate-without-proof"
        )
        assert "departed" in finding.message

    def test_gates_with_no_proofs_at_all_still_error(self, tmp_path):
        # the worst form of it, not an exempt one
        adapter = _project(tmp_path, specs=["a.feature"], proofs=[])
        _write_gate(adapter, "a")
        assert any(
            f.code == "gate-without-proof" for f in preflight(adapter).errors
        )

    def test_a_proof_with_no_gate_is_silent(self, tmp_path):
        # an unconverged scenario is ordinary unfinished work
        adapter = _project(tmp_path, specs=["a.feature"], proofs=["a"])
        result = preflight(adapter)
        assert result.ok
        assert not [f for f in result.findings if "gate" in f.code]

    def test_no_specs_is_error(self, tmp_path):
        adapter = _project(tmp_path, specs=[])
        result = preflight(adapter)
        assert any(f.code == "no-specs" for f in result.errors)

    def test_old_layout_in_home_is_an_error(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        adapter = _project(
            tmp_path,
            adapter_text='[project]\nname = "p"\n[commands]\ntest = "darkroom expose"',
            contract=False,
        )
        home = tmp_path / "home" / "projects" / "p"
        (home / "vault").mkdir(parents=True)
        assert "old-layout" not in {f.code for f in preflight(adapter).errors}
        (home / "vault" / "flow.rubric.toml").write_text("")
        finding = next(f for f in preflight(adapter).errors if f.code == "old-layout")
        assert "darkroom migrate" in finding.message

    def test_unpaired_spec_is_warning(self, tmp_path):
        adapter = _project(tmp_path, specs=["lonely.feature"], proofs=["other"])
        result = preflight(adapter)
        assert result.ok  # warnings only
        codes = {f.code for f in result.warnings}
        assert "unpaired-spec" in codes

    def test_declared_missing_contract_is_error(self, tmp_path):
        adapter = _project(
            tmp_path,
            specs=["a.feature"],
            proofs=["a"],
            contract=False,
        )
        result = preflight(adapter)
        assert any(f.code == "missing-contract" for f in result.errors)

    def test_unparseable_contract_is_error(self, tmp_path):
        adapter = _project(
            tmp_path, specs=["a.feature"], proofs=["a"], contract=False
        )
        (tmp_path / "evidence-contract.toml").write_text("[[scenario]]\n")  # no name
        result = preflight(adapter)
        assert any(f.code == "contract-error" for f in result.errors)

    def test_unloadable_adapter(self, tmp_path):
        bad = tmp_path / "darkroom.toml"
        bad.write_text("[project")
        result = preflight(bad)
        assert any(f.code == "adapter-error" for f in result.errors)


class TestPreflightAndRunCLI:
    def test_preflight_cli(self, tmp_path, capsys, monkeypatch):
        # --no-capture is the static path: this tenant's hook is a pytest
        # invocation that would produce nothing here
        _project(tmp_path, specs=["a.feature"], proofs=["a"])
        monkeypatch.chdir(tmp_path)
        from darkroom.cli import main

        assert main(["preflight", "--no-capture"]) == 0
        assert "ok:" in capsys.readouterr().out
        assert main(["preflight", "--json", "--no-capture"]) == 0
        import json as json_module

        assert json_module.loads(capsys.readouterr().out)["ok"] is True

    def test_preflight_cli_runs_the_capture_hook_by_default(
        self, tmp_path, capsys, monkeypatch
    ):
        # the operator running `darkroom preflight` is asking exactly
        # whether the hook captures, so it runs unless told not to
        _project(
            tmp_path,
            adapter_text=FULL_ADAPTER.replace(
                'capture = "EVIDENCE_MODE=1 pytest -k {scenario}"',
                'capture = "true"',
            ),
            specs=["a.feature"],
            proofs=["a"],
        )
        monkeypatch.chdir(tmp_path)
        from darkroom.cli import main

        assert main(["preflight"]) == 1
        assert "produced no new run" in capsys.readouterr().out

    def test_run_executes_command(self, tmp_path, monkeypatch):
        (tmp_path / "darkroom.toml").write_text(
            '[project]\nname = "p"\n[commands]\ntouchit = "touch made-{scenario}.txt"'
        )
        monkeypatch.chdir(tmp_path)
        from darkroom.cli import main

        assert main(["run", "touchit", "--scenario", "x"]) == 0
        assert (tmp_path / "made-x.txt").exists()

    def test_run_propagates_exit_code(self, tmp_path, monkeypatch):
        (tmp_path / "darkroom.toml").write_text(
            '[project]\nname = "p"\n[commands]\nfail = "exit 7"'
        )
        monkeypatch.chdir(tmp_path)
        from darkroom.cli import main

        assert main(["run", "fail"]) == 7

    def test_run_missing_placeholder(self, tmp_path, capsys, monkeypatch):
        (tmp_path / "darkroom.toml").write_text(
            '[project]\nname = "p"\n[commands]\ntest = "pytest -k {scenario}"'
        )
        monkeypatch.chdir(tmp_path)
        from darkroom.cli import main

        assert main(["run", "test"]) == 2
        assert "{scenario}" in capsys.readouterr().out

    def test_run_capture_writes_transcript(self, tmp_path, capsys, monkeypatch):
        (tmp_path / "darkroom.toml").write_text(
            '[project]\nname = "p"\n[commands]\nsay = "echo hello"'
        )
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
        monkeypatch.delenv("EVIDENCE_MODE", raising=False)
        from darkroom.cli import main

        assert main(["run", "say", "--capture"]) == 0
        out = capsys.readouterr().out
        assert "transcript:" in out
        import json as json_module

        transcript_path = Path(out.split("transcript: ")[1].strip())
        transcript = json_module.loads(transcript_path.read_text())
        assert transcript["stdout"].strip() == "hello"
