"""The standing report: where every scenario's campaign stands right now.

The dossier is the cross-run *record*; this is the *present tense* read
of the same state — the latest campaign per scenario (a campaign is a
run of iterations that restarts at 1), whether it converged, is still
moving, is blocked, or went quiet — plus the blocker brief, the ticket
queue, and metered spend. Everything here is derived from files the
loop already writes; nothing is judged or re-scored. States are
deliberately conservative: a campaign is "running" only while its last
iteration is recent, "exhausted" only when the operator's own iteration
cap says so, and otherwise "stopped" — the report never guesses that a
quiet run is finished.

Conservative is not the same as silent. Iteration memory is appended
when a build *completes*, so reading it alone made a campaign that had
not finished its first build indistinguishable from no campaign at all,
and a trajectory lag behind the evaluations already on disk. So two
further sources are read, both the loop's own: the invocation directory
proves a campaign exists before it has produced anything, and each
``evaluation-N.json`` in it proves an iteration was scored before the
build that follows it is recorded. Neither invents a score — an
unscored iteration is reported with none. The loop also records its own
ending there, so a campaign that has just stopped says so instead of
reading as running until its last activity goes stale.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from darkroom.adapter import ProjectAdapter
from darkroom.dossier import _evaluations, _parse_builder_log, _usage, spend_dirs
from darkroom.gallery import load_evaluation_lenient
from darkroom.gates import load_gates
from darkroom.loop import BLOCKER_FILENAME, CAMPAIGN_FILENAME, TIMED_OUT, score_for
from darkroom.retreat import CONTENT_HELD, GONE, HELD, UNKNOWN, UNREACHABLE, UNRECORDED
from darkroom.tickets import TicketStore
from darkroom.usage import read_usage

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on 3.10
    import tomli as tomllib

STATES = ("converged", "running", "blocked", "exhausted", "stopped")
DEFAULT_STALE_AFTER = 900.0  # seconds without an iteration before "running" lapses


def _parse_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def _campaigns(iterations: list[dict]) -> dict[str, list[dict]]:
    """The latest campaign per scenario: iteration numbering restarts at 1
    each time the loop is launched, so a `1` opens a fresh campaign."""
    latest: dict[str, list[dict]] = {}
    for entry in iterations:
        scenario = entry.get("scenario", "")
        if entry.get("number") == 1 or scenario not in latest:
            latest[scenario] = []
        latest[scenario].append(entry)
    return latest


_EVALUATION_FILE = re.compile(r"^evaluation-(\d+)\.json$")
_INVOCATION_STAMP = re.compile(r"^(\d{8}T\d{6})")


def _invocation_started_at(sub: Path, declared: str | None) -> datetime | None:
    """When this invocation began: what it declared, else the stamp in
    its own directory name, else the directory's mtime."""
    if (parsed := _parse_at(declared)) is not None:
        return parsed
    stamp = _INVOCATION_STAMP.match(sub.name)
    if stamp is not None:
        try:
            return datetime.strptime(stamp.group(1), "%Y%m%dT%H%M%S")
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(sub.stat().st_mtime)
    except OSError:
        return None


def _invocation_evaluations(sub: Path) -> list[tuple[int, object, datetime]]:
    """The scored iterations an invocation directory holds, in order.

    Each is timed by the file's own mtime rather than the ``evaluated_at``
    inside it: the timestamp in the document is the judging agent's
    claim, and what the report needs is when the score landed here.
    """
    found = []
    for path in sorted(sub.glob("evaluation-*.json")):
        match = _EVALUATION_FILE.match(path.name)
        if match is None:
            continue
        try:
            evaluation = load_evaluation_lenient(path)
            at = datetime.fromtimestamp(path.stat().st_mtime)
        except (OSError, ValueError, KeyError):
            continue
        found.append((int(match.group(1)), evaluation, at))
    found.sort(key=lambda triple: triple[0])
    return found


