# Regression Gates

**Format:** JSON · **Schema version:** 1.1 · **File:**
`~/.darkroom/projects/<name>/state/gates.json` in the operator home by
default (since darkroom 0.20); a tenant that declares `[evidence]
gates = "evidence-gates.json"` keeps it committed beside its code
instead.

## Purpose

A gate asserts that no future run ships a scenario below its recorded
peak. The gates file holds one **peak record** per scenario — the
high-water score, the run that earned it, the commit to retreat to,
and the rubric version that defined "good" at the time. Gates turn
"never ship below peak" from a team convention into a mechanical
check.

The governing principle: **a red gate must always mean something
real.** Every rule below exists to protect that property.

## Trust position

Written **operator-side** — by the loop on convergence (which
checkpoints its own gate write) or by an explicit operator `gate
update`. The file lives in the tenant repository and is committed, so
deliberate gate edits stay visible in history: the floor is public,
and tampering with it is attributable. The builder may *read* gates —
peak scores are targets already met, not a Goodhart channel — but a
builder-side process MUST NOT write them; the score authority behind
a peak is the evaluation, which the builder never sees.

## Schema

Top level:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `schema_version` | string | no (default `"1.0"`) | gates schema version |
| `project` | string | no (default `""`) | project name |
| `peaks` | array | yes | one record per gated scenario, sorted by scenario name |

Peak record:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `scenario` | string | yes | scenario name |
| `score` | number | yes | peak score, 0–100 |
| `run_id` | string | no (default `""`) | the run that earned the peak — the evidence |
| `recorded_at` | string | yes | ISO 8601 timestamp of the recording |
| `rubric_version` | string | no (default `""`) | rubric version the peak was scored under |
| `commit` | string | no (default `""`) | the retreat point: the commit that achieved the peak |
| `tree` | string | no (added in 1.1; default `""`) | the content that commit held — the retreat point's other half |

## Check semantics

Checking compares an evaluation against the gates file. It is pure —
a check changes nothing. Per scenario in the evaluation, exactly one
finding:

| Finding | Condition | Meaning |
|---------|-----------|---------|
| `ungated` | scenario has no scored criteria, or no recorded peak | nothing to compare; not a failure |
| `stale-peak` | peak's `rubric_version` ≠ evaluation's | scores are incomparable across rubric versions; **re-baseline needed, never a regression** |
| `regression` | same rubric version, score < peak | the only red state |
| `held` | same rubric version, score ≥ peak | the gate held |

The regression/stale-peak distinction is the heart of the format: a
rubric change silently converting into a "regression" would make red
gates ambiguous, and an ambiguous red gate destroys the trust the
whole mechanism exists to provide.

## Update semantics

Updating ratchets peaks from an evaluation; it never lowers one:

- `ungated` with a score → the score becomes the scenario's first peak.
- `stale-peak` → **re-baseline**: the new score becomes the peak under
  the new rubric version (even if numerically lower than the old peak
  — the old number was measured on a different scale).
- `held` with score ≥ peak → the peak advances (equal scores refresh
  `run_id`/`commit`/`recorded_at` to the newest achieving run).
- `regression` → the old peak is kept; the regression is reported,
  not recorded.
- Scenarios absent from the evaluation keep their peaks untouched.

Every new peak records the evaluation's `run_id` and
`rubric_version`, a `commit`, and the recording time.

The `commit` is the one the caller supplies. With none supplied, an
updater SHOULD take the commit the evaluation says its evidence was
judged against (`provenance.tenant_commit`) rather than record none: it
is the same value the operator would be retyping, and a retreat point
asked of memory is a retreat point sometimes left blank. It MUST NOT be
taken when `provenance.tenant_dirty` is true — the uncommitted work is
part of what scored, so that commit describes the evidence no better
than any other, and recording it would read as clean provenance and
report nothing. A supplied `commit` always wins, and one that disagrees
with the provenance still reports `commit-mismatch`. The `tree` resolves
by the same rules and from the same source — a tree taken from the
provenance beside a commit the caller supplied would describe two
different states and read as though it described one.

## Provenance findings

A peak is a claim about a commit: that this evidence, scored under
this rubric, came from that code. An evaluation carrying
[provenance](evaluation.md) can contradict the claim about to be
recorded from it, and an updater SHOULD report it when it does:

