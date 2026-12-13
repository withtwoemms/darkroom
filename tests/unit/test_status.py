"""The status bundle: campaign detection, conservative states, blocker
attribution, the queue, spend, and the fixed report shape."""

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from darkroom.adapter import loads_adapter
from darkroom.cli import main
from darkroom.status import (
    _campaigns,
    assemble_status,
    dumps_status_markdown,
)

NOW = datetime(2026, 9, 28, 16, 30, 0)

BUILDER_LOG = """\
## iteration 1 — 2026-09-28T15:00:00

scenario: gate_closes
score: 0.0 (best 0.0) · stagnation: 0 · action: built
changed: app.py

## iteration 2 — 2026-09-28T15:05:00

scenario: gate_closes
score: 100.0 (best 100.0) · stagnation: 0 · action: converged

## iteration 1 — 2026-09-28T15:10:00

scenario: pending_page
score: 40.0 (best 40.0) · stagnation: 0 · action: built
changed: app.py

## iteration 2 — 2026-09-28T15:12:00

scenario: pending_page
score: 40.0 (best 40.0) · stagnation: 1 · action: built
escalation: diagnostic
changed: app.py

## iteration 1 — 2026-09-28T16:28:00

scenario: badge
score: 66.7 (best 66.7) · stagnation: 0 · action: built
changed: app.py
"""

EVALUATION = {
    "run_id": "r1",
    "evaluated_at": "2026-09-28T15:12:30",
    "rubric_version": "1",
    "scenarios": [
        {
            "scenario": "pending_page",
            "criteria": [
                {"criterion": "briefing", "passed": True,
                 "points_earned": 10, "points_possible": 10},
                {"criterion": "clock_is_real", "passed": False,
                 "points_earned": 0, "points_possible": 10},
            ],
        }
    ],
}

GATES = {
    "schema_version": "1.0",
    "project": "press",
    "peaks": [
        {"scenario": "gate_closes", "score": 100.0, "run_id": "r0",
         "recorded_at": "2026-09-28T15:05:30", "rubric_version": "2", "commit": "abc"}
    ],
}


def _usage_line(role, scenario, cost, at):
    return json.dumps({
        "role": role, "iteration": 1, "model": "m", "duration_seconds": 1.0,
        "recorded_at": at, "input_tokens": 1, "output_tokens": 1,
        "cost_usd": cost, "partial": False, "scenario": scenario,
    })


@pytest.fixture()
def project(tmp_path, monkeypatch):
    # the bundle reports what version control holds of the exam, so the
    # home it asks about is this one rather than the operator's own
    monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "darkroom-home"))
    exam = tmp_path / "darkroom-home" / "projects" / "press" / "proofs" / "flow"
    exam.mkdir(parents=True)
    (exam / "exposure.toml").write_text('name = "flow"\n')
    root = tmp_path / "tenant"
    root.mkdir()
    adapter = loads_adapter(
        '[project]\nname = "press"\n[evidence]\ndir = "evidence"\n'
        'gates = "evidence-gates.json"',
        root=root,
    )
    (root / "evidence-gates.json").write_text(json.dumps(GATES))
    home = tmp_path / "home"
    state = home / "state"
    run = state / "loop" / "20260928T151000-aaaa"
    run.mkdir(parents=True)
    earlier = state / "loop" / "20260927T090000-zzzz"
    earlier.mkdir(parents=True)
    (earlier / "usage.jsonl").write_text(
        _usage_line("judge", "pending_page", 9.0, "2026-09-27T09:00:00") + "\n"
    )
    (root / "darkroom.toml").write_text(
        '[project]\nname = "press"\n[evidence]\ndir = "evidence"\n'
        'gates = "evidence-gates.json"\n'
    )
    (home / "operator.toml").write_text("[loop]\nmax_iterations = 2\n")
    (state / "builder-log.md").write_text(BUILDER_LOG)
    (run / "evaluation-1.json").write_text(json.dumps(EVALUATION))
    (run / "usage.jsonl").write_text(
        _usage_line("builder", "gate_closes", 1.0, "2026-09-28T15:01:00") + "\n"
        + _usage_line("judge", "pending_page", 0.5, "2026-09-28T15:11:00") + "\n"
        + _usage_line("builder", "pending_page", 0.25, "2026-09-28T15:12:00") + "\n"
    )
    (state / "queue" / "interview").mkdir(parents=True)
    (state / "queue" / "interview" / "t2.md").write_text(
        "---\nid: t2\nrole: interview\ntitle: Second thing\npriority: 5\n---\nbody\n"
    )
    (state / "queue" / "interview" / "t1.md").write_text(
        "---\nid: t1\nrole: interview\ntitle: First thing\npriority: 4.6\n---\nbody\n"
    )
    return adapter, state


