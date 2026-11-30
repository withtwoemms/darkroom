"""A role that outruns its wall clock: configured, announced, recorded.

A builder once exceeded the hard-coded 3600s limit on iteration 1 and
``subprocess.TimeoutExpired`` travelled out of the role, through the
loop, and killed the campaign — no checkpoint, no record, and a
campaign history reading ``[0]`` for an iteration that had taken a
scenario from 9 of 20 steps green to 18. These tests hold the three
halves of the answer: the limit is the operator's to set, reaching it
is reported as an outcome rather than raised as a crash, and the loop
records that outcome, keeps the work, and stops where a reader can see
why.

The subprocess is always stubbed. Nothing here waits on a clock — the
point is the exception path, and an hour of real waiting would test the
operating system rather than darkroom.
"""

import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from darkroom.adapter import ProjectAdapter
from darkroom.agents import AgentBuilder, human_duration
from darkroom.dossier import _parse_builder_log
from darkroom.evaluation import CriterionResult, Evaluation, ScenarioEvaluation
from darkroom.loop import (
    TIMED_OUT,
    AgentTimeout,
    Assessment,
    ConvergenceLoop,
    Escalation,
    JudgeReport,
    LoopContext,
    LoopPolicy,
)
from darkroom.operator import (
    BUILDER_DEFAULT_TIMEOUT,
    JUDGE_DEFAULT_TIMEOUT,
    RoleConfig,
    loads_operator,
)
from darkroom.status import assemble_status
from darkroom.usage import read_usage

NOW = datetime(2026, 11, 28, 3, 0, 0)


def _evaluation(score: float, scenario="notes_page") -> Evaluation:
    return Evaluation(
        run_id="r",
        evaluated_at=datetime(2026, 11, 28),
        scenarios=[
            ScenarioEvaluation(
                scenario=scenario,
                criteria=[
                    CriterionResult(
                        criterion="c",
                        passed=False,
                        points_earned=score,
                        points_possible=100,
                    )
                ],
            )
        ],
    )


class ScriptedAssessor:
    def assess(self, ctx):
        return Assessment(
            manifest_path=Path("m.json"), tests_passed=True, verify_ok=True
        )


class ScriptedJudge:
    """Scores, then times out on the iteration named."""

    def __init__(self, scores, timeout_on=None):
        self.scores = list(scores)
        self.timeout_on = timeout_on
        self.iteration = 0

    def judge(self, ctx, assessment, escalation):
        self.iteration += 1
        if self.iteration == self.timeout_on:
            raise AgentTimeout(role="judge", timeout=1800)
        return JudgeReport(
            evaluation=_evaluation(self.scores.pop(0)), feedback="try harder"
        )


class TimingOutBuilder:
    def __init__(self, timeout_on=1):
        self.timeout_on = timeout_on
        self.calls = 0

    def build(self, ctx, feedback, escalation):
        self.calls += 1
        if self.calls >= self.timeout_on:
            raise AgentTimeout(role="builder", timeout=3600)


class FakeCheckpointer:
    def __init__(self):
        self.refs = ["ref-0"]
        self.labels: list[str] = []

    def is_clean(self, ctx):
        return True

    def current(self, ctx):
        return self.refs[-1]

    def checkpoint(self, ctx, label):
        self.labels.append(label)
        self.refs.append(f"ref-{len(self.refs)}")
        return self.refs[-1]

    def reprint(self, ctx, ref):
        pass

    def changed_files(self, ctx, ref):
        return ["app.py"]


def _ctx(tmp_path, scenario="notes_page"):
    root = tmp_path / "tenant"
    root.mkdir(exist_ok=True)
    return LoopContext(
        adapter=ProjectAdapter(root=root, name="p"),
        scenario=scenario,
        state_dir=tmp_path / "state",
    )


def _loop(judge, builder, checkpointer=None, policy=None):
    return ConvergenceLoop(
        policy=policy or LoopPolicy(max_iterations=4),
        assessor=ScriptedAssessor(),
        judge=judge,
        builder=builder,
        checkpointer=checkpointer or FakeCheckpointer(),
    )


class TestConfiguredLimit:
    def test_defaults_match_the_roles_appetites(self):
        config = loads_operator("[judge]\nmodel = 'j'\n[builder]\nmodel = 'b'\n")
        assert config.judge.timeout == JUDGE_DEFAULT_TIMEOUT
        assert config.builder.timeout == BUILDER_DEFAULT_TIMEOUT

    def test_each_role_takes_its_own_timeout(self):
        config = loads_operator(
            "[judge]\nmodel = 'j'\ntimeout = 900\n"
            "[builder]\nmodel = 'b'\ntimeout = 10800\n"
        )
        assert config.judge.timeout == 900.0
        assert config.builder.timeout == 10800.0

    @pytest.mark.parametrize("value", ["0", "-1", "'an hour'"])
    def test_a_limit_that_cannot_work_is_refused(self, value):
        with pytest.raises(ValueError, match="timeout"):
            loads_operator(f"[judge]\nmodel = 'j'\ntimeout = {value}\n")

    def test_the_role_runs_under_its_configured_limit(self):
        builder = AgentBuilder(RoleConfig(model="b", tools=(), timeout=42))
        assert builder.timeout == 42

    def test_the_wall_clock_reads_as_a_duration(self):
        assert human_duration(45) == "45s"
        assert human_duration(1800) == "30m"
        assert human_duration(3600) == "60m"
        assert human_duration(10800) == "3.0h"


