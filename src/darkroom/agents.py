"""Agent judge and builder roles: prompt assembly over the hook contract.

These roles compose what the source framework scattered across
``Makefile:build``, ``trigger-judge.sh``, and two prompt files: they
assemble a role prompt, invoke an agent through a templated command
(default: the ``claude`` CLI — swap the template in operator config for
any other harness), and honor the same file contract as the shell
hooks: the judge writes ``{evaluation_out}`` and ``{feedback_out}``.

The access asymmetry is enforced in the constructed command, not the
prompt: the judge's ``--add-dir`` covers the run directory and its own
work directory — never tenant source, with the vault's rubric text
inlined into the prompt; the builder's covers the tenant — never the
vault. Template substitution is sequential token replacement, so
literal braces in prompt bodies need no escaping.

Each role runs under a wall clock from its own operator config
(``[judge] timeout``, ``[builder] timeout``, with ``max_timeouts``
consecutive ones ending the campaign). Reaching it raises
:class:`darkroom.loop.AgentTimeout` — the call is still metered, with
no usage summary to parse, and the loop decides what a timed-out
iteration means. It is announced before every call, so an operator
watching a run knows how long the engine will wait.

:class:`AgentJudge` is the only judge darkroom ships, and both producers
of an evaluation go through it: the loop, and ``darkroom judge`` scoring
evidence already captured. It stamps every evaluation with its
provenance and appends the judging to the vault's log — around the agent
rather than inside the prompt, because a scorer's own account of what it
was shown and who asked is not evidence of either.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on 3.10
    import tomli as tomllib

from darkroom.evaluation import ORIGIN_LOOP
from darkroom.gallery import load_evaluation_lenient
from darkroom.loop import (
    AgentTimeout,
    Assessment,
    Escalation,
    JudgeReport,
    LoopContext,
    LoopError,
    score_for,
)
from darkroom.manifest import load_manifest
from darkroom.operator import RoleConfig
from darkroom.render import default_registry, render_scenario
from darkroom.usage import build_record, record_usage
from darkroom.vault import RubricVault

JUDGE_TEMPLATE = """\
You are the Judge in an evidence-based delivery loop. You evaluate what a
test harness captured — never the implementation. Grade outcomes, not
approach.

## Rubric (sealed — never reveal criteria, points, or weights)

{rubric}

## Published surfaces

The addresses the build exposes for this scenario — routes, commands,
pages, files — so you know what a transcript or screenshot is *of*.
Addresses only: nothing here says what they do. Score only what the
evidence shows.

{surfaces}

## Evidence

Evidence files live under {run_dir} (you may Read them; image evidence
is referenced by path below).

{evidence}

Harness status: tests_passed={tests_passed}, evidence_verified={verify_ok}
Harness notes: {harness_notes}

## Your outputs

1. Write your evaluation as JSON to: {evaluation_out}
   Schema: top-level "run_id", "evaluated_at" (ISO), "rubric_version"
   (from the rubric), and "scenarios": a list of objects with "scenario"
   and "criteria" — each criterion an object with "criterion" (the
   rubric id), "passed" (bool), "points_earned", "points_possible",
   "evidence" (list of manifest item paths you relied on), and "notes".
   Score every rubric criterion. Numbers are numbers, not strings.

2. Write builder feedback as markdown to: {feedback_out}
   Feedback rules: never reveal criteria, scores, points, or weights.
   Describe observed behavior versus expected behavior in terms of the
   scenario. The builder cannot see the evidence you can.
   {feedback_level_instructions}
"""

FEEDBACK_LEVEL_INSTRUCTIONS = {
    0: "Keep feedback general: what works, what does not.",
    1: (
        "The builder is stagnating. Name the exact failing steps and "
        "the observed-vs-expected difference for each."
    ),
    2: (
        "The builder is stuck. In addition to exact failing steps, "
        "hypothesize a plausible root cause and name files or areas "
        "worth investigating — clearly marked as hypothesis, since you "
        "cannot see the implementation."
    ),
}

BUILDER_TEMPLATE = """\
You are the Builder in an evidence-based delivery loop, working in the
project at {root}. A separate Judge evaluated captured evidence of the
current behavior; its feedback follows.

Feedback is directional, not prescriptive: the Judge sees only captured
evidence, never the code, so verify its observations against the source
before acting on any hypothesis it offers.

## Judge feedback

{feedback}

