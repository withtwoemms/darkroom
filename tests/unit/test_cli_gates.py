"""Unit tests for the gate and diff CLI subcommands."""

import json
from datetime import datetime
from pathlib import Path

from darkroom.cli import main
from darkroom.evaluation import (
    CriterionResult,
    Evaluation,
    ScenarioEvaluation,
    dump_evaluation,
)
from darkroom.manifest import dump_manifest
from darkroom.model import EvidenceItem, RunManifest, ScenarioBundle


def _write_evaluation(
    path: Path, earned: float, run_id="r2", provenance=None
) -> Path:
    dump_evaluation(
        Evaluation(
            run_id=run_id,
            evaluated_at=datetime(2026, 9, 19),
            rubric_version="1",
            provenance=provenance or {},
            scenarios=[
                ScenarioEvaluation(
                    scenario="flow",
                    criteria=[
                        CriterionResult(
                            criterion="c",
                            passed=earned >= 10,
                            points_earned=earned,
                            points_possible=10,
                        )
                    ],
                )
            ],
        ),
        path,
    )
    return path


class TestGateCommands:
    def test_update_then_check_ok(self, tmp_path, capsys, monkeypatch):
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(tmp_path / "eval.json", earned=9)
        assert main(["gate", "update", str(evaluation), "--commit", "abc123"]) == 0
        out = capsys.readouterr().out
        assert "gates written" in out and "1 peak(s)" in out
        gates = json.loads((tmp_path / "evidence-gates.json").read_text())
        assert gates["peaks"][0]["score"] == 90.0
        assert gates["peaks"][0]["commit"] == "abc123"

        assert main(["gate", "check", str(evaluation)]) == 0
        assert "held [flow]" in capsys.readouterr().out

    def test_check_regression_exits_one(self, tmp_path, capsys, monkeypatch):
        monkeypatch.chdir(tmp_path)
        high = _write_evaluation(tmp_path / "high.json", earned=10)
        main(["gate", "update", str(high)])
        capsys.readouterr()

        low = _write_evaluation(tmp_path / "low.json", earned=6)
        assert main(["gate", "check", str(low)]) == 1
        out = capsys.readouterr().out
        assert "regression [flow]" in out and "FAILED" in out

    def test_check_without_gates_file_is_ok(self, tmp_path, capsys, monkeypatch):
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(tmp_path / "eval.json", earned=9)
        assert main(["gate", "check", str(evaluation)]) == 0
        assert "ungated [flow]" in capsys.readouterr().out

    def test_a_mismatch_is_reported_but_still_ratchets(
        self, tmp_path, capsys, monkeypatch
    ):
        """Default behavior is unchanged on purpose: every evaluation
        written before provenance existed would otherwise stop ratcheting,
        and `gate update` has always taken an evaluation on trust."""
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(
            tmp_path / "eval.json", earned=9, provenance={"tenant_commit": "old"}
        )
        assert main(["gate", "update", str(evaluation), "--commit", "new"]) == 0
        out = capsys.readouterr().out
        assert "provenance commit-mismatch" in out and "gates written" in out

    def test_strict_provenance_refuses_and_writes_nothing(
        self, tmp_path, capsys, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(
            tmp_path / "eval.json", earned=9, provenance={"tenant_dirty": True}
        )
        assert (
            main(
                [
                    "gate", "update", str(evaluation),
                    "--commit", "abc", "--strict-provenance",
                ]
            )
            == 2
        )
        assert "REFUSED" in capsys.readouterr().out
        assert not (tmp_path / "evidence-gates.json").exists()

    def test_strict_provenance_accepts_a_matching_evaluation(
        self, tmp_path, capsys, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(
            tmp_path / "eval.json",
            earned=9,
            provenance={
                "tenant_commit": "abc",
                "tenant_dirty": False,
                "rubric_versions": {"flow": "1"},
            },
        )
        assert (
            main(
                [
                    "gate", "update", str(evaluation),
                    "--commit", "abc", "--strict-provenance",
                ]
            )
            == 0
        )
        assert "gates written" in capsys.readouterr().out

    def test_the_retreat_point_comes_from_the_evidence_unasked(
        self, tmp_path, capsys, monkeypatch
    ):
        """The operator typed no commit, and the peak still names the one
        the evidence was judged against. Typing it was the step that got
        skipped, and a peak with no commit is a floor with nothing to
        retreat to."""
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(
            tmp_path / "eval.json",
            earned=9,
            provenance={"tenant_commit": "45939720b304", "tenant_dirty": False},
        )
        assert main(["gate", "update", str(evaluation)]) == 0
        out = capsys.readouterr().out
        assert "retreat point: 45939720b304" in out
        assert "no-retreat-point" not in out
        written = json.loads((tmp_path / "evidence-gates.json").read_text())
        assert written["peaks"][0]["commit"] == "45939720b304"

    def test_the_tree_is_recorded_beside_the_commit(self, tmp_path, monkeypatch):
        """The commit is the half that does not survive a rewrite, so the
        content it held is written down beside it."""
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(
            tmp_path / "eval.json",
            earned=9,
            provenance={
                "tenant_commit": "45939720b304",
                "tenant_tree": "7ee0a1b2c3d4",
                "tenant_dirty": False,
            },
        )
        assert main(["gate", "update", str(evaluation)]) == 0
        written = json.loads((tmp_path / "evidence-gates.json").read_text())
        assert written["schema_version"] == "1.1"
        assert written["peaks"][0]["commit"] == "45939720b304"
        assert written["peaks"][0]["tree"] == "7ee0a1b2c3d4"

    def test_a_typed_commit_does_not_borrow_the_evidence_tree(
        self, tmp_path, capsys, monkeypatch
    ):
        """An operator naming a commit the evidence was not judged against
        gets `commit-mismatch`, and no tree -- recording the judged
        commit's tree beside their commit would describe two states and
        read as one."""
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(
            tmp_path / "eval.json",
            earned=9,
            provenance={
                "tenant_commit": "aaaaaaaaaaaa",
                "tenant_tree": "7ee0a1b2c3d4",
                "tenant_dirty": False,
            },
        )
        assert main(["gate", "update", str(evaluation), "--commit", "bbbb"]) == 0
        assert "provenance commit-mismatch" in capsys.readouterr().out
        written = json.loads((tmp_path / "evidence-gates.json").read_text())
        assert written["peaks"][0]["commit"] == "bbbb"
        assert written["peaks"][0]["tree"] == ""

    def test_strict_provenance_refuses_a_peak_with_no_retreat_point(
        self, tmp_path, capsys, monkeypatch
    ):
        """Nothing to take from, nothing typed: the case the guard used to
        pass silently, because every check it had was about a commit being
        wrong rather than absent."""
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(tmp_path / "eval.json", earned=9)
        assert main(["gate", "update", str(evaluation), "--strict-provenance"]) == 2
        out = capsys.readouterr().out
        assert "provenance no-retreat-point" in out and "REFUSED" in out
        assert not (tmp_path / "evidence-gates.json").exists()

    def test_a_dirty_tree_is_not_adopted_as_a_retreat_point(
        self, tmp_path, capsys, monkeypatch
    ):
        """The uncommitted work is part of what scored, so the commit it
        sat on does not describe the evidence. Recording it would read as
        a clean provenance and report nothing."""
        monkeypatch.chdir(tmp_path)
        evaluation = _write_evaluation(
            tmp_path / "eval.json",
            earned=9,
            provenance={"tenant_commit": "abc", "tenant_dirty": True},
        )
        assert main(["gate", "update", str(evaluation)]) == 0
        out = capsys.readouterr().out
        assert "provenance no-retreat-point" in out
        assert "provenance dirty-tree" in out
        written = json.loads((tmp_path / "evidence-gates.json").read_text())
        assert written["peaks"][0]["commit"] == ""


class TestDiffCommand:
    def _write_manifest(self, run_dir: Path, steps) -> Path:
        run_dir.mkdir(parents=True)
        manifest_path = run_dir / "manifest.json"
        dump_manifest(
            RunManifest(
                run_id=run_dir.name,
                scenarios=[
                    ScenarioBundle(
                        scenario="flow",
                        items=[
                            EvidenceItem(
                                kind="log",
                                mime="application/json",
                                path=Path(f"flow/{step}.json"),
                                scenario="flow",
                                step=step,
                                captured_at=datetime(2026, 1, 1),
                            )
                            for step in steps
                        ],
                    )
                ],
            ),
            manifest_path,
        )
        return manifest_path

    def test_diff_reports_changes(self, tmp_path, capsys):
        old = self._write_manifest(tmp_path / "r1", ["a"])
        new = self._write_manifest(tmp_path / "r2", ["a", "b"])
        assert main(["diff", str(old), str(new)]) == 0
        out = capsys.readouterr().out
        assert "diff: r1 -> r2" in out
        assert "+ flow: log:b" in out

    def test_diff_no_changes(self, tmp_path, capsys):
        old = self._write_manifest(tmp_path / "r1", ["a"])
        new = self._write_manifest(tmp_path / "r2", ["a"])
        assert main(["diff", str(old), str(new)]) == 0
        assert "no differences" in capsys.readouterr().out
