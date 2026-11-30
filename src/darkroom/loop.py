"""The convergence loop: assess → judge → escalate → build → checkpoint.

The source framework's ``make auto`` rebuilt as a testable state
machine. The loop owns *policy* — stagnation accounting, the three
escalation dials, reprint-from-best, iteration memory — and never the
*hands*: assessment, judging, building, and checkpointing are injected
roles. v0.7 ships real implementations for the two darkroom can own
(:class:`AdapterAssessor`, :class:`GitCheckpointer`); judge and builder
arrive as shell hooks first and agent implementations later.

Opacity is preserved by construction: a :class:`JudgeReport` carries the
evaluation (scores — read by the loop, never shown to the builder) and
the feedback (builder-safe prose, authored by the judge — carried by the
loop, never derived from scores). The loop is a courier that may read
one envelope and must not open the other.

Loop policy is operator authority. Per the adapter's trust rule it is
never read from the tenant's ``darkroom.toml``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from darkroom.adapter import ProjectAdapter
from darkroom.evaluation import Evaluation


class LoopError(Exception):
    pass


class AgentTimeout(Exception):
    """A role's agent ran past the wall clock it was given.

    Raised by the role implementations rather than letting
    ``subprocess.TimeoutExpired`` escape, because a timeout is an
    *outcome* of an iteration and not a defect in the engine: the loop
    records it, keeps the work, and stops with a readable reason. The
    partial stdout and elapsed time travel with it so the call can
    still be metered — spend already incurred is not zero just because
    the agent was killed.
    """

    def __init__(
        self,
        role: str,
        timeout: float,
        stdout: str = "",
        duration: float = 0.0,
    ):
        super().__init__(f"{role} exceeded {timeout:g}s")
        self.role = role
        self.timeout = timeout
        self.stdout = stdout
        self.duration = duration


BLOCKER_FILENAME = "HARNESS-BLOCKER.md"
CAMPAIGN_FILENAME = "campaign.json"
# the action recorded for an iteration whose judge or builder ran out of
# wall clock; a campaign that reaches it stops rather than re-spending
TIMED_OUT = "timed-out"


@dataclass(frozen=True)
class LoopPolicy:
    max_iterations: int = 8
    target_score: float = 100.0
    diagnostic_after: int = 2
    escalate_model_after: int = 3
    reprint_on_regression: bool = True
    # a standing builder blocker disputes the exam itself; spending
    # frontier tokens on it fixes nothing, so model escalation pauses
    pause_escalation_on_blocker: bool = True


@dataclass(frozen=True)
class Escalation:
    stagnation: int = 0
    diagnostic: bool = False
    escalate_model: bool = False
    feedback_level: int = 0

    @classmethod
    def for_stagnation(cls, stagnation: int, policy: LoopPolicy) -> Escalation:
        return cls(
            stagnation=stagnation,
            diagnostic=stagnation >= policy.diagnostic_after,
            escalate_model=stagnation >= policy.escalate_model_after,
            feedback_level=min(stagnation, 2),
        )


def _invocation_stamp() -> str:
    import uuid

    return f"{datetime.now().strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:4]}"


@dataclass
class LoopContext:
    adapter: ProjectAdapter
    scenario: str | None = None
    state_dir: Path | None = None
    # each loop invocation gets its own work subdirectory under
    # state/loop/, so evaluations, feedback, and usage from earlier
    # invocations survive as history instead of being overwritten
    invocation: str = field(default_factory=_invocation_stamp)
    # which subdirectory of the state those invocations live in.
    # "loop" is the campaign record the dossier and status read as
    # iteration history; an on-demand judging is not a campaign and
    # writes to "judge" so it cannot be mistaken for one.
    space: str = "loop"


@dataclass
class Assessment:
    manifest_path: Path | None
    tests_passed: bool
    verify_ok: bool
    notes: str = ""


@dataclass
class JudgeReport:
    evaluation: Evaluation
    feedback: str


@dataclass
class IterationRecord:
    number: int
    # None only when the iteration has no score to report: a judge that
    # timed out never answered, and a missing score is not a zero
    score: float | None
    best_score: float | None
    stagnation: int
    escalation: Escalation
    action: str  # "converged" | "built" | "reprinted-from-best" | "timed-out"
    checkpoint: str = ""
    changed_files: list[str] = field(default_factory=list)
    blocker_raised: bool = False  # the builder disputed the exam this iteration
    timeout: str = ""  # which role ran out of wall clock, and at what limit


@dataclass
class ConvergenceResult:
    converged: bool
    reason: str  # "converged" | "exhausted" | "timed-out"
    iterations: list[IterationRecord] = field(default_factory=list)

    @property
    def final_score(self) -> float | None:
        return self.iterations[-1].score if self.iterations else None


class Assessor(Protocol):
    def assess(self, ctx: LoopContext) -> Assessment: ...


class Judge(Protocol):
    def judge(
        self, ctx: LoopContext, assessment: Assessment, escalation: Escalation
    ) -> JudgeReport: ...


class Builder(Protocol):
    def build(
        self, ctx: LoopContext, feedback: str, escalation: Escalation
    ) -> None: ...


class Checkpointer(Protocol):
    def is_clean(self, ctx: LoopContext) -> bool: ...

    def current(self, ctx: LoopContext) -> str: ...

    def checkpoint(self, ctx: LoopContext, label: str) -> str: ...

    def reprint(self, ctx: LoopContext, ref: str) -> None: ...

    def changed_files(self, ctx: LoopContext, ref: str) -> list[str]: ...


def campaign_dir(ctx: LoopContext) -> Path | None:
    """Where this invocation's record lives, when the state is known."""
    if ctx.state_dir is None:
        return None
    return Path(ctx.state_dir) / ctx.space / ctx.invocation