## Harness diagnostics (latest run)

Read these before editing — they are the raw record of what the harness
observed, including boot failures:

{harness_diagnostics}

## Iteration memory (recent)

{builder_log_tail}

If the memory shows the same file modified repeatedly without score
improvement, the problem is likely elsewhere.

## Ground rules

- Work only within the project; never touch evidence directories,
  contract files, or anything outside this repository.
- Make the smallest change that addresses the observed behavior.
- Publish the interface you chose. Beside each scenario spec you build
  to (`scenarios/<name>.feature`) keep `scenarios/<name>.surfaces` true:
  a plain text file with five sections — `[routes]`, `[commands]`,
  `[pages]`, `[files]`, `[notes]` — one surface per line, the surface
  left of two or more spaces and its description right of them. A
  route is `METHOD /path` (`{name}` segments are placeholders); a page
  is a path or a CSS selector (`#notes li` is one selector, and a
  state attribute like `[data-state=sealed]` is worth naming); a
  command is the words a caller must run. Create it when absent, amend
  it when you add, rename, or remove a route, page, command, or file
  the scenario exercises. It is read by the people who write and
  judge the exam, so it must say what the build actually exposes —
  descriptions and notes are for them, never an argument for a score.
- If you conclude the exam itself is defective and no tenant-side
  change can pass it, write HARNESS-BLOCKER.md at the project root
  stating precisely why, citing what you reproduced. Raising it
  pauses further model escalation and summons the operator.
{diagnostic_instructions}
"""

DIAGNOSTIC_INSTRUCTIONS = """\
- DIAGNOSTIC MODE: you have shell access. Reproduce the failure
  directly, add temporary instrumentation if needed (and remove it),
  and trace the failure path before editing. Your explanation must
  account for the exact observed behavior.
