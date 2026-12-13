# darkroom Roadmap

> *Major milestones from foundation through v1. `CHANGELOG.md` is the source of truth for incremental updates.*

---

## Vision

darkroom is the evidence subsystem for autonomous software delivery: typed evidence capture, a versioned manifest contract, and the machinery for judging work by what was *captured*, never by what was *claimed*. The long-form design fiction lives in [`docs/vision.md`](docs/vision.md); the short version: every behavior of a system is continuously developed into evidence, judged against criteria its builders never saw, and the manifest — not the code — becomes the artifact you review, diff, and gate on.

**Target users:**

- Teams running Judge-Builder loops who need an honest, non-fabricatable signal between builder and judge
- Test-suite authors who want evidence capture (screenshots, transcripts, snapshots) as a typed, manifest-backed byproduct of runs they already have
- Framework builders composing convergence loops — assess, score, escalate, roll back — over any scored artifact

---

## How This Document Relates to CHANGELOG

This roadmap tracks **major milestones** on the path to v1. For incremental updates — every patch and minor release, including bug fixes, new producers, renderer refinements, and small API additions — see `CHANGELOG.md`. The CHANGELOG is the source of truth; this roadmap exists only to surface the structural waypoints that connect releases into a coherent trajectory.

A note on schema versioning: the **manifest schema** (currently `2.1`) is versioned independently of the package and moves more conservatively — it is the handoff contract between builder-side and judge-side, and changes only with a documented migration path (the transparent v1→v2 loader sets the precedent).

---

## Milestone Timeline

