"""The ``.surfaces`` file: engineering's published interface, audited.

The spec says what the product must do; the build decides how it is
reached. The builder publishes that decision beside the spec, in
``scenarios/<name>.surfaces`` — a plain columnar text, five sections::

    [routes]
    POST /notes                   → 201 {id, token}
    DELETE /notes/{id}            X-Note-Token; 204; wrong token → 403
                                  a continuation line indents

    [commands]
    relay export                  writes notes.json; exit 0

    [pages]
    /                             the form; the list after a save
    #notes li                     one item per saved note

    [files]
    notes.json                    the export, one object per note

    [notes]
    free prose for whoever reads the evidence — what it is about

Left of the first run of two spaces is the surface, the rest its
description. A route opens with an HTTP method, then a path whose
``{name}`` segments match anything; a page is a path (opening with
``/``) or a selector (anything else — ``#notes li`` is one selector);
a command is the words a command step must contain, in order; files
and notes are for the reader and are never cross-checked.

The audit binds the exposure to the publication both ways: a step
touching a surface the build never published is ``surface-unpublished``
(warning — QA is probing an interface engineering has not declared, or
the file is stale), and a published surface no step reaches is
``surface-untouched`` (info — published, not proven). A scenario with
no ``.surfaces`` gets no findings. ``darkroom migrate`` drafts one from
a spec's ``Build:`` note, the place engineering's half used to live.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

SURFACES_SUFFIX = ".surfaces"
SECTIONS = ("routes", "commands", "pages", "files", "notes")
HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})

_SECTION = re.compile(r"^\[(\w+)\]\s*$")
_COLUMN_GAP = re.compile(r"\s{2,}")
_PLACEHOLDER = re.compile(r"\{[^}]*\}")
_BACKTICKED = re.compile(r"`([^`]+)`")
_BUILD_NOTE = re.compile(r"^\s*Build:\s*(.*)$")


class SurfacesError(Exception):
    pass


@dataclass(frozen=True)
class Surface:
    kind: str  # "route" | "page" | "selector" | "command" | "file"
    method: str = ""  # routes only
    target: str = ""  # a normalized path, a selector, a command's words, a file
    description: str = ""

    def __str__(self) -> str:
        return f"{self.method} {self.target}" if self.kind == "route" else self.target


@dataclass
class Surfaces:
    entries: list[Surface] = field(default_factory=list)
    notes: str = ""

    def of(self, *kinds: str) -> list[Surface]:
        return [s for s in self.entries if s.kind in kinds]


def surfaces_path(spec: Path) -> Path:
    """The ``.surfaces`` beside a spec: ``deletion_guarded.feature`` →
    ``deletion_guarded.surfaces``."""
    spec = Path(spec)
    return spec.with_name(spec.name.split(".", 1)[0] + SURFACES_SUFFIX)


def normalize_path(url: str) -> str:
    """The path a URL or template addresses, placeholders widened to ``*``:
    ``{base_url}/notes/{note_id}?x=1`` and ``/notes/{id}`` both become
    ``/notes/*``."""
    url = _PLACEHOLDER.sub("*", url)
    if url.startswith("*"):
        url = url[1:]  # an interpolated base_url
    if "://" in url:
        authority_and_path = url.split("://", 1)[1]
        url = "/" + authority_and_path.split("/", 1)[1] if "/" in authority_and_path else "/"
    path = url.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


def route(method: str, url: str) -> Surface:
    return Surface("route", method.upper(), normalize_path(url))


def page(url: str) -> Surface:
    return Surface("page", target=normalize_path(url))


def selector(text: str) -> Surface:
    return Surface("selector", target=text.strip())


def command(cmd: str) -> Surface:
    return Surface("command", target=" ".join(_PLACEHOLDER.sub("*", cmd).split()))


def _split_columns(body: str) -> tuple[str, str]:
    parts = _COLUMN_GAP.split(body, maxsplit=1)
    return parts[0].strip(), (parts[1].strip() if len(parts) > 1 else "")


def _entry(section: str, body: str, line_no: int) -> Surface:
    if section == "routes":
        # method and path are the first two words however they are
        # aligned; the description is whatever follows the path
        words = body.split(maxsplit=2)
        if len(words) < 2 or words[0].upper() not in HTTP_METHODS:
            raise SurfacesError(
                f"line {line_no}: a route opens with an HTTP method and a path ('{body}')"
            )
        description = words[2].strip() if len(words) == 3 else ""
        return Surface("route", words[0].upper(), normalize_path(words[1]), description)
    target, description = _split_columns(body)
    if section == "pages":
        if target.startswith("/"):
            return Surface("page", target=normalize_path(target), description=description)
        return Surface("selector", target=target, description=description)
    if section == "commands":
        return Surface("command", target=" ".join(target.split()), description=description)
    return Surface("file", target=target, description=description)


def parse_surfaces(text: str) -> Surfaces:
    surfaces = Surfaces()
    section: str | None = None
    notes: list[str] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        header = _SECTION.match(raw)
        if header:
            section = header.group(1).lower()
            if section not in SECTIONS:
                raise SurfacesError(
                    f"line {line_no}: unknown section [{section}] — one of "
                    + ", ".join(f"[{s}]" for s in SECTIONS)
                )
            continue
        if section is None:
            raise SurfacesError(f"line {line_no}: text before the first [section]")
        if section == "notes":
            notes.append(raw.strip())
            continue
        if raw[0].isspace() and surfaces.entries:
            # an indented line continues the previous entry's description
            last = surfaces.entries[-1]
            surfaces.entries[-1] = Surface(
                last.kind, last.method, last.target,
                (last.description + " " + raw.strip()).strip(),
            )
            continue
        surfaces.entries.append(_entry(section, raw.strip(), line_no))
    surfaces.notes = "\n".join(notes)
    return surfaces


def load_surfaces(path: Path) -> Surfaces:
    return parse_surfaces(Path(path).read_text())


def inventory(surfaces: Surfaces) -> str:
    """The published surfaces as addresses only — section by section, no
    descriptions, no notes. This is what the judge is handed: enough to
    know what a transcript or screenshot is *of*, and nothing the
    builder wrote in prose. Descriptions and notes are for QA and
    product; builder-authored text that could read as argument never
    reaches the party scoring the evidence."""
    lines: list[str] = []
    for section, kinds in (
        ("routes", ("route",)),
        ("commands", ("command",)),
        ("pages", ("page", "selector")),
        ("files", ("file",)),
    ):
        entries = surfaces.of(*kinds)
        if not entries:
            continue
        lines.append(f"[{section}]")
        lines.extend(str(s) for s in entries)
        lines.append("")
    return "\n".join(lines).rstrip()


_SHELL_CONTROL = re.compile(r"\n|<<|\|\||&&|;|\||`|\$\(|\bnohup\b|\bpkill\b|\bkill\b")


# An interpreter is not the program: what it is asked to run is. A venv's
# own python appears at argv[0] in every exposure that runs a script.
_INTERPRETERS = frozenset(
    {"python", "python3", "sh", "bash", "zsh", "node", "ruby", "perl", "uv", "uvx", "pipx"}
)


def _program(cmd: str) -> str | None:
    """The thing a command actually runs: the first word that is neither
    an interpreter nor a flag."""
    for word in cmd.split():
        stripped = word.strip("\"'")
        if not stripped or stripped.startswith("-"):
            continue
        if Path(stripped).name in _INTERPRETERS:
            continue
        return stripped
    return None


@dataclass(frozen=True)
class ExamMachinery:
    """The exam's own addresses: the environment's declared services, and
    the operator's home.

    The audit holds an exposure to what the build published, which is the
    right check for a product address and the wrong one for the exam's own
    plumbing -- and a tenant cannot silence it, because the only way to
    clear the warning is to publish the plumbing as though the product
    exposed it. Measured on a tenant whose exam declares a collector
    service, 28 of 94 ``surface-unpublished`` warnings were exam
    machinery: a reader script in the operator home, and a declared
    service's own ``/__admin`` control plane. At 30% noise an operator
    learns to skim the whole code, which is the failure mode the check
    exists to avoid.

    Neither can be a product surface by construction. A declared
    service's address is the environment's, handed to the exam as
    ``{name.host}``. The operator home is outside every tenant path, so
    the builder cannot read what lives there, let alone publish it.

    The exclusion is applied to what an exposure is read as *touching*,
    which is the side a tenant cannot otherwise control. A tenant that has
    already published the exam's control plane still hears about it, as
    the ``surface-untouched`` note it now is -- published, not a build
    interface -- rather than silence.
    """

    services: frozenset[str] = frozenset()
    home: Path | None = None

    def addresses_a_service(self, url: str) -> bool:
        """Whether a URL's authority names a declared service."""
        if not self.services:
            return False
        authority = url.split("://", 1)[-1].split("/", 1)[0]
        return any(
            f"{{{name}." in authority.lower()
            for name in self.services
        )

    def runs_from_the_home(self, cmd: str) -> bool:
        """Whether the program a command runs lives in the operator home.

        The *program*, not any word: ``<venv>/python <home>/read_journal.py``
        runs the operator's script, while ``<venv>/python
        scripts/load.py <home>/fixtures/prod.sqlite`` runs the build's
        own and is merely handed an operator fixture to read. The first
        is the operator's, the second is an interface the build exposes.
        ``~`` is expanded, because that is how an exposure spells the home.
        """
        if self.home is None:
            return False
        program = _program(cmd)
        if program is None:
            return False
        try:
            candidate = Path(program).expanduser()
        except (RuntimeError, ValueError, OSError):
            return False
        return candidate == self.home or candidate.is_relative_to(self.home)


NO_MACHINERY = ExamMachinery()


def exam_machinery(adapter) -> ExamMachinery:
    """What the exam itself owns, read off the project: the services the
    adapter declares, and the project's own operator home."""
    from darkroom.homedir import project_home

    try:
        home = project_home(adapter.name)
    except ValueError:
        home = None
    return ExamMachinery(
        services=frozenset(service.name.lower() for service in adapter.services),
        home=home,
    )


def _is_command_surface(cmd: str, machinery: ExamMachinery = NO_MACHINERY) -> bool:
    """A command surface is the words a caller runs against the build's
    own CLI. A command step that addresses the served app with a host
    tool (``curl {base_url}/…``) is QA probing a route, one that is
    a shell script — pipes, heredocs, ``nohup``, ``pkill`` — is QA's
    harness, and one that runs something out of the operator home is the
    operator's own. None is something the build exposes."""
    if not cmd or "{base_url}" in cmd:
        return False
    if machinery.runs_from_the_home(cmd):
        return False
    return _SHELL_CONTROL.search(cmd) is None


_RUNTIME_PATH = re.compile(r"^\{base_url\}\{[^}]+\}(\?.*)?$")


def _addressable(url: str) -> bool:
    """A URL whose whole path is a run-time value (``{base_url}{link}``)
    names nothing the audit can check; the step that produced the value
    already touched the route that minted it."""
    return _RUNTIME_PATH.match(url) is None


def touched_surfaces(
    script: dict, machinery: ExamMachinery = NO_MACHINERY
) -> list[Surface]:
    """Every surface an exposure's own steps address, in step order,
    deduplicated. Steps a backdrop contributed are left out: their
    surfaces belong to the scenario that owns the backdrop, and steps
    that address the exam's own machinery name nothing the build
    publishes (see :class:`ExamMachinery`)."""
    from darkroom.backdrops import BACKDROP_MARK

    seen: list[Surface] = []

    def _add(surface: Surface) -> None:
        if surface not in seen:
            seen.append(surface)

    for step in script.get("step", []):
        if BACKDROP_MARK in step:
            continue
        kind = step.get("kind", "http")
        if (
            kind == "http"
            and step.get("url")
            and _addressable(step["url"])
            and not machinery.addresses_a_service(step["url"])
        ):
            _add(route(step.get("method", "GET"), step["url"]))
        elif (
            kind == "goto"
            and step.get("url")
            and _addressable(step["url"])
            and not machinery.addresses_a_service(step["url"])
        ):
            _add(page(step["url"]))
        elif kind == "click" and step.get("selector"):
            _add(selector(step["selector"]))
        elif kind == "fill":
            for sel in step.get("fields", {}):
                _add(selector(sel))
        elif kind == "command" and _is_command_surface(
            step.get("cmd", ""), machinery
        ):
            _add(command(step["cmd"]))
        expect = step.get("expect", {})
        visible = expect.get("selector_visible")
        if visible:
            _add(selector(visible))
        # An absence names a surface too, and naming it is what keeps the
        # assertion from passing vacuously: ``[data-row][data-name="X"]``
        # must be absent, which is only meaningful if the build publishes
        # [data-row] and [data-name] at all. A value narrowed to a state
        # collapses onto the attribute, so the match is against the same
        # publication the positive form would use.
        absent = expect.get("selector_absent")
        if absent:
            _add(selector(absent))
        # A browser ``save`` addresses the page by selector too, and that
        # selector is as load-bearing as a click's: the claim it feeds is
        # only meaningful if the build publishes the element it reads. The
        # address form tells them apart without this file having to know
        # the step kinds -- an http save's ``$.`` path never carries ``>>``.
        for address in (step.get("save") or {}).values():
            read_from = str(address).rpartition(">>")[0].strip()
            if read_from:
                _add(selector(read_from))
    return seen


def _paths_match(published: str, touched: str) -> bool:
    left, right = published.split("/"), touched.split("/")
    return len(left) == len(right) and all(
        a == b or a == "*" or b == "*" for a, b in zip(left, right, strict=True)
    )


_SELECTOR_BOUNDARY = ("[", ":", " ", ">")


_ATTR_VALUE = re.compile(r"\[([^\]=~|^$*]+)[~|^$*]?=[^\]]*\]")


def _attr_shape(selector: str) -> str:
    """``[data-x="y"]`` → ``[data-x]``: a publication names the attribute,
    an exposure narrows to its value — the same surface."""
    return _ATTR_VALUE.sub(r"[\1]", selector)


def _selectors_match(published: str, touched: str) -> bool:
    """The same element, named at different specificity: ``#notes li``
    published and ``#notes li[data-archived="true"]`` touched (the
    exposure narrowing to a state), or the reverse (the publication naming
    the state, the exposure the element). One must be the other extended
    at a selector boundary — never ``#a`` against ``#ab``. Attribute
    values never decide it."""
    published, touched = _attr_shape(published), _attr_shape(touched)
    if published == touched:
        return True
    short, long = sorted((published, touched), key=len)
    return long.startswith(short) and long[len(short)] in _SELECTOR_BOUNDARY


def _words(command: str) -> list[str]:
    """A command's words, quote-aware: ``NAME='Acme Bank'`` is one word."""
    import shlex

    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _word_eq(a: str, b: str) -> bool:
    """One command word against another: equal, a wildcard, or the same
    ``KEY=`` with a wildcard value on either side (``ID=…`` published,
    ``ID=acme`` run)."""
    a, b = a.replace("…", "*").replace("...", "*"), b.replace("…", "*").replace("...", "*")
    if a == b or a == "*" or b == "*":
        return True
    if "=" in a and "=" in b:
        ka, va = a.split("=", 1)
        kb, vb = b.split("=", 1)
        return ka == kb and ("*" in va or "*" in vb)
    return False


def _words_match(published: str, touched: str) -> bool:
    """The published words occur in the touched command, contiguously, in
    order; a ``*`` or ``…`` on either side matches any one word, and a
    ``KEY=…`` any value for that key."""
    want, have = _words(published), _words(touched)
    if not want:
        return False
    for start in range(len(have) - len(want) + 1):
        window = have[start : start + len(want)]
        if all(_word_eq(a, b) for a, b in zip(want, window, strict=True)):
            return True
    return False


def matches(published: Surface, touched: Surface) -> bool:
    if published.kind == "route" and touched.kind == "route":
        return published.method == touched.method and _paths_match(
            published.target, touched.target
        )
    if published.kind == "page" and touched.kind == "page":
        return _paths_match(published.target, touched.target)
    # a page a browser opens and a GET the exposure makes are one surface
    if published.kind == "page" and touched.kind == "route" and touched.method == "GET":
        return _paths_match(published.target, touched.target)
    if published.kind == "route" and touched.kind == "page" and published.method == "GET":
        return _paths_match(published.target, touched.target)
    if published.kind == "selector" and touched.kind == "selector":
        return _selectors_match(published.target, touched.target)
    if published.kind == "command" and touched.kind == "command":
        return _words_match(published.target, touched.target)
    return False


_ADDRESS_KIND = re.compile(r"^(route|page|selector|command):\s*(.+)$", re.S)
_SELECTOR_START = ("#", ".", "[", "*", ":")
_SELECTOR_MARKS = ("#", "[", ":", ">")  # a dot alone could be a file name


def parse_address(text: str) -> Surface:
    """An address written the way a ``.surfaces`` entry is written, as the
    surface it names: ``POST /notes/{id}/archive`` is a route, ``/`` or
    ``/notes/{id}`` a page, ``#save`` or ``main[data-note-state]`` a
    selector, anything else a command. A ``kind:`` prefix (``command:``,
    ``selector:``, ``page:``, ``route:``) settles an ambiguous one."""
    text = text.strip()
    if not text:
        raise SurfacesError("an empty address names nothing")
    forced = _ADDRESS_KIND.match(text)
    if forced:
        kind, body = forced.group(1), forced.group(2).strip()
        if kind == "route":
            words = body.split(maxsplit=1)
            if len(words) != 2 or words[0].upper() not in HTTP_METHODS:
                raise SurfacesError(
                    f"a route address opens with an HTTP method and a path ('{body}')"
                )
            return route(words[0], words[1])
        if kind == "page":
            return page(body)
        if kind == "selector":
            return selector(body)
        return command(body)
    words = text.split(maxsplit=1)
    if len(words) == 2 and words[0].upper() in HTTP_METHODS and words[1].startswith("/"):
        return route(words[0], words[1])
    if text.startswith("/"):
        return page(text)
    if text.startswith(_SELECTOR_START):
        return selector(text)
    head = text.split()[0]
    if any(mark in head for mark in _SELECTOR_MARKS):
        return selector(text)  # main[data-x], li:first-child, a>b; `li.active` needs `selector:`
    return command(text)


def touches(
    script: dict, addresses: list[Surface], machinery: ExamMachinery = NO_MACHINERY
) -> bool:
    """Whether an exposure's own steps reach any of the addresses, by the
    same rules the audit holds an exposure to its publication with: a
    selector narrowed to a state is the element published, a path with a
    placeholder matches the concrete paths, a command matches by its
    words. Backdrop steps never count."""
    touched = touched_surfaces(script, machinery)
    return any(matches(address, t) for address in addresses for t in touched)


def cross_check(
    published: Surfaces, script: dict, machinery: ExamMachinery = NO_MACHINERY
) -> list[tuple[str, str]]:
    """(code, message) pairs: ``surface-unpublished`` for a touched surface
    the build never published, ``surface-untouched`` for a published one no
    step reaches. Files are never cross-checked."""
    findings: list[tuple[str, str]] = []
    touched = touched_surfaces(script, machinery)
    checkable = published.of("route", "page", "selector", "command")
    for surface in touched:
        if not any(matches(p, surface) for p in checkable):
            findings.append(
                (
                    "surface-unpublished",
                    f"the exposure touches {surface.kind} '{surface}' but the build "
                    "publishes no such surface — QA is probing an interface engineering "
                    "has not declared, or the .surfaces is stale",
                )
            )
    for surface in checkable:
        if not any(matches(surface, t) for t in touched):
            findings.append(
                (
                    "surface-untouched",
                    f"the build publishes {surface.kind} '{surface}' but no step "
                    "reaches it — published, not proven",
                )
            )
    return findings


DRAFT_NOTE = (
    "draft: these addresses are what the scenario's exposure reaches on the current "
    "build; engineering describes each and removes what the build does not expose"
)

_SECTION_FOR_KIND = {"route": "routes", "command": "commands", "page": "pages", "selector": "pages"}


def _section_lines(surfaces_by_section: dict[str, list[str]], notes: list[str]) -> str:
    lines: list[str] = []
    for section in SECTIONS[:-1]:
        lines.append(f"[{section}]")
        lines.extend(surfaces_by_section.get(section, []))
        lines.append("")
    lines.append("[notes]")
    lines.extend(notes)
    return "\n".join(lines).rstrip() + "\n"


def draft_from_exposure(
    script: dict, machinery: ExamMachinery = NO_MACHINERY
) -> str:
    """A ``.surfaces`` drafted from the addresses an exposure touches —
    the baseline for a scenario whose builder has not yet published, so
    the audit holds the exposure to something real. Descriptions are left
    for engineering; the notes say the file is a draft."""
    by_section: dict[str, list[str]] = {}
    for surface in touched_surfaces(script, machinery):
        by_section.setdefault(_SECTION_FOR_KIND[surface.kind], []).append(str(surface))
    return _section_lines(by_section, [DRAFT_NOTE])


def merge_addresses(
    text: str, script: dict, machinery: ExamMachinery = NO_MACHINERY
) -> tuple[str, list[str]]:
    """The file with every address the exposure touches and the file does
    not yet publish appended to its section (created when absent);
    existing lines are kept verbatim. Returns the new text and the
    addresses added."""
    published = parse_surfaces(text)
    checkable = published.of("route", "page", "selector", "command")
    missing: dict[str, list[str]] = {}
    for surface in touched_surfaces(script, machinery):
        if not any(matches(p, surface) for p in checkable):
            missing.setdefault(_SECTION_FOR_KIND[surface.kind], []).append(str(surface))
    if not missing:
        return text, []
    lines = text.splitlines()
    sections: dict[str, int] = {}  # section -> index of the line after its last entry
    current = None
    for index, raw in enumerate(lines):
        header = _SECTION.match(raw)
        if header:
            current = header.group(1).lower()
            sections[current] = index + 1
        elif current is not None and raw.strip():
            sections[current] = index + 1
    added: list[str] = []
    for section in reversed(SECTIONS[:-1]):  # insert bottom-up so indexes hold
        entries = missing.get(section)
        if not entries:
            continue
        if section in sections:
            at = sections[section]
            lines[at:at] = entries
        else:
            notes_at = next(
                (i for i, raw in enumerate(lines) if raw.strip().lower() == "[notes]"),
                len(lines),
            )
            lines[notes_at:notes_at] = [f"[{section}]", *entries, ""]
        added.extend(entries)
    return "\n".join(lines).rstrip() + "\n", added


def build_notes(spec_text: str) -> list[str]:
    """Every ``Build:`` paragraph in a spec, as one string each — the
    place engineering's half used to be written, in product's file."""
    notes: list[str] = []
    current: list[str] | None = None
    for raw in spec_text.splitlines():
        opened = _BUILD_NOTE.match(raw)
        if opened:
            if current:
                notes.append(" ".join(current))
            current = [opened.group(1).strip()]
            continue
        if current is None:
            continue
        if not raw.strip():
            notes.append(" ".join(current))
            current = None
            continue
        current.append(raw.strip())
    if current:
        notes.append(" ".join(current))
    return [" ".join(n.split()) for n in notes if n.strip()]


def draft_surfaces(spec_text: str) -> str | None:
    """A ``.surfaces`` drafted from a spec's ``Build:`` notes, or None when
    it has none: every backticked ``METHOD /path`` becomes a route, every
    backticked path or selector a page, and the notes carry the prose
    verbatim so nothing is lost. Descriptions are engineering's to add."""
    notes = build_notes(spec_text)
    if not notes:
        return None
    routes: list[str] = []
    pages: list[str] = []
    for note in notes:
        for token in _BACKTICKED.findall(note):
            words = token.split()
            if len(words) >= 2 and words[0].upper() in HTTP_METHODS and words[1].startswith("/"):
                entry = f"{words[0].upper()} {words[1]}"
                if entry not in routes:
                    routes.append(entry)
            elif token.startswith("/") and " " not in token:
                if token not in pages:
                    pages.append(token)
            elif token[0] in "#.[" and "=" not in token.split("[")[0]:
                if token not in pages:
                    pages.append(token)
    lines = ["[routes]", *routes, "", "[commands]", "", "[pages]", *pages, "", "[files]", ""]
    lines += ["[notes]", *notes]
    return "\n".join(lines) + "\n"