def _invocation_scenario(sub: Path, evaluations: list[tuple]) -> str | None:
    """Which scenario an invocation is campaigning for, or None when
    nothing on disk says yet. A campaign declares it at launch; older
    runs are read back from what their judge and their metering left."""
    for _, evaluation, _ in evaluations:
        named = (getattr(evaluation, "provenance", None) or {}).get("scenario")
        if named:
            return str(named)
        if len(evaluation.scenarios) == 1:
            return evaluation.scenarios[0].scenario
    for record in read_usage(sub):
        if record.scenario:
            return record.scenario
    return None


def _invocation(sub: Path) -> dict:
    """What a loop invocation directory says about its campaign."""
    declared: dict = {}
    marker = sub / CAMPAIGN_FILENAME
    if marker.is_file():
        try:
            loaded = json.loads(marker.read_text())
        except (OSError, ValueError):
            loaded = None
        if isinstance(loaded, dict):
            declared = loaded
    evaluations = _invocation_evaluations(sub)
    scenario = declared.get("scenario")
    if not isinstance(scenario, str):
        scenario = _invocation_scenario(sub, evaluations)
    concluded = declared.get("reason") if declared.get("ended_at") else None
    return {
        "scenario": scenario,
        "started_at": _invocation_started_at(sub, declared.get("started_at")),
        "evaluations": evaluations,
        "concluded": concluded if isinstance(concluded, str) else None,
    }


def _judged_iterations(
    invocation: dict, name: str, after: int, best: float | None
) -> list[dict]:
    """Iteration entries for scores the builder log has not caught up
    with. ``action`` is ``judged`` and nothing more: the evaluation
    proves the iteration was scored, never what the builder then did."""
    entries = []
    for number, evaluation, at in invocation["evaluations"]:
        if number <= after:
            continue
        score = score_for(evaluation, name or None)
        best = score if best is None else max(best, score)
        entries.append(
            {
                "number": number,
                "at": at.isoformat(),
                "scenario": name,
                "score": score,
                "best_score": best,
                "stagnation": None,
                "action": "judged",
            }
        )
    return entries


def _with_loop_directories(
    campaigns: dict[str, list[dict]], iterations: list[dict], loop_dir: Path
) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """Add what the loop directory knows and iteration memory does not.

    Two gaps, both of them windows in which a live campaign reads as a
    dead one. A campaign whose first build has not landed has no
    iteration memory at all, so it is reported from its directory alone
    — one iteration, ``judging``, no score. A campaign mid-flight has
    memory that stops at the last *completed* build, while the judge has
    already scored the iteration after it, so those evaluations are
    appended to it.

    Which campaign a directory belongs to is settled by time, not by
    name: iteration memory is a single append-only file that outlives
    every campaign in it, and a three-day-old entry for this scenario is
    not this run. A directory no logged iteration post-dates is a
    campaign the log has not reached.

    Returns the campaigns and, for those whose loop recorded its own
    ending, the reason it gave.
    """
    concluded: dict[str, str] = {}
    if not loop_dir.is_dir():
        return campaigns, concluded
    logged = [at for at in (_parse_at(e.get("at")) for e in iterations) if at]
    for sub in sorted(p for p in loop_dir.glob("*") if p.is_dir()):
        invocation = _invocation(sub)
        started, name = invocation["started_at"], invocation["scenario"]
        remembered = [at for at in logged if started is None or at >= started]
        if not remembered:
            campaigns[name or ""] = _campaign_from(invocation, name or "")
            if invocation["concluded"]:
                concluded[name or ""] = invocation["concluded"]
            continue
        if name is None:
            continue  # nothing says which campaign to credit; say nothing
        campaign = campaigns.get(name)
        if not campaign:
            continue
        last_at = _parse_at(campaign[-1].get("at"))
        if started is not None and (last_at is None or last_at < started):
            continue  # this campaign is older than the invocation
        scores = [e["score"] for e in campaign if e.get("score") is not None]
        campaign.extend(
            _judged_iterations(
                invocation,
                name,
                after=max(e.get("number") or 0 for e in campaign),
                best=max(scores) if scores else None,
            )
        )
        if invocation["concluded"]:
            concluded[name] = invocation["concluded"]
    return campaigns, concluded


