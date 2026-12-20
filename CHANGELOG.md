# Changelog

All notable changes to this project are documented here. The format is
based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the
project follows [semantic versioning](https://semver.org/) (pre-1.0: minor
releases may break API, patch releases never do). The manifest schema is
versioned independently of the package — see `ROADMAP.md`.

## [0.27.2] - 2026-12-20

### Fixed

**The manifest spec stated an integrity property the engine does not
provide.** `docs/spec/manifest.md` told a reader that in drive mode
"the manifest's integrity does not depend on tenant honesty." As
wired it does: the run to judge is the newest `manifest.json` by
modification time under the tenant's own evidence directory,
manifests are unsigned, and the `exposure_sha256` a conforming
producer records is written and never read back. A tenant-side
process that writes a well-formed manifest is indistinguishable from
the harness that should have written it.

The sentence is corrected rather than the behavior, so a reader
deciding whether to trust a manifest is told what it actually proves:
what was scored, not that it was measured. Binding the judged
manifest to the harness that measured it is open work.

**The exam inherited the operator's environment, vault token
included — and `darkroom.toml` is builder-writable.** `SCRUBBED_ENV`
kept `BAO_TOKEN` and `VAULT_TOKEN` out of the judge and builder
subprocesses. It did not keep them out of the code those agents write.
Seven other launches ran code the operator did not author and passed
no environment at all, so each inherited the operator's shell whole:

- the capture hook (`roles.py`), and the same hook under `preflight`;
- the served app and the `environment` build (`drive.py`);
- every command an exposure names (`producers/command.py`);
- any declared command run by `darkroom run` (`cli.py`);
- **role hooks (`hooks.py`)** — the configurable path that *replaces*
  the built-in agent launch, so the one boundary that was scrubbed
  could be bypassed by configuring a hook.

A builder holding only Read, Write and Edit therefore reached host
execution with the operator's authority one iteration later, and a
rubric read made with the operator's own token is indistinguishable
from the operator's own read in an OpenBao audit log. The vault's
stated purpose — that a builder cannot read the exam — did not survive
it.

The scrub now lives in `darkroom.environ` and is applied at every
launch of code darkroom did not write. It stays a denylist of the
credentials darkroom itself issues, not an allowlist: a tenant's
command legitimately needs `PATH`, `HOME` and whatever its own app
reads, and an allowlist that guessed at those would break every
project rather than protect it. Darkroom's own fixed-program tooling —
`git`, `docker`, `lsof`, the agent CLI — still inherits, because it
needs to.

A guard test walks the engine's own AST and fails on any
`subprocess.run`/`Popen` that launches a shell, or an argv assembled
elsewhere, without an explicit environment, so a new launch site
cannot quietly reopen this.

**The audit read the exam's own machinery as a product surface the
build had failed to publish.** `darkroom audit` compares every address
an exposure reaches against what the build published in `.surfaces`,
which is the right check for a product address and the wrong one for
the exam's plumbing — and a tenant could not silence it, because the
only way to clear the warning was to publish the plumbing as though the
product exposed it.

Measured on a tenant whose exam declares a collector service, 28 of its
94 `surface-unpublished` warnings — 30% — were exam machinery: a reader
script in the operator home, and a declared service's own `/__admin`
control plane. The genuine warnings were a minority of the output, and
an operator learns to skim a code that cries wolf.

Neither can be a product surface by construction. A declared service's
address is the environment's, handed to the exam as `{name.host}`; the
operator home is outside every tenant path, where the builder cannot
read what lives there, let alone publish it. Both are now excluded from
what an exposure is read as touching — so from the audit, from
`surfaces --merge`, and from a drafted `.surfaces`, which previously
wrote the machinery in and left the tenant to prune it by hand.

The command rule names *the program a command runs*, not any word in
it: `<venv>/python <home>/read_journal.py` runs the operator's script,
while `<venv>/python scripts/load.py <home>/fixtures/prod.sqlite` runs
the build's own and is merely handed an operator fixture to read. The
second is an interface the build exposes and still cross-checks as
one — an any-word rule turned a published interface into a false note,
which is how the distinction was found.

A tenant that has already published the exam's control plane is not
silenced either: it hears the `surface-untouched` note such a line now
is, rather than nothing.

On the measured tenant the warnings go 28 → 0 with its notes byte for
byte unchanged. A tenant that declares no services and whose commands
run from the tenant is unaffected.

## [0.27.1] - 2026-12-13

### Fixed

**A cleared gate and a campaign's last verdict are two records, and
`status` printed both as equals.** A convergence row read every
criterion as failing beside a gate of 100:

```
| a_note_reaches_the_relay | stopped | 3 | 0 → 0 → 0 | 0 | 100 |
- a_note_reaches_the_relay: stopped, last moved 439.6h ago; failing:
  <every criterion in the rubric, by id>
```

The scenario was green. It had been judged on demand after its campaign
stopped, and the gate had stood since. The two halves of the row come
from two places: the trajectory, the best score and the failing criteria
are the campaign's, read from the loop's own evaluations, while the gate
is read from the gates file — which an on-demand judging also writes.
That judging deliberately writes its evaluation elsewhere, because it is
not a campaign, so nothing reconciled the two and the louder half was
the stale one. An operator reading the row could not tell which to
believe, and the reflex a report like that teaches is to stop believing
any of it.

The clocks settle it: a gate recorded after its campaign last moved was
recorded by something other than that campaign, and the campaign's
verdict is history. Such a row now suppresses the stale list the way a
converged row already did, carries `gate_supersedes_campaign` in the
JSON, and says so in the rendering — `gate recorded later (2026-11-30),
so this campaign's verdict is history`.

Recency alone is not the rule, which is the part worth writing down. A
converged campaign's gate is recorded moments *after* the iteration that
cleared it, by the loop that ran it, so a recency test applied without
asking about convergence first calls every healthy convergence
superseded. Nor does score decide it: the gates file keeps peaks, so a
later gate is at least as high as the one before, and comparing it
against the campaign's best reads a campaign that stalled at its own
peak as superseded by itself.

The campaign's trajectory, best score and metered figure are left as
they are. They are honestly that campaign's, the metered column beside
them is deliberately the campaign's spend rather than the project's, and
what was wrong was never the numbers — it was a verdict presented as
current. The `darkroom-status` skill learns to read the mark the same
way: the gate is where the scenario stands, the campaign is what it
cost.

## [0.27.0] - 2026-12-13

### Added

**Absence can be asserted.** Every expectation in the engine said that
something *is* so; none could say that something is not. The sharp half
of a great many scenarios is the negative — a refusal that stored
nothing, a revoked session that can no longer read the thing, a draft
nobody but its author can see, an error page that leaks no stack trace —
and each of those is the half where the damage lives. `body_lacks` (http,
command, browser) and `selector_absent` (browser) say it directly.

What an exposure reached for instead was a count rendered as a machine
surface: three requests sent, one complete, and a staff list reporting
`1` is a list the refusals never entered. It works, and it makes the
engine's missing feature into a product change — the tenant grew an
attribute it would not otherwise carry, and the gate came to depend on a
particular number rather than on the absence it meant. The first thing
reached for was worse: an unauthenticated read of every lead's name,
email, phone and street address, so the exam could count the rows. An
exam should not be able to talk a product into a customer-data leak
because the alternative is unexpressible.

**The absence forms do not wait, and a browser step whose only claim is
an absence is refused by name.** Nothing can be waited for to not happen
without picking a duration, and that duration would become the floor on
every run using one — so they are evaluated last, after the keys that do
wait have settled the page, and checked once. A step with nothing to
settle it would assert an absence of a page that had not rendered, which
passes and proves nothing, so it is refused and told what to pair with:
a `selector_visible` on the container, a `body_contains`, a
`url_contains`, any geometric key — one that holds whether or not the
absent thing is there, since an empty `<ul>` has no height and is
therefore not visible, which makes the container a row is absent from
the worst available settler for that row's absence. `darkroom audit`
reports an unsettled absence statically as `absence-without-settle`, so
it costs nothing to learn. On http and command steps the
question does not arise — a transcript is complete when it is read — and
`selector_absent` is refused there for the same reason geometry is.

`selector_absent` asks about the DOM, not visibility: an element
rendered and hidden is a different claim, and a gate that accepted it
would pass on a row one CSS rule from being on the page. An absent
selector is still a surface the build must publish, and `darkroom audit`
cross-checks it like any other — which is what keeps the assertion from
being vacuous, since `[data-row][data-name="nobody"]` must be absent and
that is only a claim if the build publishes such rows at all. The
witness names what was looked for and whether it was there, because an
absence whose record does not say what was searched for is an absence of
evidence.

`docs/spec/drive-scripts.md` goes to **1.11**, additively, and the
author skill's "witness absence with a positive" rule is rewritten: the
positive is now the settling expectation beside the absence rather than
a substitute for it.

**An exam can assert a response header.** The engine captured every
response in full and could assert nothing in the envelope.
`location_contains` was the only header-aware expectation and it was
hard-wired to `Location`, and `save` walks the response *body*, so no
path reached a header either. Every behavior whose decision lives in a
header was therefore unwitnessable: CORS, `Cache-Control` and `ETag`,
`WWW-Authenticate`, `Retry-After`, and content negotiation.

`headers = { "name" = "value" }` compares a header exactly and
`headers_contain = { "name" = "substring" }` asks about part of one,
which is how a list-valued header is interrogated —
`Access-Control-Allow-Methods: GET, POST` is answered one element at a
time. Names match case-insensitively, since that is the only casing rule
HTTP guarantees and an exam depending on a particular server's
capitalization would be asserting a property of that server. The witness
carries each name's value, so the claim is a value-witness rather than a
green step name. `save_headers = { note_etag = "etag" }` takes a header
into the namespace a `save` writes to, where interpolation and the
existing `assert` step already work; it addresses the envelope by name
rather than by a `$.` path, because `$.` means the response body
everywhere in the engine and a root that sometimes meant one and
sometimes the other would be the single piece of syntax an author could
not read off the page. Both tables sit behind the expectation gate, so a
step whose `expect` fails extracts no header either.

What the gap cost, measured: a scenario whose whole subject was a CORS
preflight had only the status code left to gate on, and a preflight's
status is an implementation detail — Starlette's `CORSMiddleware` answers
200 and Fetch accepts that exactly as happily as a 204. Pinning 204 sent
the builder to subclass `CORSMiddleware` for the sole purpose of changing
the number, and it spent two iterations there, on a gate that said
nothing about whether a browser would send the request. The working
alternative was `curl -D -` piped through `tr` in a `command` step: a
second HTTP client in the exam, the request re-sent once per claim, and
the claim itself outside the vocabulary `audit` can read.

An envelope claim belongs to `http` and nothing else — a command's
stdout is not a response, and a browser step records the page rather
than the exchange that delivered it, so a navigation's headers are never
captured. Both are refused at the step and reported statically as
`headers-off-response`. A redacted header can be neither asserted nor
saved: `authorization`, `cookie`, `set-cookie`, `proxy-authorization`
and `x-api-key` are replaced with `[REDACTED]` as the transcript is
written, because transcripts are read by judges, galleries and people
and a credential must never develop into evidence — so a claim about one
could only ever be a claim about the redaction, and it is refused by
name rather than compared, with `header-redacted` reported before a run
is spent. The consequence stated plainly, because the issue named it as
the sharpest case: an exam can prove a session works and **cannot**
prove its cookie is `HttpOnly`. Whether that stays true is a question
about the redaction list, which no config has ever been able to reach,
and it is its own decision rather than a detail of this one.

`docs/spec/drive-scripts.md` goes to **1.12**, additively. The spec
index shipped in 0.26 understated it: that row read **1.10** while the
document itself was at 1.11. The index is corrected, so a version read
off either place now agrees with the other.

**A browser step can save a value off the page, so a claim can compare
two rendered things.** `save` reached one thing — an `http` step's JSON
response body. A browser step logged what its `expect` checked but could
not place a value anywhere, so a claim about what a page actually
rendered had to know the expected value in advance and spell it into the
exposure.

That ruled out the *relational* claim, where what matters is how two
rendered things compare to each other rather than what either of them
equals: a page lists one row per note, two notes filed in the same
archive render identical rows, and the claim is that the two rows do not
read as the same note. It names no value — the build is free to
distinguish them by title, by token, by when they were filed, and the
exam must not care which. Siblings the gap covered: two figures that
must agree, one timestamp later than another, a count matching what a
list shows.

