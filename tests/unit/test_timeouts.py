"""A role that outruns its wall clock: configured, announced, recorded.

A builder once exceeded the hard-coded 3600s limit on iteration 1 and
``subprocess.TimeoutExpired`` travelled out of the role, through the
loop, and killed the campaign — no checkpoint, no record, and a
campaign history reading ``[0]`` for an iteration that had taken a
scenario from 9 of 20 steps green to 18. These tests hold the answer:
the limit and the run of them that ends a campaign are the operator's
to set, reaching the limit is reported as an outcome rather than raised
as a crash, and the loop records that outcome, keeps the work, tells
the next call so it can take on less, and ends the campaign only on
consecutive timeouts of the same role.

The subprocess is always stubbed. Nothing here waits on a clock — the
point is the exception path, and an hour of real waiting would test the
operating system rather than darkroom.
"""

import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from darkroom.adapter import ProjectAdapter
from darkroom.agents import AgentBuilder, human_duration
from darkroom.dossier import _parse_builder_log
from darkroom.evaluation import CriterionResult, Evaluation, ScenarioEvaluation
from darkroom.loop import (
    CAMPAIGN_FILENAME,
    DEFAULT_MAX_TIMEOUTS,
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
    """Scores, except on the calls named, where it runs out of time."""

    def __init__(self, scores, timeout_on=(), tolerance=DEFAULT_MAX_TIMEOUTS):
        self.scores = list(scores)
        self.timeout_on = set(timeout_on)
        self.tolerance = tolerance
        self.iteration = 0

    def judge(self, ctx, assessment, escalation):
        self.iteration += 1
        if self.iteration in self.timeout_on:
            raise AgentTimeout(
                role="judge", timeout=1800, tolerance=self.tolerance
            )
        return JudgeReport(
            evaluation=_evaluation(self.scores.pop(0)), feedback="try harder"
        )


class TimingOutBuilder:
    """Builds, except on the calls named, where it runs out of time.
    Keeps the feedback it was handed, which is where a timeout has to
    reach the next call."""

    def __init__(self, timeout_on=(1,), tolerance=DEFAULT_MAX_TIMEOUTS):
        self.timeout_on = set(timeout_on)
        self.tolerance = tolerance
        self.calls = 0
        self.feedback: list[str] = []

    def build(self, ctx, feedback, escalation):
        self.calls += 1
        self.feedback.append(feedback)
        if self.calls in self.timeout_on:
            raise AgentTimeout(
                role="builder", timeout=3600, tolerance=self.tolerance
            )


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

    def test_the_tolerated_run_of_timeouts_defaults_to_two(self):
        config = loads_operator("[judge]\nmodel = 'j'\n[builder]\nmodel = 'b'\n")
        assert config.judge.max_timeouts == DEFAULT_MAX_TIMEOUTS == 2
        assert config.builder.max_timeouts == 2

    def test_each_role_takes_its_own_tolerance(self):
        config = loads_operator(
            "[judge]\nmodel = 'j'\nmax_timeouts = 1\n"
            "[builder]\nmodel = 'b'\nmax_timeouts = 3\n"
        )
        assert config.judge.max_timeouts == 1  # today's stop-on-first
        assert config.builder.max_timeouts == 3

    @pytest.mark.parametrize("value", ["0", "-2", "'two'", "1.5"])
    def test_a_tolerance_that_cannot_work_is_refused(self, value):
        with pytest.raises(ValueError, match="max_timeouts"):
            loads_operator(f"[builder]\nmodel = 'b'\nmax_timeouts = {value}\n")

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
    def test_one_timeout_is_recorded_and_the_campaign_goes_on(self, tmp_path):
        checkpointer = FakeCheckpointer()
        judge = ScriptedJudge([25.0, 60.0, 100.0])
        result = _loop(judge, TimingOutBuilder(), checkpointer).run(_ctx(tmp_path))

        # the next iteration drives and judges afresh over what the
        # timed-out call did land, so its feedback is new
        assert result.converged and result.reason == "converged"
        assert [r.action for r in result.iterations] == [
            TIMED_OUT, "built", "converged"
        ]
        record = result.iterations[0]
        assert record.timeout == "builder exceeded 3600s"
        # the score the judge did give is kept, not replaced by a zero
        assert record.score == 25.0
        # and the builder's partial work is committed, not abandoned
        assert checkpointer.labels[0] == (
            "auto: notes_page, iteration 1\n\n"
            "scored 25.0% before this build; builder timed out"
        )
        assert record.changed_files == ["app.py"]

    def test_two_consecutive_timeouts_of_one_role_end_the_campaign(self, tmp_path):
        judge = ScriptedJudge([25.0, 25.0, 25.0])
        result = _loop(judge, TimingOutBuilder(timeout_on=(1, 2))).run(
            _ctx(tmp_path)
        )
        assert not result.converged and result.reason == TIMED_OUT
        assert [r.action for r in result.iterations] == [TIMED_OUT, TIMED_OUT]

    def test_a_completed_call_resets_the_run(self, tmp_path):
        judge = ScriptedJudge([10.0, 20.0, 30.0, 40.0])
        result = _loop(
            judge,
            TimingOutBuilder(timeout_on=(1, 3)),
            policy=LoopPolicy(max_iterations=4),
        ).run(_ctx(tmp_path))
        # two timeouts, but not consecutive ones: the campaign runs out
        # of iterations rather than out of tolerance
        assert result.reason == "exhausted"
        assert [r.action for r in result.iterations] == [
            TIMED_OUT, "built", TIMED_OUT, "built"
        ]

    def test_consecutive_is_per_role(self, tmp_path):
        # a judge timeout then a builder timeout is one each, not two
        result = _loop(
            ScriptedJudge([25.0, 25.0], timeout_on=(1,)),
            TimingOutBuilder(timeout_on=(1,)),
            policy=LoopPolicy(max_iterations=3),
        ).run(_ctx(tmp_path))
        assert result.reason == "exhausted"
        assert [r.action for r in result.iterations] == [
            TIMED_OUT, TIMED_OUT, "built"
        ]

    def test_stopping_on_the_first_timeout_is_the_operators_to_ask_for(
        self, tmp_path
    ):
        result = _loop(
            ScriptedJudge([25.0]), TimingOutBuilder(tolerance=1)
        ).run(_ctx(tmp_path))
        assert result.reason == TIMED_OUT
        assert len(result.iterations) == 1

    def test_a_timed_out_judge_records_no_score(self, tmp_path):
        result = _loop(
            ScriptedJudge([], timeout_on=(1, 2), tolerance=2),
            TimingOutBuilder(timeout_on=()),
        ).run(_ctx(tmp_path))

        assert result.reason == TIMED_OUT
        record = result.iterations[-1]
        assert record.score is None  # a missing score is not a zero
        assert record.timeout == "judge exceeded 1800s"

    def test_the_timeout_reaches_iteration_memory(self, tmp_path):
        ctx = _ctx(tmp_path)
        _loop(ScriptedJudge([25.0]), TimingOutBuilder(tolerance=1)).run(ctx)
        text = (ctx.state_dir / "builder-log.md").read_text()
        assert "timeout: builder exceeded 3600s" in text

        [entry] = _parse_builder_log(text)
        assert entry["action"] == TIMED_OUT
        assert entry["timeout"] == "builder exceeded 3600s"
        assert entry["score"] == 25.0

    def test_an_unscored_timeout_writes_no_score_line(self, tmp_path):
        ctx = _ctx(tmp_path)
        _loop(
            ScriptedJudge([], timeout_on=(1,), tolerance=1), TimingOutBuilder()
        ).run(ctx)
        text = (ctx.state_dir / "builder-log.md").read_text()
        assert "score:" not in text

        [entry] = _parse_builder_log(text)
        assert entry["action"] == TIMED_OUT and "score" not in entry

    def test_a_checkpointer_that_cannot_commit_still_leaves_a_record(self, tmp_path):
        class BrokenCheckpointer(FakeCheckpointer):
            def checkpoint(self, ctx, label):
                raise subprocess.CalledProcessError(1, "git commit")

        result = _loop(
            ScriptedJudge([25.0]),
            TimingOutBuilder(tolerance=1),
            BrokenCheckpointer(),
        ).run(_ctx(tmp_path))
        assert result.reason == TIMED_OUT
        assert result.iterations[-1].checkpoint == ""


class TestTheBuilderIsTold:
    def test_the_next_call_is_told_it_ran_out_of_time(self, tmp_path):
        builder = TimingOutBuilder()
        _loop(ScriptedJudge([25.0, 60.0, 100.0]), builder).run(_ctx(tmp_path))

        first, second, *_ = builder.feedback
        assert "ran out of time" not in first
        # which role, what the limit was, what survived, what to do
        assert "ran out of time" in second
        assert "3600s" in second and "app.py" in second
        assert "Take on less" in second
        # and the judge's own prose is still there, beneath it
        assert "try harder" in second

    def test_it_is_said_once_not_carried_forward(self, tmp_path):
        builder = TimingOutBuilder()
        _loop(
            ScriptedJudge([10.0, 20.0, 30.0, 40.0]),
            builder,
            policy=LoopPolicy(max_iterations=4),
        ).run(_ctx(tmp_path))
        assert ["ran out of time" in f for f in builder.feedback] == [
            False, True, False, False
        ]

    def test_a_judge_timeout_is_not_blamed_on_the_builder(self, tmp_path):
        builder = TimingOutBuilder(timeout_on=())
        _loop(
            ScriptedJudge([25.0, 60.0], timeout_on=(1,)),
            builder,
            policy=LoopPolicy(max_iterations=3),
        ).run(_ctx(tmp_path))
        # the builder neither caused it nor can act on it
        assert all("ran out of time" not in f for f in builder.feedback)


class TestTheOperatorCanSeeIt:
    def test_status_reports_an_ended_campaign_as_stopped(self, tmp_path):
        ctx = _ctx(tmp_path)
        _loop(ScriptedJudge([25.0]), TimingOutBuilder(tolerance=1)).run(ctx)

        bundle = assemble_status(ctx.adapter, ctx.state_dir, now=datetime.now())
        [scenario] = bundle["scenarios"]
        # not "running": the loop recorded that it had returned
        assert scenario["state"] == "stopped"
        assert scenario["timed_out"] == "builder exceeded 3600s"
        assert scenario["timeouts"] == 1
        assert scenario["trajectory"] == [25.0]

    def test_a_tolerated_timeout_mid_campaign_still_reads_running(self, tmp_path):
        ctx = _ctx(tmp_path)
        _loop(ScriptedJudge([25.0]), TimingOutBuilder(tolerance=1)).run(ctx)
        # the same state as a loop that is still working: the campaign
        # was declared, one iteration timed out, nothing has concluded
        marker = ctx.state_dir / "loop" / ctx.invocation / CAMPAIGN_FILENAME
        declared = json.loads(marker.read_text())
        for key in ("ended_at", "reason", "iterations"):
            declared.pop(key, None)
        marker.write_text(json.dumps(declared))

        bundle = assemble_status(ctx.adapter, ctx.state_dir, now=datetime.now())
        [scenario] = bundle["scenarios"]
        assert scenario["state"] == "running"
        assert scenario["timed_out"] == "builder exceeded 3600s"