| Version | Milestone | Status |
|---------|-----------|--------|
| v0.x | Evidence core extracted from the Judge-Builder framework: frozen `EvidenceItem` records, `EvidenceProducer` protocol, `RunManifest` with schema-versioned serialization (v2.0, transparent v1 upgrade), run lifecycle (`start_run`/`end_run`, `EVIDENCE_MODE`/`EVIDENCE_DIR`), `EvidenceCapture` API, legacy `compat` shim, zero core dependencies with Playwright as an extra | Complete |
| **v0.1.0** | **Publishable foundation** — LICENSE file, CI (test matrix 3.10–3.13, coverage, lint), tag-triggered release workflow with PyPI trusted publishing, distribution-name resolution (`darkroom` is squatted on PyPI; shipped as `darkroom-ai` keeping `import darkroom`), CHANGELOG seeded, `docs/vision.md` + roadmap committed | Complete |
| v0.2.0 | **Pytest plugin** — entry point registering session hooks (`start_run`/`end_run`), an `evidence` fixture keyed off the test node, screenshot-on-failure; first real integration tests; `compat` documented as legacy-only | Complete |
| v0.3.0 | **Producer plurality** — `EvidenceItem.metadata` populated by existing producers; `VideoProducer` (screencast dirs exist today with no producer); `CommandTranscriptProducer`, `FileSnapshotProducer`/`DiffProducer`, `HTTPTranscriptProducer` — the first non-browser evidence kinds | Complete |
| v0.4.0 | **Evidence contracts + first CLI** — declared per-scenario required-evidence kinds; manifest validation against contract; `darkroom verify <manifest>` console entry point. Two design questions to settle here: *rubric-as-root* (deriving the sanitized scenario and evidence contract from the rubric rather than treating them as sibling files — see [docs/rubric-lifecycle.md](docs/rubric-lifecycle.md)) and *statistical rubrics* (criteria over N trials rather than a single run — required for nondeterministic domains such as distributed systems, implying a trial-count dimension on contracts) | Complete |
| v0.5.0 | **Consumption side** — `JudgeRenderer` protocol dispatched on `EvidenceItem.kind`; typed `Evaluation`/`CriterionResult` score model with normalization; `darkroom gallery <run>` static-HTML contact sheet; manifest diffing and `PeakRecord` regression gates | Complete |
| v0.6.0 | **Project adapter + ticketing** — `darkroom.toml` (commands with placeholder substitution, spec/rubric globs, evidence paths, advisory defaults; trust rule: builder-writable, so no judging/gating/loop authority) replacing the framework's symlinks-as-API; preflight validation + `darkroom run`; `state/queue|locks|history` ticketing conventions as a Python module | Complete |
| v0.7.0 | **Convergence loop** — the assess → score → stagnate → escalate → roll back → checkpoint state machine, with the three escalation dials (diagnostic access, model escalation, feedback specificity) as configuration; roles as injected protocols with shell-hook judge/builder implementations, and `darkroom auto` running a fully automated convergence (proven end-to-end in CI) | Complete |
| v0.8.0 | **Agent invocation + vault** — judge/builder trigger layer with prompt assembly from templates (invocation as a swappable command template, `claude` CLI default); rubric isolation (the vault) replacing prompt-enforced opacity as a pluggable store — OS-permission filesystem default with audited reads, secret-manager backends (OpenBao/HashiCorp) as the graduation path; rubric-as-root contract derivation; operator config as the authority side of the trust split; end-to-end agent-mode convergence proven in CI | Complete |
| v0.8.x | **The intent interview as a Claude skill** (`skills/darkroom-interview/`) — the rubric lifecycle conducted as a conversation: charter, scenario enumeration with negative space, threshold interviews, drafting under the capturable-evidence rule, gaming self-audit, preflight-validated artifacts. Proven on a greenfield example app | Complete |
| v0.9.0 | **The exam line: operator home + drive** — `~/.darkroom` per-project operator home (auto-discovered operator config, vault, drives, and state; relocates loop state out of the tenant, closing the builder-readable-scores leak); `darkroom drive`: the harness as a distributable engine plus declarative per-scenario scripts (`http`/`command`/`keygen`/`sign`/`assert`/`wait` steps captured via existing producers; serve/health lifecycle; environment seam for container backends) — the exam leaves the tenant entirely, builders own their tests, and any HTTP service or CLI in any language becomes a tenant; loop integration via `test = "darkroom drive"`; the harness diagnostics pipeline (builder-visible `harness.log`, judge harness notes) so empty repos bootstrap from feedback; `examples/relay-service/` as the living example, run green by CI | Complete |
| v0.10.0 | **Hardened backends** — OpenBao/HashiCorp vault backend (`[vault]` extra: KV v2 versioned rubric reads, token-gated access, server-side audit a compromised builder cannot edit); container environments (`[containers]` extra: SUT containment at assess time — builder-authored code runs without filesystem access to the operator home — hermetic per-run environments with image digests recorded as evidence, and a container step kind enabling failure-injection scenarios) | Complete |
| v0.11.0 | **The spec** — `docs/spec/`: manifest, contract, evaluation, gates, tickets, drive scripts, and the role hook contract written as format specifications independent of the Python implementation; warts surfaced by spec review fixed before the 1.0 freeze. The standard play: neutral formats other harnesses can emit and consume. Alongside it: `darkroom dossier` — deterministic assembly of the cross-run record (iterations, per-criterion score trajectories, checkpoint subjects, escalations, gate movements) into one operator-facing bundle, the substrate for a narration skill that surfaces sticking points and novelties (shipped as `skills/darkroom-chronicle/`, alongside usage metering — the cost ledger) | Complete |
| v0.12.0 | **Browser steps** — the drive vocabulary grows `goto`/`click`/`fill`/`screenshot` step kinds (Playwright behind the existing extra), extending the exam engine to visual tenants; screenshots flow through the existing producer, so no new evidence kind — the drive-script spec's first minor bump (1.1) exercised the versioning policy as written. Shipped with the example tenant's UI slice and the CI-tested quickstart | Complete |
| v0.15.0 | **Exam authoring safety** — the chronicle's systemic finding (≈27% of the first tenant's spend traced to operator authoring defects, zero to builder failures) answered as tooling: `darkroom audit`, the witnessability lint (rubric evidence kinds statically checked against what each drive can produce); the blocker protocol (a builder disputing the exam pauses model escalation — a signal that may only *reduce* resources spent on the builder, never halt, score, or gate, per the codified invariant in role-hooks 1.1); and the interview skill's hard rules (name the witness; exams assert machine surfaces, judges assess presentation) | Complete |
| v0.16.0 | **Witnessability gaps found in the field** — two drive/manifest contract gaps, same species (the harness needs or enforces something the evidence can't express). First, **expect witnesses**: browser and http step `expect` outcomes recorded in the manifest as evidence, not just enforced — a `click` whose expect requires a selector or a `goto` whose expect requires a body value writes what it checked and what it found into the log the judge reads (three builder blockers in one tenant — flagged_not_me, the landing exit, passkey_signin — were all this class, each costing an operator round-trip this retires wholesale). Second, a **raw-body http step**: the http step serializes only `json`, so it cannot send a raw body with a custom header — webhook-style scenarios (an HMAC-SHA256 over the exact request bytes plus a signature header) are therefore not witnessable, and had to be verified by a local script and shipped as un-gated production code. A `body` string option (sibling to `json`) closes it. Third, **witness citations in `darkroom audit`**: criteria may list `witnesses = [...]`, and the audit verifies each cited step exists and can resolve a value — a bare `goto` cited as proof fails at authoring time, the same class caught statically | Complete |
| v0.17.0 | **Skills as a first-class artifact, and two more engine seams** — the skills ship inside the wheel and as a Claude Code plugin (the repo is a marketplace pinned to each release tag), `darkroom skills check` catches installed copies that drift from the engine by hash, and the release workflow guards manifest/tag agreement; plus two drive-script gaps found in the field: `http` steps that can observe a redirect (`follow_redirects = false`) and act as the browser's signed-in member (`session = "browser"`), retiring the need for tenant-side auth bridges in exams | Complete |
| v0.18.0 | **The standing report** — `darkroom status` reads loop state into a present-tense bundle (latest campaign per scenario with conservative states, blocker attribution, failing criteria, gates, queue, spend) and the `darkroom-status` skill fixes the operator report's shape around it, so status is never hand-assembled from loop files again; plugin manifest license corrected | Complete |
| v0.19.0 | **Services in process mode** — `[[environment.services]]` boot a fresh container per scenario beside a process-booted app, addresses substituted into the serve command, digests logged; the exam runs on the same database engine as production without an app image per run; converge skill learns the migration-safety rule | Complete |
| v0.20.0 | **The proof, and who writes what** — a corpus assay of the first tenant (73% of lines were drives; 49% of steps byte-identical repeats; serve keys 91–98% default; witnesses restated in rubric prose) answered by taking the tech firm's division of labor literally: product writes the spec and the rubric, engineering the code and its `.surfaces` (the interface it chose, published beside the spec and audited against every exposure both ways), QA the exposure, review the verdict. The exam becomes a sealed folder per scenario (`exposure.toml` + `rubric.toml`), shared setup becomes backdrops, the contract derives at run time, gates ratchet in the home, `[serve.defaults]`/`[serve.env]`/`[browser.defaults]` end the Makefile seam chain, the manifest (2.1) names the exam each run answered, and `darkroom migrate` carries a project across mechanically — drafting each spec's `Build:` note into the `.surfaces` that replaces it | Complete |
| v0.21.0 | **The run, faster** — measured on the first tenant's 76-scenario suite: 72 minutes of wall clock, of which 13 are steps and 59 are per-scenario boot and teardown (two service containers, the app, a browser; ~47s each against a median 8s of steps). Three changes, compounding: `expose --workers N` runs scenarios as a process pool with a merged manifest and a stable harness log (measured: 72 → 28.7 min at 3 workers); a **warm services pool** starts each declared service once per run and hands every scenario a fresh namespace — a template-cloned database, a fresh bucket name — so only the app and the browser boot per scenario (measured on the first tenant's 76 scenarios: 10.6 min single-worker, **6.4 min with three**, verdicts unchanged); opened by retiring the pre-0.20 drive-plus-vault layout so both were written against one exam (`migrate` stays the one door in). Run selection by **tags** and **touched surfaces** (`--tag`, `--touching`) and the `audit --redundant` report follow as 0.21.x patches. Backdrop snapshots (a backdrop run once per run, its database and browser state — passkeys included — restored per scenario) are scoped but deferred until the pool lands | Complete |
| v0.22.0 | **A tenant that notifies, and one language for the loop** — the exam supplies the Push API the way it already supplies an authenticator: `[browser] push` installs a stub over `serviceWorker.register`, `pushManager.subscribe`/`getSubscription`/`permissionState`, the subscription's keys and `unsubscribe`, and `Notification`, with state that outlives the document so a reload reads the subscription back, and `permission = "denied" | "default"` to reach the refused and unanswered states. The keypair is real P-256, the curve RFC 8291 encryption is defined over, and the private half is published to the drive on purpose so a `command` step can open what the tenant posted to a collector and assert the body names nothing it shouldn't — retiring the only alternative, a product flag that faked a subscription under exam posture. **Drive-scripts 1.8.** Alongside it the loop speaks one language: `reprinted-from-best`, `reprint_on_regression`, `--no-reprint`, and a body of work is a **roll** (dossier schema 1.2); `docs/rolls.md` writes down how a roll travels from a ticket to a gated behavior, the four hats, and the two questions a tenant answers before authoring | Complete |
| v0.23.0 | **What a failed run is allowed to tell you** — a drive stopped at the first failure, which is right for a gate and wrong for a campaign: a builder learns at most one unmet expectation per iteration, and a score reports how far the drive got rather than how much behavior exists, so a flat trajectory and a genuinely stuck builder look alike. `darkroom drive --all-steps` runs on and reports every unmet expectation; `auto` always does. Steps the failure made meaningless are **skipped**, not failed, with the cause named — a value the failed step owed, or a browser step after a failed navigation — so a cascade of consequences is not handed over as separate defects; `requires = ["step"]` declares what the engine cannot infer, and `halt_on_failure = true` lets an exposure that must not be continued say so itself. Green is unchanged: a skipped step is not a pass, so this alters what is reported and never what gates. Alongside it darkroom has a face (brand marks in `assets/brand/`, the README lockup, the gallery header, and evidence that stacks rather than flowing), a scenario's tenant-side half is named the **brief**, and every mainline merge now publishes to Test PyPI so the release path is exercised before a release depends on it | Complete |
| v0.24.0 | **A score without a build** — everything downstream of an evaluation was already a standalone command, and nothing produced one but `auto`, a convergence loop that also edits the tenant and commits; recording a gate for a scenario that already passes meant reasoning about which branch was checked out and whether an open pull request would collect builder commits. `darkroom judge --run <id>` runs the loop's own judge over a run already captured — same prompt assembly, same vault rendering with the exposure's steps absent, same metering — and writes an evaluation to `state/judge/`, building nothing and touching no gates. Judging is the cheap half of the loop, so a score is now reachable without waking the builder, and judge variance becomes measurable: score one fixed set of evidence twice and the spread says how much of a verdict is the rubric and how much is the draw. Against gate laundering, every judging is appended to the vault's audit log with its origin, evaluations carry **provenance** (schema 1.1: run, manifest digest, rubric digest, tenant commit and whether it was clean), and `gate update` reports when that provenance does not describe the peak being recorded — findings by default, a refusal under `--strict-provenance` | Complete |
| v0.25.0 | **A run's record matches what happened** — three ways the engine misreports its own state, and one thing it learns to report. A builder that outruns the agent timeout raises `TimeoutExpired` out of `loop.run` and takes the campaign with it: no checkpoint, no blocker, no configurable limit, and a record reading `[0]` for an iteration that took a scenario from 9 of 20 green to 18. `darkroom status` reports no campaign at all until the first build lands and a stale trajectory after that, so a running campaign is indistinguishable from none (#148). On-demand judge spend meters into `state/judge/` while `status` and `dossier` read `state/loop/` only, so an operator is told less was spent than was. And an exposure gains geometry: `no_overlap`, `nothing_clipped`, `within_viewport`, `no_page_overflow` (#152) — overlap is a fact and belongs in the harness, where legibility stays a judge's question. Measurement then showed those four caught neither defect that prompted them (the boxes were adjacent, not intersecting), so `min_gap` and `max_lines` follow with a geometry survey recorded as evidence on every surveyed browser step — the false-positive data a default-on decision needs, gathered at zero gate risk (#155). **Drive-scripts 1.10.** | Complete |
| v0.26.0 | **Whether the exam ran at all** — the sequel: 0.25 fixes a record that understates a run that happened, this fixes records about runs that did not. `[commands] test` was named for the unit suite and meant the capture hook, now `capture` with the old name honored and warned about (#132); preflight did not prove that hook produces a run and now runs it once (#134); and `auto` scored stale evidence when it produced none, and now refuses it (#131) — together a campaign could spend its whole budget scoring nothing while reporting a flat zero. The loop enforced a clean tenant tree and said nothing about the operator home, where the exam lives, and now warns at launch and on convergence and reports what version control holds of the exam in `status` (#133); and `audit` honored the tenant's spec pattern while `drive` never read it, so the two disagreed about what the suite is and nothing reconciled specs against proofs against gates — the proofs are the answer, the key is now `[scenarios] specs` with the old name honored and warned about, and the one place the pattern reached into a run (a judge shown fewer published surfaces than the builder published) is closed (#172). Alongside them the record of a run that *did* happen: a checkpoint's subject carries the score its build was answering rather than anything it achieved, names no scenario, and never appears on convergence at all, so the tip of a campaign that reached 100 is labelled with a failing score — fixed with a closing commit in the project's own style, which is also the hand-off from a converged branch to a pull request that `docs/rolls.md` had no answer for (#168) | Complete |
| v0.27.0 | **What an exam is allowed to claim** — the expectation vocabulary, which 0.25 opens with geometry and this finishes. Nothing could be asserted absent (#140) — now `body_lacks` and `selector_absent`, which do not wait and are refused on a browser step with nothing to settle the page; absence used to be written as a count of what remains — a workaround that also lets a check pass vacuously when the counted surface does not exist yet, comparing zero to zero and reporting success. An exam could not assert a response header, so a CORS preflight -- whose whole decision a browser reads out of the headers -- had only its status code left to gate on, and 204 is an implementation detail a builder spent two iterations producing: now `headers` and `headers_contain` on the http step, case-insensitive by name, with `save_headers` taking one into the namespace `assert` already compares, and the `curl -D -` workaround retired along with the second HTTP client it put in the exam (#139). A redacted header stays unassertable, so a cookie's `HttpOnly` is still not provable -- that is a question about the redaction list, which no config has ever reached, and it is its own decision. And saves resolve before expectations, so a rejected request reports as a bad JSONPath rather than as the refusal it was (#137). And a browser step could not save a value off the page, so an exam could say what a row reads but never that one row differs from another — the relational claim, which names no value and so leaves a build free to distinguish two rows however it likes: now `save` on any browser step, reading `>> text`, `>> attr:<name>` or `>> count` into the namespace `http` saves already use, where the existing `assert` compares them, and the `command`-step comparison retired along with the selectors it hid from `audit` and the `.surfaces` cross-check (#176). Ordering and arithmetic are not part of it — a total equal to the sum of its parts is a decision about typed comparison, and it is its own. Alongside them, the record a gate keeps of itself: `gate update` asked the operator to retype the commit its evaluation already named, recorded none when they did not, and had no finding for a peak that carries none -- so a tenant's scenario sat at 100 with no retreat point and `gate check` passed on it every time (#181). And the sha a gate records is the half the workflow does not keep: a squash merge or a reworded checkpoint leaves it in no branch, measured three times in one tenant's ten gates, twice before the pull request was even opened -- so a peak records the tree beside it, which survives every rewrite that preserves content, and `status` reads the pair back and says which retreat points are still reachable while `gc.pruneExpire` still allows a tag (#170). A defect in the same table follows as **0.27.1**: `status` prints a stopped campaign's stale verdict -- every criterion failing, by name -- beside the gate that a later on-demand judging cleared, because the two halves of the row are read from the campaign record and from `gates.json` and nothing reconciles them (#188) | Complete |
| v0.28.0 | **What a gate can prove** — the record behind a floor the project trusts, which names the rubric and the tree and almost nothing else about the apparatus that produced it. `docs/spec/manifest.md` publishes an integrity property the code does not provide: the judged manifest is the newest one by modification time, produced by the tenant's own capture hook, unsigned, and its recorded `exposure_sha256` is never checked anywhere (#167) — so all three convergence conditions derive from inputs the builder can write (#166). Two holes in the record follow from the same place, and leave a peak unreconstructable even when it is honest: a gate records which rubric judged it and nothing about the exposure that measured, so QA's half of a proof has none of the versioning discipline product's half has and a changed exposure moves a score with no marker that it must not be compared to what came before (#160); and provenance records which model judged but not what it could do — narrow the judge's tools and the judging still completes, still writes a score, and still clears a gate, with the score the one artifact that looks identical either way (#189). Ordered ahead of the browser line on purpose: every release cut before this adds gates resting on a claim the specification makes and the engine does not keep | Planned |
| v0.29.0 | **The browser's world, continued** — the line 0.22 opened with WebAuthn and push: the platform piece a headless browser lacks comes from the exam, never from a flag in the product. A UI path behind a third-party API cannot be driven without faking it in the product today (#138), and a control's state often depends on what the browser *is* — `user_agent`, standalone display mode (#128) | Planned |
| v0.30.0 | **Audit learns the difference** — authoring help rather than engine correctness, and rightly last. A declared service's own admin API is not an unpublished product surface (#130), `audit --backdrops` proposes backdrops from the steps many exposures open with (#120), `auto` pauses for alignment once a first build publishes the surfaces an exposure guessed at (#122), and a scenario's description is a brief rather than a spec (#124) | Planned |
| **v1.0.0** | **Generality proven live, API frozen** — a greenfield example app (fully non-visual: `http_transcript` + `log` evidence only) converges under `darkroom auto --operator` with real agents and real spend (**achieved**: a greenfield tenant converged its full scenario slate live, gates at 100); remaining: the source framework's pilot migrates and its Makefile/bin orchestration retires onto darkroom; manifest schema and public API declared stable as written spec | Planned |

---

## v0.2–v0.4 — The Evidence Line

**Theme:** Make capture adoptable by any pytest project, plural in kind, and checkable for sufficiency — before any judging exists.

**Motivation:**
The extracted core works but carries its pilot's fingerprints: users hand-wire session hooks that a plugin should own, screenshots are the only substantive evidence kind, and nothing can answer "did this run capture enough to be judged?" until a judge fails to find what it needs. The evidence line removes each limitation in dependency order:

- **v0.2.0 — Adoption.** The pytest plugin makes darkroom a one-line `pip install` + zero-conf experience for the ecosystem it already targets. It also retires the reason `compat.py` exists for new projects.
- **v0.3.0 — Plurality.** Non-browser producers (command transcripts, file snapshots, HTTP transcripts, video) prove the `EvidenceProducer` protocol is actually general rather than a screenshot API with extension points. This is the prerequisite for ever judging non-visual work.
- **v0.4.0 — Sufficiency.** Evidence contracts invert the check: instead of judges discovering missing evidence downstream, `darkroom verify` fails the run at capture time. First CLI surface; the manifest becomes gate-able.

**Why three releases and not one:**
Each release hardens against a different user. The plugin's design risk is pytest-integration ergonomics (fixture naming, hook ordering) — feedback comes from test-suite authors. Producer design risk is the shape of non-visual evidence — feedback comes from what judges can actually consume. Contract design risk is expressiveness vs. ceremony — feedback requires both prior layers in real use. Bundling them would force contract decisions before a single non-visual producer had been exercised.

---

## v0.5 — The Consumption Side

**Theme:** The manifest is a handoff contract with only one side implemented. Build the consumer.

**Motivation:**
In the source framework, everything downstream of the manifest is improvised: the evaluation JSON schema lives inside a shell script's prompt string, score normalization exists because the judge drifts (`get-score.sh`), regression gates were designed but never built, and the only human-facing view of evidence is `ls`. v0.5.0 makes each of these a typed, tested artifact:

- `JudgeRenderer` mirrors `EvidenceProducer` on the consuming side — per-kind rendering (image reference for vision models, excerpt for transcripts, structured summary for JSON) is what breaks the screenshots-only anchoring.
- The `Evaluation` model absorbs schema-pinning and normalization into one versioned place.
- `PeakRecord` gates make "never ship below peak" a mechanical property instead of a Makefile convention.
- `darkroom gallery` is the first human-facing payoff of the vision's contact sheet — useful standalone, with no judge in the loop at all.

**Status:** Planned. Pure library + CLI work; no orchestration decisions required, so it can proceed in parallel with v0.6 planning.

---

## v0.6–v0.8 — The Orchestration Line

**Theme:** Retire the source framework's 546-line Makefile and `bin/` scripts into testable Python, one subsystem per release, with the pilot project as the regression test.

**Motivation:**
The Judge-Builder framework's control loop works but is unmaintainable and single-tenant: the convergence loop is shell embedded in Make, prompt assembly is split across three files, the target project is reached through symlinks (the root cause of both documented defects — the rubric leak and the judge's glob churn), and the builder/judge boundary is enforced only by CLI flags and prompts. The orchestration line replaces each subsystem where it hurts most:

- **v0.6.0 — Ground truth for "a project."** The `darkroom.yaml` adapter kills the symlinks and makes multi-tenancy fall out of workspace partitioning. Ticketing ports nearly as-is; it is already project-agnostic.
- **v0.7.0 — The loop as a state machine.** Stagnation counters, escalation dials, rollback, checkpointing, and iteration memory become inspectable, unit-testable Python with thresholds in config.
- **v0.8.0 — The boundary as an OS property.** Prompt assembly consolidates into templates; rubric isolation moves from "the prompt says don't look" to filesystem enforcement. A soft boundary becoming hard is the last prerequisite for trusting unattended runs.

**Why the pilot migrates at every release:**
Each release lands with the source framework's pilot project running on it. The pilot is the only existing end-to-end workload; keeping it green at every step is what distinguishes generalization from rewrite.

---

## v0.9–v0.11 — The Post-Parity Arc

**Theme:** From parity to trustworthiness and portability — the exam
leaves the tenant, authority gets a home, boundaries harden from
prompt-enforced to structural, and the formats become a spec.

**Motivation:**
Parity (v0.8) reproduced the source framework's capability; the
post-parity arc removes its residual weaknesses. Three run deep:

- **The harness lived in builder-writable space.** A tenant-resident
  test suite is an exam the examinee can edit; the defenses were
  prompt rules and tamper-evidence. `darkroom drive` dissolves the
  problem instead of mitigating it: the engine is a pip-installed
  package, the per-scenario scripts are operator-side data, and the
  system is driven as a black box over real interfaces. Corollaries:
  builders freely write their *own* tests (nobody grades their own
  final — but everyone does practice problems), and any HTTP service or
  CLI in any language becomes a tenant with no Python in its repo.
- **Operator material was scattered, and one piece leaked.** Loop state
  defaulted inside the tenant, leaving judge evaluations — scores —
  readable by the builder between iterations. The per-project home
  (`~/.darkroom`, mode 700, the `~/.ssh` precedent) consolidates
  operator config, vault, drives, and state outside every
  builder-addressable path, and turns required flags into discovered
  defaults.
- **Prevention has a same-UID ceiling; detection does not.** The
  hardened backends convert remaining soft boundaries into detected,
  attributable events: a secret-manager vault (OpenBao) adds token-gated
  reads and server-side audit no compromised builder can edit —
  rubric exposure becomes a rotatable incident, not an invisible
  corruption; containerized environments contain builder-authored code
  at assess time and stamp image digests into the evidence, making the
  run's environment part of the chain of custody.

The spec (v0.11) then writes the accumulated contract stack — manifest,
contract, evaluation, gates, tickets, drives, role hooks — as formats
independent of the implementation, deliberately *before* 1.0 freezes
them: a spec review finds warts an implementation hides, and neutral
formats other tools can emit are the difference between a framework and
a standard.

---

## v1.0 — The Proof

**Theme:** 1.0 is earned by evidence, not by a date.

The gate is **a greenfield example app converging live**: a tenant whose
scenarios and rubrics were authored by the intent-interview skill,
driven by `darkroom drive`, judged purely on `http_transcript` and
`log` evidence — zero screenshots — under `darkroom auto --operator`
with real agents and real spend. If that loop closes, the
generalization is real end to end: intake, exam, producers, renderers,
contracts, vault, and the loop, all exercised with no pixels and no
hand-wiring.

**That loop has now closed.** A greenfield tenant converged its full
scenario slate live — security scenarios passing in single iterations
(evidence the criteria measure the behavior, not the letter of the
exam), and one exhausted run correctly attributed by the judge to an
operator-side exam defect rather than the application. What 1.0 still
awaits is the rest of the gate: the source framework's pilot migrates
and its Makefile/bin orchestration retires; the manifest schema and
public API freeze under semantic versioning as the written spec.

---

## Beyond 1.0

Unscheduled, in rough dependency order once the freeze lands:

- **The converge skill** (`skills/darkroom-converge/`) — the operator's
  run-a-scenario loop as a Claude skill, picking up where the interview
  skill hands off: author the drive against the sealed rubric, audit
  (static) → dry-run (executes) → auto (spends) in that order, commit
  both repos, triage blockers, regress the full suite, gate the deploy,
  verify live. Encodes the dry-run-before-spend gate whose absence
  routinely costs four wasted iterations, and the tenant/operator-home
  two-repo discipline. *(This entry ships the skill; the row records it.)*
- **The grease-pencil skill** — annotate → revise → re-derive: rubric
  revision as a conversation over rendered evidence, completing the
  rubric lifecycle's calibration stage as tooling.
- **Calibration tooling** — reliability trials and gaming audits as
  commands; gate credibility as a measured property, not a promise.
- **The operator console** (`darkroom ui`) — gate trends, run browser,
  the chronicle as its narrative layer.
- **A second implementation, `darkrm`** — the evidence-side subset
  (drive, verify, gates, audit) built against `docs/spec/` rather than
  this codebase, as a native (Rust) binary for polyglot tenants; a
  standard is proven by its second implementation, and the spec
  exists precisely so one can be written. Ruled 2026-09-29: after the
  freeze, never before — a port of a moving target in two languages
  proves nothing; the reserved CLI alias is its name.
- **A darkroom container image** — the harness and judge as a
  digest-pinned image, so the manifest's `environment` item can name
  the evaluator as well as the app. Ruled 2026-09-29: not now; the
  wheel plus a pinned Playwright is the CI story. Build it when hosted
  judging (the Safelight standby) or an evaluator-provenance audit
  asks for it.

---

## Guiding Principle

> "If it happened, it can be captured.
> If it can be captured, it can be judged.
> If it can be judged, it can be trusted."