def declare_campaign(ctx: LoopContext, policy: LoopPolicy) -> None:
    """Say that a campaign exists before it has produced anything.

    Iteration memory is appended when a build *completes*, so for the
    whole of iteration 1 nothing on disk named the run — and a report
    reading only that memory could not tell a live campaign from an
    idle project. This writes the launch itself: the scenario, the
    moment, and the cap it will run to. Like metering, it is
    instrumentation and never fails a run.
    """
    directory = campaign_dir(ctx)
    if directory is None:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / CAMPAIGN_FILENAME).write_text(
            json.dumps(
                {
                    "scenario": ctx.scenario or "",
                    "started_at": datetime.now().isoformat(),
                    "invocation": ctx.invocation,
                    "max_iterations": policy.max_iterations,
                    "target_score": policy.target_score,
                },
                indent=2,
            )
        )
    except OSError:
        pass


def score_for(evaluation: Evaluation, scenario: str | None) -> float:
    """The score a scenario-scoped run is held to: that scenario's own
    percentage, or the whole evaluation's when the run was not scoped."""
    if scenario is None:
        return evaluation.percentage
    scenario_eval = evaluation.for_scenario(scenario)
    if scenario_eval is None or not scenario_eval.points_possible:
        return 0.0
    return 100.0 * scenario_eval.points_earned / scenario_eval.points_possible