class TestTheThreeSidesCounted:
    """Specs, proofs and gates, as the standing number. ``preflight``
    carries the severities; this is what a report reads so nobody has to
    run a check to say where a project is."""

    def _project(self, tmp_path, monkeypatch, specs=(), proofs=(), gated=()):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        root = tmp_path / "tenant"
        (root / "scenarios").mkdir(parents=True)
        for name in specs:
            (root / "scenarios" / f"{name}.feature").write_text("Feature: x\n")
        for name in proofs:
            folder = (
                tmp_path / "home" / "projects" / "press" / "proofs" / name
            )
            folder.mkdir(parents=True)
            (folder / "exposure.toml").write_text(f'name = "{name}"\n')
        state = tmp_path / "home" / "projects" / "press" / "state"
        state.mkdir(parents=True, exist_ok=True)
        if gated:
            (state / "gates.json").write_text(json.dumps({
                "schema_version": "1.0",
                "project": "press",
                "peaks": [
                    {"scenario": n, "score": 100.0, "run_id": "r",
                     "recorded_at": "2026-09-28T15:05:30",
                     "rubric_version": "1", "commit": "abc"}
                    for n in gated
                ],
            }))
        adapter = loads_adapter(
            '[project]\nname = "press"\n'
            '[scenarios]\nspecs = "scenarios/*.feature"\n',
            root=root,
        )
        work = tmp_path / "work" / "state"
        work.mkdir(parents=True)
        return adapter, work

    def test_three_sides_in_agreement_report_matching_numbers(
        self, tmp_path, monkeypatch
    ):
        adapter, state = self._project(
            tmp_path, monkeypatch,
            specs=["filed", "sent"], proofs=["filed", "sent"],
            gated=["filed", "sent"],
        )
        counted = assemble_status(adapter, state, now=NOW)["reconciliation"]
        assert (counted["specs"], counted["proofs"], counted["gates"]) == (2, 2, 2)
        assert counted["specs_without_proof"] == []
        assert counted["proofs_without_gate"] == []
        assert counted["gates_without_proof"] == []

    def test_each_side_names_what_the_others_lack(self, tmp_path, monkeypatch):
        adapter, state = self._project(
            tmp_path, monkeypatch,
            specs=["filed", "written"], proofs=["filed", "sent"],
            gated=["filed", "departed"],
        )
        counted = assemble_status(adapter, state, now=NOW)["reconciliation"]
        assert counted["specs_without_proof"] == ["written.feature"]
        assert counted["proofs_without_gate"] == ["sent"]
        assert counted["gates_without_proof"] == ["departed"]

    def test_the_report_names_the_three_sides(self, tmp_path, monkeypatch):
        adapter, state = self._project(
            tmp_path, monkeypatch,
            specs=["filed", "written"], proofs=["filed", "sent"],
            gated=["filed", "departed"],
        )
        text = dumps_status_markdown(assemble_status(adapter, state, now=NOW))
        assert "2 spec(s) · 2 proof(s) · 2 gate(s)" in text
        assert "no proof yet: written.feature" in text
        assert "not converged yet: sent" in text
        assert "gated with no proof to defend it: departed" in text

    def test_an_undeclared_pattern_is_not_reported_as_no_specs(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        root = tmp_path / "tenant"
        root.mkdir()
        folder = tmp_path / "home" / "projects" / "press" / "proofs" / "filed"
        folder.mkdir(parents=True)
        (folder / "exposure.toml").write_text('name = "filed"\n')
        adapter = loads_adapter('[project]\nname = "press"\n', root=root)
        work = tmp_path / "work" / "state"
        work.mkdir(parents=True)
        bundle = assemble_status(adapter, work, now=NOW)
        assert bundle["reconciliation"]["specs_declared"] is False
        text = dumps_status_markdown(bundle)
        assert "no [scenarios] specs declared" in text
        assert "0 spec(s)" not in text

    def test_separators_do_not_split_a_pair(self, tmp_path, monkeypatch):
        adapter, state = self._project(
            tmp_path, monkeypatch, specs=["a-note-is-filed"],
            proofs=["a_note_is_filed"], gated=["a_note_is_filed"],
        )
        counted = assemble_status(adapter, state, now=NOW)["reconciliation"]
        assert counted["specs_without_proof"] == []
        assert counted["gates_without_proof"] == []


class TestCampaigns:
    def test_iteration_one_opens_a_fresh_campaign(self):
        iterations = [
            {"number": 1, "scenario": "a", "at": "t1"},
            {"number": 2, "scenario": "a", "at": "t2"},
            {"number": 1, "scenario": "a", "at": "t3"},
        ]
        assert [e["at"] for e in _campaigns(iterations)["a"]] == ["t3"]


class TestStates:
    def test_states_are_conservative(self, project):
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["gate_closes"]["state"] == "converged"
        assert by["gate_closes"]["gate"]["score"] == 100.0
        # two iterations against a cap of two, 78 minutes quiet: exhausted
        assert by["pending_page"]["state"] == "exhausted"
        assert by["pending_page"]["trajectory"] == [40.0, 40.0]
        assert by["pending_page"]["escalation"] == ["diagnostic"]
        assert by["pending_page"]["failing"] == ["clock_is_real"]
        # one iteration two minutes ago: running, with its last score
        assert by["badge"]["state"] == "running"
        assert by["badge"]["seconds_since_activity"] == 120
        assert bundle["counts"] == {
            "converged": 1, "running": 1, "blocked": 0, "exhausted": 1, "stopped": 0
        }

    def test_quiet_run_under_the_cap_is_stopped_not_exhausted(self, project):
        adapter, state = project
        (state.parent / "operator.toml").write_text("[loop]\nmax_iterations = 6\n")
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["pending_page"]["state"] == "stopped"

    def test_blocker_attaches_to_the_last_moving_unconverged_campaign(self, project):
        adapter, state = project
        adapter.resolve("HARNESS-BLOCKER.md").write_text("# blocker\nthe drive cites a bare goto\n")
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["blocker"]["scenario"] == "badge"
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["badge"]["state"] == "blocked"
        assert by["gate_closes"]["state"] == "converged"

    def test_campaign_spend_excludes_earlier_campaigns(self, project):
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        # the $9 judge call in the earlier run directory is not this campaign's
        assert by["pending_page"]["campaign_spend_usd"] == 0.75
        assert bundle["spend"]["cost_usd"] == 10.75

    def test_queue_in_priority_order(self, project):
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        assert [t["id"] for t in bundle["queue"]] == ["t1", "t2"]

    def test_scenario_filter(self, project):
        adapter, state = project
        bundle = assemble_status(adapter, state, scenario="badge", now=NOW)
        assert [s["scenario"] for s in bundle["scenarios"]] == ["badge"]


class TestAGateRecordedAfterTheCampaign:
    """#188: the campaign's verdict and the gate come from two records
    that nothing reconciled, so a scenario judged green on demand after
    its campaign stopped still reported every criterion as failing."""

    def _with_peak(self, adapter, recorded_at):
        gates = json.loads(json.dumps(GATES))
        gates["peaks"].append({
            "scenario": "pending_page", "score": 100.0, "run_id": "r9",
            "recorded_at": recorded_at, "rubric_version": "1", "commit": "def",
        })
        adapter.resolve("evidence-gates.json").write_text(json.dumps(gates))

    def test_a_later_gate_makes_the_last_verdict_history(self, project):
        adapter, state = project
        # the campaign last moved at 15:12; this judging came after
        self._with_peak(adapter, "2026-09-28T16:00:00")
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["pending_page"]["gate_supersedes_campaign"] is True
        assert by["pending_page"]["failing"] == []

    def test_the_campaigns_own_numbers_are_still_its_own(self, project):
        """Only the verdict is history. The trajectory, the best score and
        the metered figure are honestly the campaign's, and the metered
        column beside them is deliberately the campaign's spend."""
        adapter, state = project
        self._with_peak(adapter, "2026-09-28T16:00:00")
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["pending_page"]["trajectory"] == [40.0, 40.0]
        assert by["pending_page"]["best"] == 40.0
        assert by["pending_page"]["state"] == "exhausted"

    def test_an_earlier_gate_supersedes_nothing(self, project):
        adapter, state = project
        self._with_peak(adapter, "2026-09-28T15:11:00")
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["pending_page"]["gate_supersedes_campaign"] is False
        assert by["pending_page"]["failing"] == ["clock_is_real"]

    def test_no_gate_supersedes_nothing(self, project):
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["pending_page"]["gate"] is None
        assert by["pending_page"]["gate_supersedes_campaign"] is False
        assert by["pending_page"]["failing"] == ["clock_is_real"]

    def test_a_converged_campaign_is_not_superseded_by_its_own_gate(self, project):
        """The gate of a converged campaign is recorded moments after the
        iteration that cleared it, by the loop that ran it -- later by the
        clock, and not a later judging. Recency alone would call every
        healthy convergence superseded."""
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        # the gate is at 15:05:30, against a campaign that last moved at 15:05:00
        assert by["gate_closes"]["state"] == "converged"
        assert by["gate_closes"]["gate_supersedes_campaign"] is False

    def test_the_report_says_which_record_is_the_news(self, project):
        adapter, state = project
        self._with_peak(adapter, "2026-09-28T16:00:00")
        bundle = assemble_status(adapter, state, now=NOW)
        report = dumps_status_markdown(bundle)
        line = next(
            line for line in report.splitlines()
            if line.startswith("- pending_page:")
        )
        assert "gate recorded later (2026-09-28)" in line
        assert "verdict is history" in line
        assert "failing:" not in line


class TestTheExamsOwnHistory:
    """A gate is only as reproducible as the exposure that set it, and for
    all of 0.25 nothing looked (#133)."""

    def test_an_unversioned_exam_is_reported(self, project):
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["exam"]["state"] == "unversioned"
        text = dumps_status_markdown(bundle)
        # loud at the top, detailed in its own section
        assert "warning: the operator home has no history" in text
        assert "## exam" in text

    def test_a_versioned_exam_says_so_quietly(self, project, tmp_path):
        adapter, state = project
        home = tmp_path / "darkroom-home" / "projects" / "press"
        for args in (
            ["init", "-q"],
            ["config", "user.email", "t@example.com"],
            ["config", "user.name", "t"],
            ["config", "commit.gpgsign", "false"],
            ["add", "-A"],
            ["commit", "-q", "-m", "exam"],
        ):
            subprocess.run(["git", "-C", str(home), *args], check=True)
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["exam"]["state"] == "versioned"
        text = dumps_status_markdown(bundle)
        assert "warning:" not in text
        assert "versioned, nothing outstanding" in text


class TestRetreatPointsAreReported:
    """A gate names the commit that cleared it, and the repository is
    under no obligation to keep it. For all of 0.26 nothing looked, so a
    scenario sat at 100 against a commit in no branch and `gate check`
    passed on it every time (#170)."""

    def _repo(self, root: Path) -> None:
        for args in (
            ["init", "-q", "-b", "main"],
            ["config", "user.email", "t@example.com"],
            ["config", "user.name", "t"],
            ["config", "commit.gpgsign", "false"],
        ):
            subprocess.run(["git", "-C", str(root), *args], check=True)

    def _commit(self, root: Path, content: str, message: str) -> str:
        (root / "app.py").write_text(content)
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-q", "-m", message], check=True
        )
        return subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()

    def _gates(self, root: Path, commit: str, tree: str = "") -> None:
        (root / "evidence-gates.json").write_text(json.dumps({
            "schema_version": "1.1",
            "project": "press",
            "peaks": [{
                "scenario": "gate_closes", "score": 100.0, "run_id": "r0",
                "recorded_at": "2026-09-28T15:05:30", "rubric_version": "2",
                "commit": commit, "tree": tree,
            }],
        }))

    def test_a_tenant_without_a_repository_is_unknown_not_lost(self, project):
        """The fixture's tenant is not a repository, and reporting its
        retreat points lost would send an operator looking for something
        that was never there."""
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["retreat"]["counts"] == {"unknown": 1}
        assert bundle["retreat"]["at_risk"] == []
        text = dumps_status_markdown(bundle)
        assert "warning:" in text and "no way back" not in text
        assert "git did not answer" in text

    def test_a_held_retreat_point_says_so_quietly(self, project):
        adapter, state = project
        self._repo(adapter.root)
        commit = self._commit(adapter.root, "x = 1", "the behavior")
        self._gates(adapter.root, commit)
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["retreat"]["counts"] == {"held": 1}
        text = dumps_status_markdown(bundle)
        assert "every retreat point still reachable" in text
        assert "no way back" not in text

    def test_an_orphaned_retreat_point_is_named_and_warned_about(self, project):
        """The field case: a checkpoint reworded before the push, and the
        gate had already written the pre-reword sha down."""
        adapter, state = project
        self._repo(adapter.root)
        commit = self._commit(adapter.root, "x = 1", "auto: iteration 1 (90.0%)")
        (adapter.root / "app.py").write_text("x = 2")
        subprocess.run(["git", "-C", str(adapter.root), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(adapter.root), "commit", "-q", "--amend",
             "-m", "names the behavior"],
            check=True,
        )
        self._gates(adapter.root, commit)

        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["retreat"]["counts"] == {"unreachable": 1}
        assert bundle["retreat"]["at_risk"] == [
            {"scenario": "gate_closes", "state": "unreachable", "commit": commit}
        ]
        text = dumps_status_markdown(bundle)
        assert "warning: 1 gate(s) assert a floor with no way back" in text
        assert f"- gate_closes: unreachable ({commit[:12]})" in text
        assert "gc.pruneExpire is the clock" in text

    def test_a_recorded_tree_turns_a_loss_into_a_move(self, project):
        """The same rewrite, with the tree recorded: the content is on a
        ref, so the news is that the retreat point moved rather than that
        it is gone -- and that is not a warning."""
        adapter, state = project
        self._repo(adapter.root)
        commit = self._commit(adapter.root, "x = 1", "auto: iteration 1 (90.0%)")
        tree = subprocess.run(
            ["git", "-C", str(adapter.root), "rev-parse", "HEAD^{tree}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        subprocess.run(
            ["git", "-C", str(adapter.root), "commit", "-q", "--amend",
             "-m", "names the behavior"],
            check=True,
        )
        self._gates(adapter.root, commit, tree)

        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["retreat"]["counts"] == {"content-held": 1}
        assert bundle["retreat"]["at_risk"] == []
        text = dumps_status_markdown(bundle)
        assert "no way back" not in text
        assert "a ref still carries the content" in text

    def test_a_peak_with_no_commit_at_all_is_at_risk(self, project):
        adapter, state = project
        self._repo(adapter.root)
        self._commit(adapter.root, "x = 1", "the behavior")
        self._gates(adapter.root, "")
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["retreat"]["counts"] == {"unrecorded": 1}
        text = dumps_status_markdown(bundle)
        assert "- gate_closes: unrecorded (no commit recorded)" in text


class TestReport:
    def test_shape_is_fixed(self, project):
        adapter, state = project
        text = dumps_status_markdown(assemble_status(adapter, state, now=NOW))
        headings = [line for line in text.splitlines() if line.startswith("## ")]
        assert headings == [
            "## convergence", "## last run", "## exam", "## retreat points",
            "## blocker", "## queue", "## metered equivalent",
        ]
        assert "3 campaign(s): 1 converged · 1 running · 1 exhausted" in text
        assert "| gate_closes | converged | 2 | 0 → 100 | 100 | 100 | $1.00 |" in text
        assert "failing: clock_is_real" in text
        assert "- interview/t1 — First thing (4.6)" in text

    def test_last_run_names_its_selection(self, project):
        adapter, state = project
        runs = adapter.root / "evidence" / "runs"
        (runs / "2026-10-09T10-00-00").mkdir(parents=True)
        (runs / "2026-10-09T10-00-00" / "harness.log").write_text(
            "selection: all\nscenario gate_closes: ok\nscenario badge: FAILED\n"
        )
        (runs / "2026-10-09T11-00-00").mkdir()
        (runs / "2026-10-09T11-00-00" / "harness.log").write_text(
            "selection: --touching '#save'\nscenario gate_closes: ok\n"
        )
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["last_run"] == {
            "run": "2026-10-09T11-00-00", "selection": "--touching '#save'",
            "scenarios": 1, "green": 1, "partial": True,
        }
        text = dumps_status_markdown(bundle)
        assert "2026-10-09T11-00-00: 1/1 green · selection --touching '#save' (a partial run" in text

    def test_last_run_without_a_selection_line_is_unknown(self, project):
        adapter, state = project
        run = adapter.root / "evidence" / "runs" / "2026-10-01T00-00-00"
        run.mkdir(parents=True)
        (run / "harness.log").write_text("scenario gate_closes: ok\n")
        last = assemble_status(adapter, state, now=NOW)["last_run"]
        assert last["selection"] == "unknown" and last["partial"] is False
        assert "selection unknown" in dumps_status_markdown(
            assemble_status(adapter, state, now=NOW)
        )

    def test_no_run_is_no_run(self, project):
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["last_run"] is None
        assert "no run on record" in dumps_status_markdown(bundle)

    def test_empty_state_reports_nothing_ran(self, tmp_path):
        root = tmp_path / "t"
        root.mkdir()
        adapter = loads_adapter('[project]\nname = "p"', root=root)
        text = dumps_status_markdown(assemble_status(adapter, tmp_path / "s", now=NOW))
        assert "no campaigns in loop state yet" in text


def _written_at(path, moment: str) -> None:
    """Backdate a file: an evaluation is timed by when it landed, which
    is the file's own mtime and not the judge's claim inside it."""
    stamp = datetime.fromisoformat(moment).timestamp()
    os.utime(path, (stamp, stamp))


LIVE_EVALUATION = {
    "run_id": "r9",
    "evaluated_at": "2026-09-28T16:20:00",
    "rubric_version": "1",
    "scenarios": [
        {
            "scenario": "notes_page",
            "criteria": [
                {"criterion": "saves", "passed": False,
                 "points_earned": 25, "points_possible": 100},
            ],
        }
    ],
}


@pytest.fixture()
def live_campaign(tmp_path):
    """A campaign under way, with iteration memory three days stale from
    an unrelated run — the shape #148 was filed on."""
    root = tmp_path / "tenant"
    root.mkdir()
    adapter = loads_adapter('[project]\nname = "press"', root=root)
    state = tmp_path / "home" / "state"
    (state / "loop").mkdir(parents=True)
    (state / "builder-log.md").write_text(
        "## iteration 1 — 2026-09-25T01:10:00\n\n"
        "scenario: notes_page\n"
        "score: 5.0 (best 5.0) · stagnation: 0 · action: built\n"
    )
    run = state / "loop" / "20260928T162000-4084"
    run.mkdir()
    return adapter, state, run


class TestRunningCampaignIsVisible:
    def test_a_launched_campaign_is_reported_before_it_builds(self, live_campaign):
        adapter, state, run = live_campaign
        (run / "campaign.json").write_text(json.dumps({
            "scenario": "notes_page",
            "started_at": "2026-09-28T16:20:00",
            "max_iterations": 8,
        }))
        bundle = assemble_status(adapter, state, now=NOW)
        [scenario] = bundle["scenarios"]
        assert scenario["scenario"] == "notes_page"
        assert scenario["state"] == "running"
        assert scenario["trajectory"] == [None]  # nothing scored yet
        assert scenario["last_action"] == "judging"
        assert bundle["counts"]["running"] == 1
        # and the report no longer reads like an idle project
        assert "no campaigns in loop state yet" not in dumps_status_markdown(bundle)

    def test_the_declared_campaign_wins_over_stale_memory(self, live_campaign):
        adapter, state, run = live_campaign
        (run / "campaign.json").write_text(json.dumps({
            "scenario": "notes_page", "started_at": "2026-09-28T16:20:00",
        }))
        (run / "evaluation-1.json").write_text(json.dumps(LIVE_EVALUATION))
        _written_at(run / "evaluation-1.json", "2026-09-28T16:25:00")
        scenario = assemble_status(adapter, state, now=NOW)["scenarios"][0]
        # the 5.0 belongs to a campaign that ended three days ago
        assert scenario["trajectory"] == [25.0]
        assert scenario["iterations"] == 1
        assert scenario["seconds_since_activity"] == 300

    def test_a_campaign_without_a_marker_is_still_found(self, live_campaign):
        adapter, state, run = live_campaign
        (run / "evaluation-1.json").write_text(json.dumps(LIVE_EVALUATION))
        _written_at(run / "evaluation-1.json", "2026-09-28T16:25:00")
        scenario = assemble_status(adapter, state, now=NOW)["scenarios"][0]
        # the scenario is read back from the evaluation, the start from
        # the directory's own stamp
        assert scenario["scenario"] == "notes_page"
        assert scenario["state"] == "running"
        assert scenario["trajectory"] == [25.0]

    def test_the_trajectory_keeps_up_with_the_evaluations(self, tmp_path):
        root = tmp_path / "tenant"
        root.mkdir()
        adapter = loads_adapter('[project]\nname = "press"', root=root)
        state = tmp_path / "home" / "state"
        run = state / "loop" / "20260928T160000-abcd"
        run.mkdir(parents=True)
        # iteration 1 built (and is remembered); iteration 2 is judged
        # but its build has not landed, so memory stops at 1
        (state / "builder-log.md").write_text(
            "## iteration 1 — 2026-09-28T16:10:00\n\n"
            "scenario: notes_page\n"
            "score: 5.0 (best 5.0) · stagnation: 0 · action: built\n"
        )
        (run / "evaluation-1.json").write_text(json.dumps(
            dict(LIVE_EVALUATION, scenarios=[{
                "scenario": "notes_page",
                "criteria": [{"criterion": "saves", "passed": False,
                              "points_earned": 5, "points_possible": 100}],
            }])
        ))
        (run / "evaluation-2.json").write_text(json.dumps(LIVE_EVALUATION))
        _written_at(run / "evaluation-2.json", "2026-09-28T16:25:00")

        scenario = assemble_status(adapter, state, now=NOW)["scenarios"][0]
        assert scenario["iterations"] == 2
        assert scenario["trajectory"] == [5.0, 25.0]
        assert scenario["best"] == 25.0
        assert scenario["state"] == "running"
        assert scenario["seconds_since_activity"] == 300

    def test_a_converged_campaign_is_not_reopened(self, project):
        # the fixture's loop directories sit inside the logged campaigns;
        # nothing is synthesized over them
        adapter, state = project
        bundle = assemble_status(adapter, state, now=NOW)
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["gate_closes"]["state"] == "converged"
        assert by["gate_closes"]["trajectory"] == [0.0, 100.0]
        assert len(bundle["scenarios"]) == 3


class TestSpendCountsEveryProducer:
    def test_on_demand_judging_appears_in_the_total(self, project):
        adapter, state = project
        judging = state / "judge" / "20260928T170000-bbbb"
        judging.mkdir(parents=True)
        (judging / "usage.jsonl").write_text(
            _usage_line("judge", "pending_page", 2.0, "2026-09-28T17:00:00") + "\n"
        )
        bundle = assemble_status(adapter, state, now=NOW)
        assert bundle["spend"]["cost_usd"] == 12.75  # 10.75 of loop, 2 on demand
        assert bundle["spend"]["by_role"]["judge (on-demand)"]["calls"] == 1
        # the campaign figure stays the campaign's: this was not one
        by = {s["scenario"]: s for s in bundle["scenarios"]}
        assert by["pending_page"]["campaign_spend_usd"] == 0.75
        assert "judge (on-demand) $2.00" in dumps_status_markdown(bundle)


class TestCli:
    def test_status_json(self, project, capsys):
        adapter, state = project
        code = main(
            ["status", "--project", str(adapter.root), "--state", str(state), "--format", "json"]
        )
        assert code == 0
        bundle = json.loads(capsys.readouterr().out)
        assert bundle["project"] == "press"
        assert {s["scenario"] for s in bundle["scenarios"]} == {
            "gate_closes", "pending_page", "badge"
        }