`save = { row_a = "#notes li:nth-child(1) >> attr:data-note" }` on any
browser step reads the page into the namespace an `http` save writes to,
where the existing `assert` compares it: `that = "{row_a} != {row_b}"`.
Three reads — `>> text` (the element's text, whitespace collapsed the
way a reader sees it rather than the way the markup is indented),
`>> attr:<name>`, and `>> count` — and the read is always named rather
than defaulted to text, because an element's text and its `data-`
attribute are different values that look alike on a rendered page and a
claim that silently read the wrong one of the two would be a gate nobody
thinks to doubt.

What a `save` reads follows from the kind of step it sits on: an `http`
step has a JSON body and addresses it with `$.`, a browser step has a
rendered page and addresses it with a selector. Each form on the other
kind of step is refused, statically as `page-save-off-browser`. They
coexist rather than unify for the reason `save_headers` is its own table
— a root meaning the body in one place and the page in another would be
the one piece of syntax an author could not read off the page — while
the namespace they write to is shared, which is the point: `assert`
compares a figure read off a page with one taken out of a response
without knowing which was which. A `text` or `attr` read waits for its
element and is refused when none arrives or when the attribute is
missing; reading an absent thing as `""` would make a comparison against
another absent thing hold, which is the vacuous pass the feature exists
to avoid. A `>> count` does not wait, for the same reason the absence
forms do not, so a counted save with nothing to settle the page is
refused as an absence-only step is, and reported as
`count-without-settle`.

The working alternative was a `command` step that fetched the page and
parsed it. It works — and `audit` cannot see the claim, the `.surfaces`
cross-check cannot see the selectors inside it, and the witness becomes
a transcript whose meaning lives in a shell fragment; the same shape the
absence workaround was retired for. A selector a `save` reads is now a
touched surface, cross-checked exactly as a click's is, and the saved
values are their own `<step>.saved` log record carrying each variable's
selector, read and value.

What this does not add is any new comparison. `assert` still reads `==`
and `!=` over strings, which is what a relational claim needs; ordering
and arithmetic — one timestamp later than another, a total equal to the
sum of its parts — are a decision about typed comparison, and that is
its own.

`docs/spec/drive-scripts.md` goes to **1.13**, additively — the third
move in this release, after 1.11 for absence and 1.12 for headers. All
three add keys and relax nothing, and consumers ignore fields they do
not recognize, so an exposure written against any earlier version runs
unchanged.

**A gate records the content it was cleared on, not only the commit, and
`status` says which retreat points are still reachable.** A peak names
the commit that achieved it so there is somewhere to retreat to, and the
ordinary delivery workflow does not keep that name: a squash merge
replaces a branch's commits with one of its own, and rewording a
checkpoint — which every converged branch wanted before 0.26 named its
own closing commit — amends the sha the gate had already written down.
Measured in one tenant's ten gates: three commits in no branch and
absent from the reflog, two of them orphaned before their pull request
was opened, plus one peak naming no commit at all. `gate check` passed
on every one of them, because nothing looked.

Peaks now carry a `tree` beside the `commit` (gates **1.1**, additive),
stamped as `provenance.tenant_tree` when the judge records what it
scored (evaluation **1.2**, additive). A git tree id names content, so it
is the same id after a reword, an amend, a rebase, a cherry-pick, or a
squash whose result holds the same content — every rewrite that orphaned
a retreat point in the field left the tree untouched. A tree is only
ever recorded beside the commit it belongs to: name a commit the
evidence was not judged against and the peak takes `commit-mismatch`
and no tree, because a pair describing two states would read as though
it described one.

What a tree cannot do is keep anything alive: prune the last commit
reaching it and the tree goes too. So the two halves ship together.
`darkroom status` grows a **retreat points** section reading the pair
back against the tenant, which distinguishes a retreat point that *moved*
from one that is *gone* — `held`, `content-held` (the commit was
rewritten, a ref still carries the content), `unreachable` (reflog only,
and `gc.pruneExpire` is the clock), `gone`, `unrecorded`. Only the last
three warn, since content on a ref is a way back. A tenant that is not a
git repository reports `unknown` rather than a loss, so nobody is sent
looking for something that was never there. None of it is a gate
failure: the score was earned, and what a lost retreat point costs is
the way back.

### Fixed

**A refused request reports the refusal, not a bad path.** An `http`
step resolved its `save` extractions before it evaluated its `expect`
table, so a step declaring `status = 201` and `save = { note_id =
"$.[0].id" }` against a request the service refused failed with `path
'$.[0].id' not found in response body`. The status the author asked to
be told about was never read. The transcript held the truth — a 400 and
an error code — and the operator went looking at their path first,
because that is what the engine said was wrong.

Expectations are now answered first, and a step whose expectation fails
extracts nothing. "The response was 400, expected 201" is a diagnosis;
"path not found" is a riddle whose answer is in another file. A value
pulled from a response the author did not ask for is not worth keeping
either: a later step that interpolates it is skipped naming the step
that owed it, which is the cause rather than the symptom.

A bodyless response was the sharper form of the same defect — a save
against a 204 or an empty 200 raised `cannot save from a non-JSON
response` before any declared status was read, so an exposure asking
about an empty response could not be told what it actually got.
`docs/spec/drive-scripts.md` states the order under execution
semantics; no schema version, because no key changed.

**A gate's retreat point is taken from the evidence instead of asked of
the operator.** `darkroom gate update --commit` defaulted to the empty
string, so a peak ratcheted by hand recorded whatever the operator
remembered to type, or nothing. The evaluation being ratcheted already
names the commit its evidence was judged against, and did so in every
on-demand evaluation measured across a tenant's history — the flag was
asking for a value the engine had been handed. It is now the default;
an explicit `--commit` still wins, and one that disagrees with the
provenance still reports `commit-mismatch`. A tree that was dirty when
judged yields nothing, because the uncommitted work is part of what
scored and the commit it sat on describes the evidence no better than
any other sha would.

**A peak recorded with no commit is now a provenance finding
(`no-retreat-point`).** The guard had four checks and all of them were
about a recorded commit being wrong about the evidence; none fired when
there was no commit to be wrong, so `--strict-provenance` passed the one
case with the least provenance of all. A gate whose peak records no
commit asserts a floor with no way back to the tree that cleared it,
which is the strongest reason to say something and was the only case
that said nothing. Found in a tenant's gates, where one scenario had
carried a score of 100 and an empty retreat point since the day it
converged, and `gate check` had been passing on it ever since.
No field changed for this one; the schema's move to **1.1** is the
retreat-point tree's, above.

## [0.26.0] - 2026-12-06

### Changed

**A campaign can no longer spend its whole budget scoring nothing while
reporting a flat zero.** Three defects, one shape: the hook that produces
the evidence a judge scores was named for something else, nothing proved
it produced anything, and nothing noticed when it did not.

`[commands] test` is now **`[commands] capture`**. The old name said the
opposite of what the key does to every reader: every project already has
a thing called test and it is the unit suite, so the natural mapping when
bootstrapping a tenant is `test = "make test"` — which looks obviously
right and is wrong in the one way that costs a whole campaign. The suite
passes every iteration, writes no evidence, and the judge re-scores
whatever run was already on disk. One tenant, one wrong mapping: six
iterations, three harness blockers, $6.79, and a builder writing an
accurate diagnosis of something it had no power to fix, because darkroom
is deliberately unreachable from inside the tenant.

`test` still resolves, because a hook that silently stopped being read
would reproduce the exact defect the rename prevents. `darkroom preflight`
says so instead of staying quiet: the legacy name draws a warning stating
what the hook is for, and declaring both draws one naming which runs and
which is ignored. Silence is what let a tenant point this at its unit
suite in the first place. One place resolves the key —
`ProjectAdapter.capture_key`, with `capture_template` and
`capture_command()` over it — so the assessor, the loop's drives lookup
and preflight no longer each spell a literal.

The README and the quickstart gained the sentence neither had: that this
hook runs the exam and not the unit suite, and what going wrong looks
like. A rename alone would have left the trap intact for anyone who reads
a key name and infers its job, which is how it was set in the first place.

A commit a campaign makes now says what it did. Three defects in the
record, one shape: **a number an operator reads as fact was not true.**

An iteration checkpoint read `auto: iteration 1 (90.0%)`. The score in
it is the score the build was *answering* — the judge runs, the loop
scores, and only then does the builder build — so the percentage
described the tree as it stood *before* the commit's own changes, which
are judged in the next iteration under the next number. A two-iteration
campaign that converged at 100.0 therefore left `auto: iteration 1
(0.0%)` and `auto: iteration 1 (90.0%)`: the same iteration number
twice, and the final score nowhere.

Nowhere, because convergence committed nothing at all. The success path
reported the previous checkpoint as its own, so the tip of a campaign
that earned its gate was labelled with the score that prompted its last
build, and a branch of finished work read like work abandoned.

And nothing in a subject named the scenario, so two scenarios
converging in one afternoon produced four indistinguishable subjects.

A checkpoint now names the behavior and keeps the score out of the
subject:

    auto: a note can be opened from where it is listed, iteration 2

    scored 90.0% before this build; built

The `auto: ` marker stays, because `docs/spec/dossier.md` specifies it
and the dossier greps for it. The body says *which* score it is, next
to the action the loop already computed (`built`,
`reprinted-from-best`, `builder timed out`).

**What a project's suite is has one answer, and the tenant's own file
cannot narrow it.** `audit` honored `[scenarios] spec_glob` and `drive`
never read it, so the two commands answered different questions about
which scenarios a project has and neither said so. The proofs are the
answer, and were already: a proof folder in the operator home is what
`drive` runs and what the judge scores. The declared pattern reports
which specs have no proof yet — an authoring question, which may widen
the work it names and can never withhold any.

That matters because `darkroom.toml` is builder-writable by the trust
rule. A key deciding the extent of the exam is a key letting the
examined party shrink its own exam, and no check could catch it: an
operator narrowing a pattern and a builder narrowing it produce
identical diffs, so unlike a mis-wired capture hook there is no
intent-free question to ask.

The one place the pattern reached into a run is fixed. The judge's
inventory of published surfaces walked `spec_files()`, so a proof whose
spec sat outside the pattern was judged without the `.surfaces` its
builder had published for it — the proof still ran, still scored and
still wrote a gate, but its judging was quietly less informed, decided
by a line in the repo being judged. The scenarios now come from the
sealed rubrics, which are the proofs, and each one's spec is found by
name through `ProjectAdapter.spec_for`. `behavior_of` — the sentence a
checkpoint subject and a closing commit print — resolves the same way,
so a scenario outside the pattern no longer falls back to printing its
own identifier.

**`[scenarios] spec_glob` is now `[scenarios] specs`.** The old name
stated its mechanism rather than its role, and stated it in shell
jargon: a reader asking what a glob is has been told nothing about what
the key decides, and what it appeared to decide was scope. `spec_glob`
still resolves — a key that silently stopped being read would narrow a
project's spec checks to nothing without saying so, which is the shape
of the defect the rename exists to prevent — and `darkroom preflight`
names which spelling is in use, or which one is ignored when both are
declared. One property resolves it, `ProjectAdapter.specs`, over
`specs_key` for the name actually found.

**`preflight` reconciles specs against proofs against gates, and
`status` carries the standing number.** The three are not peers and the
severities say so: a proof with no gate is silent, because a scenario
that has not converged yet is ordinary unfinished work; a spec with no
proof is a note, because a project can carry hundreds of specs ahead of
its proofs and an error there would bury every real finding under the
authoring frontier; a gate with no proof is an error, because the
ratchet is holding a peak nothing will measure again, so nothing can
defend it. `status` reports the three counts and names what each side
lacks, so a report can say where a project stands without anyone
running a check — the reconciliation a local viewer of these resources
would open on.

One normalization pairs the three, `adapter.scenario_key`, so a
`a-note-is-filed.feature` spec, an `a_note_is_filed` proof and a gate
recording either are one scenario everywhere. Spelled separately per
module, three things pair three ways.

### Added

**The home says when the exam it holds is not versioned.** `auto` has
always refused to start on a dirty tenant — the loop checkpoints there and
will not mix its commits with someone's work in progress. It said nothing
about the operator home, where the exposures and rubrics live. The
asymmetry was backwards: an uncommitted edit in the tenant is
recoverable, and an uncommitted exposure *is* the exam. One project ran
five converged campaigns in a day with every exposure written that
morning untracked, while the specs those exposures enforce went out in
reviewed pull requests.

`auto` now warns once before it spends anything and again when the gate
is written, and `darkroom status` carries an `exam` section saying what
version control holds: `versioned`, `uncommitted` — naming the proofs —
`unversioned` when there is no history at all, or `unknown` when git
could not answer.

