# Delivering a roll

How one roll travels from a ticket to a gated behavior, which
skill owns which file, and what each hand-off must be true before the
next begins. The format specs say what each file *is*; this page says
who writes it, when, and what the next stage refuses to accept.

A **roll** is a set of scenarios shipped together: one product idea,
several behaviors, one closing regression. The word is the
photographer's: a roll holds exposures, is shot as one body of work,
and is developed together, and the unit below it is already called an
exposure.

## Who writes what

Four hats. On a small team one person wears several, which is fine;
what must not happen is one hat editing another's file to make a run
go green.

| hat | writes | never writes |
|-----|--------|--------------|
| product | `scenarios/<name>.feature`, `proofs/<name>/rubric.toml` | the exposure, the surfaces |
| engineering | the build, `scenarios/<name>.surfaces` | the rubric, the exposure |
| QA | `proofs/<name>/exposure.toml`, `backdrops.toml` | the rubric |
| review | the evaluation | everything else |

The spec is product's description of what must be true, in plain
Gherkin with no routes and no selectors: how a behavior is reached is
engineering's call. The `.surfaces` file is engineering's publication
of the addresses it chose. Together those two are the **brief** — the
tenant-side half of a scenario, and everything the builder may read.
The exposure drives those addresses and captures evidence. The rubric
says what a good record shows, in product's words. Together those two
are the **proof**, and the builder never sees either. The audit holds
the exposure and the publication to each other, both ways.

## The ordinary names for these

The four hats are the ordinary stages of delivery. What darkroom
compresses is the hand-offs between them — four roles, one loop — while
making the boundaries harder than a team usually keeps them.

| hat | the ordinary name |
|-----|-------------------|
| product | acceptance criteria, weighted |
| engineering | the build, and documenting the interface it chose |
| QA | test execution and evidence capture |
| review | acceptance sign-off |

Acceptance testing is the stage that splits in two here, and the split
is the point. Running the thing and deciding it is what was asked for
are separate acts: the exposure performs the steps and captures what
happened, and the review reads that record against criteria it cannot
see the build for. A step that certifies its own adequacy is not a
sign-off, which is why these are two hats and not one.

Three things the ordinary stages do not have.

**Acceptance is graded.** A scenario scores rather than passing, so a
criterion no assertion can express still carries points — and that is
usually where the value sits. A record can satisfy every machine claim
and still show something useless to a person; only the review hat can
say so, and it needs the points to say it with.

**It ratchets.** A gate records the best score a scenario has reached
and refuses a retreat from it, so acceptance once earned is structural
rather than a convention somebody remembers. Regression is not a policy
here; it is a refusal.

**The separation is a capability, not an agreement.** The builder cannot
read the rubric it is scored against because the vault is outside every
path it can address, and it cannot see the exposure for the same reason.
In an organization, separation of duties is a policy people can quietly
violate, and the usual violation is the author of the code adjusting the
test until it passes. Here there is nothing to adjust.

That last one is the property worth auditing, because it is the one that
can go soft without anyone editing a rule. A boundary held by
addressability fails quietly: something starts reading a tenant-side
file to decide an operator-side question, and nothing refuses, because
nothing was asked to. What the tenant's own config may do is report
work; what it may never do is narrow what is examined.

## The chain

```
ticket ──▶ interview ──▶ author ──▶ converge ──▶ status / chronicle
 charter    spec +        rubric     campaigns,   the standing
 rulings    scenarios     shape +    regression,  report; the
                          exposure   deploy       narrative
```

### 1. The ticket carries the charter

Before anything is authored, the ticket should hold what the product
is, who it serves, what it must never do, and **every ruling already
made, with its reason**. Conclusions without reasons rot: a later
reader cannot tell a deliberate constraint from an accident.

A ticket is ready for the interview when a reader who was not in the
conversation could answer "why this and not the obvious alternative?"
for each ruling.

### 2. The interview turns the charter into scenarios

`darkroom-interview`, product's hat. Enumerate the behaviors the
description implies, including the negative space it only implies:
authorisation failures, immutability after commitment, error
behavior. Interrogate every vague term into a threshold — *notified*
by what channel within what window; *fast* measured where. A term the
product declines to pin down becomes a criterion marked
`confidence = "low"` with few points: flagged, never silently guessed.

Output: one `.feature` per scenario. Nothing is ready for the next
stage while a threshold is still a feeling.

### 3. The author stage shapes the proof

`darkroom-author`. Rubric first, in product's words, with the witness
*names* it intends; then the exposure built to produce exactly those.
Writing the rubric first is the point: an exposure written first
produces whatever it happens to produce, and the rubric ends up
describing the exposure instead of the product.

Four rules bite here more than anywhere else, and each exists because
skipping it cost a real project real money:

