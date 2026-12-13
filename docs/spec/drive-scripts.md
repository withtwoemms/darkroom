# Drive Scripts

**Format:** TOML · **Schema version:** 1.13 · **File:** the exposure of a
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
| `[browser]` *(1.3)* | table | no | browser-session options: `viewport = { width, height }` sizes the page (phone-width criteria); `webauthn = true` attaches a virtual authenticator (platform, user-verifying, presence auto-simulated) so passkey flows run headlessly — the scenario's `{base_url}` then addresses the server as `localhost`, since WebAuthn rejects IP origins; `prf` *(1.6, default true)* gives that authenticator the WebAuthn PRF extension so a ceremony can return per-salt secrets, and `prf = false` models an authenticator without it; `push` *(1.8)* stubs the Push API (below); `geometry` *(1.10)* sets the geometry survey's reach — `true` (default) surveys every `screenshot` step, `"all"` every browser step, `false` none |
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
| `save_headers` *(1.12)* | table var → header name | take a response header's value, addressed by name (case-insensitive); a redacted header or one the response does not carry is refused |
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

Every browser step also takes `save` *(1.13)* — a table of var →
`<selector> >> <read>`, reading a value off the rendered page into the
same namespace an `http` step's `save` writes to. See [Saving a value off
the page](#saving-a-value-off-the-page-since-113).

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
| `min_gap` *(1.10)* | browser steps | no two elements matching the selector come within `px` of each other |
| `max_lines` *(1.10)* | browser steps | a matching element's rendered text occupies no more than `lines` line boxes |
| `body_lacks` *(1.11)* | http, command, browser steps | the substring is **not** in the response body, stdout, or live page content |
| `selector_absent` *(1.11)* | browser steps | the selector matches no element in the DOM |
| `headers` *(1.12)* | http | each named response header equals the given value exactly; names match case-insensitively |
| `headers_contain` *(1.12)* | http | each named response header contains the given substring — the form a list-valued header wants |

### Geometric expectations *(since 1.9)*

The six keys above assert **where** things are; every other key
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
  the document element. The weakest of the set and worth having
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
- **`min_gap = { selector = "<selector>", px = N }`** *(1.10)* — no two
  of the matching border boxes come within N pixels of each other. The
  **separation of a pair is the larger of its two axis gaps**: boxes side
  by side are separated by the gutter between them even though they share
  a band of y, stacked boxes by the gutter above and below even though
  they share a band of x, and a diagonal pair by whichever gutter is
  wider. One clear channel of whitespace is what makes two boxes read as
  two things; taking the *smaller* gap would demand a vertical gutter from
  everything laid out in a row, which fires on every layout there is. A
  pair that intersects has a negative separation and fails too, reported
  as the *smaller* of its two overlaps — how far the pair is from being
  apart at all, rather than how deep the collision runs at its worst. So
  `no_overlap` is exactly the `px = 0` case of this measure and `min_gap`
  is the same family with the threshold moved off zero — `px` itself must
  be positive, since the zero case is spelled `no_overlap`. The 1px
  tolerance applies to the shortfall, so a 7.5px gap against `px = 8` is
  rounding rather than a defect. There is no default for `px`: 8 rather
  than 4 is a house style this project does not have, and the number is
  the whole claim.
- **`max_lines = { selector = "<selector>", lines = N }`** *(1.10)* —
  each matching element's rendered text occupies at most N line boxes.
  Counted from `Range.getClientRects()` over the element's contents,
  which yields a rect per rendered text fragment; rects are grouped into
  lines by vertical overlap (a rect joins a line when it shares more than
  half its height with it). Dividing height by line-height would be
  cheaper and wrong — it reads padding, borders and a tall inline image
  as text lines. An element with **no text** is a failure, not a pass:
  "this value fits on one line" is a claim about nothing when the selector
  names a wrapper the text does not live in. Name the element that holds
  the value, not its container.

`no_overlap` and `min_gap` are **targeted, not global**, and there is no
global form: every child overlaps its parent by definition, so a
page-wide check would be pure noise. The selector is the author naming a
set of things that genuinely must not collide, or must not crowd —
`no_overlap = ".page-header > *"`. Both keep parent/child pairs in the
measurement rather than excusing them, so a selector naming both a card
and the badge nested inside it fails by construction: name a set of
siblings.

In all of the selector forms, a selector matching **no rendered**
element is a **failure**, not a vacuous pass (the same answer
`selector_visible` gives), and a selector matching **one** element is
the same failure for the pairwise checks (`no_overlap`, `min_gap`),
which have no pair to measure. Elements with no layout box — `display:
none`, zero-sized — are left out of the measurement; there is no
geometry to assert about them.

**The settling rule.** Every measurement first waits for the document's
fonts (`document.fonts.ready`, bounded at 1s so a font that never
arrives cannot hang a run), then polls to the shared ~5s expectation
deadline, returning the first measurement that satisfies the invariant
or the last one taken. A web font swap moves every text box on the page,
so a gap or a line count read mid-swap measures a page that never
existed — which is why geometry read at 390px and at desktop width is
repeatable, and why a late reflow is waited for rather than raced.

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
expect = { no_page_overflow = true, no_overlap = ".page-header > *", nothing_clipped = "[data-amount]", min_gap = { selector = ".page-header > *", px = 8 } }

[[step]]
name = "the_due_date_fits_its_column"
kind = "screenshot"
expect = { max_lines = { selector = "td[data-due] time", lines = 1 } }
```

The witness records the measurements, not only the verdict:

```json
{"no_overlap": {"selector": ".page-header > *", "matched": 3,
                "ok": false},
 "min_gap": {"selector": ".page-header > *", "px": 8, "matched": 3,
             "closest": "h1#title and button#pay are 0px apart horizontally",
             "ok": false},
 "max_lines": {"selector": "td[data-due] time", "lines": 1, "matched": 4,
               "most_lines": 2, "ok": false},
 "no_page_overflow": {"scroll_width": 420, "inner_width": 390, "ok": true}}
```

These are one layer, not the whole claim. Geometry catches a button on
top of a heading, a heading and a button crowding each other, a cell cut
off by its column, and a value that wraps when it was required to fit on
one line. It does not say whether a *permitted* wrap is ugly, which
column widths read as a table, or whether a page looks finished. That is
legibility, and it belongs to a judge reading a screenshot of the right
page at the right width.

### The geometry survey *(since 1.10)*

**Capture broadly, enforce narrowly.** The expectations above are opt-in,
which is right for enforcement: default-on would re-mean every existing
gate, and a dependency bump moving a box two pixels would flip a green
scenario red with no authoring change. But opt-in alone leaves no data on
how often these would fire on pages nobody considers broken, which is
exactly what a later default-on decision is waiting on. So every
`screenshot` step also records a **geometry survey** — the same
measurements, asserting nothing — as an ordinary `log` item named
`<step>.geometry`. It can never fail a step; a survey that cannot be
taken records its error and the step is unaffected.

It is a **summary, not the element tree**. Dumping every box on a real
page is hundreds of kilobytes per step of numbers no judge will read, and
the two things the survey is for — false-positive data, and handing the
judge measurements instead of pixels to infer from — are both better
served by aggregates plus a handful of named examples. The counts are
produced by the same verdict functions the expectations use, so *would
`nothing_clipped` fire here* is answered rather than estimated.

```json
{"viewport": {"width": 390, "height": 844},
 "document": {"scroll_width": 390, "height": 1480},
 "page_overflow": {"ok": true, "detail": ""},
 "measured": 47, "capped": false,
 "outside_viewport": {"count": 0, "examples": []},
 "clipped": {"count": 1, "examples": ["time[12] has 24px off its right cut by td#when"]},
 "overlapping": {"count": 0, "examples": []},
 "gaps": {"pairs": 812, "under": {"1": 3, "4": 5, "8": 9, "16": 22},
          "closest": ["h1#title and button#pay are 0px apart horizontally"]},
 "lines": {"measured": 31, "wrapping": 2,
           "examples": ["time[12] renders on 2 lines"]}}
```

`gaps.under` is the instrument the default-on question needs: how many
pairs on this page sit under each candidate threshold. The surveyed set
is a fixed, documented list of text-bearing and interactive elements —
`h1`–`h6`, `p`, `li`, `th`, `td`, `time`, `label`, `button`, `a`,
`input`, `select`, `textarea`, `summary`, `[role="button"]` — capped at
200 elements in document order (`capped` says if the cap bit), with line
counting on the first 60 of them whose text is 120 characters or shorter
(a paragraph is meant to wrap; a heading, a cell, a button label is not).
One `evaluate` per surveyed step, and at most five examples per list.

The survey **excludes pairs where one box contains the other** — nesting
is how layout works, and counting it would drown the numbers in negative
gaps that mean nothing. The enforced `min_gap` keeps those pairs on
purpose: there an author named the set, and a set naming a parent and its
child is a mistake worth hearing about.

Surveying every browser step rather than only `screenshot` steps was
considered and declined. A `goto` followed by a `click` and a `fill`
surveys nearly the same page three more times, for data the screenshot
step already carries; a screenshot step is the one whose purpose is
*here is the page, look at it*, and the survey is that moment in numbers
beside the pixels. `[browser] geometry = "all"` asks for every browser
step anyway (the reflow a click caused), and `= false` turns surveys off.

The survey is taken **after** the step's expectations settle, so it
records the page the expectations were measured against. On a
`screenshot` step whose page was still laying out when it was
photographed, the survey therefore describes the settled page rather
than the image.

### Asserting absence *(since 1.11)*

Every other key asserts that something **is** so. `body_lacks` and
`selector_absent` assert that something is not, which is the sharp half
of a great many scenarios: a refusal that stored nothing, a revoked
session that can no longer read the thing, a draft nobody but its author
can see, an error page that leaks no stack trace. Before 1.11 an exposure
reached for a count rendered as a machine surface instead — which works,
and makes the engine's missing feature into a product change, with the
gate depending on a particular number rather than on the absence it
means.

**They do not wait.** Nothing can be waited for to *not* happen without
picking a duration, and whatever duration were picked would become the
floor on every run that used one. A browser step's absence keys are
evaluated last instead, after the keys that do wait have settled the
page, and then checked once.

**A browser step whose only claim is an absence is refused**, by name,
rather than run. There is nothing in such a step to settle the page, so
the absence would be asserted of a page that may not have rendered —
which passes, and proves nothing. Pair it with an expectation that
settles: a `selector_visible` on the container the thing is absent from,
a `body_contains`, a `url_contains`, or any geometric key. Pick one that
holds whether or not the absent thing is there — an empty `<ul>` has no
height and is therefore *not visible*, so the container a row is absent
from is the worst possible settler for that row's absence. On `http` and
`command` steps the question does not arise, since a transcript is
complete when it is read; `selector_absent` is refused there for the
same reason geometry is, because a transcript has no selectors.

`selector_absent` asks about the **DOM**, not about visibility. An
element rendered and hidden is a different claim, and a gate that
accepted it would pass on a row one CSS rule away from being on the
page.

An absent selector is still a surface the build must publish, and
`darkroom audit` cross-checks it like any other, and reports an
unsettled absence statically as `absence-without-settle`, before a run
is spent learning it. That is what keeps the assertion from being
vacuous: `[data-row][data-name="nobody"]` must be
absent, which is only a claim at all if the build publishes `[data-row]`
and `[data-name]` somewhere. A value narrowed to a state collapses onto
its attribute (see `.surfaces`), so the match is against the same
publication the positive form would use.

### Asserting response headers *(since 1.12)*

An `http` transcript records the full exchange, headers included, and
until 1.12 nothing could assert one. `location_contains` was the only
header-aware key and it was hard-wired to `Location`, so every behavior
whose decision lives in a header was unwitnessable: CORS
(`Access-Control-Allow-*`, `Vary`), caching (`Cache-Control`, `ETag`,
`Last-Modified`), auth challenges (`WWW-Authenticate`), rate limiting
(`Retry-After`), and content negotiation (`Content-Type`).

What that cost, measured: a scenario whose whole subject was a CORS
preflight had only the status code left to gate on, and a preflight's
status is an implementation detail — Starlette's `CORSMiddleware`
answers 200, and Fetch accepts that exactly as happily as a 204.
Pinning 204 sent the builder to subclass `CORSMiddleware` for the sole
purpose of changing the number, and it spent two iterations there, on a
gate that said nothing about whether a browser would send the request.

```toml
expect = { status_in = [200, 204], headers = { "access-control-allow-origin" = "https://relay.example" } }
expect = { headers_contain = { "access-control-allow-methods" = "POST" } }
```

Two forms, because a header value is sometimes one thing and sometimes
a list. `headers` compares the whole value; `headers_contain` asks about
a substring, which is how a list-valued header is usually interrogated —
`Access-Control-Allow-Methods: GET, POST` is answered one element at a
time. Names match case-insensitively in both, since case-insensitivity
is the only thing HTTP guarantees about a header name, and an exam that
depended on the casing a particular server chose would be asserting a
property of that server.

The witness carries each name's value and whether the claim held, so a
header assertion is a value-witness rather than a green step name — a
judge reading the record sees what the header said. The names asked
about all reach the witness even when the first one fails.

**Envelope claims belong to `http` and nothing else.** A `command`
step's stdout is not a response, and a browser step records the page
rather than the exchange that delivered it, so a navigation's headers
are never captured. Both are refused at the step and reported
statically by `darkroom audit` as `headers-off-response`.

**A redacted header cannot be asserted or saved.** `authorization`,
`cookie`, `set-cookie`, `proxy-authorization` and `x-api-key` are
replaced with `[REDACTED]` when the transcript is written, because
transcripts are read by judges, galleries and people, and a credential
must never develop into evidence. A claim about one of those would
therefore be a claim about the redaction, so it is refused by name
rather than compared — and `audit` reports it as `header-redacted`
before a run is spent. The consequence worth stating plainly: an exam
can prove a session works and **cannot** prove its cookie is
`HttpOnly`. Assert what the header causes instead — the request it lets
through, or the one it does not.

`save_headers` addresses the envelope by header name rather than by a
`$.` path. `$.` means the response body everywhere in this document, and
a root that sometimes meant the body and sometimes the envelope would be
the one piece of syntax an author could not read off the page. A saved
header lands in the same namespace a `save` writes to, so `{note_etag}`
interpolates and the existing `assert` step compares it:

```toml
[[step]]
name = "read_a_note"
kind = "http"
url = "{base_url}/notes/{note_id}"
expect = { status = 200 }
save_headers = { note_etag = "etag" }
```

Both tables sit behind the expectation gate: a step whose `expect` fails
extracts nothing, headers included, and a later step that interpolates
the unsaved value is skipped naming the step that owed it.

### Saving a value off the page *(since 1.13)*

Until 1.13 `save` reached one thing: an `http` step's JSON response
body. A browser step logged what its `expect` checked but could not
place a value anywhere, so a claim about what a page actually rendered
had to know the expected value in advance and spell it into the
exposure.

That ruled out the **relational** claim, where what matters is how two
rendered things compare to each other rather than what either of them
equals. The shape, in the relay example's terms: a page lists one row
per note, each labelled with the archive it belongs to, and two notes
filed in the same archive render identical rows. The claim is *the two
rows do not read as the same note*. It names no value — a build is free
to distinguish them by title, by token, by when they were filed, and the
exam must not care which. Siblings the same gap covered: two figures on
a page that must agree, one timestamp later than another, a count
matching what a list shows.

```toml
[[step]]
name = "read_both_rows"
kind = "screenshot"
expect = { selector_visible = "#notes li:nth-child(2)" }
save = { row_a = "#notes li:nth-child(1) >> attr:data-note", row_b = "#notes li:nth-child(2) >> attr:data-note", listed = "#notes li >> count" }

[[step]]
name = "the_rows_do_not_read_as_the_same_note"
kind = "assert"
that = "{row_a} != {row_b}"
```

**What a `save` reads follows from the kind of step it sits on.** An
`http` step has a JSON body and addresses it with `$.`; a browser step
has a rendered page and addresses it with a selector. Each form on the
other kind of step is refused, and `darkroom audit` reports it as
`page-save-off-browser`. The two forms coexist rather than unify
because a root that meant the body in one place and the page in another
would be the one piece of syntax an author could not read off the page —
the same reason `save_headers` *(1.12)* is its own table. The namespace
they write to **is** shared, which is the point: `assert` compares a
figure read off a page with one taken out of a response without knowing
which was which.

| Read | Value |
|------|-------|
| `>> text` | the element's text content, whitespace collapsed to single spaces and trimmed — markup indentation is not something a reader sees |
| `>> attr:<name>` | the named attribute's value, verbatim |
| `>> count` | how many elements the selector matches |

The read is named rather than defaulted to text: an element's text and
its `data-` attribute are different values that look alike on a
rendered page, and a claim that silently read the wrong one of the two
would be a gate nobody thinks to doubt. An address naming no read, or a
read a page does not offer, is refused — statically as
`page-save-malformed`. The selector is split from the right, so a
chained selector keeps its own `>>` and only the last one is read as the
read.

A `text` or `attr` read waits for its element (bounded, as the settling
expectations are) and is refused when none arrives, or when the element
carries no such attribute. Reading an absent thing as `""` would make a
comparison against another absent thing hold, which is the vacuous pass
this whole section exists to avoid.

**A counted save needs something that settles the page.** `>> count`
does not wait — for the same reason the absence expectations *(1.11)*
do not — so a browser step that counts and has no settling expectation
beside it is refused, as an absence-only step is, and reported
statically as `count-without-settle`. Without one the count is of a page
that may not have rendered, and zero is a number an assertion compares
as happily as any other.

The selector a `save` reads is a touched surface, so it participates in
the `.surfaces` cross-check exactly as a click's does. That is most of
the reason this belongs in the exposure's own vocabulary: the same claim
written as a `command` step that fetches the page and parses it works,
but `audit` cannot see it, the cross-check cannot see the selectors
inside it, and the witness becomes a transcript whose meaning lives in a
shell fragment.

Saved values are logged as a `log` item named `<step>.saved`, carrying
each variable's selector, read, and value — a saved number whose record
did not say which selector produced it would be a figure in a log with
nothing to check it against.

What 1.13 does **not** add is any new comparison. `assert` still reads
`==` and `!=` over strings, which is what a relational claim needs;
ordering and arithmetic — one timestamp later than another, a total
equal to the sum of its parts — would be a decision about typed
comparison, and it is its own.

### Expectation witnesses *(since 1.4)*

Every step carrying an `expect` table also records what it checked
and what it found, as a `log` item named `<step>.expect`:

```json
{"expect": {"status": 200, "selector_visible": "#join"},
 "found": {"status": 200, "selector_visible": true}, "ok": true}
```

`status` and `exit_code` record the actual value; `title`, `url`, and
`location` the actual string; `body_contains` and `selector_visible`
a boolean; the absence keys *(1.11)* a table naming what was looked for
and whether it was there (`{"needle": ..., "absent": true}`,
`{"selector": ..., "matched": 0}`) — an absence whose record does not say
what was searched for is an absence of evidence; the geometric keys *(1.9, 1.10)* a table of what was measured
(the selector, how many elements it matched, the widths involved, the
tightest pair, the highest line count) with its own `ok`. A browser step
that is surveyed *(1.10)* also records a separate `<step>.geometry` log
item, which is evidence rather than a check and has no `ok`.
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
- **A step answers its own expectation before it extracts**: `expect`
  is evaluated first, and a step whose expectation fails performs no
  `save`. The declared expectation is what the author asked to be told
  about, and a path resolved ahead of it reports a refused request as
  a missing path — a riddle whose answer is in the transcript. A later
  step that interpolates the unsaved value is skipped naming this one,
  which is the true cause.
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
`url_contains`, `body_contains`, `selector_visible`); `1.4` added the raw `body` field on `http` steps and expectation witnesses (every step with an `expect` logs a `<step>.expect` record of what it checked and found); `1.5` added `follow_redirects` and `session` on `http` steps and the `location_contains` expectation; `1.6` added `prf` on the `[browser]` table; `1.7` added array indexes in `save`/expectation paths; `1.8` added `push` on the `[browser]` table (the Push API stub) and its four `{push.*}` interpolation values; `1.9` added the four geometric expectations on browser steps (`no_page_overflow`, `within_viewport`, `nothing_clipped`, `no_overlap`), opt-in per step; `1.10` added `min_gap` and `max_lines` (the crowding and line-count signals the first four could not give), the documented font-settling rule they all measure under, and the geometry survey — evidence recorded on every surveyed browser step, asserting nothing — with `geometry` on the `[browser]` table to set its reach — `1.11` added the two absence expectations (`body_lacks`, `selector_absent`), which do not wait and are refused on a browser step that has nothing to settle the page; `1.12` added the two header expectations (`headers`, `headers_contain`) and `save_headers`, which read an `http` step's response envelope — case-insensitive by name, refused on any other step kind and on a redacted header; `1.13` added `save` on the four browser step kinds, which reads a value off the rendered page (`>> text`, `>> attr:<name>`, `>> count`) into the namespace an `http` save writes to, making the relational claim writable — refused on a step whose kind does not match the address form, and, for a count, on a step with nothing to settle the page; each additive, per the shared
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
- The geometry survey *(1.10)* MUST NOT affect a step's outcome: it is
  evidence, and an engine that cannot take it MUST record that and carry
  on. It MUST be bounded (a fixed selector set, a capped element count)
  so that recording it costs the same on any page.
- Engines MUST refuse a header expectation or a `save_headers` table
  *(1.12)* on a step that has no response envelope, and MUST NOT skip
  it, for the same reason geometry is refused. Header names MUST be
  matched case-insensitively.
- Engines MUST NOT assert or save a redacted header *(1.12)*. The
  transcript carries `[REDACTED]` in its place, so a comparison would
  be against the placeholder rather than the header, and a saved value
  would carry the credential into every later step that interpolates it
  — and into that step's own evidence, undoing the redaction.
- Engines MUST refuse a `save` *(1.13)* whose address form does not
  match its step's kind — a `$.` body path on a browser step, a
  `<selector> >> <read>` page address on any other — and MUST NOT skip
  it. A browser `save` MUST name its read rather than default to one,
  MUST refuse a `text` or `attr` read that matches nothing, and MUST
  refuse a `count` read on a step with no settling expectation, for the
  same reason an absence-only step is refused.
- A browser `save` MUST write to the same value namespace an `http`
  `save` writes to: what a saved value can be compared against MUST NOT
  depend on where it was read.
- Private keys generated by `keygen` MUST NOT be written to evidence,
  logs, or the context's exported values. The push stub's private half
  is the stated exception — it is exported as `{push.private}` so the
  exam can read a payload, and MUST NOT be reachable from the page.
- Scripts MUST NOT contain criteria, points, or scoring information;
  they live operator-side and are never shown to the builder.