It warns rather than refuses, because the two costs are different. A
dirty tenant corrupts the record the loop is making; an unversioned home
costs reproducibility, which is a gate nobody can re-derive. Refusing
would also turn the quickstart's free stages — where the exam sits in the
tenant on purpose — into an error, so the check stays quiet until the exam
has moved operator-side, the same line the in-tenant exam refusal already
draws.

Only the exam counts: `proofs/` and the backdrops file. `state/` changes
every iteration and `vault/` holds the audit log, so counting either would
fire the warning after every run, and a warning that always fires is one
the operator learns to read past.

**The assessor refuses to score evidence the capture hook did not
produce.** It notes what was newest before the hook runs and will not
hand over the same run afterwards, saying so in the notes the builder and
the judge both read — and naming the command to go and look at, since the
cause is nearly always that key pointing at the wrong thing. A run that
exists but holds no bundle for the selected scenario is refused the same
way: that is somebody else's evidence wearing a hat. Identity is path
plus mtime compared before against after, rather than a clock reading
taken around the hook, because comparing against a timestamp needs a
tolerance and a run written inside the same filesystem tick would be
called stale.

**`darkroom preflight` proves the hook captures.** It runs the capture
hook once and looks for the run it should have made. No new run is an
error that names the key and quotes what the command said; a run that
appears but holds nothing for the scenario asked for is a warning, since
the hook captured something but is ignoring its `{scenario}` placeholder
and capturing the whole suite — which looks fine by run count alone.
This is the one execution in an otherwise static command, so it is
opt-in in the library and on by default at the CLI, with `--no-capture`
for an operator whose stack is down.

**A converged campaign closes with a commit of its own**, carrying the
final score and the rubric version, deliberately *without* the marker:

    a note can be opened from where it is listed

    converged at 100.0% after 2 iterations against rubric v2

This is the commit an operator turns into a pull request, so it is
written in the project's own commit style and the dossier must not
collect it as loop exhaust. A checkpointer that cannot commit no longer
turns a converged run into a traceback — it falls back to reporting the
tree as it stands, the rule the timeout record already followed.

The subject is the scenario's `Feature:` line with its first letter
lowered, read through `ProjectAdapter.behavior_of`, falling back to the
scenario name when there is no spec glob, no spec whose stem matches, or
no `Feature:` line. Product already wrote that sentence; lowering one
letter is the whole of the transformation, and that is a deliberate
limit. Re-voicing it into the verb-first form both repos' histories use
("makes a note openable from where it is listed") means rewriting
arbitrary English with string rules, which goes wrong on the fourth
scenario — and asking the builder to summarize its own work would trade
evidence for a claim, which is the one thing this project does not do. A
subject worth merging may still want a verb; that edit is the
operator's.

`docs/spec/dossier.md` gains the rule rather than a schema bump — the
bundle's shape is unchanged — stating what the marker selects, that a
closing commit is deliberately absent, and that a consumer reads scores
from `iterations[]`, where they are typed, and never parses them out of
a subject. `docs/rolls.md` writes down what a converged branch holds and
what squashing it costs, which was the one hand-off in a roll that had
no written answer.

## [0.25.0] - 2026-11-30

### Added

An exposure can now assert **where** things are, not only what a page
says. Four geometric expectations on browser steps — `no_page_overflow`,
`within_viewport = "<selector>"`, `nothing_clipped = "<selector>"`, and
`no_overlap = "<selector>"` — measure the live layout and fail the step
with the pixels that were wrong. **Drive-scripts schema 1.8 → 1.9**,
additive: every earlier exposure remains valid, and the keys do nothing
unless a step asks for them.

The distinction they draw is between a fact and a judgment. `body_contains`
answers "is this text present" and `selector_visible` answers "is this in
the DOM and displayed"; neither notices that two elements occupy the same
pixels. So a gate can be green on a page that is visibly broken — a button
rendered on top of a heading, a date cut off by the column holding it. Both
were found by a person looking at a screenshot of a fully gated scenario.
Overlap and clipping are facts, and asking a model whether two boxes
intersect is slower, costlier and less reliable than computing it; the
harness already has the page open in a real browser, so it measures.
Legibility stays with the judge, where it belongs.

Exact semantics, with a 1px tolerance throughout so subpixel rounding is
not a defect: `no_page_overflow = true` is `scrollWidth <= innerWidth + 1`
on the document element. `within_viewport` requires every matching
element's box inside the viewport's width and the document's height — the
vertical bound is the *scrollable document*, not the visible fold, because
an element below the fold is reachable by scrolling while one off the side
is not reachable at all. `nothing_clipped` requires every matching element
inside the padding box of its nearest clipping ancestor (the closest
ancestor whose computed `overflow-x` or `overflow-y` is `hidden`, `auto`,
or `scroll`); with no clipping ancestor there is nothing to cut the element
off and the check passes. `no_overlap` requires that no two matching boxes
intersect by more than 1px on both axes, so adjacent cells that merely
touch are not a collision.

`no_overlap` takes a selector and there is no global form. A page-wide
"nothing overlaps" would be worthless — every child overlaps its parent by
definition — so the selector is the author naming the things that must not
collide (`no_overlap = ".page-header > *"`). Asked with a bare `true`, the
engine refuses and says why. In all three selector forms a selector that
matches no rendered element is a failure, not a vacuous pass, which is the
answer `selector_visible` already gives; elements with no layout box
(`display: none`, zero-sized) are left out of the measurement.

**Opt-in, not default-on.** The case for on-by-default is real — nobody
writes "assert nothing overlaps" until after something has overlapped — but
turning these on for every captured page would re-evaluate every existing
gate in every tenant, and a dependency bump that shifts a box by two pixels
would flip a green scenario red with no authoring change. Default-on is a
candidate for a later release, once there is data on how often these fire
on pages nobody considers broken. Until then an author asks for them.

Browser-only, and refused rather than ignored elsewhere: on an `http` or
`command` step the engine fails the step (a silently skipped expectation is
the vacuous pass the spec forbids), and `darkroom audit` reports the same
mistake statically as `geometry-off-page`, before a run is spent learning
it. That makes the audit, for the first time, a check on the exposure
alone — it is reported whether or not the scenario's rubric is sealed.

These are only as meaningful as the width they run at, which `[browser]
viewport = { width, height }` has set per scenario since 1.3; the relay
example's `notes_page` now declares 390px and carries three of the four
invariants. The witness records the measurements rather than only the
verdict (the selector, how many elements matched, the widths involved), so
a judge reading evidence sees what was measured.

What this does not do, measured rather than assumed. These catch genuine
stacking -- a box painted over another by absolute positioning, a negative
margin, a z-index collision -- and genuine clipping. They do **not** catch
elements that merely crowd. Run against the real page that prompted the
issue, with its fix undone, `no_overlap` passes: the heading's box ends at
181px and the button's begins at 181px, so they share an edge and never
intersect, and with webfonts loaded the heading's text paints to its own
box edge too. The same is true of a table header sitting flush against the
next column -- adjacent cells do not intersect, and an overlap check must
pass touching boxes or every table in existence fails.

Those defects want a different assertion: a minimum separation between
things that must not touch, and a line count for a value that must fit on
one line. Neither is here. A date wrapping inside a column wide enough to
hold it is a third thing again -- legibility, which needs a judge looking at
a screenshot of the right page at the right width.
Nothing here measures contrast, reading order, or whether a control is big
enough for a thumb. `overflow: clip` is not yet treated as clipping, and
content scrolled out of a scrolling pane reads as clipped — true to "cut
off right now", but it means the selector should name what should be
showing.

Geometry gains the two signals those four could not give, and starts
recording what it measures whether or not anything was asserted.
**Drive-scripts schema 1.9 → 1.10**, additive again.

`min_gap = { selector = "...", px = N }` is the assertion both crowding
defects needed: *these must not touch*, which is a different claim from
*these must not intersect*. It is the same measure with the threshold
moved, so `no_overlap` is exactly its `px = 0` case and the two are one
family rather than two ideas. A pair's separation is the larger of its two
axis gaps; [drive-scripts.md](docs/spec/drive-scripts.md) says why, since
that rule is the whole of what the key means. There is no default for `px`
— the number is the claim.

`max_lines = { selector = "...", lines = N }` counts line boxes, grouping
the rects `Range.getClientRects()` returns so a line holding two inline
spans is still one line. An element with no text **fails**: "this value
fits on one line" is a claim about nothing when the selector names a
wrapper the text does not live in.

**Behavior change worth checking before upgrading:** a selector matching a
single element now fails the pairwise checks, `no_overlap` included, where
1.9 passed it vacuously. An exposure asserting `no_overlap` against a
selector that happens to match one element will go red.

**Capture broadly, enforce narrowly.** Enforcement stays opt-in, but
opt-in alone gathers no evidence about how often these fire on pages
nobody considers broken — which is what the default-on decision is waiting
on. So every `screenshot` step now records a geometry survey as ordinary
log evidence (`<step>.geometry`): viewport and document extent, what was
measured, the counts the checks would report, the tightest pairs, how many
pairs sit under each candidate threshold, and how many elements wrap. It
asserts nothing and cannot fail a step. A summary rather than the element
tree, bounded to one `evaluate` over a fixed selector set so it costs the
same on any page. `[browser] geometry = "all"` surveys every browser step;
`= false` turns it off.

It found something immediately: the relay example's own page, which nobody
considers broken, reports one pair under 8px — a default-styled `<input>`
flush against its submit button. That is the argument for opt-in, in
numbers.

Every geometric measurement now waits for `document.fonts.ready` (bounded
at 1s) before polling to the expectation deadline. A font swap moves every
text box on the page, so a gap read mid-swap measures a page that never
existed — and that is the likeliest explanation for the one screenshot in
this history that showed a collision the boxes denied.

Negative fixtures are half the tests here, because a check that cries wolf
on a modal gets switched off and then protects nothing: an intentional
overlay, a nested badge, a carousel parked outside its pane, and a control
below the fold all pass the assertions an author would write about them.

What this does not do. Nothing aggregates surveys across runs, so the
default-on decision still waits on someone reading records. `min_gap`
keeps parent/child pairs, so a selector naming a card and the badge inside
it fails by construction — documented, not solved. Occlusion is absent,
and the one case that would have motivated it could not be reproduced as
one. Contrast, reading order and whether a control is big enough for a
thumb remain outside. And the claim underneath all of this — that geometry
is specification a builder converges against rather than a regression net
— is still untested: no defect has been put in front of the loop and
watched get fixed because the geometry failed.
### Fixed

Three places where the engine misreported its own state. Each one left
an operator reading a number that was not true, and in two of them the
cheapest response to the wrong number was to spend more.

**A role that outruns its wall clock is now an outcome, not a crash.**
`subprocess.TimeoutExpired` used to travel out of the agent role,
through `AgentBuilder.build`, through `loop.run`, and out of the
process. Observed in the field: a builder exceeded the hard-coded 3600s
on iteration 1 and took the campaign with it — no checkpoint, no
record, and a campaign history reading `[0]` for an iteration in which
the builder had taken a scenario from 9 of 20 steps green to 18. The
work survived only because it was still in the working tree.

Both role implementations (the agents and the shell hooks) now raise a
timeout the loop understands. The loop records the iteration as
`timed-out`, commits whatever the builder had written exactly as a
completed iteration would, and carries on. The score the judge did give
is kept; a judge that timed out never answered, so that iteration
carries no score at all rather than a zero. The call is still metered —
killed mid-flight it emits no usage summary, so the record is *partial*:
the spend is unknown, which is not the same as zero. That is the honest
report and also a real limit of this fix.

**The timeout is fed back, because it is information.** The next
builder call is told, in the same feedback it already reads: which
limit was hit, what was committed as a checkpoint when the clock ran
out, and the instruction that follows — take on less in one pass,
finish it, leave the rest to the next iteration. The loop is the only
party that knows and the builder is the only one that can act on it, so
discarding it was the larger loss. It reaches a hook builder and an
agent builder alike with no change to either contract, and it carries
no scores. A judge timeout is not fed back: the builder neither caused
it nor can do anything about it.

**One timeout is not a verdict; a run of them is.** The campaign ends
on `max_timeouts` *consecutive* timeouts of the same role — default 2,
per role, and a completed call by that role clears the count. The
reason to continue is that each iteration drives and judges afresh
*before* it builds, so iteration N+1's feedback is generated from a new
run over whatever the cut-off call did land: it is not the same
feedback, and it is usually shorter. The field case is the argument —
that builder had taken a scenario from 9 of 20 steps green to 18, so
the next iteration opens with two failures to describe instead of
eleven, which is a short iteration very likely to converge. Ending the
campaign there would have handed a human the job of recovering work the
loop was about to finish. It also sits badly with 0.23.0's `--all-steps`,
which deliberately front-loads work so the builder sees every unmet
expectation at once: that makes iterations bigger and timeouts *more*
likely, so stop-on-first is the policy least compatible with the change
before it. An operator who wants stop-on-first sets `max_timeouts = 1`.

