# Drive Scripts

**Format:** TOML · **Schema version:** 1.9 · **File:** the exposure of a
[proof](proofs.md), `proofs/<scenario>/exposure.toml`.

> **The standalone `.drive.toml` file is retired since darkroom 0.21.**
> Its step vocabulary lives on unchanged as the exposure of a proof,
> beside the `rubric.toml` that scores it; everything below — step
> kinds, fields, interpolation, expectations — versions here and
> applies to exposures verbatim, and an exposure may name
> `backdrop = [...]` (proofs.md). The only reader of a `.drive.toml`
> left is `darkroom migrate`, which turns each pre-0.20 pair into a
> proof folder.

## Purpose

An exposure (historically, a drive script) is the exam as data: a declarative step sequence that
drives the system under test as a black box over its real interfaces
(HTTP, CLI), capturing every exchange as ordinary evidence. The
engine executing it is a distributed package, the script is
operator-side data, and the tenant contains no harness — the examinee
cannot edit the exam.

## Trust position

Authored and held **operator-side**; the builder never reads drive
scripts. What the builder learns of the exam comes from two sanitized
channels: the scenario specs (which state the behaviors) and the
harness log (step names and failure details — see
[role-hooks.md](role-hooks.md)). Step names and failure details are
spec-level information; a script whose step names or details would
reveal criteria or scoring is misauthored.

## Document shape

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `scenario` | string | yes | the scenario this script exercises |
| `[serve]` | table | no | variables substituted into the adapter's serve command / container env |
| `record` *(1.2)* | boolean (default false) | no | browser scenarios only: record a screencast of the whole scenario, registered as one `video` evidence item (step `screencast`) at teardown |
| `[browser]` *(1.3)* | table | no | browser-session options: `viewport = { width, height }` sizes the page (phone-width criteria); `webauthn = true` attaches a virtual authenticator (platform, user-verifying, presence auto-simulated) so passkey flows run headlessly — the scenario's `{base_url}` then addresses the server as `localhost`, since WebAuthn rejects IP origins; `prf` *(1.6, default true)* gives that authenticator the WebAuthn PRF extension so a ceremony can return per-salt secrets, and `prf = false` models an authenticator without it; `push` *(1.8)* stubs the Push API (below) |
| `[[step]]` | array of tables | yes | the steps, executed in order |

Every step carries:

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `name` | string | no (default: the kind) | step name; becomes the evidence item's `step` |
| `kind` | string | no (default `"http"`) | one of the step kinds below |

## Step kinds

### `http`

Performs a request against the system under test; the full exchange
is captured as `http_transcript` evidence.