| Finding | Condition |
|---------|-----------|
| `no-retreat-point` | the peak would record no commit at all, from either source |
| `no-provenance` | a commit is being recorded and the evaluation carries no provenance at all |
| `commit-mismatch` | the evaluation was judged against a different commit than the one being recorded |
| `dirty-tree` | the tenant had uncommitted changes when judged, so no commit describes the evidence |
| `rubric-version-mismatch` | the `rubric_version` the evaluation claims is not one it was judged against |

These are **reported, not enforced**, by default. `gate update` has
always taken an evaluation by path and on trust, every evaluation
written before provenance existed carries none, and an updater that
refused them would stop ratcheting work that is otherwise sound.
`darkroom gate update --strict-provenance` turns the findings into a
refusal (nothing is written), which is the mode for a project whose
gate integrity is an audit requirement rather than an operator's own
discipline.

The likeliest of these is an accident rather than an attack: scoring
a manifest captured days ago and ratcheting a claim about code that
has since changed.

`no-retreat-point` is the odd one out, and was added later. Every other
finding says a recorded commit is wrong about the evidence; this one
says there is no commit to be wrong. A gate whose peak records none
asserts a floor with no way back to the tree that cleared it, which is
why the absence is reportable even though nothing is being contradicted.

## Reaching a retreat point

A `commit` records where the tree was; it does not keep it there. The
ordinary delivery workflow rewrites commits — a squash merge replaces a
branch's history with one commit of its own, and rewording a checkpoint
amends the sha a gate may already have written down. A recorded commit
can therefore be in no branch at all, kept only by the reflog until
`gc.pruneExpire` passes.

`tree` is the half that survives that. A git tree id names content, so
it is unchanged by a reword, an amend, a rebase, a cherry-pick, and by a
squash merge whose result holds the same content. What it cannot do is
keep anything alive: prune the last commit reaching a tree and the tree
is pruned with it.

The two are therefore recorded and read together, and a reader of a
gates file SHOULD distinguish:

| State | Meaning |
|-------|---------|
| held | a ref reaches the recorded commit |
| content-held | no ref reaches the commit, but a ref's tree is the recorded `tree` — the retreat point moved rather than went |
| unreachable | the commit object exists, no ref reaches it, no ref carries its content: reflog only, and `gc` is the clock |
| gone | the commit object no longer exists and no ref carries its content |
| unrecorded | the peak names neither |

A reader MUST NOT treat any of these as a gate failure. The score was
earned; what a lost retreat point costs is the way back, which is the
operator's to restore. Reporting it while the objects still exist is the
whole point: an operator told nothing learns at the next `git gc`, and
by then there is nothing to tag.

## Versioning

`schema_version` follows the shared policy in [README.md](README.md).
An absent `schema_version` means `"1.0"`. A 1.0 file loads unchanged:
its peaks have no `tree`, and a consumer MUST treat the absence as
unknown rather than as a defect, since every peak recorded before 1.1
has none.

## Example

```json
{
  "schema_version": "1.1",
  "project": "relay-service",
  "peaks": [
    {
      "scenario": "note_created",
      "score": 100.0,
      "run_id": "20260922T081500-3f2a",
      "recorded_at": "2026-09-22T08:17:02+00:00",
      "rubric_version": "2",
      "commit": "9c1e2f4",
      "tree": "4b825dc"
    }
  ]
}
```

## Conformance

- Scores MUST be on the 0–100 scale; `recorded_at` MUST be ISO 8601.
- A checker MUST report a rubric-version mismatch as `stale-peak`,
  MUST NOT report it as `regression`, and MUST compare scores only
  under equal rubric versions.
- An updater MUST NOT lower a peak within a rubric version and MUST
  re-baseline on a version change; peaks it writes MUST carry the
  evaluating run's `run_id` and `rubric_version`.
- An updater SHOULD report the provenance findings above and MUST NOT
  refuse on them unless asked to; an absent `provenance` MUST NOT by
  itself block a ratchet in the default mode.
- Writers MUST be operator-side processes; the file SHOULD be
  committed so gate movements remain attributable in history.
- Consumers MUST ignore unrecognized fields.