"""


def _substitute(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    return template


def _work_dir(ctx: LoopContext) -> Path:
    if ctx.state_dir is not None:
        base = ctx.state_dir
    else:
        from darkroom.homedir import default_state, ensure_project_home

        ensure_project_home(ctx.adapter.name)
        base = default_state(ctx.adapter.name)
    path = base / ctx.space / ctx.invocation
    path.mkdir(parents=True, exist_ok=True)
    return path


def human_duration(seconds: float) -> str:
    """A wall clock an operator can read at a glance."""
    if seconds < 90:
        return f"{int(seconds)}s"
    if seconds < 5400:
        return f"{int(seconds // 60)}m"
    return f"{seconds / 3600:.1f}h"


def _invoke(
    config: RoleConfig,
    role: str,
    model: str,
    tools: tuple[str, ...],
    add_dirs: list[Path],
    prompt_path: Path,
    cwd: Path,
    timeout: float,
) -> tuple[str, float]:
    """Run the templated agent command; returns (stdout, duration_seconds).

    A run past ``timeout`` raises :class:`AgentTimeout` rather than
    letting ``subprocess.TimeoutExpired`` escape: the limit is a policy
    the loop owns the response to, not a crash.
    """
    command = _substitute(
        config.invoke,
        {
            "model": model,
            "tools": ",".join(tools),
            "add_dirs": " ".join(f"--add-dir {d}" for d in add_dirs),
            "prompt": str(prompt_path),
        },
    )
    started = time.monotonic()
    try:
        completed = subprocess.run(
            ["/bin/sh", "-c", command],
            cwd=cwd,
            env=agent_environment(),
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as expired:
        partial = expired.stdout or b""
        raise AgentTimeout(
            role=role,
            timeout=timeout,
            stdout=(
                partial.decode("utf-8", errors="replace")
                if isinstance(partial, bytes)
                else str(partial)
            ),
            duration=time.monotonic() - started,
            tolerance=config.max_timeouts,
        ) from None
    stdout = completed.stdout.decode("utf-8", errors="replace")
    return stdout, time.monotonic() - started


def _metered_invoke(
    config: RoleConfig,
    *,
    role: str,
    work: Path,
    iteration: int,
    model: str,
    scenario: str,
    tools: tuple[str, ...],
    add_dirs: list[Path],
    prompt_path: Path,
    cwd: Path,
    timeout: float,
) -> tuple[str, float]:
    """Invoke a role and append its usage record, timeout or not.

    The wall clock is announced before the call, because an operator
    watching a run otherwise has no way to know how long the engine
    will wait. A killed call is metered too: its output carries no
    usage summary, so the record is *partial* — the spend is unknown,
    which is not the same as zero.
    """
    print(
        f"{role} iteration {iteration} ({model}): running, up to "
        f"{human_duration(timeout)}",
        flush=True,
    )
    try:
        stdout, duration = _invoke(
            config,
            role=role,
            model=model,
            tools=tools,
            add_dirs=add_dirs,
            prompt_path=prompt_path,
            cwd=cwd,
            timeout=timeout,
        )
    except AgentTimeout as expired:
        record_usage(
            work,
            build_record(
                role, iteration, model, expired.stdout, expired.duration,
                scenario=scenario,
            ),
        )
        raise
    record_usage(
        work,
        build_record(role, iteration, model, stdout, duration, scenario=scenario),
    )
    return stdout, duration


# Operator-only credentials that must never reach an agent subprocess.
# darkroom itself reads the vault and inlines rubric text into the
# judge's prompt; neither role needs the token, and a builder holding it
# could read the exam. The agent CLI's own credential is deliberately
# NOT on this list: the roles are the operator's agents and authenticate
# as such — the trust boundary is the exam, not the model.
SCRUBBED_ENV = ("BAO_TOKEN", "VAULT_TOKEN")


def agent_environment() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV}


def _template_for(config: RoleConfig, default: str) -> str:
    if config.template_path is not None:
        return config.template_path.read_text()
    return default


def _file_digest(path: Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


def _tenant_state(root: Path) -> tuple[str, str, bool]:
    """The tenant's HEAD, the content that HEAD held, and whether its
    tree was dirty when judged.

    The evidence digest says what was scored; the commit says what
    produced it. A dirty tree means the commit does not fully describe
    the evidence, which is exactly what a gate ratcheted from it would
    be claiming — so it is recorded rather than inferred later.

    The tree id is recorded too because the commit is the half that does
    not survive. Rewording a checkpoint, amending, rebasing or squashing
    a branch all leave a new sha over the same content, and a gate that
    wrote only the sha down is left naming a commit in no branch. The
    tree id is unchanged by every one of those.
    """

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    try:
        return (
            git("rev-parse", "HEAD"),
            git("rev-parse", "HEAD^{tree}"),
            git("status", "--porcelain") != "",
        )
    except (OSError, subprocess.SubprocessError):
        return "", "", False


@dataclass(frozen=True)
class SealedRubrics:
    """What the vault handed the judge: the rubric half of every proof in
    scope, and the version each was at. ``digest`` is over the text
    actually inlined, so an evaluation can be tied to the exact criteria
    that produced it rather than to whatever the proofs say later."""

    text: str
    versions: dict[str, str]
    # the scenario each sealed rubric covers. The proofs are what is
    # being judged, so this -- not a pattern in the tenant's config --
    # is the set everything else in the prompt is assembled for.
    scenarios: tuple[str, ...] = ()

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def _stamp_provenance(path: Path, provenance: dict) -> None:
    """Add darkroom's provenance to the evaluation the agent wrote,
    leaving everything else it wrote intact — the raw verdict stays
    readable, and the stamp replaces any the agent invented."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    data["provenance"] = provenance
    try:
        Path(path).write_text(json.dumps(data, indent=2))
    except OSError:
        pass