def _campaign_from(invocation: dict, name: str) -> list[dict]:
    """A campaign reported from its loop directory alone."""
    judged = _judged_iterations(invocation, name, after=0, best=None)
    if judged:
        return judged
    at = invocation["started_at"] or datetime.now()
    return [
        {
            "number": 1,
            "at": at.isoformat(),
            "scenario": name,
            "score": None,
            "best_score": None,
            "stagnation": None,
            # under way, nothing scored yet: the honest report is that
            # the campaign exists, which is the question being asked
            "action": "judging",
        }
    ]


def _max_iterations(state_dir: Path) -> int | None:
    """The operator's iteration cap, if an operator.toml sits beside the
    state (the darkroom home layout); None when unknown."""
    operator = Path(state_dir).parent / "operator.toml"
    if not operator.exists():
        return None
    try:
        loaded = tomllib.loads(operator.read_text())
    except (OSError, ValueError):
        return None
    value = loaded.get("loop", {}).get("max_iterations")
    return int(value) if isinstance(value, int) else None


def _campaign_state(
    campaign: list[dict],
    *,
    now: datetime,
    stale_after: float,
    blocked: bool,
    max_iterations: int | None,
    concluded: str | None = None,
) -> tuple[str, float | None]:
    """``concluded`` is the reason the loop recorded on its way out, when
    it got to record one. A timed-out *iteration* is not a stopped
    campaign — the loop tolerates a run of one and keeps going — so only
    a conclusion settles it early; without one the recency rule stands,
    which is the conservative answer when a run died unannounced."""
    last = campaign[-1]
    at = _parse_at(last.get("at"))
    age = (now - at).total_seconds() if at is not None else None
    if last.get("action") == "converged":
        return "converged", age
    if blocked:
        return "blocked", age
    if concluded == TIMED_OUT:
        return "stopped", age
    if concluded is None and age is not None and age <= stale_after:
        return "running", age
    if max_iterations is not None and len(campaign) >= max_iterations:
        return "exhausted", age
    return "stopped", age


def _gate_supersedes_campaign(
    gate: dict | None, campaign: list[dict], state: str
) -> bool:
    """Whether this scenario's gate was recorded by something other than
    the campaign reported beside it, after that campaign last moved.

    The two halves of a convergence row come from two records that
    nothing reconciles: the campaign's score, trajectory and failing
    criteria are the loop's own, read from ``state/loop``, while the
    gate is read from the gates file, which an *on-demand* judging also
    writes. An on-demand judging deliberately writes its evaluation to
    ``state/judge`` instead, because it is not a campaign -- so a
    scenario judged green after its campaign stopped keeps that
    campaign's last verdict here, and reporting it beside the cleared
    gate tells an operator every criterion is failing on a scenario
    that is green.

    Recency alone does not settle it. A converged campaign's gate is
    recorded moments *after* the iteration that cleared it, by the loop
    that ran it -- the ordinary case, and the gate is that campaign's
    own work rather than a later judging's. So convergence is asked
    first, and nothing is superseded there: a converged row has no
    stale verdict to hide, because reaching 100 is what ended it.

    Score does not settle it either. The gates file keeps peaks, so a
    gate recorded later is at least as high as the one before it, and
    comparing it to the campaign's best would read a campaign that
    stalled at its own peak as superseded by itself.

    A clock missing from either record answers no, which leaves the row
    as it was rather than suppressing a verdict on a guess.
    """
    if not gate or state == "converged":
        return False
    recorded = _parse_at(gate.get("recorded_at"))
    moved = _parse_at(campaign[-1].get("at")) if campaign else None
    return recorded is not None and moved is not None and recorded > moved


def _latest_evaluation_for(evaluations: list[dict], scenario: str) -> dict | None:
    for entry in reversed(evaluations):
        for s in entry["scenarios"]:
            if s["scenario"] == scenario:
                return s
    return None


