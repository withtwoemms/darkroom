"""Peak gates: per-scenario high-water marks with retreat points.

A gate asserts that no future run ships a scenario below its recorded
peak. Each :class:`PeakRecord` carries the evidence (``run_id``), the
retreat point (``commit``), and the ``rubric_version`` that scored it —
peaks are only comparable under the same rubric version, so a version
mismatch reports ``stale-peak`` (re-baseline needed), never
``regression``. A red gate must always mean something real.

``check_gates`` and ``update_gates`` are pure functions; the gates file
is committed JSON, so deliberate gate edits stay visible in history.

``retreat_point`` decides which commit a peak records, and
``retreat_tree`` the content that commit held. The evaluation
already names the commit its evidence was judged against, so that is
what is recorded unless the caller names one explicitly -- a retreat
point asked of the operator's memory is a retreat point sometimes left
blank, and a peak with no commit is a floor with no way back to the tree
that cleared it. The tree is recorded beside the commit because the
workflow rewrites commits: a reword, an amend, a rebase or a squash
leaves a different sha over identical content, and three retreat points
in the field were orphaned that way (a fourth recorded no commit at
all, which is what ``no-retreat-point`` reports). ``darkroom.retreat`` is what reads
the pair back.

``provenance_findings`` inspects what an evaluation says about its own
making before a peak is ratcheted from it — the commit it was judged
against, whether that tree was clean, whether the rubric version it
claims is the one it was handed. A peak is a claim about a commit, and
these are the ways that claim can be false by accident: scoring a
three-day-old manifest, or ratcheting from a tree with uncommitted work
in it. They are findings rather than refusals by default; see
``darkroom gate update --strict-provenance``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from darkroom.evaluation import Evaluation

CURRENT_GATES_SCHEMA_VERSION = "1.1"


@dataclass(frozen=True)
class PeakRecord:
    scenario: str
    score: float  # 0-100
    run_id: str
    recorded_at: datetime
    rubric_version: str = ""
    commit: str = ""
    tree: str = ""  # the content the commit held; survives a rewrite the sha does not


@dataclass
class GateFile:
    schema_version: str = CURRENT_GATES_SCHEMA_VERSION
    project: str = ""
    peaks: list[PeakRecord] = field(default_factory=list)

    def peak_for(self, scenario: str) -> PeakRecord | None:
        for peak in self.peaks:
            if peak.scenario == scenario:
                return peak
        return None


@dataclass(frozen=True)
class GateFinding:
    kind: str  # "regression" | "stale-peak" | "new-peak" | "held" | "ungated"
    scenario: str
    message: str
    score: float | None = None
    peak: PeakRecord | None = None


def has_regressions(findings: list[GateFinding]) -> bool:
    return any(f.kind == "regression" for f in findings)


@dataclass(frozen=True)
class ProvenanceFinding:
    kind: str  # "no-retreat-point" | "no-provenance" | "commit-mismatch"
    #          | "dirty-tree" | "rubric-version-mismatch"
    message: str


def retreat_point(evaluation: Evaluation, commit: str = "") -> str:
    """The commit a peak ratcheted from this evaluation should record.

    An explicit ``commit`` always wins: the caller may know something
    the evidence does not, and naming one that disagrees with the
    provenance still reports ``commit-mismatch``. With none given, the
    evaluation's own ``tenant_commit`` stands in — it is the commit the
    evidence was actually judged against, which is the value the
    operator would otherwise be retyping from it.

    A tree that was dirty when judged yields nothing. The uncommitted
    work is part of what scored, so its ``tenant_commit`` describes the
    evidence no better than any other sha, and adopting it would assert
    a tree that never existed. Recording nothing is reported by
    ``no-retreat-point``; recording the sha would not be reported at all.
    """
    if commit:
        return commit
    provenance = evaluation.provenance or {}
    if provenance.get("tenant_dirty"):
        return ""
    return str(provenance.get("tenant_commit", ""))


def retreat_tree(
    evaluation: Evaluation, commit: str = "", tree: str = ""
) -> str:
    """The tree a peak should record beside the ``commit`` it is recording.

    The commit is an argument because the tree has to belong to it. An
    explicit ``tree`` wins, as an explicit commit does. Otherwise the
    evaluation's ``tenant_tree`` stands in only when the evaluation was
    judged against this very commit -- a tree taken from the provenance
    beside a commit that came from somewhere else describes two
    different states and reads as though it described one, which is the
    defect this field exists to close and must not introduce.

    A git tree id names content rather than history, so it is the same
    id after a reword, an amend, a rebase, or a cherry-pick — every
    rewrite that orphaned a retreat point in the field left the tree
    untouched. What it cannot do is keep anything alive: prune the last
    commit reaching a tree and the tree goes with it. It says *which*
    content cleared the gate, so a surviving commit can be recognized
    as that content or ruled out; being told in time is the reporting
    half's job.
    """
    if tree:
        return tree
    provenance = evaluation.provenance or {}
    if provenance.get("tenant_dirty"):
        return ""
    judged = str(provenance.get("tenant_commit", ""))
    if commit and judged and judged != commit:
        return ""
    return str(provenance.get("tenant_tree", ""))


def provenance_findings(
    evaluation: Evaluation, commit: str = ""
) -> list[ProvenanceFinding]:
    """Ways the peak about to be recorded could misdescribe its evidence.

    Pure; reports and decides nothing. Checks only what the evaluation
    carries: no vault is opened and no repository is inspected, so this
    is as honest as the file — which is the trust boundary gates have
    always had, since ``gate update`` takes an evaluation by path.
    """
    provenance = evaluation.provenance or {}
    findings: list[ProvenanceFinding] = []

    if not commit:
        findings.append(
            ProvenanceFinding(
                "no-retreat-point",
                (
                    "the peak would record no commit, so the gate asserts a "
                    "floor with no way back to the tree that cleared it"
                ),
            )
        )

    if commit and not provenance:
        findings.append(
            ProvenanceFinding(
                "no-provenance",
                (
                    "the evaluation carries no provenance, so nothing ties "
                    f"it to commit {commit[:12]} — it predates evaluation "
                    "schema 1.1 or came from a scorer that stamps none"
                ),
            )
        )

    judged_at = str(provenance.get("tenant_commit", ""))
    if commit and judged_at and judged_at != commit:
        findings.append(
            ProvenanceFinding(
                "commit-mismatch",
                (
                    f"the evidence was judged against commit "
                    f"{judged_at[:12]}, but the peak would record "
                    f"{commit[:12]}"
                ),
            )
        )

    if provenance.get("tenant_dirty"):
        findings.append(
            ProvenanceFinding(
                "dirty-tree",
                (
                    "the tenant had uncommitted changes when this was "
                    "judged, so no commit fully describes the evidence"
                ),
            )
        )

    sealed = {
        str(version)
        for version in (provenance.get("rubric_versions") or {}).values()
        if str(version)
    }
    if sealed and evaluation.rubric_version and evaluation.rubric_version not in sealed:
        findings.append(
            ProvenanceFinding(
                "rubric-version-mismatch",
                (
                    f"the evaluation claims rubric version "
                    f"'{evaluation.rubric_version}'; the sealed rubric it "
                    f"was judged against was at "
                    f"{', '.join(repr(v) for v in sorted(sealed))}"
                ),
            )
        )
    return findings


# --- serialization --------------------------------------------------------


def dumps_gates(gates: GateFile) -> str:
    return json.dumps(
        {
            "schema_version": gates.schema_version,
            "project": gates.project,
            "peaks": [
                {
                    "scenario": p.scenario,
                    "score": p.score,
                    "run_id": p.run_id,
                    "recorded_at": p.recorded_at.isoformat(),
                    "rubric_version": p.rubric_version,
                    "commit": p.commit,
                    "tree": p.tree,
                }
                for p in sorted(gates.peaks, key=lambda p: p.scenario)
            ],
        },
        indent=2,
    )


def dump_gates(gates: GateFile, path: Path) -> None:
    Path(path).write_text(dumps_gates(gates))


def loads_gates(text: str) -> GateFile:
    data = json.loads(text)
    return GateFile(
        schema_version=data.get("schema_version", CURRENT_GATES_SCHEMA_VERSION),
        project=data.get("project", ""),
        peaks=[
            PeakRecord(
                scenario=p["scenario"],
                score=p["score"],
                run_id=p.get("run_id", ""),
                recorded_at=datetime.fromisoformat(p["recorded_at"]),
                rubric_version=p.get("rubric_version", ""),
                commit=p.get("commit", ""),
                tree=p.get("tree", ""),
            )
            for p in data.get("peaks", [])
        ],
    )


def load_gates(path: Path) -> GateFile:
    return loads_gates(Path(path).read_text())


# --- gate logic -----------------------------------------------------------


def _scenario_scores(evaluation: Evaluation) -> list[tuple[str, float | None]]:
    scores = []
    for scenario in evaluation.scenarios:
        possible = scenario.points_possible
        score = 100.0 * scenario.points_earned / possible if possible else None
        scores.append((scenario.scenario, score))
    return scores


def check_gates(gates: GateFile, evaluation: Evaluation) -> list[GateFinding]:
    """Compare an evaluation against recorded peaks. Pure; changes nothing."""
    findings = []
    for name, score in _scenario_scores(evaluation):
        if score is None:
            findings.append(
                GateFinding("ungated", name, "no scored criteria; skipped")
            )
            continue
        peak = gates.peak_for(name)
        if peak is None:
            findings.append(
                GateFinding(
                    "ungated", name, f"no recorded peak (scored {score:.1f})",
                    score=score,
                )
            )
        elif peak.rubric_version != evaluation.rubric_version:
            findings.append(
                GateFinding(
                    "stale-peak",
                    name,
                    (
                        f"peak {peak.score:.1f} was scored under rubric "
                        f"'{peak.rubric_version}', evaluation under "
                        f"'{evaluation.rubric_version}' — re-baseline with "
                        "gate update"
                    ),
                    score=score,
                    peak=peak,
                )
            )
        elif score < peak.score:
            findings.append(
                GateFinding(
                    "regression",
                    name,
                    (
                        f"scored {score:.1f}, below peak {peak.score:.1f} "
                        f"(run {peak.run_id}"
                        + (f", commit {peak.commit}" if peak.commit else "")
                        + ")"
                    ),
                    score=score,
                    peak=peak,
                )
            )
        else:
            findings.append(
                GateFinding(
                    "held",
                    name,
                    f"scored {score:.1f}, at or above peak {peak.score:.1f}",
                    score=score,
                    peak=peak,
                )
            )
    return findings


def update_gates(
    gates: GateFile,
    evaluation: Evaluation,
    commit: str = "",
    tree: str = "",
) -> tuple[GateFile, list[GateFinding]]:
    """Ratchet peaks upward from an evaluation; returns the new gate file.

    A rubric-version mismatch re-baselines (the new score becomes the
    peak under the new version). A same-rubric score below peak keeps the
    old peak and reports the regression. Scenarios absent from the
    evaluation keep their peaks untouched.
    """
    findings = check_gates(gates, evaluation)
    updated = {p.scenario: p for p in gates.peaks}
    now = datetime.now()

    for finding in findings:
        if finding.kind in ("ungated", "stale-peak") and finding.score is not None:
            updated[finding.scenario] = PeakRecord(
                scenario=finding.scenario,
                score=finding.score,
                run_id=evaluation.run_id,
                recorded_at=now,
                rubric_version=evaluation.rubric_version,
                commit=commit,
                tree=tree,
            )
        elif finding.kind == "held" and finding.score is not None:
            peak = finding.peak
            if peak is None or finding.score >= peak.score:
                updated[finding.scenario] = PeakRecord(
                    scenario=finding.scenario,
                    score=finding.score,
                    run_id=evaluation.run_id,
                    recorded_at=now,
                    rubric_version=evaluation.rubric_version,
                    commit=commit,
                    tree=tree,
                )

    new_gates = GateFile(
        schema_version=gates.schema_version,
        project=gates.project or evaluation.project,
        peaks=list(updated.values()),
    )
    return new_gates, findings