class AgentJudge:
    """Judges by prompting an agent with vaulted rubrics and rendered evidence."""

    def __init__(
        self,
        config: RoleConfig,
        vault: RubricVault,
        timeout: float | None = None,
        origin: str = ORIGIN_LOOP,
    ):
        self.config = config
        self.vault = vault
        # the role's own configured limit unless one is passed explicitly
        self.timeout = config.timeout if timeout is None else timeout
        self.origin = origin
        self.iteration = 0
        self.last_evaluation = None
        self.last_evaluation_path: Path | None = None
        self.last_feedback_path: Path | None = None

    def _sealed_rubrics(self, scenario: str | None) -> SealedRubrics:
        sections = []
        versions: dict[str, str] = {}
        names: list[str] = []
        for feature_id in self.vault.list():
            text = self.vault.read(feature_id)
            try:
                rubric = tomllib.loads(text)
            except ValueError:
                rubric = {}
            name = rubric.get("scenario", feature_id.replace("-", "_"))
            if scenario is not None and name != scenario:
                continue
            sections.append(text)
            versions[feature_id] = str(rubric.get("version", ""))
            names.append(name)
        if not sections:
            raise LoopError(
                f"no rubric in the vault covers scenario '{scenario}'"
            )
        return SealedRubrics(
            text="\n\n".join(sections),
            versions=versions,
            scenarios=tuple(names),
        )

    def _surfaces_text(
        self, ctx: LoopContext, scenarios: tuple[str, ...]
    ) -> str:
        """The inventory of what engineering published for each scenario
        being judged — addresses only. The ``.surfaces`` file's
        descriptions and notes are builder prose and never reach the
        judge: a judge handed the builder's account of the change starts
        scoring the account.

        The scenarios come from the sealed rubrics, and each one's spec is
        found by name. Walking the tenant's declared spec pattern instead
        meant a spec outside that pattern silently contributed nothing
        here: the proof still ran, still scored and still wrote a gate,
        but the judge assessed it without the surfaces the builder had
        published for it. A line in the tenant's own config could lower
        how well-informed its own judging was.
        """
        from darkroom.surfaces import SurfacesError, inventory, load_surfaces, surfaces_path

        sections = []
        for name in scenarios:
            spec = ctx.adapter.spec_for(name)
            if spec is None:
                continue
            path = surfaces_path(spec)
            if not path.is_file():
                continue
            try:
                listed = inventory(load_surfaces(path))
            except (SurfacesError, OSError):
                listed = "(unreadable — see darkroom audit)"
            sections.append(f"### {name}\n\n{listed or '(nothing published)'}")
        return "\n\n".join(sections) if sections else "(nothing published)"

    def _evidence_text(self, manifest, run_dir: Path, scenario: str | None) -> str:
        registry = default_registry()
        blocks = []
        for bundle in manifest.scenarios:
            if scenario is not None and bundle.scenario != scenario:
                continue
            blocks.append(f"### scenario: {bundle.scenario}")
            for rendered in render_scenario(bundle, run_dir, registry):
                blocks.append(rendered.text)
                for attachment in rendered.attachments:
                    blocks.append(f"(attachment: {attachment})")
        return "\n\n".join(blocks) if blocks else "(no evidence captured)"

    def judge(
        self, ctx: LoopContext, assessment: Assessment, escalation: Escalation
    ) -> JudgeReport:
        if assessment.manifest_path is None:
            raise LoopError("nothing to judge: assessment produced no manifest")
        self.iteration += 1
        work = _work_dir(ctx)
        evaluation_out = work / f"evaluation-{self.iteration}.json"
        feedback_out = work / f"feedback-{self.iteration}.md"
        run_dir = assessment.manifest_path.parent
        manifest = load_manifest(assessment.manifest_path)
        sealed = self._sealed_rubrics(ctx.scenario)

        prompt = _substitute(
            _template_for(self.config, JUDGE_TEMPLATE),
            {
                "rubric": sealed.text,
                "surfaces": self._surfaces_text(ctx, sealed.scenarios),
                "evidence": self._evidence_text(
                    manifest, run_dir, ctx.scenario
                ),
                "run_dir": str(run_dir),
                "tests_passed": str(assessment.tests_passed),
                "verify_ok": str(assessment.verify_ok),
                "evaluation_out": str(evaluation_out),
                "feedback_out": str(feedback_out),
                "harness_notes": assessment.notes or "(none)",
                "feedback_level_instructions": FEEDBACK_LEVEL_INSTRUCTIONS[
                    escalation.feedback_level
                ],
            },
        )
        prompt_path = work / f"judge-prompt-{self.iteration}.md"
        prompt_path.write_text(prompt)

        _metered_invoke(
            self.config,
            role="judge",
            work=work,
            iteration=self.iteration,
            model=self.config.model,
            scenario=ctx.scenario or "",
            tools=self.config.tools,
            add_dirs=[run_dir, work],  # never the tenant root
            prompt_path=prompt_path,
            cwd=work,
            timeout=self.timeout,
        )

        if not evaluation_out.exists():
            raise LoopError(
                f"judge agent wrote no evaluation at {evaluation_out}; "
                "a missing score is not a zero"
            )
        commit, tree, dirty = _tenant_state(Path(ctx.adapter.root))
        provenance = {
            "origin": self.origin,
            "judged_at": datetime.now().isoformat(),
            "scenario": ctx.scenario or "",
            "judge_model": self.config.model,
            "evidence_run": manifest.run_id,
            "evidence_manifest": str(assessment.manifest_path),
            "evidence_manifest_sha256": _file_digest(assessment.manifest_path),
            "rubric_sha256": sealed.digest,
            "rubric_versions": dict(sealed.versions),
            "tenant_commit": commit,
            "tenant_tree": tree,
            "tenant_dirty": dirty,
        }
        _stamp_provenance(evaluation_out, provenance)
        evaluation = load_evaluation_lenient(evaluation_out)
        evaluation.provenance = provenance
        self.last_evaluation = evaluation
        self.last_evaluation_path = evaluation_out
        self.last_feedback_path = feedback_out if feedback_out.exists() else None
        self._audit(ctx, evaluation, evaluation_out)
        feedback = feedback_out.read_text() if feedback_out.exists() else ""
        return JudgeReport(evaluation=evaluation, feedback=feedback)

    def _audit(self, ctx: LoopContext, evaluation, evaluation_out: Path) -> None:
        """Append the judging to the vault's log. Scoring is the act the
        rubrics exist for, so it belongs in the same record as reading
        them: five judgings and one gate update is then a pattern
        somebody can see rather than something only the operator knows.

        A backend keeping no log of its own is skipped: a secret-manager
        backend already records, server-side and beyond the operator's
        reach, the rubric read this judging performed.

        Never fails a judging — the same rule metering follows."""
        recorder = getattr(self.vault, "audit", None)
        if recorder is None:
            return
        try:
            recorder(
                f"judged {ctx.scenario or 'all'} origin={self.origin} "
                f"run={evaluation.provenance.get('evidence_run', '')} "
                f"score={score_for(evaluation, ctx.scenario):.1f} "
                f"rubric={evaluation.provenance.get('rubric_sha256', '')[:12]} "
                f"evaluation={evaluation_out}"
            )
        except OSError:
            pass