def _queue(state_dir: Path) -> list[dict]:
    store = TicketStore(Path(state_dir))
    tickets = []
    try:
        roles = store.roles()
    except OSError:
        return tickets
    for role in roles:
        for ticket in store.queue(role):
            priority = ticket.fields.get("priority")
            try:
                sort_key = float(priority) if priority is not None else float("inf")
            except ValueError:
                sort_key = float("inf")
            tickets.append(
                {
                    "role": role,
                    "id": ticket.id,
                    "title": ticket.title,
                    "priority": priority,
                    "_sort": sort_key,
                }
            )
    tickets.sort(key=lambda t: (t["_sort"], t["id"]))
    for ticket in tickets:
        del ticket["_sort"]
    return tickets


def _campaign_spend(loop_dir: Path) -> dict[str, float | None]:
    """Metered cost of each scenario's latest run directory. `darkroom auto`
    writes one directory per invocation, so the newest directory holding a
    scenario's records is that scenario's latest campaign — a cleaner
    boundary than timestamps, since the judge's first usage record lands
    before the iteration line that opens the campaign."""
    spend: dict[str, float | None] = {}
    if not loop_dir.is_dir():
        return spend
    for sub in sorted(p for p in loop_dir.glob("*") if p.is_dir()):
        per_scenario: dict[str, list[float]] = {}
        for record in read_usage(sub):
            per_scenario.setdefault(record.scenario, [])
            if record.cost_usd is not None:
                per_scenario[record.scenario].append(record.cost_usd)
        for name, costs in per_scenario.items():
            spend[name] = round(sum(costs), 6) if costs else None
    return spend


def _last_run(adapter: ProjectAdapter) -> dict | None:
    """The newest run's record from its harness log: the selection it was
    made with (``all``, or the flags), and how many scenarios went green.
    A run older than the selection line reads ``unknown``."""
    runs = adapter.resolve(adapter.evidence_dir) / "runs"
    logs = sorted(runs.glob("*/harness.log")) if runs.is_dir() else []
    if not logs:
        return None
    log = logs[-1]
    try:
        lines = log.read_text().splitlines()
    except OSError:
        return None
    selection = "unknown"
    if lines and lines[0].startswith("selection: "):
        selection = lines[0][len("selection: "):].strip() or "unknown"
    results = [line for line in lines if line.startswith("scenario ")]
    return {
        "run": log.parent.name,
        "selection": selection,
        "scenarios": len(results),
        "green": sum(1 for line in results if line.endswith(": ok")),
        "partial": selection not in ("all", "unknown"),
    }


