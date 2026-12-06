"""Unit tests for AdapterAssessor and GitCheckpointer."""

import subprocess

from darkroom.adapter import loads_adapter
from darkroom.loop import LoopContext
from darkroom.roles import AdapterAssessor, GitCheckpointer

ADAPTER = """
[project]
name = "p"
[commands]
capture = "{cmd}"
[evidence]
dir = "evidence"
"""


def _ctx(tmp_path, cmd: str, scenario=None) -> LoopContext:
    adapter = loads_adapter(ADAPTER.replace("{cmd}", cmd), root=tmp_path)
    return LoopContext(adapter=adapter, scenario=scenario)


def _manifest_json(name: str, scenario: str) -> str:
    return (
        '{"schema_version": "2.0", "run_id": "' + name + '", "project": "", '
        '"timestamp": "", "scenarios": [{"scenario": "' + scenario + '", '
        '"items": [{"kind": "log", "mime": "application/json", '
        '"path": "' + scenario + '/01-x.json", "scenario": "' + scenario + '", '
        '"step": "x", "captured_at": "2026-01-01T00:00:00", "metadata": {}}]}]}'
    )


def _write_run(tmp_path, name="r1", scenario="flow"):
    """A run already on disk before the hook runs."""
    run = tmp_path / "evidence" / "runs" / name
    (run / scenario).mkdir(parents=True)
    (run / scenario / "01-x.json").write_text("{}")
    (run / "manifest.json").write_text(_manifest_json(name, scenario))
    return run


def _capture_writing(tmp_path, name="r2", scenario="flow") -> str:
    """A capture command that actually produces a run, as a real hook does.

    Most of these tests used to pair a pre-written run with a `true`
    hook, which is precisely the defect the assessor now refuses: a hook
    that writes nothing while an older run sits on disk.
    """
    template = tmp_path / f"{name}-manifest.json"
    template.write_text(_manifest_json(name, scenario))
    # the item is copied rather than echoed: a literal brace in a command
    # is a format placeholder by the time the adapter substitutes it
    item = tmp_path / f"{name}-item.json"
    item.write_text("{}")
    run = f"evidence/runs/{name}"
    return (
        f"mkdir -p {run}/{scenario}"
        f" && cp {item} {run}/{scenario}/01-x.json"
        f" && cp {template} {run}/manifest.json"
    )


class TestAdapterAssessor:
    def test_green_run_with_manifest(self, tmp_path):
        ctx = _ctx(tmp_path, _capture_writing(tmp_path))
        assessment = AdapterAssessor().assess(ctx)
        assert assessment.tests_passed and assessment.verify_ok
        assert assessment.manifest_path is not None

    def test_failing_capture_still_assessed(self, tmp_path):
        # a hook that produced evidence and then exited non-zero is
        # still assessable: the evidence is there to verify
        ctx = _ctx(tmp_path, _capture_writing(tmp_path) + "; exit 1")
        assessment = AdapterAssessor().assess(ctx)
        assert not assessment.tests_passed
        assert assessment.verify_ok

    def test_no_manifest_found(self, tmp_path):
        ctx = _ctx(tmp_path, "true")
        assessment = AdapterAssessor().assess(ctx)
        assert assessment.manifest_path is None
        assert not assessment.verify_ok
        assert "produced no run at all" in assessment.notes

    def test_newest_run_selected(self, tmp_path):
        import os
        import time

        old = _write_run(tmp_path, "r1")
        os.utime(old / "manifest.json", (time.time() - 100,) * 2)
        ctx = _ctx(tmp_path, _capture_writing(tmp_path, "r2"))
        assessment = AdapterAssessor().assess(ctx)
        assert assessment.manifest_path == (
            tmp_path / "evidence" / "runs" / "r2" / "manifest.json"
        )

    def test_a_hook_that_writes_nothing_scores_nothing(self, tmp_path):
        # the defect this refusal exists for: a hook wired to a unit
        # suite passes, writes no evidence, and the judge re-scores
        # whatever run was already on disk -- six iterations of one
        # campaign went that way at a flat zero
        _write_run(tmp_path, "r1")
        ctx = _ctx(tmp_path, "true")
        assessment = AdapterAssessor().assess(ctx)
        assert assessment.tests_passed  # the hook itself was happy
        assert assessment.manifest_path is None
        assert not assessment.verify_ok
        assert "produced no new run" in assessment.notes
        # and it names the key to go and look at
        assert "[commands] capture" in assessment.notes

    def test_a_run_for_another_scenario_is_not_this_one_s_evidence(self, tmp_path):
        ctx = _ctx(
            tmp_path,
            _capture_writing(tmp_path, "r2", scenario="other_flow"),
            scenario="flow",
        )
        assessment = AdapterAssessor().assess(ctx)
        assert assessment.manifest_path is None
        assert not assessment.verify_ok
        assert "does not contain 'flow'" in assessment.notes
        assert "other_flow" in assessment.notes

    def test_a_fresh_run_holding_the_scenario_is_accepted(self, tmp_path):
        ctx = _ctx(tmp_path, _capture_writing(tmp_path, "r2"), scenario="flow")
        assessment = AdapterAssessor().assess(ctx)
        assert assessment.manifest_path is not None
        assert assessment.verify_ok

    def test_missing_capture_command(self, tmp_path):
        adapter = loads_adapter('[project]\nname = "p"', root=tmp_path)
        assessment = AdapterAssessor().assess(LoopContext(adapter=adapter))
        assert not assessment.tests_passed
        assert "capture" in assessment.notes


class TestGitCheckpointer:
    def _repo(self, tmp_path) -> LoopContext:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        for key, value in (
            ("user.email", "t@example.com"),
            ("user.name", "t"),
            ("commit.gpgsign", "false"),
            ("tag.gpgsign", "false"),
        ):
            subprocess.run(["git", "config", key, value], cwd=tmp_path, check=True)
        (tmp_path / "app.py").write_text("v1\n")
        subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
        adapter = loads_adapter('[project]\nname = "p"', root=tmp_path)
        return LoopContext(adapter=adapter)

    def test_clean_and_current(self, tmp_path):
        ctx = self._repo(tmp_path)
        checkpointer = GitCheckpointer()
        assert checkpointer.is_clean(ctx)
        (tmp_path / "app.py").write_text("v2\n")
        assert not checkpointer.is_clean(ctx)

    def test_checkpoint_and_changed_files(self, tmp_path):
        ctx = self._repo(tmp_path)
        checkpointer = GitCheckpointer()
        (tmp_path / "app.py").write_text("v2\n")
        ref = checkpointer.checkpoint(ctx, "auto: notes_page, iteration 1")
        assert checkpointer.is_clean(ctx)
        assert checkpointer.changed_files(ctx, ref) == ["app.py"]
        assert ref == checkpointer.current(ctx)

    def test_reprint_restores_best(self, tmp_path):
        ctx = self._repo(tmp_path)
        checkpointer = GitCheckpointer()
        best = checkpointer.current(ctx)
        (tmp_path / "app.py").write_text("regressed\n")
        checkpointer.checkpoint(ctx, "auto: notes_page, iteration 2")
        checkpointer.reprint(ctx, best)
        assert (tmp_path / "app.py").read_text() == "v1\n"

    def test_empty_iteration_still_checkpoints(self, tmp_path):
        ctx = self._repo(tmp_path)
        checkpointer = GitCheckpointer()
        before = checkpointer.current(ctx)
        after = checkpointer.checkpoint(ctx, "auto: notes_page, iteration 1")
        assert before != after  # --allow-empty keeps the iteration trail