| Field | Type | Meaning |
|-------|------|---------|
| `url` | string (interpolated) | request URL; `{base_url}` is the booted server |
| `method` | string (default `GET`) | HTTP method |
| `headers` | table (interpolated) | request headers |
| `json` | any (interpolated) | JSON request body; sets `Content-Type: application/json` unless given |
| `body` *(1.4)* | string (interpolated) | raw request body, sent verbatim with no content type implied — for exact-bytes scenarios (a webhook's HMAC over the payload); mutually exclusive with `json` |
| `follow_redirects` *(1.5)* | bool (default `true`) | when `false`, a 3xx is the response the step records — its status and `Location` header — rather than what following it led to; the transcript's `request.follow_redirects` records the choice |
| `session` *(1.5)* | `"browser"` | send the scenario's browser-session cookies for this URL (an explicit `Cookie` header wins), so the request acts as whoever the browser signed in; the scenario then gets a browser session even without browser steps |
| `save` | table var → path | extract values from the JSON response body: paths use `$.field.sub` form; a segment may index an array, `$.items[0].id` or `$.receipts[-1].who` *(1.7)* |
| `expect` | table (interpolated) | expectations (below) |

`session = "browser"` is one-way: the browser's cookies reach the
request, but the response's `Set-Cookie` does not reach the browser.
Before 1.5 an exam that needed to act as a signed-in member from an
http step needed a tenant-side bridge (a header the app honored only
under a test flag) — auth machinery in production code for the exam's
benefit. Now the exam signs in through the browser like a person
does, and the http step borrows that identity.

### `command`

Runs a command via the command-transcript producer.

| Field | Type | Meaning |
|-------|------|---------|
| `argv` | array of strings (interpolated) | exec form |
| `cmd` | string (interpolated) | shell form (`sh -c`); one of `argv`/`cmd` is required |
| `expect` | table | expectations (below) |

### `keygen`

Generates Ed25519 key pairs (requires the `crypto` extra). No
evidence item; populates the interpolation context.

| Field | Type | Meaning |
|-------|------|---------|
| `names` | array of strings | for each `n`: `{keys.n.public}` (base64 raw public key) becomes available, and `sign(keys.n, ...)` can sign with the private key, which never leaves the engine |

### `assert`

Evaluates a simple comparison over interpolated values; captured as
`log` evidence recording the expression, its resolution, and the
outcome.

| Field | Type | Meaning |
|-------|------|---------|
| `that` | string (interpolated) | exactly one `==` or `!=` between two values; surrounding whitespace is trimmed |

### `wait`

| Field | Type | Meaning |
|-------|------|---------|
| `seconds` | number (default 1) | sleep |

### `container`

Container mode only: failure injection against a running scenario
environment; captured as `log` evidence.

| Field | Type | Meaning |
|-------|------|---------|
| `action` | string | `stop`, `start`, `pause`, or `unpause` |
| `service` | string | a declared service name, or `app` |

### Browser steps *(since 1.1)*

`goto`, `click`, `fill`, and `screenshot` drive a real browser
(engines need the Playwright extra and an installed chromium). A
scenario containing any browser step gets **one fresh browser
session** for its duration, booted alongside the served system —
the visual counterpart of the fresh-environment rule. Actions are
captured as `log` evidence; screenshots as `screenshot` evidence via
the ordinary producer, so browser steps introduce **no new evidence
kind**.

`goto`:

| Field | Type | Meaning |
|-------|------|---------|
| `url` | string (interpolated) | page to navigate to |

`click`:

| Field | Type | Meaning |
|-------|------|---------|
| `selector` | string (interpolated) | element to click |

`fill`:

| Field | Type | Meaning |
|-------|------|---------|
| `fields` | table selector → value (both interpolated) | form fields to fill, in order |

`screenshot`:

| Field | Type | Meaning |
|-------|------|---------|
| `full_page` | boolean (default false) | capture the full page rather than the viewport |

A browser-level failure (timeout, missing selector, navigation
error) is an ordinary step failure — the scenario stops, its
evidence is kept.

### The push stub *(since 1.8)*

A tenant that notifies cannot be driven otherwise: turning
notifications on means the page asks the browser to subscribe, and
the browser hands that to a real push service, of which a headless
browser in an exam has none. The alternative a tenant reaches for is
a flag in the product that fakes a subscription under exam posture —
a permanent hazard in production code, and one more absence to prove.
So the **exam** supplies the missing platform piece, exactly as
`webauthn = true` supplies the authenticator.

```toml
[browser]
push = { endpoint = "http://{collector.host}:{collector.port}/push/one", permission = "granted" }
```

| Field | Type | Meaning |
|-------|------|---------|
| `push` | `true`, or a table | `true` takes the defaults; a table may carry `endpoint` and `permission` |
| `endpoint` | string (interpolated) | the address the subscription carries. Interpolates the usual drive values, so it can address a declared service — the engine's own collector. Default: a per-session URL under `https://push.darkroom.invalid/`, a reserved TLD that can reach nothing |
| `permission` | `"granted"` (default), `"denied"`, `"default"` | what `Notification.permission` reads and what `requestPermission()` answers. Anything but `granted` makes `subscribe()` reject with a `NotAllowedError`, the way a browser does — so "this device has refused" and "the prompt went unanswered" are reachable states |

The session installs an init script before any page script on every
document, stubbing what a notifying page reaches for:
`navigator.serviceWorker.register` (which still fetches the tenant's
own worker file, and still fails if it is not served) resolving to a
registration whose `pushManager` answers `subscribe`,
`getSubscription`, and `permissionState`; a subscription carrying
`endpoint`, `getKey("p256dh")`, `getKey("auth")`, `toJSON()`, and
`unsubscribe()`; `Notification` and `navigator.permissions.query`
answering the configured permission, each in its own vocabulary —
`Notification.permission` reads `"default"` where `permissionState()`
and the Permissions API read `"prompt"`. The state outlives the document,
as a real profile's does: a reload reads the subscription back, and
after `unsubscribe()` finds nothing.

The keypair is real — P-256, the curve RFC 8291 payload encryption is
defined over. The public point and a 16-byte auth secret are what the
page receives, so they travel to the tenant's server exactly as a
browser's would. Four values reach the interpolation context:

| Placeholder | Meaning |
|-------------|---------|
| `{push.endpoint}` | the configured endpoint, resolved |
| `{push.p256dh}` | the subscription's public point, base64url (65 bytes) |
| `{push.auth}` | the subscription's auth secret, base64url (16 bytes) |
| `{push.private}` | the private scalar, base64url (32 bytes, big-endian) |

`{push.private}` is published on purpose, and is the one exception to
the rule that private keys stay inside the engine (`keygen`'s do).
Its point is that a `command` step can **decrypt what the tenant's
server posted to a collector** and assert on the plaintext — without
it the payload is opaque, and the most important criterion a notifying
tenant has, that the body names nothing it shouldn't, is unprovable.
It is the exam's own ear, never a tenant secret; an exposure that
passes it to a shell command puts it in that command's transcript,
which is ordinary evidence an operator holds.

What the option does **not** do: deliver a notification, show one, or
prove a real browser ever reached a real push service. Those stay
outside every driver and belong beside a gate as manual checks. It
makes the tenant's half driveable — the control, the subscription
record, the send, the payload, and the dropping of an address.

Resolving the option needs the `crypto` extra; a scenario declaring
`push` without it fails with that instruction.

## Interpolation

String values marked *interpolated* substitute, at execution time:

- `{base_url}` — the booted server's origin;
- `{name}` — any value placed by a `save` extraction or the serve
  table's substitutions;
- `{keys.<n>.public}` — a generated public key;
- `{sign(keys.<n>, <var>)}` — the base64 Ed25519 signature of
  variable `<var>`'s value under key `<n>`;
- `{push.endpoint}` / `{push.p256dh}` / `{push.auth}` /
  `{push.private}` *(1.8)* — the push stub's subscription, when the
  `[browser]` table declares `push`.

An unknown placeholder is an error, not empty text. *(1.3)* `{{`
and `}}` are literal-brace escapes — shell fragments like curl's
`%{http_code}` are written `%{{http_code}}` and resolve to literal
braces after substitution. `expect` tables
are interpolated like any other value, so expectations can reference
saved values.

## Expectations

An `expect` table may check:

| Key | Applies to | Meaning |
|-----|-----------|---------|
| `status` | http, goto | exact response status |
| `status_in` | http | status is one of the listed values |
| `exit_code` | command | exact exit code |
| `body_contains` | http, command, browser steps | substring of the response body, stdout, or live page content |
| `title_contains` *(1.1)* | browser steps | substring of the page title |
| `url_contains` *(1.1)* | browser steps | substring of the current page URL |
| `selector_visible` *(1.1)* | browser steps | the selector resolves to a visible element |
| `location_contains` *(1.5)* | http | substring of the response's `Location` header — the witness for a redirect's target (pair with `follow_redirects = false`; a followed redirect has no `Location` left to check) |
| `no_page_overflow` *(1.9)* | browser steps | `document.documentElement.scrollWidth <= window.innerWidth + 1` |
| `within_viewport` *(1.9)* | browser steps | every element matching the selector lies inside the viewport's width and the document's height |
| `nothing_clipped` *(1.9)* | browser steps | every element matching the selector lies inside the padding box of its nearest clipping ancestor |
| `no_overlap` *(1.9)* | browser steps | no two elements matching the selector intersect by more than 1px on both axes |

### Geometric expectations *(since 1.9)*

The four keys above assert **where** things are; every other key
asserts what the page *says*. The distinction is the point: overlap is
a fact, legibility is a judgment. A button rendered on top of a
heading passes `selector_visible` and `body_contains` and every other
content check, so a gate can be green on a page that is visibly
broken; the harness already has the page open in a real browser and
can measure instead.

They are **opt-in per step** and **browser-only** (`goto`, `click`,
`fill`, `screenshot`): geometry needs a live page. On an `http` or
`command` step the engine refuses the step rather than ignoring the
key — a quietly skipped expectation is a vacuous pass — and
`darkroom audit` reports the same mistake statically, as
`geometry-off-page`, before a run is spent on it.

Each check carries a **1px tolerance** throughout, so subpixel layout
rounding is not a defect. Exact semantics:

- **`no_page_overflow = true`** — `scrollWidth <= innerWidth + 1` on
  the document element. The weakest of the four and worth having
  because it is free: flex and grid shrink rather than overflow, so a
  page can be badly broken with nothing here to see.
  (`no_page_overflow = false` asks for nothing.)
- **`within_viewport = "<selector>"`** — every matching element's
  border box satisfies `0 <= left` and `right <= innerWidth`
  horizontally, and `0 <= top` and `bottom <= document height`
  vertically, measured in document coordinates. The vertical bound is
  the **scrollable document**, not the visible fold: an element 900px
  down a 1200px page is reachable by scrolling, while one off the side
  is not reachable at all.
- **`nothing_clipped = "<selector>"`** — every matching element's
  border box lies within the padding box of its nearest **clipping
  ancestor**: the closest ancestor whose computed `overflow-x` or
  `overflow-y` is `hidden`, `auto`, or `scroll`. With no clipping
  ancestor there is nothing to cut the element off, and the check
  passes. Both boxes are read in viewport coordinates, so content
  scrolled out of a scrolling pane reads as clipped — which is what
  "cut off right now" means; scope the selector to what should be
  showing. (`overflow: clip` is not yet in the set.)
- **`no_overlap = "<selector>"`** — among the elements the selector
  matches, no two border boxes intersect by more than 1px on **both**
  axes. Adjacent cells that merely touch pass; stacked rows sharing a
  column of x and no y pass.

`no_overlap` is **targeted, not global**, and there is no global form:
every child overlaps its parent by definition, so a page-wide check
would be pure noise. The selector is the author naming a set of things
that genuinely must not collide — `no_overlap = ".page-header > *"`.

In all three selector forms, a selector matching **no rendered**
element is a **failure**, not a vacuous pass (the same answer
`selector_visible` gives). Elements with no layout box — `display:
none`, zero-sized — are left out of the measurement; there is no
geometry to assert about them.

Asserting geometry without controlling width is half a test: a
scenario making these claims declares its width with `[browser]
viewport = { width, height }` (above), which drives the whole exam at
that size. *The portal works on a phone* is a different claim from
*the portal works*, with its own gate.

```toml
[browser]
viewport = { width = 390, height = 844 }

[[step]]
name = "the_header_reads_as_one_row"
kind = "screenshot"
expect = { no_page_overflow = true, no_overlap = ".page-header > *", nothing_clipped = "[data-amount]" }
```

The witness records the measurements, not only the verdict:

```json
{"no_overlap": {"selector": ".page-header > *", "matched": 3,
                "ok": false},
 "no_page_overflow": {"scroll_width": 420, "inner_width": 390, "ok": true}}
```

These are one layer, not the whole claim. Geometry catches a button on
top of a heading and a cell cut off by its column; it does not catch a
date that wraps onto two lines inside a column wide enough to hold it.
That is legibility, and it belongs to a judge reading a screenshot of
the right page at the right width.

### Expectation witnesses *(since 1.4)*

Every step carrying an `expect` table also records what it checked
and what it found, as a `log` item named `<step>.expect`:

```json
{"expect": {"status": 200, "selector_visible": "#join"},
 "found": {"status": 200, "selector_visible": true}, "ok": true}
```

`status` and `exit_code` record the actual value; `title`, `url`, and
`location` the actual string; `body_contains` and `selector_visible`
a boolean; the geometric keys *(1.9)* a table of what was measured
(the selector, how many elements it matched, the widths involved) with
its own `ok`.
An enforced check the judge cannot see is not evidence — before 1.4,
a `goto` whose `expect` required a selector gated the run but left
nothing in the record, so a rubric could not cite it. Since 1.4 such
a step is a witness in its own right.

A witness records the expected value as well as the found one. A
judge that searches evidence for expected text must therefore scope
to transcripts (or read `found`/`ok`) — matching the needle inside a
witness is a vacuous pass, not proof.

## Execution semantics

- **Fresh environment per scenario**: the engine boots the system
  under test (a process, or containers in container mode) per
  script, waits for health, runs the steps, and tears down —
  hermetic state, no cross-scenario contamination.
- **Failure stops the scenario, not the drive**: a step whose
  expectation fails (or that errors) ends its scenario; later steps
  are skipped, later scenarios still run. Evidence captured before
  the failure is kept — **a failing scenario is still judgeable,
  which is the point**.
- A scenario that cannot even boot is recorded as a failed scenario
  (a single failed `serve` step), never as a failed drive.
- In container mode, an `environment` log item recording image
  digests precedes the step evidence. In process mode, an adapter
  that declares `[[environment.services]]` gets them started once per
  run beside the process-booted app (per scenario before 0.21): the
  service's mapped address reaches the serve command as `{name.host}`
  / `{name.port}`, and a service that declares `fresh` gives each
  scenario its own `{name.database}` or `{name.name}` — all of them
  drive values too (0.19.1), so a scenario that re-boots the app in
  place, or reads the store directly, addresses the same services and
  the same namespace. A TCP probe waits for a declared port before the
  first app boots, and the same `environment` log item records the
  digests. A scenario's database is therefore as hermetic as its
  process, at the cost of a `CREATE DATABASE` rather than a container
  boot; see [proofs.md](proofs.md) for `fresh` and the opt-out.
- The engine writes the harness log (step names, ok/FAIL, failure
  details) beside the manifest — the builder-visible diagnostics
  channel specified in [role-hooks.md](role-hooks.md).

## Versioning

`1.0` named the document shape, the six original step kinds,
interpolation forms, and expectation keys; `1.1` added the four
browser step kinds and three browser expectation keys; `1.2` added
the `record` flag; `1.3` added the `[browser]` session table
(viewport, webauthn), literal-brace escapes, and bounded waiting
(~5s) on all page-settling browser expectations (`title_contains`,
`url_contains`, `body_contains`, `selector_visible`); `1.4` added the raw `body` field on `http` steps and expectation witnesses (every step with an `expect` logs a `<step>.expect` record of what it checked and found); `1.5` added `follow_redirects` and `session` on `http` steps and the `location_contains` expectation; `1.6` added `prf` on the `[browser]` table; `1.7` added array indexes in `save`/expectation paths; `1.8` added `push` on the `[browser]` table (the Push API stub) and its four `{push.*}` interpolation values; `1.9` added the four geometric expectations on browser steps (`no_page_overflow`, `within_viewport`, `nothing_clipped`, `no_overlap`), opt-in per step — each additive, per the shared
policy, so every earlier script remains valid. New step
kinds, fields, or expectation keys arrive as minor bumps; consumers
(engines) MUST refuse unknown step kinds loudly rather than skip
them — a silently skipped step would make an exam pass vacuously.

## Example

```toml
scenario = "note_created"

[serve]
ttl = "60"

[[step]]
name = "create"
kind = "http"
method = "POST"
url = "{base_url}/notes"
json = { text = "first" }
save = { note_id = "$.id" }
expect = { status = 201 }

[[step]]
name = "fetch"
url = "{base_url}/notes/{note_id}"
expect = { status = 200, body_contains = "first" }
```

## Conformance

- Engines MUST execute steps in order, stop a scenario at its first
  failure, keep already-captured evidence, and continue with later
  scenarios.
- Engines MUST boot a fresh environment per scenario and MUST error
  on unknown placeholders and unknown step kinds.
- Engines MUST capture each step through the corresponding evidence
  producer so a drive run yields a conforming manifest.
- Engines MUST refuse a geometric expectation *(1.9)* on a step that
  has no live page, and MUST NOT skip it: a skipped expectation is a
  vacuous pass. Geometric checks are opt-in — an engine MUST NOT apply
  one to a step that did not ask for it.
- Private keys generated by `keygen` MUST NOT be written to evidence,
  logs, or the context's exported values. The push stub's private half
  is the stated exception — it is exported as `{push.private}` so the
  exam can read a payload, and MUST NOT be reachable from the page.
- Scripts MUST NOT contain criteria, points, or scoring information;
  they live operator-side and are never shown to the builder.