def assemble_status(
    adapter: ProjectAdapter,
    state_dir: Path,
    scenario: str | None = None,
    *,
    stale_after: float = DEFAULT_STALE_AFTER,
    now: datetime | None = None,
) -> dict:
    """The present-tense bundle for a project (optionally one scenario)."""
    now = now or datetime.now()
    state_dir = Path(state_dir)
    loop_dir = state_dir / "loop"

    builder_log = state_dir / "builder-log.md"
    iterations = (
        _parse_builder_log(builder_log.read_text()) if builder_log.exists() else []
    )
    campaigns, concluded = _with_loop_directories(
        _campaigns(iterations), iterations, loop_dir
    )
    if scenario is not None:
        campaigns = {k: v for k, v in campaigns.items() if k == scenario}

    blocker_path = adapter.resolve(BLOCKER_FILENAME)
    blocker_text = blocker_path.read_text() if blocker_path.exists() else None
    # a blocker file belongs to whichever unconverged campaign moved last
    blocked_scenario = None
    if blocker_text is not None:
        candidates = [
            (c[-1].get("at") or "", name)
            for name, c in campaigns.items()
            if c[-1].get("action") != "converged"
        ]
        if candidates:
            blocked_scenario = max(candidates)[1]

    gates: dict[str, dict] = {}
    from darkroom.homedir import exam_versioning, gates_file
    from darkroom.retreat import reachability

    gates_path = gates_file(adapter)
    if gates_path.exists():
        try:
            peaks = load_gates(gates_path).peaks
            # A gate's retreat point is the one part of a peak that the
            # file cannot vouch for: the repository decides whether the
            # commit it names still exists, and squash merges and
            # reworded checkpoints routinely decide that it does not.
            # Asking costs two git calls for the whole file, and the
            # answer has a deadline -- gc.pruneExpire -- so a report
            # that leaves it out is a report that arrives too late.
            left = {r.scenario: r for r in reachability(adapter.root, peaks)}
            for peak in peaks:
                retreat = left.get(peak.scenario)
                gates[peak.scenario] = {
                    "score": peak.score,
                    "recorded_at": peak.recorded_at.isoformat(),
                    "rubric_version": peak.rubric_version,
                    "commit": peak.commit,
                    "tree": peak.tree,
                    "retreat": None
                    if retreat is None
                    else {
                        "state": retreat.state,
                        "held_by": retreat.held_by,
                        "at_risk": retreat.at_risk,
                    },
                }
        except (OSError, ValueError, KeyError):
            gates = {}

    evaluations = _evaluations(loop_dir, scenario)
    # the project total counts every producer that meters a call, the
    # loop and on-demand judging both; campaign spend below stays the
    # loop's, because an on-demand judging is not a campaign
    usage_all = _usage(spend_dirs(state_dir), None)
    max_iterations = _max_iterations(state_dir)
    campaign_spend = _campaign_spend(loop_dir)

    scenarios = []
    for name, campaign in campaigns.items():
        state, age = _campaign_state(
            campaign,
            now=now,
            stale_after=stale_after,
            blocked=(name == blocked_scenario),
            max_iterations=max_iterations,
            concluded=concluded.get(name),
        )
        latest = _latest_evaluation_for(evaluations, name)
        failing = (
            [c["criterion"] for c in latest["criteria"] if not c["passed"]]
            if latest is not None
            else []
        )
        gate = gates.get(name)
        superseded = _gate_supersedes_campaign(gate, campaign, state)
        dials: list[str] = []
        for entry in campaign:
            for dial in entry.get("escalation", []):
                if dial not in dials:
                    dials.append(dial)
        # a tolerated timeout is not the last word on a campaign, so the
        # run of them is reported rather than only the final entry
        timeouts = [e["timeout"] for e in campaign if e.get("timeout")]
        scenarios.append(
            {
                "scenario": name,
                "state": state,
                "iterations": len(campaign),
                "trajectory": [e.get("score") for e in campaign],
                "best": max((e.get("best_score") or 0.0) for e in campaign),
                "stagnation": campaign[-1].get("stagnation"),
                "last_action": campaign[-1].get("action"),
                "last_at": campaign[-1].get("at"),
                "seconds_since_activity": None if age is None else round(age),
                "escalation": dials,
                "blocker_raised": any(e.get("blocker") for e in campaign),
                "timed_out": timeouts[-1] if timeouts else None,
                "timeouts": len(timeouts),
                "failing": [] if state == "converged" or superseded else failing,
                # kept deliberately: a converged campaign suppresses its
                # verdict because it has none to hide, and a superseded
                # one because the verdict is no longer current. Two
                # reasons, one effect.
                "gate": gate,
                "gate_supersedes_campaign": superseded,
                "campaign_spend_usd": campaign_spend.get(name),
            }
        )
    scenarios.sort(key=lambda s: s["last_at"] or "", reverse=True)

    counts = {state: sum(1 for s in scenarios if s["state"] == state) for state in STATES}
    return {
        "project": adapter.name,
        "generated_at": now.isoformat(),
        "scenario": scenario,
        "stale_after_seconds": stale_after,
        "max_iterations": max_iterations,
        "counts": counts,
        "scenarios": scenarios,
        "blocker": (
            None
            if blocker_text is None
            else {"scenario": blocked_scenario, "text": blocker_text}
        ),
        "reconciliation": _reconcile(adapter, set(gates)),
        # Summarized as well as carried per scenario: a gate with no
        # proof to defend it is in `gates` and in no scenario row, so a
        # reader working from the convergence table alone would miss
        # exactly the gates most likely to have been left behind.
        "retreat": {
            "counts": _retreat_counts(gates),
            "at_risk": [
                {
                    "scenario": name,
                    "state": (gate.get("retreat") or {}).get("state"),
                    "commit": gate.get("commit", ""),
                }
                for name, gate in sorted(gates.items())
                if (gate.get("retreat") or {}).get("at_risk")
            ],
        },
        "last_run": _last_run(adapter),
        # the gates above are only as reproducible as the exam that set
        # them, so the report says what version control holds of it
        "exam": exam_versioning(adapter.name).as_dict(),
        "queue": _queue(state_dir),
        "metering": metering_info(),
        "spend": usage_all["totals"],
    }