This also keeps the blocker channel's invariant whole rather than
leaning on a distinction to excuse it. Builder behavior alone cannot
halt a campaign: a blocker never halts one, and a builder that stalls
spends a limit, is told, and is asked to do less. What ends a run is a
*persistent* mismatch between the work per call and the clock, which is
a fact about the configuration and not a signal the builder can send.

**The limits are configurable, per role**, as `timeout` and
`max_timeouts` in `[judge]` and `[builder]` of `operator.toml` — a
judge reads evidence and writes a verdict, a builder reads a codebase
and edits it, so one number for both was never right. Timeout defaults
are the previous hard-coded values (1800 and 3600), so nothing changes
for a config that does not mention them. A non-positive or non-numeric
value is refused at load rather than accepted: `timeout = 0` would kill
every call the instant it started, and the failure would read as an
agent that cannot work. `auto` prints both limits at launch, the
ceiling they imply with `max_iterations`, and each call's own clock
before it starts — because a tolerated timeout means a campaign can
spend more than one of them, and an operator watching a run should be
able to read the worst case rather than discover it.

**`darkroom status` no longer reports no campaign while one is
running** (#148). The iteration list was built from
`state/builder-log.md` alone, which is appended when a build
*completes* — so for the whole of iteration 1, minutes with a builder
actively working and spending, the report was `counts` all zero and
`scenarios: []`, indistinguishable from an idle project. The wrong
responses it invited were concrete: launch a second run on top of the
first, or debug a loop that was working.

The second half, observed after the issue was filed: the trajectory
stayed stale for the whole run. With iteration 2 already judged at 25,
status still read `iterations: 1, trajectory: [5.0]`, because the
builder log only knew about iteration 1's build — a flat trajectory
that says the builder gained nothing when it had gained 20 points.
That is the misdiagnosis #141/#142 were about.

Two further sources are now read, both the loop's own. The invocation
directory proves a campaign exists before it has produced anything: the
loop declares itself there at launch (`campaign.json` — scenario, start
time, iteration cap), so the scenario is known from the first moment
rather than inferred once something lands. And each `evaluation-N.json`
proves an iteration was scored, which happens before the builder is
prompted, so a mid-flight campaign's trajectory keeps up with the
evaluations on disk instead of lagging a build behind. Older runs with
no marker are still found — the directory's own name carries its start,
and the scenario is read back from the evaluation's provenance or the
metering.

Nothing is invented. A campaign under way with nothing scored yet is
reported `running` with no score, which keeps the module's conservative
stance: it claims the run exists, not that it is going well. Which
campaign a directory belongs to is settled by time rather than by name,
because iteration memory is one append-only file that outlives every
campaign in it — the stale entry in the field report was three days old
and for the same scenario.

The loop also records its own ending in that directory, with the reason,
so a campaign that has just stopped says so instead of reading as
running until its last activity goes stale — the same wrong answer in
the other direction. A *timed-out iteration* is deliberately not read as
a stopped campaign, since the loop tolerates a run of one and keeps
going; the report names the timeouts a campaign has had and the latest
one's reason. When a run dies without recording anything, the existing
recency rule is still what answers, which is the conservative stance
this module already took.

The suggested fix in #148 held up with one correction worth recording.
"A campaign exists when its loop directory exists" is right, but the
directory alone does not say *which scenario* is campaigning, and
status is keyed by scenario — nothing in a `20261128T023624-4084` names
one. Hence the declaration at launch rather than detection alone.

**On-demand judge spend is counted.** 0.24.0 added `darkroom judge` and
named the gap in the same entry: the call is metered into
`state/judge/<stamp>/usage.jsonl` as the loop's are, but `status` and
`dossier` read the ledger under `state/loop/` only, so on-demand
judging never appeared in reported spend — an operator was told less
was spent than was. Both commands now read every space that meters a
call. The breakdown keeps them apart as `judge` and `judge
(on-demand)`: the same role spending the same way, but not money a
campaign paid, and the loop-versus-on-demand split is what makes judge
variance measurable. Each usage record carries its `origin`, so the
dossier schema goes to **1.3** (additive).

What deliberately did *not* change: per-campaign spend and the
iteration history stay the loop's alone. An on-demand judging is not a
campaign, and showing one inside a campaign's figure would trade this
misreport for a different one.

## [0.24.0] - 2026-11-28

### Added

A score without a build. `darkroom judge --run <run-id> [--scenario <name>]`
runs the loop's own judge over a run already captured: it writes an
evaluation, prints the scorecard, and names the `gate check` that comes
next. Everything downstream of an evaluation was already a standalone
command — `gate check` and `gate update` both take one by path — but
nothing produced one except `auto`, which is a convergence loop that also
edits the tenant and commits. Recording a gate for a scenario that already
passes is conceptually read-only, and it required reasoning about which
branch was checked out and whether an open pull request would collect
builder commits if the judge came back under 100. That is a lot of care to
answer a question that changes nothing.

It is the same judge, not a second one: the command reuses `AgentJudge`,
so prompt assembly, the vault's rubric rendering (criteria with the
exposure's steps absent), the access asymmetry, and metering are shared
with the loop's path. It builds nothing, commits nothing, and does not
touch the gates — ratcheting stays an explicit `gate update`. Its
evaluations are written to `state/judge/` rather than `state/loop/`,
because an on-demand judging is not a campaign and the dossier reads
`state/loop/` as iteration history. One consequence of that separation
is a gap: the call is metered into `state/judge/<stamp>/usage.jsonl` as
the loop's are, but `darkroom status` and `darkroom dossier` read the
ledger under `state/loop/` only, so on-demand judge spend does not yet
appear in the reported totals.

Two consequences worth naming. Judging is the cheap half of the loop — on
one project here, judge 6 calls / $3.54 against builder 4 calls / $11.16 —
so a score is now reachable without waking the builder. And judge variance
becomes measurable at last: score one fixed set of evidence more than once
and the spread says how much of a rubric's verdict is the rubric and how
much is the draw. Nothing here measures it; the command is the instrument,
not the result.

Every judging is appended to the vault's `audit.log`, which already
records proof reads, as `judged <scenario> origin=… run=… score=… rubric=…
evaluation=…`. The concern this answers is gate laundering: an operator
(or an agent acting as one) re-rolling a nondeterministic judge until it
is generous, then ratcheting from the best draw. That was already possible
— `gate update` takes any file by path — so the hole is not new, but
making it cheap is a real change. The response is the project's own move:
replace a claim with evidence. Five judgings and one `gate update` is now
a visible pattern rather than something only the operator knows.

Evaluations carry **provenance** (schema 1.1, additive): the origin
(`loop` or `on-demand`), the judging time and model, the evidence run with
its manifest digest, a digest of the rubric text the judge was handed with
each sealed rubric's version, and the tenant commit with whether that tree
was clean. darkroom writes it around the judge rather than asking the
judge for it, and replaces any the judge wrote — a scorer's account of
what it was shown and who asked is not evidence of either. Existing
consumers are unaffected: the key is omitted when there is no provenance,
and 1.0 documents load with it empty.

`darkroom gate update` now reports when an evaluation's provenance does
not describe the peak being recorded — a commit the evidence was not
judged against, a tree that was dirty when judged, a claimed rubric
version the judge was not handed, or no provenance at all behind a
`--commit`. These are **findings, not refusals**, by default: `gate
update` has always taken an evaluation on trust, and every evaluation
written before this release carries no provenance, so refusing them would
stop ratcheting work that is otherwise sound. `--strict-provenance` turns
them into a refusal that writes nothing, for a project where gate
integrity is an audit requirement rather than an operator's own
discipline. The likeliest finding is an accident, not an attack: scoring
a three-day-old manifest and ratcheting a claim about code that has since
moved.

Not done, deliberately: nothing here changes what happens when the same
evidence is scored repeatedly and the best draw is ratcheted. Recording
the best of N is a property of the gate ratchet — `update_gates` advances
a peak when the score is at or above it — and not of a rubric's `trials`,
which is a dimension of the evidence contract (the number of supplied
manifests a requirement must hold in) that neither `auto` nor `judge`
exercises, since both hand the judge exactly one run. Aggregating across
repeated scorings is a change to gate semantics and wants the variance
measurement this command makes possible before a rule is picked.

## [0.23.0] - 2026-11-27

### Added

darkroom has a face. The brand marks live in `assets/brand/` — symbol,
reversed symbol, wordmark, horizontal lockup and app icon — and two surfaces
use them.

The README opens with the lockup, by absolute URL and as a PNG rather than
the SVG beside it: this file is also the PyPI project page, where a relative
path resolves against pypi.org and PyPI's renderer is strict about SVG. A
logo that silently vanishes on the page most people see is worse than no
logo.

`darkroom gallery` puts the mark in its header, inlined rather than linked. A
gallery is one self-contained file an operator opens out of a run directory,
often with no network and sometimes after the run has been moved; anything
fetched is a broken image in exactly those conditions. Its gradient ids are
namespaced so they cannot collide with whatever the page grows later, and the
header now sits on the brand's near-black.

A scenario's evidence stacks rather than flowing. The strip was a wrapping
row, which reads as a filmstrip: it flatters a run of screenshots and
misrepresents everything else, because the items of a scenario are a sequence
somebody follows in order and side by side they read as alternatives. One per
row, and each figure may now be 720px rather than 320px — wide enough that a
screenshot of a table is legible instead of being a thumbnail of one.

A drive can run every step. `darkroom drive --all-steps` keeps going after a
failure and reports every unmet expectation instead of stopping at the first;
`auto` always does, via `DARKROOM_ALL_STEPS`.

What is demonstrated: a five-step exposure whose second step fails reports
three passes, one failure and one skip, where it previously reported one pass
and one failure and stopped. Two assertions that were passing the whole time
were invisible.

The reason for it is an argument rather than a measurement, and worth stating
as one. Halting bounds what a run can observe, so a builder learns at most
one unmet expectation per iteration and a score reflects how far the drive
got rather than how much behavior exists — which makes a flat trajectory and
a genuinely stuck builder look alike. Whether this changes how campaigns
actually converge has not been measured yet.

Steps whose dependencies the failure destroyed are reported as **skipped**
rather than failed, with the cause named: a step needing a value the failed
step was meant to save, or a browser step after a failed navigation. A
cascade of consequences presented as separate defects is worse than silence,
because a builder spends an iteration on symptoms. The next successful `goto`
clears a lost page; an author can declare what the engine cannot infer with
`requires = ["step_name"]`.

Green is unchanged: it still requires every step to have passed, and a
skipped step is not a pass. This alters what is reported, never what gates.

An exposure that must not be continued — destructive steps whose cascade
misleads, an external service that would be hammered — says so itself with
`halt_on_failure = true`. That lives on the exposure rather than in operator
config because whether continuing is safe is a property of the exam, not of
who is running it.

### Changed

A scenario's tenant-side half has a name: the **brief** — the spec and
the surfaces, both under `scenarios/`. It is the counterpart to the proof,
and it exists so the sealing boundary fits in one line: *the brief is in
the tenant, the proof is in the home.* The builder reads the brief and
never sees the proof. Deliberately no collective noun for all four files:
a single word for the set would invite "edit the ⟨word⟩" when the whole
discipline is that each hat edits its own file. Documentation only — no
schema, format, or API change.

Every mainline merge now publishes to Test PyPI, and a tag publishes to
both indexes. The release workflow ran on tags alone, so the path a release
takes was exercised for the first time by the release itself — the part
that fails is the part nobody has run. A dev version from `main` costs
nothing and proves the OIDC registration, the build, and the upload while
there is still time to fix them.

## [0.22.0] - 2026-10-12

### Changed

The loop speaks one language. The iteration action
`rolled-back-and-built` is now `reprinted-from-best`, the policy
`rollback_on_regression` is `reprint_on_regression`, the flag
`--no-rollback` is `--no-reprint`, and a checkpointer reprints rather
than rolls back. In the darkroom you keep the best print and its
settings; a worse one is discarded and you go back to what worked.
`converged` and `built` were already neutral; this was the last term
borrowed from databases. **Dossier schema 1.1 → 1.2**: the action's
value changed, and a consumer SHOULD accept the former spelling for
one release.

A body of work is a **roll**, not a slice — a roll holds exposures, is
shot as one body of work, and is developed together, and the unit
below it was already called an exposure.

### Added

`[browser] push`: the Push API the exam supplies, as `webauthn = true`
supplies the authenticator. A tenant that notifies could not be driven
end to end before — the page asks the browser to subscribe, the
browser wants a real push service, and a headless Chromium in an exam
has none, so every scenario about the control's states died at the
first click. The only alternative was a flag in the product that faked
a subscription under exam posture: a permanent hazard in production
code, plus one more absence to prove. Now the session installs a stub
before any page script, over `serviceWorker.register`,
`pushManager.subscribe` / `getSubscription` / `permissionState`,
the subscription's `endpoint` / `getKey` / `toJSON` / `unsubscribe`,
and `Notification` — state outliving the document as a real profile's
does, so a reload reads the subscription back. `push = { permission =
"denied" | "default" }` makes `subscribe()` reject the way a browser
does, so "this device has refused" and "the prompt went unanswered"
are reachable states. The keypair is real (P-256, the curve RFC 8291
encryption is defined over): the page gets the public point and a
16-byte auth secret, and the drive context gets `{push.endpoint}`,
`{push.p256dh}`, `{push.auth}`, and `{push.private}` — the private
half published on purpose, so a `command` step can open what the
tenant's server posted to a collector and assert that the body names
nothing it shouldn't. The endpoint interpolates drive values, so it
can address a declared service. Resolving the option needs the
`crypto` extra. **Drive-scripts schema 1.7 → 1.8.** The option
delivers no notification and shows none; that a real browser reaches a
real push service stays a manual check beside a gate. The relay
example grew a `/telling` page and two proofs for the browser-side
contract (`telling_can_be_turned_on`, `a_phone_that_refused_says_so`).

`docs/rolls.md`: how a roll travels from a ticket to a gated
behavior — the four hats and the file each writes, the chain from
interview through author and converge to the closing regression, the
rules that bite at each hand-off, and the two questions a tenant must
answer before authoring (whether the exam needs infrastructure the
product lacks, and which claims no exposure can witness at all, which
belong beside a gate as manual checks rather than inside a rubric).
The README listed four skills and shipped five since 0.20; it now
lists `darkroom-author` and points at the new page.

## [0.21.1] - 2026-10-09

### Added

`darkroom audit --redundant`: a report of which scenarios reach no
published surface another already reaches — candidates first, each
with the scenario(s) whose reach contains its own, every entry with
its rubric's criterion count and points so a scenario that alone
proves a refusal on a shared surface stays visible. A report, never a
verdict; nothing is retired.

`darkroom status` reads the newest run's harness log and reports the
run under `## last run`: how many scenarios went green and the
selection the run was made with (`all`, or the flags), so a partial
run is never mistaken for the full gate.

### Fixed

Once the exam has moved operator-side, `auto` refuses one that lives
inside the tenant — proofs under the tenant root, whether the project's
home resolves there or the test command names them with `--drives` —
naming the path and the home they belong in; the quickstart's free
stages, which keep the exam in the tenant on purpose, are untouched. The pre-0.20 drives-in-tenant check went with its layout in
0.21.0; this is its equivalent for proofs. `expose` is unaffected, so
an in-tree example still runs.

A run can be narrowed to what a slice affects. `darkroom expose --tag
<name>` keeps the proofs whose new `tags` key carries the name;
`--touching <address>` keeps the proofs whose own steps reach a surface
written the way a `.surfaces` entry is written, by the audit's own
matching rules (a selector narrowed to a state is the element
published, a placeholder path matches the concrete paths, a command
matches by its words; backdrop steps never count). Both repeat; given
together, or with `--scenario`, they intersect. The harness log opens
with `selection: <flags>` or `selection: all`, the command prints it,
the contract is scoped to the proofs selected, and `darkroom audit`
takes the same flags — so a partial run is never mistaken for the
gate. Gates are untouched by any expose. On the first tenant,
an address on the ledger page selects nine of seventy-six scenarios and
runs them in 1 min 44 s with three workers on the warm pool.

## [0.21.0] - 2026-10-09

### Added

`darkroom expose --workers N` (or `[evidence] workers = N`; the flag
wins) runs scenarios side by side in N worker processes. Scenarios
were always hermetic — a fresh server, services, browser and port each
— so the pool changes nothing but the clock: one run directory, one
manifest with bundles in proof order, one harness log in that order;
a worker that fails is a failed scenario, never a lost run. Scenarios
are scheduled longest-first from the newest earlier run's timings, and
each worker draws ports from its own band so two can never collide.
Measured on the first tenant's 76-scenario suite: 72 minutes serial,
29 minutes with three workers on a four-core container VM, the same
verdicts both ways (one scenario red once in each, green alone). A
serve template under a pool must not name a fixed shared path; name it
with `{port}`.

A tenant's `[[environment.services]]` now start **once per run** and
hand every scenario a namespace of its own instead of a container of
its own. A service that declares `fresh = "database"` gives each
scenario a database created before it and dropped after it (by `psql`
inside the container — the engine gains no client), reaching the serve
template, `[serve.env]` and the exposure's own steps as
`{name.database}`; `fresh = "name"` gives each a unique token,
`{name.name}`, for an app that names its own bucket; a service that
declares neither is shared as-is. A Postgres image with no `command`
of its own runs with durability off, since an exam's database never
has to survive a crash. A scenario that stops or starts a service, or
declares `[environment] fresh_services = true`, keeps services of its
own. Measured on the first tenant's 76-scenario suite, three workers:
29 minutes with a container per scenario, **6 minutes 21 seconds** on
the pool, the same 75/76 verdicts — and the one red was the pool
earning its keep: an in-place restart step re-booted the app without
the scenario's bucket name, a defect the per-scenario store had hidden.
A single worker on the pool: 10 minutes 36 seconds, 76/76 — against 72 minutes serial before 0.21.

### Removed

The pre-0.20 exam layout — `drives/<scenario>.drive.toml` beside
rubrics sealed from the tenant into `vault/*.rubric.toml` — is no
longer read. Proofs are the only exam: `proofs/<scenario>/` holding
`exposure.toml` and `rubric.toml`, backdrops beside them, the contract
derived at run time. Gone with it: `drives/` discovery, the `.drive.toml`
branch in the engine and the audit, `[scenarios] rubric_glob` and the
vault's seal-from-tenant path (`darkroom vault seal` validates proofs
in place; a secret-manager backend receives each proof's rubric half),
the `vault move` alias, preflight's older-layout pairing, and the loop's
drives-in-tenant check. A home still on the old pair is refused by name
— every command but `darkroom migrate` answers "run `darkroom migrate`"
— and `migrate` remains the one door in, reading the pair and writing
proof folders. An explicit `--vault` now reads the project's proofs and
backdrops from the home, the same as the configured backend does.

## [0.20.5] - 2026-10-08

### Added

A `backdrops.toml` beside the proofs a `--drives` directory holds wins
over the operator home's — for the run, the derived contract and the
expose command alike — so an in-tree example or a slice carried in a
directory brings its own setup.

### Changed

darkroom never uses a tenant's name or domain language. The author
skill's example proof, its backdrop naming and before/after rubric
sentence, the converge skill's one aside, the backdrops and surfaces
docstrings, the proofs spec's backdrop example and three earlier
changelog lines spoke in the first tenant's words; every example now
speaks in the relay example's vocabulary — notes, tokens, archive, the
notes page and its form. The skills ship in the wheel, which is why
this is a release rather than a note.

The relay example grows to publish every surface those examples cite
(#106): state attributes on the page (`main[data-note-state]`), the
list items (`#notes li[data-archived]`, `data-gone-reason`) and the
Save control (`#save[data-state]`); read-once notes that answer `410`
with a reason at every door; a `token_in_hand` backdrop that
`deletion_guarded` is posed against; and an exam-only bridge
(`RELAY_OPEN_DELETE`) held at its production value by
`[serve.defaults]`. Two scenarios join the slate (`read_once_note`,
`archived_note_shows_its_state`); `notes_page` witnesses the empty
state and the ready control (rubric v2).

## [0.20.4] - 2026-10-07

### Fixed

The converge skill now says what a first campaign on a new feature is
for: a publication to align to, not a gate — read exhaustion at zero
for the `.surfaces` it produced, realign, relaunch.

Four audit-precision defects, all surfaced by the first scenario posed
against a backdrop:

- **A backdrop's surfaces belong to the scenario that owns it.** Steps
  a backdrop contributes are marked on expansion and left out of the
  posing scenario's cross-check; the founding's `/setup` no longer
  shows as unpublished on every scenario posed against the founding backdrop.
- **A run-time path is not addressable.** A `goto`/`http` whose whole
  path is a saved value (`{base_url}{request_link}`) names nothing the
  audit can check and is skipped; the route that minted the value was
  already touched.
- **Attribute values never decide a selector match.** The publication
  names the attribute (`#approve[data-partner]`); the exposure
  narrows to its value; they are one surface.
- **A published command's placeholders match the words run.** `ID=…`
  matches `ID=acme`, `…`/`*` match any word, and quoted words
  (`NAME='Acme Bank'`) are one word.

## [0.20.3] - 2026-10-06

### Added

- **The `darkroom-author` skill**: authoring or repairing a proof in
  the 0.20 shape — the rubric under product's hat, the exposure under
  QA's, posed against backdrops, bound to the published surfaces — and
  the discipline for bringing a migrated corpus up to style: backdrop
  extraction (name for the state left, lift verbatim, no witness in a
  backdrop, prove nothing moved) and rubric rewrites in product's
  words (keep thresholds, drop step names and codes, `version` stays
  unless the schema moved). Five skills ship with the engine.

### Fixed

- **A shell-script command step is not a command surface.** A `command`
  whose `cmd` carries pipes, heredocs, `;`, `&&`, `nohup`, `pkill`, or
  a newline is QA's harness (a stub server, a restart), not something
  the build exposes; `darkroom surfaces --merge` had published one
  tenant's 40-line Stripe stub as a command.
- **Preflight knows the proofs derive the contract.** `no-contract`
  fired on every tenant that had retired its declared file; it now
  fires only when there are no proofs in the home either.

## [0.20.2] - 2026-10-06

### Added

- **`darkroom surfaces [--merge] [--check] [--scenario]`**: a baseline
  publication for scenarios the builder has not touched — a
  `.surfaces` drafted from the addresses the scenario's exposure
  reaches on the current build (descriptions blank, the notes saying
  it is a draft), or with `--merge` the unpublished addresses added to
  an existing file, its lines kept verbatim. The audit then holds every
  exposure to something real instead of warning about the whole corpus;
  engineering describes and prunes as it goes.
- **`[evidence] keep_runs = N`**: after each drive the evidence run
  directories are pruned to the newest N, keeping any run a gate cites.
  Unset keeps everything, as before.
- **`darkroom status` names how the agents are billed.** The bundle
  carries `metering` (auth method, subscription, whether an API key is
  in the environment) and the report's last section is now *metered
  equivalent*: the CLI's `cost_usd` is the API list price of the tokens
  used, which is a charge only when the CLI runs on an API key; under a
  claude.ai login it is a reference figure drawn against the plan.
- **Preflight `container-runtime`** (info): names the colima docker
  host and the Ryuk socket override the engine will set.

### Changed

- **`darkroom audit` output has a shape**: findings grouped by scenario,
  each with its code, and a per-code tally after the totals.
- **`darkroom vault move`** is the name for moving a filesystem vault's
  rubrics to the configured backend; `vault migrate` still works.
- A rubric's `version` bumps for a change to its schema — criteria,
  ids, points, witnesses, trials, stated thresholds — never for a
  rewording (docs/spec/proofs.md).

### Fixed

- **Servers an exposure restarts itself no longer outlive the run.**
  After the process-group stop, whatever still listens on the
  scenario's port is swept — a `nohup uvicorn …` from a restart step
  lives outside the group the engine signals and left one pair behind
  every full run.
- **colima needs no incantation.** When the docker host is a colima
  socket and nothing has set `TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE`,
  the engine sets it to `/var/run/docker.sock` before the first
  container; without it Ryuk fails in seconds (`mkdir …/docker.sock:
  operation not supported`) and every service boot with it.

## [0.20.1] - 2026-10-06

### Fixed

- **The builder was never told to publish its surfaces.** The judge
  read them and the audit checked them, but the builder's prompt said
  nothing — so the first 0.20 slice converged with no `.surfaces`
  written. The builder's ground rules now say what the file is, its
  five sections and columns, when to create and amend it, and that
  its prose is for the people writing and judging the exam, never an
  argument for a score.
- **A selector narrowed to a state is the same surface.** The audit
  matched selectors by exact string, so `#notes li` published and
  `#notes li[data-archived="true"]` touched read as two
  surfaces. One extending the other at a selector boundary (`[`, `:`,
  a space, `>`) now matches in either direction; `#a` never matches
  `#ab`.
- **A command that probes the served app is not a command surface.**
  A `command` step whose `cmd` interpolates `{base_url}` (a `curl` of
  the landing, say) is QA reaching a route with a host tool; it is no
  longer cross-checked against `[commands]`.

## [0.20.0] - 2026-10-06

### Fixed

- The release build stamped itself `0.20.1.dev0`: a unit test wrote
  evidence under the repo root, those files had been committed, and
  CI's test run dirtied the tree before `uv build`. Unit tests now
  capture evidence under a temporary directory, `evidence/` is
  ignored, and the release workflow refuses to build a dirty tree.

### Added

- **Proofs** (`docs/spec/proofs.md`, format 1.0): the sealed exam as
  one folder per scenario — `~/.darkroom/projects/<name>/proofs/
  <scenario>/` holds `exposure.toml` (QA's steps, drive-scripts 1.7
  vocabulary unchanged) beside `rubric.toml` (product's criteria): one
  lifecycle, two authors, two files. A criterion's `witnesses` resolve
  against the exposure beside it and its evidence kinds derive from
  the steps it cites; `kind = "http"` and `feature_id` are defaults.
  The vault hands the judge the rubric half only (`list` by scenario,
  `read` renders criteria, never steps), on the filesystem and OpenBao
  backends alike, so judging code is untouched. The rubric's
  `description` is product's words; status codes, selectors, and
  step names belong to the exposure.
- **The `.surfaces` file**: engineering publishes the interface it
  chose for a scenario beside the spec — `scenarios/<name>.surfaces`,
  five columnar sections (`[routes]`, `[commands]`, `[pages]`,
  `[files]`, `[notes]`) — and `darkroom audit` binds every exposure to
  it both ways: `surface-unpublished` (warning: a step probes what the
  build never declared) and `surface-untouched` (info: published, not
  proven); a malformed file is `surfaces-malformed`. The judge's prompt
  carries the publication's addresses only — descriptions and notes
  are builder prose and never reach the judge. Audit
  findings now carry a `code`, and the audit reads the tenant's
  `spec_glob`. Specs stay plain Gherkin: no routes, no selectors, no
  `Build:` notes.
- **Manifest 2.1**: each scenario bundle may carry `provenance` — the
  exposure's `sha256` as run and the rubric's `version` — so a verdict
  names the exam it answered. 2.0 readers ignore it.
- **Screenshots as witnesses**: a criterion may cite a `screenshot`
  step; the picture is the record.
- **A proof folder may hold the exposure alone** while the exam is
  being written (the quickstart's stage 1): it runs and is verified
  structurally; sealing, auditing (`no-rubric`), judging, and contract
  derivation refuse it by name until `rubric.toml` arrives.
- **Derived contract and home-side gates.** With no `[evidence]
  contract` declared, the contract a run is verified against is
  derived from the proofs at run time (`drive`/`expose`, `auto`'s
  assessor); with no `[evidence] gates`, the ratchet lives at
  `~/.darkroom/projects/<name>/state/gates.json`. A tenant on proofs
  commits neither file. Declared paths still win.
- **Backdrops**: `~/.darkroom/projects/<name>/backdrops.toml` names
  step sequences an exposure is posed against (`backdrop = [...]`) —
  set before the sitting, reused across many, never the subject —
  expanded ahead of its own steps, names intact; collisions and
  unknown backdrops are load errors. Drive scripts may carry
  `backdrop` too. The rule that follows: a witness is never in the
  backdrop.
- **`[serve.defaults]`, `[serve.env]`, `[browser.defaults]`** in
  `darkroom.toml`: every exam's `[serve]`/`[browser]` starts from the
  project's defaults, and the engine sets the served process's
  environment from `[serve.env]` templates (`{port}`, serve vars,
  `{service.host}`/`{service.port}`) — a missing value fails boot by
  name.
- **`darkroom migrate [--check] [--force]`**: turns each drive +
  rubric pair in the home into a proof folder, dropping the
  restatements, renaming `include` to `backdrop`, carrying
  `version`/`trials`, reporting unpaired files, and printing the
  `[serve.defaults]` block for serve keys identical across ≥ 90% of
  the corpus (dropped from each exposure once darkroom.toml declares
  them). For every spec with a `Build:` note and no `.surfaces`, a
  draft `.surfaces` is written beside it — routes and selectors
  lifted, the prose kept under `[notes]`, descriptions left to
  engineering; the spec itself is never edited.
- **`darkroom expose`**: `darkroom drive` under the proof vocabulary.
  `darkroom preflight` pairs each spec with its proof folder in the
  home (`unpaired-spec`) before falling back to a tenant `rubric_glob`;
  `darkroom home init` lays down `proofs/` and names `backdrops.toml`.
- The example tenant (`examples/relay-service`) ships in the new
  shape: plain specs, a `.surfaces` beside each, proof folders in
  `proofs/` and `proofs-ui/`, no committed contract.

### Deprecated

- Drive scripts and vault rubrics as two files. Both keep working
  unchanged (a home without proofs is read exactly as before), and a
  home holding proofs ignores `drives/` and vault rubrics — the
  layouts never mix. `darkroom migrate` converts.
- Tenant-side `evidence-contract.toml` / `[evidence] contract` and
  `evidence-gates.json` / `[evidence] gates`: honored when declared,
  needed no longer.
- `feature_id` in rubrics and `kind = "http"` on steps: now defaults.
- `Build:` notes in specs: engineering's half in product's file;
  `darkroom migrate` drafts the `.surfaces` that replaces each.

## [0.19.7] - 2026-10-02

### Fixed

- 0.19.6's process-group stop raised `PermissionError` and took the
  whole drive down when the leader shell had already exited — a
  restart scenario kills its own server tree from a command step, and
  on macOS the vacated pgid can be recycled by a process the engine
  may not signal. The group is now signalled only while the leader
  lives, and both "no such group" and "not permitted" are tolerated.

## [0.19.6] - 2026-10-01

### Fixed

- **Every process-mode scenario leaked its app server.** `_Server`
  ran the serve command through `/bin/sh -c` and stopped it with
  `terminate()` — which reached the shell and nothing below it, so a
  `make serve` → `uv run` → server tree lived on as orphans. One
  operator's machine accumulated 252 exam servers in a day (4.8 GB
  resident, swap exhausted), which then showed up as boot failures,
  slow service readiness, and timing races in the suite. The server now
  starts in its own session and `stop()` signals the whole process
  group, SIGTERM then SIGKILL; a unit test spawns a three-generation
  tree and asserts the grandchild dies.

### Changed

- A declared service's `ready_path` wait allows 90s rather than 30s.
  The bound only ever costs time on failure, and a JVM object store on
  a loaded machine has taken a minute to serve its first request.

## [0.19.5] - 2026-09-30

### Added

- `[[environment.services]]` entries take a `ready_path`: after the
  declared port accepts a connection the engine also waits for an HTTP
  response at that path before booting the app. A JVM object store
  accepts TCP seconds before it serves; handed to the app on TCP alone,
  every bucket call in the app's boot window died with "connection
  closed", and seven converged scenarios went red in the same
  full-suite run — a race the single-scenario loops had been winning.

## [0.19.4] - 2026-09-30

### Fixed

- A browser expectation polled `page.content()` / `page.title()`
  unguarded; landing a poll between a navigation's start and commit —
  exactly what a click that redirects does — raised out of the probe
  and failed the step as "click failed: Page.content: Unable to
  retrieve content…". A raising probe now counts as not-yet within the
  bounded wait, and the witness reads the settled page. Found by a
  builder whose scenario failed the same step six runs running while
  the identical click, asserted with `selector_visible` alone, passed.

## [0.19.3] - 2026-09-30

### Added

- Save and expectation paths can index arrays: `$.items[0].id`,
  `$.receipts[-1].who` (drive-scripts 1.7). A list endpoint's newest
  entry was unreachable from a drive before — a builder proved it with
  the engine's own evaluator after a scenario stalled on it.

### Changed

- The server health window after boot is 30s, not 15s: an app that
  runs migrations at import against a service the engine only
  TCP-probed can take longer than that to answer on a loaded machine.

### Fixed

- **The exam could be left where the builder reads it.** The quickstart
  keeps `drives/` in the tenant through stage 3 and never said to move
  it; an adopter following it verbatim committed the exam beside the
  code. Stage 4 now has the move as its own step, `darkroom preflight`
  warns (`drives-in-tenant`) about drive scripts inside a tenant whose
  exam has moved operator-side — an `operator.toml` or sealed rubrics
  in the project's home — and `darkroom auto` refuses to start against
  one. Stages 1–3 are untouched: the free loop makes a home for its
  state, but seals nothing.
- **Vault tokens reached the agents.** Judge and builder subprocesses
  inherited the operator's whole environment, `BAO_TOKEN` /
  `VAULT_TOKEN` included — contrary to what the OpenBao backend
  promised. Agent invocations now run with those scrubbed
  (`agents.SCRUBBED_ENV`), so a role can only hold a vault token it
  was handed on purpose — and OpenBao's policies are the boundary: the
  quickstart now shows an operator policy that reads the rubric path
  and a builder policy that denies it, with the builder's own token
  passed in its invoke template. The agent CLI's own credential is
  passed through by design: the roles are the operator's agents and
  authenticate as such; the boundary is the exam, not the model.

## [0.19.2] - 2026-09-30

### Added

- The browser session's virtual authenticator now carries the WebAuthn
  **PRF extension** (CTAP 2.1 hmac-secret), so a passkey ceremony in a
  drive can yield per-salt secrets the way a real platform passkey
  does — the mechanism a tenant needs to derive encryption keys from
  the thumb rather than store them. On by default; `[browser] prf =
  false` models an authenticator without it, so the fallback road is
  examinable too (drive-scripts 1.6). Every existing passkey drive is
  unaffected: the extension only answers when a ceremony asks for it.
- `[[environment.services]]` entries take a `command` (array of
  strings) for images whose entrypoint wants arguments — an object
  store's `["server", "/data"]` beside the database. Applied in both
  process mode and container mode; absent, the image's own command
  runs as before.

## [0.19.1] - 2026-09-29

### Fixed

- Declared services' mapped addresses now reach the drive's steps as
  `{name.host}` / `{name.port}`, not only the serve command. A
  restart scenario re-boots the app in place from a command step and
  must hand it the same database the engine started; without the
  values it could not.

## [0.19.0] - 2026-09-29

### Added

- **Services in process mode**: an adapter's `[[environment.services]]`
  now apply when the app is process-booted, not only in container
  mode. Each scenario gets a fresh container per service (a Postgres
  per exam), its mapped address substituted into the serve command as
  `{name.host}` / `{name.port}`, a TCP probe on the declared port
  before the app boots, teardown with the server, and the image
  digests logged as the `environment` item. Needed by a tenant moving
  to Postgres whose exam must run on the same engine as production;
  the alternative — the Makefile launching its own container — has
  no teardown and is the bridge pattern again.

### Changed

- The converge skill's deploy stage gains the migration-safety rule
  (test a schema change against a copy of production's database
  before deploying; columns arrive by ALTER TABLE), reads the
  trajectory through `darkroom status`, and says where a service
  belongs (the adapter, never the Makefile).
- The roadmap records two deferred decisions under Beyond 1.0: a
  darkroom container image (built when hosted judging or an
  evaluator-provenance audit asks for it) and the native second
  implementation as `darkrm` (after the freeze, as the spec's
  conformance proof).

## [0.18.0] - 2026-09-28

### Added

- **`darkroom status`**: the present-tense read of loop state — the
  latest campaign per scenario (iteration numbering restarts at 1)
  with a conservative state (`converged`, `running`, `blocked`,
  `exhausted`, `stopped`), trajectory, best, escalation dials,
  failing criteria from the latest evaluation, the ratcheted gate,
  and campaign spend; plus the blocker brief attributed to the
  campaign it interrupted, the ticket queue in priority order, and
  project spend. `--format json` for consumers; `--stale-after` sets
  how long a quiet run still counts as running. The dossier is the
  record; this is the report.
- **`darkroom-status` skill**: the fourth packaged skill — a fixed
  report shape (headline, convergence, shipped state, queue, spend)
  whose numbers come only from `darkroom status`, with the two
  judgments the engine cannot make (blocker triage; shipped state as
  separate merged/released/deployed/live-verified claims) spelled out.
  Written after an operator report quoted a stale commit count from
  memory; the skill forbids exactly that.

### Fixed

- The plugin manifest said MIT; the project is Apache-2.0.

## [0.17.0] - 2026-09-28

### Added

- **Skills ship with the engine.** The three skills move into the
  package (`darkroom/skills/`, package data), so every wheel carries
  the skills that match its engine. `darkroom skills path` prints
  them; `darkroom skills install` links (or `--copy`) them into
  `~/.claude/skills`; **`darkroom skills check`** compares every
  installed copy — hand-installed or plugin-installed — against the
  packaged one by content hash and exits nonzero on drift. A stale
  copy of a skill was found steering an operator in the field; this
  makes that impossible to miss.
- **A Claude Code plugin and marketplace.** `src/darkroom` is a plugin
  (`.claude-plugin/plugin.json`) and the repo is a one-entry
  marketplace pinned to the release tag: `claude plugin marketplace
  add withtwoemms/darkroom`, then install `darkroom@darkroom` for
  `darkroom:interview`, `darkroom:converge`, `darkroom:chronicle`.
  Skills are version-locked to the engine by construction.
- **Release guards.** The release workflow refuses a tag whose
  plugin version or marketplace pin disagree with it, or whose
  SKILL.md names disagree with their folders, and refuses a wheel
  that does not carry the skills.
- **Redirects as evidence** (drive-scripts 1.5): `http` steps accept
  `follow_redirects = false`, so a 3xx is the response the transcript
  records — status and `Location` — and the new `location_contains`
  expectation witnesses where it pointed. Before, `urlopen` followed
  every redirect silently, so "a refused action routes to sign-in"
  could only be gated through the browser.
- **http steps as the browser's member** (drive-scripts 1.5): `session
  = "browser"` sends the scenario's browser-session cookies with the
  request, so an http step acts as whoever the browser signed in. A
  tenant in the field carried a test-only auth bridge in production
  code so exams could mint invites as a member; that bridge can now be
  retired.

### Changed

- The skills' canonical location is `src/darkroom/skills/` (was
  `skills/` at the repo root).
- The drive-scripts spec index said 1.3 while the spec was at 1.4; it
  now tracks the spec (1.5).

## [0.16.0] - 2026-09-27

### Added

- **Expectation witnesses** (drive-scripts 1.4): every step carrying
  an `expect` table now records what it checked and what it found as
  a `log` item named `<step>.expect` — `{expect, found, ok}`. An
  enforced check the judge could not see was not evidence: three
  field blockers in one tenant (a `data-state` checked but never
  logged, a landing exit asserted by a bare `goto`, a join flow's
  beats gated but invisible) were all this class, each costing an
  operator round-trip. A `goto` whose `expect` requires a selector is
  now a witness, not merely a gate. (A witness carries the expected
  value; a judge that greps evidence for expected text must scope to
  transcripts or read `found`/`ok` — the quickstart's judge now does,
  and the spec says why.)
- **Raw request bodies**: `http` steps accept `body` (a string, sent
  verbatim, no content type implied) beside `json`, so exact-bytes
  scenarios — a webhook's HMAC over the raw payload plus a signature
  header — can be exam-gated instead of verified out-of-band.
- **Witness citations in `darkroom audit`**: rubric criteria may name
  their witnesses (`witnesses = ["step_a", "step_b"]`); the audit
  verifies each cited step exists in the drive and can produce a
  resolved value (an `assert`, an `http`/`command` step, or any step
  with an `expect` table). Citing a bare `goto` fails at authoring
  time instead of at run three.

### Changed

- Rubric criteria gain the optional `witnesses` list (additive); the
  interview skill's example carries it, and `producible_kinds`
  counts a step's `expect` as `log` evidence.

## [0.15.0] - 2026-09-25

### Added

- `darkroom audit` — the witnessability lint: an operator-side static
  cross-check of every sealed rubric criterion's declared evidence
  kinds against what its scenario's drive script can actually produce
  (the step-kind → evidence-kind map, plus `record` → video). The
  costliest observed authoring defect — a criterion demanding
  evidence no step captures, discovered at run six instead of at
  writing time — becomes an authoring-time error; a rubric with no
  drive script is a warning. Exits nonzero on errors, for operator
  pre-campaign hygiene (#58)
- The blocker protocol: a builder that concludes the exam itself is
  defective raises `HARNESS-BLOCKER.md` at the project root — the
  loop detects it in the iteration's changed files, records it
  (`IterationRecord.blocker_raised`, a builder-log line, a console
  marker), and by default **pauses model escalation while it
  stands** (`[loop] pause_escalation_on_blocker`), since frontier
  spend cannot fix an operator-side defect. The builder template
  names the channel; role-hooks spec 1.0 → 1.1 specifies it; the
  dossier (schema 1.1) carries a `blocker` field per iteration.
  Field precedent: builders invented this channel unprompted, and
  were right each time (#59)

## [0.14.1] - 2026-09-24

### Fixed

- Bounded waiting (~5s) now covers `url_contains` and
  `title_contains` browser expectations, matching
  `body_contains`/`selector_visible` — a click whose page script
  navigates asynchronously (a passkey ceremony completing, a
  redirect after a fetch) no longer races the check. Found by the
  first tenant's founding ceremony, which exhausted a run on the
  race (#56)

## [0.14.0] - 2026-09-23

### Added

- Browser-session options (`[browser]` in drive scripts, spec 1.3):
  `viewport = { width, height }` for phone-width criteria, and
  `webauthn = true` attaching a CDP virtual authenticator (platform,
  user-verifying, presence auto-simulated) so passkey enrollment and
  assertion run headlessly — with `{base_url}` addressing the server
  as `localhost` in webauthn scenarios, since WebAuthn rejects IP
  origins. Browser expectations now wait (bounded, ~5s) for
  `body_contains`/`selector_visible`, so asynchronously-settling
  pages are assertable (#53)
- Literal-brace escapes in drive interpolation: `{{` and `}}`
  resolve to `{` and `}` after substitution, so shell fragments like
  curl's `%{http_code}` no longer collide with placeholders — found
  the hard way by a tenant exam that exhausted a run on the
  collision (#53)

## [0.13.0] - 2026-09-23

### Added

- Screencast recording for browser scenarios: `record = true` in a
  drive script records the whole scenario through Playwright's
  context recorder and registers the webm as one `video` evidence
  item (step `screencast`) at teardown — continuity evidence of the
  manipulation itself, opt-in because video fattens evidence dirs.
  Drive-script spec 1.1 → 1.2 (additive). The example UI slice now
  records, its contract requires the video, and CI uploads the
  example screencast as an actions artifact on every run (#51)

## [0.12.0] - 2026-09-22

### Added

- Browser steps in the drive vocabulary (`goto`, `click`, `fill`,
  `screenshot` — the `playwright` extra plus an installed chromium):
  one fresh browser session per scenario alongside the served app;
  actions captured as log evidence, screenshots through the existing
  producer (no new evidence kind); `expect` gains `title_contains`,
  `url_contains`, `body_contains`, and `selector_visible` over the
  live page; a browser failure is a judgeable step failure, never a
  crashed drive. CI runs the browser tests against real chromium.
  The exam engine reaches visual tenants (#47)
- Drive-script spec 1.0 → 1.1 (`docs/spec/drive-scripts.md`): the four
  browser step kinds and three browser expectation keys, additive per
  the shared versioning policy — the policy's first exercise. The
  example tenant grows a UI slice: a rendered notes page, a
  `notes_page` scenario (feature + rubric + browser drive script +
  its own contract), run against real chromium in CI (#48)
- `docs/quickstart.md`: the marked trail — four stages in ~15 minutes
  (first evidence, the exam, the convergence loop with shell hooks
  and zero spend, then real agents), each stage copy-paste runnable;
  stages 1–3 are executed verbatim by a CI integration test so the
  guide cannot silently rot. README links it up top (#49)

## [0.11.0] - 2026-09-22

### Added

- `docs/spec/`: format specifications independent of the Python
  implementation — scaffolding (conformance language, shared
  versioning policy, the trust-boundary map) plus the evidence-side
  pages: manifest (2.0, with the v1→v2 migration as the major-bump
  precedent), evidence contract (1.0, with the no-scoring-information
  invariant and scoping rules), and evaluation (1.0, with the
  strict/lenient loading disciplines and citation requirements) (#39)
- `docs/spec/`: the judgment-side pages — gates (1.0: peak records,
  the four check findings with the regression/stale-peak distinction
  as a conformance rule, ratchet-and-re-baseline update semantics) and
  tickets (1.0: the queue/locks/history layout, flat-frontmatter
  documents, exclusive-create claiming, disposition-append
  resolution) (#40)
- `docs/spec/`: the exam-side pages — drive scripts (1.0: the full
  step vocabulary with field tables, interpolation forms incl.
  `sign()`, expectation keys, fresh-environment-per-scenario and
  failure-stops-the-scenario semantics, the refuse-unknown-step-kinds
  rule) and the role hook contract (1.0: judge/builder placeholder
  sets, the missing-score-is-not-a-zero rule, the two harness
  diagnostics channels, boundary conformance rules) (#41)
- Usage metering for agent invocations (`darkroom.usage`): every
  judge/builder call appends one record — role, iteration, model,
  tokens, cost, duration — to `usage.jsonl` in operator-side loop
  state. The default invoke template gains `--output-format json` so
  the `claude` CLI reports usage structurally; custom templates that
  emit no parseable usage degrade to partial records (model +
  duration), and metering never fails a run. The raw material for the
  dossier's cost ledger (#42)
- `darkroom dossier` (`darkroom.dossier`): deterministic assembly of
  the cross-run record — iteration memory, per-criterion score
  trajectories, `auto:` checkpoint subjects, gate peaks, and the usage
  ledger with per-role totals — as one JSON bundle (schema 1.0, specced
  in `docs/spec/dossier.md`) or its Markdown rendering; `--scenario`
  scopes every section. Operator-facing only: the CLI refuses an
  output path inside the tenant. Usage records and builder-log entries
  now carry scenario attribution (additive fields) so cross-run spend
  and iterations attribute per scenario (#43)
- The chronicle skill (`skills/darkroom-chronicle/`): narrates a
  project's delivery from its dossier — progression as a story,
  collation of what the judge witnessed (sticking points with the
  check-the-exam recommendation, novelty callouts, the rubric-drift
  incomparability rule), spend accounting, and at most three
  actionable surfacings; every claim traceable to a dossier field,
  operator-facing only (#44)

### Fixed

- Dossier evaluation entries order chronologically under mixed
  UTC-offset timestamps (a string sort misordered them) — found by
  assembling the first tenant's real record (#44)
- Loop work files survive across invocations: each `auto` run now
  writes evaluations, feedback, prompts, and usage into its own
  `state/loop/<invocation>/` subdirectory instead of overwriting the
  previous run's files — evaluation history accrues instead of being
  a palimpsest of the last run. The dossier aggregates across
  invocation subdirectories and still reads the flat legacy layout
  (#45)

## [0.10.0] - 2026-09-22

### Added

- OpenBao / HashiCorp Vault backend for the rubric vault
  (`darkroom.vault_openbao`, behind the `vault` extra): KV v2 storage
  with token-gated reads (`BAO_TOKEN`/`VAULT_TOKEN` in the operator
  process only — agents never hold credentials) and rubric-version
  resolution by bounded newest-first walk of KV history; configured via
  `[vault] backend/url/mount/path` in operator config, with
  `build_vault` selecting the backend everywhere. `vault seal` writes to
  the configured backend; new `vault migrate` moves a filesystem vault
  into it, archiving local copies. CI runs the backend tests against a
  real `bao server -dev` (#36)
- Container environments (behind the `containers` extra, testcontainers):
  the adapter's `[environment]` declares run-me facts — `app_image`,
  `app_port`, a `build` command, `app_env` templates with `{serve-var}`
  and `{service.host}`/`{service.port}` substitution, and
  `[[environment.services]]` — while containment *policy* is operator
  authority: `[containers] mode = off | auto | required` (`required`
  makes containment a control a builder cannot disable by editing the
  adapter), flowing to the drive via `--containers`/`DARKROOM_CONTAINERS`.
  Container mode runs each scenario in fresh containers on a private
  network, records **image digests as evidence** (an `environment` log
  item per scenario), and closes the assess-time vector: builder-authored
  code no longer executes with the operator's UID and environment (#37)
- The `container` drive step kind (`action = stop|start|pause|unpause`
  on a declared service or the app) — failure-injection scenarios,
  captured as log evidence (#37)

## [0.9.2] - 2026-09-22

### Fixed

- `darkroom auto` checkpoints its own gate write on convergence, leaving
  a clean tree — previously the post-checkpoint `evidence-gates.json`
  update left the tenant dirty, so a following per-scenario run was
  refused by the clean-tree guard. Found by the first tenant's
  multi-scenario live slate (#34)

## [0.9.1] - 2026-09-22

### Fixed

- Scenario-scoped runs verify against a scenario-scoped contract:
  `darkroom drive --scenario X` and the loop's assessor no longer fail
  verification for scenarios the run deliberately did not attempt —
  previously making per-scenario `darkroom auto` convergence impossible
  under a multi-scenario contract. Found by the first tenant dry run (#32)

## [0.9.0] - 2026-09-21

### Added

- The intent interview as a Claude Code skill
  (`skills/darkroom-interview/`): charter elicitation, scenario
  enumeration with negative space, threshold interviews (declined
  answers become low-confidence criteria, never silent guesses), rubric
  drafting under the capturable-evidence rule, a gaming self-audit
  before presentation, full artifact writing, and mechanical validation
  via `darkroom preflight`; README documents installation (#25)
- The darkroom home (`darkroom.homedir`): `~/.darkroom` (override:
  `DARKROOM_HOME`), mode 700, partitioned per project by the adapter's
  name — operator config, vault, drives, and loop state consolidated
  outside every builder-addressable path. `darkroom home init/path`;
  `vault seal`/`derive-contract` default their `--vault` to the home;
  agent mode auto-discovers `operator.toml` from the home and its
  missing `[vault]` path falls back to the home vault (#27)

- The drive engine (`darkroom.drive`): the exam as data — declarative
  per-scenario `.drive.toml` scripts executed against the system as a
  black box, a fresh server per scenario via the adapter's `serve`
  command with health-wait, every exchange captured through the existing
  producers into an ordinary evidence manifest. Step vocabulary: `http`
  (expect/save with dot-path extraction), `command`, `keygen` (Ed25519,
  via the new `crypto` extra), `sign(...)` interpolation, `assert`
  (captured as log evidence), `wait`. A failed expectation stops its
  scenario but keeps the evidence captured before it — a failing
  scenario is still judgeable (#28)

- `darkroom drive [--scenario] [--drives]` — the exam as a CLI: runs the
  drive scripts (defaulting to the project home's `drives/`), prints
  per-step results, and verifies the produced manifest against the
  contract in the same invocation; the adapter's `test` command can now
  simply be `darkroom drive`, wiring the loop to the external exam (#29)
- The harness diagnostics pipeline, restoring the source framework's
  builder-visible test log: drive writes `harness.log` beside the
  manifest (boot outcomes and per-step results — spec-level information,
  never criteria or scores); a scenario that cannot boot is a failed
  scenario, not a failed drive (later scenarios still run); the assessor
  captures the failing test command's output tail into its notes; the
  judge prompt gains `Harness notes:` and the builder prompt gains a
  `Harness diagnostics` section read from the latest run — so an empty
  repo bootstraps from feedback alone, no seeded skeleton required (#29)
- `examples/relay-service/` — a stdlib-only example tenant with specs,
  rubrics, a derived contract, and drive scripts; exercised green by CI (#29)

### Changed

- Loop state relocated from the tenant's `.darkroom/state` to the
  project's home, closing a leak where agent-mode judge evaluations
  (scores) were readable by the builder between iterations. Agent mode
  now ignores the tenant's advisory `[defaults] state`; explicit
  `--state` still wins everywhere (#27)

## [0.8.0] - 2026-09-20

### Added

- The rubric vault (`darkroom.vault`): `RubricVault` protocol (with a
  `version` read parameter reserved for secret-manager backends) and
  `FilesystemVault` — mode-700 storage outside builder-visible paths
  with every read appended to `audit.log`. `darkroom vault seal` moves
  rubrics out of the tenant tree (move, not copy: one authority);
  `darkroom vault derive-contract [--check]` regenerates the evidence
  contract from the rubrics' evidence declarations (rubric-as-root),
  demoting the tenant contract to a drift-checked cache (#21)
- Operator configuration (`darkroom.operator`): the authority-side file —
  judge/builder models, tool allowlists, invocation command templates,
  vault location, loop policy; no default location, explicitly never in
  the tenant repo (#22)
- Agent roles (`darkroom.agents`): `AgentJudge` (vaulted rubric +
  rendered evidence + escalating feedback instructions assembled into a
  prompt; honors the hook file contract) and `AgentBuilder` (feedback +
  iteration-memory tail; diagnostic instructions, model and tool
  escalation per the dials). Access asymmetry enforced in the
  constructed command: judge add-dirs never include tenant source,
  builder add-dirs never include the vault. Invocation is a swappable
  command template defaulting to the `claude` CLI;
  `darkroom auto --operator operator.toml` runs the loop fully
  agent-driven (#22)
- End-to-end agent-mode integration test: seal → derive-contract →
  `auto --operator` convergence with fake agents honoring the real
  prompt/file contract — vault reads audited, opacity structurally
  verified (no rubric anywhere in the tenant), gates ratcheted; README
  documents the loop in both modes (#23)

## [0.7.0] - 2026-09-20

### Added

- Convergence loop (`darkroom.loop`): the source framework's `make auto`
  as a testable state machine — stagnation accounting, the three
  escalation dials (diagnostic access, model escalation, judge feedback
  specificity), rollback-to-best-checkpoint, iteration memory in
  `builder-log.md`, clean-tree precondition, typed
  `ConvergenceResult`. Roles (assess/judge/build/checkpoint) are
  injected protocols; opacity is preserved by construction (the judge
  authors builder feedback; the loop never derives it from scores) (#18)
- Loop roles darkroom owns (`darkroom.roles`): `AdapterAssessor` (runs
  the adapter's test command, locates the newest run, verifies against
  the contract) and `GitCheckpointer` (checkpoints with
  `--allow-empty`, best-ref rollback without history rewrites, change
  listing) (#18)
- Shell-hook roles (`darkroom.hooks`): `CommandJudge` and
  `CommandBuilder` invoke operator-supplied commands under a documented
  file contract (`{manifest}`/`{evaluation_out}`/`{feedback_out}`;
  `{feedback}`/`{diagnostic}`/`{escalate_model}`) — the loop is runnable
  before built-in agent roles exist, and the contract is a public
  interface those roles will honor. A judge hook that writes no
  evaluation aborts the loop: a missing score is not a zero (#19)
- `darkroom auto --judge-cmd ... --build-cmd ...`: the convergence loop
  as a CLI — live per-iteration reporting, policy via flags (operator
  authority, never the tenant file), gates ratcheted automatically on
  convergence with the winning checkpoint as the retreat point (#19)

## [0.6.0] - 2026-09-20

### Added

- Project adapter (`darkroom.adapter`): `darkroom.toml` at the tenant
  root declaring run-me facts — commands with `{placeholder}`
  substitution, evidence/contract/gates paths, spec and rubric globs,
  advisory `[defaults]`. Carries the trust rule: the file is
  builder-writable, so judging/gating/loop authority never reads from it (#15)
- Preflight (`darkroom.preflight` + `darkroom preflight [--json]`): is
  the project wired for evidence-based delivery — adapter loads, a test
  command exists, spec glob resolves, specs pair with rubrics
  (normalized-stem matching), declared contract loads (#15)
- `darkroom run <command> [--scenario] [--seed] [--capture]`: execute an
  adapter command with substitution; `--capture` records the execution
  as command-transcript evidence (#15)
- Filesystem ticketing (`darkroom.tickets`), porting the source
  framework's `state/queue|locks|history` conventions: markdown tickets
  with flat frontmatter (yaml-compatible subset, no dependency),
  `O_CREAT|O_EXCL` claim locks with stale-age detection and `force`,
  dispositions appended on resolve; CLI `darkroom ticket
  new/list/resolve` with the state dir taken from the adapter's
  `[defaults]` (#16)

## [0.5.0] - 2026-09-19

### Added

- Evaluation score model (`darkroom.evaluation`): typed
  `Evaluation`/`ScenarioEvaluation`/`CriterionResult` with derived
  totals and 0-100 percentage, evidence citations as manifest item
  paths, and `rubric_version` provenance; strict JSON round-trip plus
  lenient `coerce_evaluation`/`normalize_percentage` absorbing observed
  LLM-judge drift (0-1 scales, `overall_score`/`pass_rate` synonyms,
  mapping-or-list criteria, string numbers) (#11)
- Judge renderers (`darkroom.render`): the consuming mirror of the
  producer protocol — `RenderedEvidence` (text + attachments),
  `JudgeRenderer` protocol dispatched on item kind via a registry, and
  built-ins covering all eight kinds; unknown kinds fall back to a
  descriptive line and broken evidence files render as stated defects
  rather than raising (#12)
- The contact sheet: `darkroom gallery <manifest> [--evaluation] [--embed]
  [-o]` renders a run as a single static HTML page — image strips with
  FAILURE flagging, playable videos, collapsible text evidence, and an
  optional score overlay (per-scenario badges, criterion verdicts linked
  to cited evidence, rubric-version chip). Relative media refs by
  default; `--embed` inlines data URIs for a shareable single file (#13)
- Peak gates (`darkroom.gates`): per-scenario high-water marks carrying
  run id (evidence), commit (retreat point), and rubric version — a
  version mismatch reports `stale-peak` (re-baseline), never
  `regression`. CLI: `darkroom gate check` (exit 1 on regression) and
  `darkroom gate update [--commit]` over a committed
  `evidence-gates.json` (#14)
- Run diffing (`darkroom.rundiff` and `darkroom diff <old> <new>`):
  scenario- and item-level changes between two manifests (#14)

## [0.4.0] - 2026-09-18

### Added

- Evidence contracts (`darkroom.contract`): TOML-declared per-scenario
  capture requirements — kinds, counts, named steps, and a `trials`
  dimension for run-series checking. Deliberately a pure projection of
  what a rubric's evidence declarations could generate (#9)
- Manifest verification (`darkroom.verify`): structural checks (paths
  resolve, files non-empty, manifests parse) plus contract satisfaction
  with typed findings; multi-manifest series supported (#9)
- `tomli` as a conditional dependency on Python 3.10 only (stdlib
  `tomllib` thereafter) (#9)
- First CLI, installed as `darkroom` and the terse alias `darkrm`:
  `verify <manifest…> [--contract] [--json]` (exit 1 on errors, 2 on
  usage problems; auto-discovers `evidence-contract.toml`) and
  `show <manifest>` for a human-readable run summary (#10)

## [0.3.0] - 2026-09-18

### Added

- `HTTPTranscriptProducer` (kind `http_transcript`): performs the request
  via stdlib urllib and captures the full exchange — status, headers,
  bodies (truncation-capped), duration, connection errors — with
  sensitive headers redacted by default; plus `EvidenceCapture.http()` (#8)

- First non-browser producers: `CommandTranscriptProducer` (runs the
  command itself — exit code, stdout/stderr with truncation caps,
  duration, timeout capture), `FileSnapshotProducer` (content copy with
  sha256 and guessed mime), and `DiffProducer` (unified diff with
  added/removed line counts) (#7)
- `EvidenceCapture.command()`, `.snapshot()`, and `.diff()` convenience
  methods; new kinds use the scenario-directory layout in both modes (#7)

- `VideoProducer` (kind `video`) filing finalized recordings into the run,
  plus `EvidenceCapture.video()` with a flat screencasts-directory
  fallback — the screencast directories finally have a producer (#6)
- Producers now populate `EvidenceItem.metadata`: screenshots record
  `full_page` and the viewport, element screenshots record the `selector`,
  videos record `size_bytes` (#6)

## [0.2.0] - 2026-09-18

### Added

- Pytest plugin, auto-loaded via the `pytest11` entry point: evidence-mode
  session hooks (`start_run`/`end_run` with manifest write), the
  `evidence` fixture named from the test node, full-page screenshot on
  failure for tests using a `page` fixture, and the `darkroom_project`
  ini option (#5)
- First integration tests, driving real pytest sessions via pytester (#5)

### Changed

- `darkroom.compat` documented as legacy-only; new projects use the
  plugin (#5)

## [0.1.0] - 2026-09-18

### Added

- Apache-2.0 `LICENSE` file (#1)
- Ruff configuration and lint fixes (#1)
- GitHub Actions CI: ruff lint + test matrix over Python 3.10–3.13 (#2)
- `ROADMAP.md` and design docs: vision, rubric lifecycle, generalization
  plan (#3)
- Tag-triggered release workflow publishing to PyPI via trusted
  publishing (#4)

### Changed

- Distribution renamed to `darkroom-ai` (the bare `darkroom` name is
  squatted on PyPI); the import name remains `darkroom` (#4)

### Fixed

- `test_v1_drops_scenario_file` asserted a tautology; it now verifies the
  v1 `scenario_file` field is dropped on load and never serialized (#1)