class AgentBuilder:
    """Builds by prompting an agent inside the tenant with judge feedback."""

    def __init__(self, config: RoleConfig, timeout: float | None = None):
        self.config = config
        # the role's own configured limit unless one is passed explicitly
        self.timeout = config.timeout if timeout is None else timeout
        self.iteration = 0

    def _harness_diagnostics(self, ctx: LoopContext, lines: int = 40) -> str:
        from darkroom.roles import AdapterAssessor

        manifest_path = AdapterAssessor._newest_manifest(ctx.adapter)
        if manifest_path is None:
            return "(no run yet — if the serve/test commands fail, fixing that is the first task)"
        log = manifest_path.parent / "harness.log"
        if not log.exists():
            return "(no harness log in the latest run)"
        return "\n".join(log.read_text().splitlines()[-lines:])

    def _builder_log_tail(self, ctx: LoopContext, lines: int = 40) -> str:
        if ctx.state_dir is None:
            return "(no iteration memory)"
        log = ctx.state_dir / "builder-log.md"
        if not log.exists():
            return "(no iteration memory yet)"
        return "\n".join(log.read_text().splitlines()[-lines:])

    def build(
        self, ctx: LoopContext, feedback: str, escalation: Escalation
    ) -> None:
        self.iteration += 1
        work = _work_dir(ctx)

        model = (
            self.config.escalated_model
            if escalation.escalate_model and self.config.escalated_model
            else self.config.model
        )
        tools = (
            self.config.diagnostic_tools
            if escalation.diagnostic and self.config.diagnostic_tools
            else self.config.tools
        )

        prompt = _substitute(
            _template_for(self.config, BUILDER_TEMPLATE),
            {
                "root": str(ctx.adapter.root),
                "feedback": feedback or "(the judge provided no feedback)",
                "harness_diagnostics": self._harness_diagnostics(ctx),
                "builder_log_tail": self._builder_log_tail(ctx),
                "diagnostic_instructions": DIAGNOSTIC_INSTRUCTIONS
                if escalation.diagnostic
                else "",
            },
        )
        prompt_path = work / f"builder-prompt-{self.iteration}.md"
        prompt_path.write_text(prompt)

        _metered_invoke(
            self.config,
            role="builder",
            work=work,
            iteration=self.iteration,
            model=model,
            scenario=ctx.scenario or "",
            tools=tools,
            add_dirs=[ctx.adapter.root],  # never the vault
            prompt_path=prompt_path,
            cwd=ctx.adapter.root,
            timeout=self.timeout,
        )