def _retreat_counts(gates: dict[str, dict]) -> dict:
    """How many gates are in each retreat state, highest concern first.

    Ordered rather than sorted alphabetically: a reader scanning this
    should meet ``gone`` before ``held``.
    """
    order = [GONE, UNREACHABLE, UNRECORDED, CONTENT_HELD, HELD, UNKNOWN]
    tally: dict[str, int] = {}
    for gate in gates.values():
        state = (gate.get("retreat") or {}).get("state")
        if state:
            tally[state] = tally.get(state, 0) + 1
    return {state: tally[state] for state in order if state in tally}


def _reconcile(adapter, gated: set[str]) -> dict:
    """The three sides of a project, counted and named.

    Specs are what product wrote, proofs are the suite, gates are the
    peaks the ratchet holds. In agreement the three numbers match and the
    three lists are empty; a project under active authoring normally has
    specs ahead of proofs and proofs ahead of gates, which is progress
    rather than a fault. ``preflight`` is where the same comparison
    carries severities; here it is the standing number, so a report can
    say where a project is without anyone running a check.
    """
    from darkroom.adapter import scenario_key
    from darkroom.homedir import default_proofs
    from darkroom.proof import proof_dirs

    specs = adapter.spec_files()
    proofs = proof_dirs(default_proofs(adapter.name)) if adapter.name else []
    proof_keys = {scenario_key(p.name) for p in proofs}
    gate_keys = {scenario_key(g) for g in gated}
    return {
        # whether a pattern is declared at all, so a report does not read
        # "0 specs" as an absence of specs when it is an absence of a key
        "specs_declared": bool(adapter.specs),
        "specs": len(specs),
        "proofs": len(proofs),
        "gates": len(gated),
        "specs_without_proof": sorted(
            s.name for s in specs if scenario_key(s.name) not in proof_keys
        ),
        "proofs_without_gate": sorted(
            p.name for p in proofs if scenario_key(p.name) not in gate_keys
        ),
        "gates_without_proof": sorted(
            g for g in gated if scenario_key(g) not in proof_keys
        ),
    }


# --- markdown rendering ---------------------------------------------------