class TestRoleReportsRatherThanRaises:
    def test_a_killed_builder_raises_a_timeout_not_a_subprocess_error(
        self, tmp_path, monkeypatch, capsys
    ):
        def _killed(*args, **kwargs):
            raise subprocess.TimeoutExpired(
                cmd="claude -p", timeout=kwargs["timeout"], output=b"partial"
            )

        monkeypatch.setattr(subprocess, "run", _killed)
        ctx = _ctx(tmp_path)
        builder = AgentBuilder(RoleConfig(model="claude-sonnet-5", tools=(), timeout=3600))

        with pytest.raises(AgentTimeout) as raised:
            builder.build(ctx, "feedback", Escalation())

        assert raised.value.role == "builder"
        assert str(raised.value) == "builder exceeded 3600s"
        # announced before the call, so an operator knows the wait
        assert "builder iteration 1 (claude-sonnet-5): running, up to 60m" in (
            capsys.readouterr().out
        )

    def test_the_killed_call_is_still_metered_as_partial(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *a, **k: (_ for _ in ()).throw(
                subprocess.TimeoutExpired(cmd="claude -p", timeout=k["timeout"])
            ),
        )
        ctx = _ctx(tmp_path)
        builder = AgentBuilder(RoleConfig(model="m", tools=(), timeout=60))
        with pytest.raises(AgentTimeout):
            builder.build(ctx, "feedback", Escalation())

        records = read_usage(tmp_path / "state" / "loop" / ctx.invocation)
        assert [r.role for r in records] == ["builder"]
        # the agent's output carried no usage summary: unknown, not zero
        assert records[0].partial and records[0].cost_usd is None
        assert records[0].scenario == "notes_page"


class TestLoopRecordsTheOutcome:
    def test_a_timed_out_builder_stops_the_campaign_with_a_record(self, tmp_path):
        checkpointer = FakeCheckpointer()
        judge = ScriptedJudge([25.0])
        result = _loop(judge, TimingOutBuilder(), checkpointer).run(_ctx(tmp_path))

        assert not result.converged and result.reason == TIMED_OUT
        assert len(result.iterations) == 1
        record = result.iterations[-1]
        assert record.action == TIMED_OUT
        assert record.timeout == "builder exceeded 3600s"
        # the score the judge did give is kept, not replaced by a zero
        assert record.score == 25.0
        # and the builder's partial work is committed, not abandoned
        assert checkpointer.labels == ["auto: iteration 1 timed out (25.0%)"]
        assert record.changed_files == ["app.py"]

    def test_a_timed_out_judge_records_no_score(self, tmp_path):
        result = _loop(
            ScriptedJudge([], timeout_on=1), TimingOutBuilder(timeout_on=99)
        ).run(_ctx(tmp_path))

        assert result.reason == TIMED_OUT
        record = result.iterations[-1]
        assert record.score is None  # a missing score is not a zero
        assert record.timeout == "judge exceeded 1800s"

    def test_iterations_before_the_timeout_are_kept(self, tmp_path):
        judge = ScriptedJudge([10.0, 20.0])
        result = _loop(judge, TimingOutBuilder(timeout_on=2)).run(_ctx(tmp_path))
        assert [r.action for r in result.iterations] == ["built", TIMED_OUT]
        assert [r.score for r in result.iterations] == [10.0, 20.0]

    def test_the_timeout_reaches_iteration_memory(self, tmp_path):
        ctx = _ctx(tmp_path)
        _loop(ScriptedJudge([25.0]), TimingOutBuilder()).run(ctx)
        text = (ctx.state_dir / "builder-log.md").read_text()
        assert "timeout: builder exceeded 3600s" in text

        [entry] = _parse_builder_log(text)
        assert entry["action"] == TIMED_OUT
        assert entry["timeout"] == "builder exceeded 3600s"
        assert entry["score"] == 25.0

    def test_an_unscored_timeout_writes_no_score_line(self, tmp_path):
        ctx = _ctx(tmp_path)
        _loop(ScriptedJudge([], timeout_on=1), TimingOutBuilder()).run(ctx)
        text = (ctx.state_dir / "builder-log.md").read_text()
        assert "score:" not in text

        [entry] = _parse_builder_log(text)
        assert entry["action"] == TIMED_OUT and "score" not in entry

    def test_a_checkpointer_that_cannot_commit_still_leaves_a_record(self, tmp_path):
        class BrokenCheckpointer(FakeCheckpointer):
            def checkpoint(self, ctx, label):
                raise subprocess.CalledProcessError(1, "git commit")

        result = _loop(
            ScriptedJudge([25.0]), TimingOutBuilder(), BrokenCheckpointer()
        ).run(_ctx(tmp_path))
        assert result.reason == TIMED_OUT
        assert result.iterations[-1].checkpoint == ""


class TestTheOperatorCanSeeIt:
    def test_status_reports_a_timed_out_campaign_as_stopped(self, tmp_path):
        ctx = _ctx(tmp_path)
        _loop(ScriptedJudge([25.0]), TimingOutBuilder()).run(ctx)

        bundle = assemble_status(ctx.adapter, ctx.state_dir, now=NOW)
        [scenario] = bundle["scenarios"]
        # not "running": the loop returned, however recently it moved
        assert scenario["state"] == "stopped"
        assert scenario["timed_out"] == "builder exceeded 3600s"
        assert scenario["trajectory"] == [25.0]