class ConvergenceLoop:
    def __init__(
        self,
        policy: LoopPolicy,
        assessor: Assessor,
        judge: Judge,
        builder: Builder,
        checkpointer: Checkpointer,
        on_iteration=None,
    ):
        self.policy = policy
        self.assessor = assessor
        self.judge = judge
        self.builder = builder
        self.checkpointer = checkpointer
        self.on_iteration = on_iteration

    @staticmethod
    def _refuse_exam_in_tenant(ctx: LoopContext) -> None:
        """Spend nothing against an exam the builder could read. The proofs
        a run will expose — the project's home, or a ``--drives`` directory
        the tenant's test command names — must resolve outside the tenant
        root; an in-tree ``proofs/`` is fine for ``expose`` (an example runs
        that way) and never for ``auto``."""
        import re

        from darkroom.homedir import default_proofs, exam_is_operator_side
        from darkroom.proof import proof_dirs

        adapter = ctx.adapter
        # the quickstart's free stages keep the exam in the tenant on purpose;
        # the refusal begins once the exam has moved operator-side
        if not exam_is_operator_side(adapter.name):
            return
        root = Path(adapter.root).resolve()
        home = default_proofs(adapter.name) if adapter.name else None
        candidates: list[Path] = []
        if home is not None:
            candidates.append(home)
        named = re.search(r"--drives\s+(\S+)", adapter.commands.get("test", ""))
        if named:
            candidates.append(adapter.resolve(Path(named.group(1))))
        for proofs in candidates:
            resolved = Path(proofs).resolve()
            if not resolved.is_dir() or not proof_dirs(resolved):
                continue
            if resolved == root or root in resolved.parents:
                raise LoopError(
                    f"the exam lives inside the tenant ({resolved}); the builder could read "
                    f"it. auto runs only against proofs outside the tenant root — the "
                    f"project's home is {home or 'a darkroom home (set [project] name)'}"
                )

    def run(self, ctx: LoopContext) -> ConvergenceResult:
        if not self.checkpointer.is_clean(ctx):
            raise LoopError(
                "working tree is not clean; the loop makes checkpoints and "
                "will not mix them with uncommitted work"
            )
        self._refuse_exam_in_tenant(ctx)
        declare_campaign(ctx, self.policy)

        records: list[IterationRecord] = []
        best_score: float | None = None
        best_ref = self.checkpointer.current(ctx)
        stagnation = 0
        blocker_standing = False

        def _escalation(stag: int) -> Escalation:
            escalation = Escalation.for_stagnation(stag, self.policy)
            if (
                blocker_standing
                and self.policy.pause_escalation_on_blocker
                and escalation.escalate_model
            ):
                escalation = Escalation(
                    stagnation=escalation.stagnation,
                    diagnostic=escalation.diagnostic,
                    escalate_model=False,
                    feedback_level=escalation.feedback_level,
                )
            return escalation

        def _timed_out(record: IterationRecord) -> ConvergenceResult:
            """Close the campaign on a timeout: record it, remember it,
            report it. Continuing would re-prompt the same role at the
            same limit, so the next iteration's likeliest outcome is
            another full wall clock spent for no score."""
            records.append(record)
            self._remember(ctx, record)
            if self.on_iteration:
                self.on_iteration(record)
            return ConvergenceResult(
                converged=False, reason=TIMED_OUT, iterations=records
            )

        for number in range(1, self.policy.max_iterations + 1):
            escalation_in = _escalation(stagnation)
            assessment = self.assessor.assess(ctx)
            try:
                report = self.judge.judge(ctx, assessment, escalation_in)
            except AgentTimeout as expired:
                # nothing was scored, so the iteration carries no score
                return _timed_out(
                    IterationRecord(
                        number=number,
                        score=None,
                        best_score=best_score,
                        stagnation=stagnation,
                        escalation=escalation_in,
                        action=TIMED_OUT,
                        checkpoint=self.checkpointer.current(ctx),
                        timeout=str(expired),
                    )
                )
            score = score_for(report.evaluation, ctx.scenario)

            if (
                score >= self.policy.target_score
                and assessment.tests_passed
                and assessment.verify_ok
            ):
                records.append(
                    IterationRecord(
                        number=number,
                        score=score,
                        best_score=score,
                        stagnation=stagnation,
                        escalation=escalation_in,
                        action="converged",
                        checkpoint=self.checkpointer.current(ctx),
                    )
                )
                self._remember(ctx, records[-1])
                if self.on_iteration:
                    self.on_iteration(records[-1])
                return ConvergenceResult(
                    converged=True, reason="converged", iterations=records
                )

            action = "built"
            if best_score is None or score > best_score:
                best_score = score
                best_ref = self.checkpointer.current(ctx)
                stagnation = 0
            else:
                if score < best_score and self.policy.reprint_on_regression:
                    self.checkpointer.reprint(ctx, best_ref)
                    action = "reprinted-from-best"
                stagnation += 1

            escalation_out = _escalation(stagnation)
            try:
                self.builder.build(ctx, report.feedback, escalation_out)
            except AgentTimeout as expired:
                # the builder was killed mid-edit, but whatever it had
                # already written is in the tree: checkpoint it exactly
                # as a completed iteration would, so the work survives
                # and the tree the loop leaves is still clean
                return _timed_out(
                    self._timeout_record(
                        ctx,
                        number=number,
                        score=score,
                        best_score=best_score,
                        stagnation=stagnation,
                        escalation=escalation_out,
                        expired=expired,
                    )
                )
            ref = self.checkpointer.checkpoint(
                ctx, f"auto: iteration {number} ({score:.1f}%)"
            )
            changed = self.checkpointer.changed_files(ctx, ref)
            raised = any(Path(f).name == BLOCKER_FILENAME for f in changed)
            if raised:
                blocker_standing = True
            record = IterationRecord(
                number=number,
                score=score,
                best_score=best_score,
                stagnation=stagnation,
                escalation=escalation_out,
                action=action,
                checkpoint=ref,
                changed_files=changed,
                blocker_raised=raised,
            )
            records.append(record)
            self._remember(ctx, record)
            if self.on_iteration:
                self.on_iteration(record)

        return ConvergenceResult(
            converged=False, reason="exhausted", iterations=records
        )

    def _timeout_record(
        self,
        ctx: LoopContext,
        *,
        number: int,
        score: float,
        best_score: float | None,
        stagnation: int,
        escalation: Escalation,
        expired: AgentTimeout,
    ) -> IterationRecord:
        """The record for a builder that ran out of wall clock, with its
        partial work committed. A checkpointer that cannot commit must
        not replace the timeout with a traceback, so the record is still
        written — without a checkpoint to name."""
        ref, changed = "", []
        try:
            ref = self.checkpointer.checkpoint(
                ctx, f"auto: iteration {number} timed out ({score:.1f}%)"
            )
            changed = self.checkpointer.changed_files(ctx, ref)
        except Exception:  # noqa: BLE001 - any checkpointer, any failure
            pass
        return IterationRecord(
            number=number,
            score=score,
            best_score=best_score,
            stagnation=stagnation,
            escalation=escalation,
            action=TIMED_OUT,
            checkpoint=ref,
            changed_files=changed,
            blocker_raised=any(Path(f).name == BLOCKER_FILENAME for f in changed),
            timeout=str(expired),
        )

    def _remember(self, ctx: LoopContext, record: IterationRecord) -> None:
        """Append the iteration to builder-log.md — the builder's memory."""
        if ctx.state_dir is None:
            return
        ctx.state_dir.mkdir(parents=True, exist_ok=True)
        log = ctx.state_dir / "builder-log.md"
        lines = [
            f"## iteration {record.number} — {datetime.now().isoformat()}",
            "",
        ]
        if ctx.scenario:
            lines.append(f"scenario: {ctx.scenario}")
        if record.timeout:
            lines.append(f"timeout: {record.timeout}")
        if record.score is None:
            # no score to report: the action alone, so a reader is never
            # handed a zero the judge did not give
            lines.append(f"action: {record.action}")
        else:
            best = record.best_score if record.best_score is not None else record.score
            lines.append(
                f"score: {record.score:.1f} (best {best:.1f}) · "
                f"stagnation: {record.stagnation} · action: {record.action}"
            )
        if record.escalation.diagnostic or record.escalation.escalate_model:
            dials = []
            if record.escalation.diagnostic:
                dials.append("diagnostic")
            if record.escalation.escalate_model:
                dials.append("model-escalation")
            lines.append(f"escalation: {', '.join(dials)}")
        if record.blocker_raised:
            lines.append("blocker: raised")
        if record.changed_files:
            lines.append("changed: " + ", ".join(record.changed_files))
        lines.append("")
        with open(log, "a") as f:
            f.write("\n".join(lines) + "\n")