def _age(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    if seconds < 90:
        return f"{int(seconds)}s ago"
    if seconds < 5400:
        return f"{int(seconds // 60)}m ago"
    return f"{seconds / 3600:.1f}h ago"


def _trajectory(scores: list[float | None]) -> str:
    return " → ".join("?" if s is None else f"{s:g}" for s in scores) or "—"


def _money(value: float | None) -> str:
    return "—" if value is None else f"${value:.2f}"


_metering_cache: dict | None = None


def metering_info(timeout: float = 5.0) -> dict:
    """Once per process (the CLI is asked, which costs a second)."""
    global _metering_cache
    if _metering_cache is None:
        _metering_cache = _metering_info(timeout)
    return dict(_metering_cache)


def _metering_info(timeout: float) -> dict:
    """How the agent CLI is billed, so the metered figure can be read
    correctly: the ``claude`` CLI's ``total_cost_usd`` is the API list price
    of the tokens used, which is a charge only under an API key — under a
    claude.ai login it is a reference equivalent drawn against the plan's
    usage. Fail-soft: an unknown auth method is reported as unknown."""
    import json
    import subprocess

    info: dict = {
        "auth_method": None,
        "subscription": None,
        "api_key_in_env": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "note": (
            "cost_usd is the CLI's API-equivalent figure for the tokens used; "
            "a charge only when the CLI runs on an API key"
        ),
    }
    try:
        out = subprocess.run(
            ["claude", "auth", "status"], capture_output=True, text=True, timeout=timeout
        ).stdout
        data = json.loads(out[out.index("{"):])
        info["auth_method"] = data.get("authMethod")
        info["subscription"] = data.get("subscriptionType")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    if info["api_key_in_env"] or info["auth_method"] == "api_key":
        info["billing"] = "metered"
    elif info["auth_method"]:
        info["billing"] = "subscription"
    else:
        info["billing"] = "unknown"
    return info


def dumps_status_markdown(bundle: dict) -> str:
    counts = bundle["counts"]
    total = len(bundle["scenarios"])
    lines = [f"# darkroom status — {bundle['project']} ({bundle['generated_at']})", ""]
    if total == 0:
        lines.append("no campaigns in loop state yet")
    else:
        parts = [f"{counts[s]} {s}" for s in STATES if counts[s]]
        lines.append(f"{total} campaign(s): " + " · ".join(parts))
    exam = bundle.get("exam") or {}
    if exam.get("warning"):
        lines.append(f"warning: {exam['warning']}")
    retreat = bundle.get("retreat") or {}
    at_risk = retreat.get("at_risk") or []
    if at_risk:
        lines.append(
            f"warning: {len(at_risk)} gate(s) assert a floor with no way back "
            "to the tree that cleared it"
        )
    lines += ["", "## convergence", ""]
    if bundle["scenarios"]:
        lines.append("| scenario | state | iters | trajectory | best | gate | metered |")
        lines.append("|---|---|---|---|---|---|---|")
        for s in bundle["scenarios"]:
            gate = s["gate"]
            gate_cell = "—" if gate is None else f"{gate['score']:g}"
            lines.append(
                f"| {s['scenario']} | {s['state']} | {s['iterations']} | "
                f"{_trajectory(s['trajectory'])} | {s['best']:g} | "
                f"{gate_cell} | {_money(s['campaign_spend_usd'])} |"
            )
        for s in bundle["scenarios"]:
            if s["state"] == "converged":
                continue
            moved = _age(s["seconds_since_activity"])
            detail = f"- {s['scenario']}: {s['state']}, last moved {moved}"
            if s.get("timed_out"):
                detail += (
                    f"; timed out {s['timeouts']}× (last: {s['timed_out']})"
                )
            if s["escalation"]:
                detail += f"; dials: {', '.join(s['escalation'])}"
            if s["failing"]:
                detail += f"; failing: {', '.join(s['failing'])}"
            if s.get("gate_supersedes_campaign"):
                recorded = str((s["gate"] or {}).get("recorded_at", ""))[:10]
                detail += (
                    f"; gate recorded later ({recorded}), so this campaign's "
                    "verdict is history"
                )
            lines.append(detail)
    else:
        lines.append("(nothing has run)")
    # the three sides, inside convergence rather than under a heading of
    # their own: the report's shape is fixed, and what the suite consists
    # of is part of saying how it converged
    counted = bundle.get("reconciliation")
    if counted:
        lines.append("")
        if not counted["specs_declared"]:
            lines.append(
                f"{counted['proofs']} proof(s) · {counted['gates']} gate(s); "
                "no [scenarios] specs declared, so specs with no proof "
                "cannot be reported"
            )
        else:
            lines.append(
                f"{counted['specs']} spec(s) · {counted['proofs']} proof(s) · "
                f"{counted['gates']} gate(s)"
            )
            if counted["specs_without_proof"]:
                lines.append(
                    "- no proof yet: "
                    + ", ".join(counted["specs_without_proof"])
                )
        if counted["proofs_without_gate"]:
            lines.append(
                "- not converged yet: "
                + ", ".join(counted["proofs_without_gate"])
            )
        if counted["gates_without_proof"]:
            # the one side that is never a stage of progress
            lines.append(
                "- gated with no proof to defend it: "
                + ", ".join(counted["gates_without_proof"])
            )
    lines += ["", "## last run", ""]
    last = bundle.get("last_run")
    if last is None:
        lines.append("no run on record")
    else:
        gate = (
            "a partial run — not the gate"
            if last["partial"]
            else ("the full gate" if last["selection"] == "all" else "selection unknown")
        )
        lines.append(
            f"{last['run']}: {last['green']}/{last['scenarios']} green · "
            f"selection {last['selection']} ({gate})"
        )
    lines += ["", "## exam", ""]
    state = exam.get("state", "unknown")
    if state == "versioned":
        lines.append(f"versioned, nothing outstanding ({exam.get('home')})")
    elif state == "unknown":
        lines.append(f"unknown — git did not answer for {exam.get('home')}")
    else:
        lines.append(exam.get("warning") or state)
        for path in exam.get("uncommitted", []):
            lines.append(f"- {path}")
    lines += ["", "## retreat points", ""]
    counted = retreat.get("counts") or {}
    if not counted:
        lines.append("no gates recorded")
    elif set(counted) == {UNKNOWN}:
        lines.append(
            f"unknown — git did not answer for {bundle['project']}'s tenant"
        )
    elif not at_risk:
        lines.append(
            f"{sum(counted.values())} gate(s), every retreat point still "
            "reachable"
        )
    else:
        for item in at_risk:
            commit = (item.get("commit") or "")[:12]
            lines.append(
                f"- {item['scenario']}: {item.get('state')}"
                + (f" ({commit})" if commit else " (no commit recorded)")
            )
        lines.append("")
        lines.append(
            "a tag on each is the cheapest repair; gc.pruneExpire is the clock"
        )
    if counted.get(CONTENT_HELD):
        # Not a warning: the content is on a ref, so the way back exists
        # and only the name of it moved. Worth repointing at leisure.
        lines.append(
            f"{counted[CONTENT_HELD]} gate(s) name a commit that was "
            "rewritten; a ref still carries the content"
        )
    lines += ["", "## blocker", ""]
    blocker = bundle["blocker"]
    if blocker is None:
        lines.append("none")
    else:
        lines.append(f"raised on {blocker['scenario'] or 'an unknown scenario'}:")
        lines.append("")
        lines.extend("> " + line for line in blocker["text"].strip().splitlines())
    lines += ["", "## queue", ""]
    if bundle["queue"]:
        for t in bundle["queue"]:
            priority = f" ({t['priority']})" if t["priority"] is not None else ""
            lines.append(f"- {t['role']}/{t['id']} — {t['title']}{priority}")
    else:
        lines.append("empty")
    lines += ["", "## metered equivalent", ""]
    metering = bundle.get("metering") or {}
    billing = metering.get("billing", "unknown")
    if billing == "subscription":
        who = metering.get("subscription") or metering.get("auth_method")
        lines.append(
            f"agents run on a claude.ai login ({who}): the figures below are the "
            "API-equivalent of the tokens used, drawn against the plan — not a charge"
        )
    elif billing == "metered":
        lines.append("agents run on an API key: the figures below are charges")
    else:
        lines.append("agent billing method unknown (`claude auth status` did not answer)")
    lines.append("")
    spend = bundle["spend"]
    by_role = ", ".join(
        f"{role} {_money(v['cost_usd'])}" for role, v in spend.get("by_role", {}).items()
    )
    lines.append(
        f"project total {_money(spend.get('cost_usd'))} across {spend.get('calls', 0)} call(s)"
        + (f" ({by_role})" if by_role else "")
    )
    campaign_total = sum(
        s["campaign_spend_usd"] or 0.0 for s in bundle["scenarios"]
    )
    if bundle["scenarios"]:
        lines.append(f"campaigns in this report {_money(campaign_total)}")
    return "\n".join(lines) + "\n"