- **A witness is never in a backdrop.** What a scenario proves lives
  in its own steps. The moment a rubric cites shared setup, every
  scenario posed against that backdrop depends on it, and one edit
  silently re-scores them all. A scenario that proves something about
  the setup itself must own those steps rather than pose against them.
- **Absence is witnessed positively.** "The field is gone" is not a
  selector that fails to appear; it is a state attribute that does, a
  count that resolves to zero, or a body an assert inspects.
- **Address only what is published.** Read the `.surfaces` first. On a
  new feature there is nothing to read yet, so the exposure is written
  to the spec's intent and the audit flags `surface-unpublished` until
  engineering publishes. That is expected, and it is also where the
  next stage's most expensive failure begins.
- **Machine surfaces, never display text.** Typography is the judge's
  business, from screenshots, and must never be able to break a gate.

The stage ends at two checks, both free: `darkroom audit` clean, and a
dry run whose only red steps are genuinely unbuilt ones. A red step
that *should* pass against the build as it exists is an authoring
defect, and fixing it costs nothing compared to discovering it inside
a campaign.

### 4. Converge runs it

`darkroom-converge`, one scenario at a time. Commit both repos first:
the loop refuses a dirty tenant rather than mix its checkpoints with
uncommitted work.

The home has no refusal of its own, because the loop does not commit
there — an uncommitted exposure costs nothing *during* a run and
everything after one, since a gate whose exam has no history cannot be
re-derived. `auto` warns at launch and again when it writes the gate,
and `darkroom status` reports what version control holds of the exam.
Put the home under version control once and neither fires again.

The pattern worth recognising on a scenario whose surfaces did not
exist yet: iteration 1 builds and publishes them, the judge scores
zero because the exposure's steps address shapes that were guessed,
and the next iterations are the builder bending its code toward those
guesses. **Stop and realign the exposure to what was published.** On
one measured roll, three such scenarios took five iterations each
where two would have done, and that accounted for most of the roll's
cost.

A `HARNESS-BLOCKER.md` means the builder believes the exam is wrong.
Read it in full. Often it is right, and the brief contains the fix.

What a converged campaign leaves behind is a branch of two commit
kinds. Each iteration is a checkpoint, marked `auto:` and named for the
scenario and the iteration — a journal of attempts, some of them
reprinted over. On top of them sits one closing commit, written in the
project's own commit style with no marker, carrying the final score and
the rubric it was scored against. That one is the branch's subject, and
turning it into a pull request is the operator's job, not the loop's:
the engine writes the scenario's `Feature:` line as product wrote it
and never tries to re-voice it, so a subject worth merging may still
want a verb.

Squashing is a choice with a cost. The checkpoints are the only record
of how many attempts a behavior took and which ones were reprinted
from; the dossier reads them, and the chronicle narrates from the
dossier. Squash and that history is the operator's to keep elsewhere or
to lose.

### 5. The roll closes, not the scenario

A scenario's gate is not the end. Close the roll with:

- `darkroom surfaces --merge`, then `darkroom audit` clean;
- the **full regression**, not the roll's own scenarios. A later
  campaign can change a surface an earlier campaign gated against, and
  nothing but the full suite will notice. On one measured roll the
  closing regression found four stale exams and one real product
  defect that a campaign had introduced four hours earlier;
- a red rerun alone before it is called a regression;
- deploy, then verify the live surface. A green gate and a live
  surface are two different claims.

Now that a full suite can cost minutes rather than an hour, running it
*between* campaigns within a roll is cheaper than discovering the
drift at the end.

## What a tenant must decide before authoring

Two questions have no home in any format spec, and both bite at the
author stage:

**Does the exam need infrastructure the product does not have?** A
scenario may need somewhere for a message to land, a clock it can
scale, a second service to observe. That is a tenant-side decision
(`[[environment.services]]`, `[serve.env]`, a seam the product reads)
and it belongs in the ticket, not in a surprise mid-exposure.

**Which claims can no exposure witness at all?** Some truths are
outside every driver: an operating-system notification arriving, an
install gesture a person performs, a signature over a byte sequence the
engine cannot reproduce. Decide these *before* writing criteria. A
criterion no record can prove is not a high bar, it is an unprovable
one, and the audit will refuse it. State the claim as a manual check
alongside the gate, the way a live-surface probe sits alongside a green
run, and let the rubric claim only what the record shows.

## The skills

Five ship inside the package, version-locked to the engine.

| skill | stage | owns |
|-------|-------|------|
| `darkroom-interview` | 2 | the charter and the specs |
| `darkroom-author` | 3 | the shape of the proof: rubric, then exposure |
| `darkroom-converge` | 4–5 | the run, the triage, the regression |
| `darkroom-status` | any | the standing report, every number from `darkroom status` |
| `darkroom-chronicle` | after | the narrative, from the dossier |

`darkroom-author` also runs over an existing corpus: extracting
backdrops from repeated openings, and rewriting migrated rubrics into
product's words.
