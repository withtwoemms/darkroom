"""The project adapter: ``darkroom.toml`` at a tenant project's root.

The adapter holds a project's *run-me facts* — commands, evidence paths,
spec/rubric globs — so the machinery asks the project where things live
instead of reaching in by convention (the source framework's
symlinks-as-API, retired).

**Trust rule** (load-bearing; do not relax): the tenant file lives in
the repo a builder agent edits, so everything in it is builder-writable.
It may therefore contain only configuration whose manipulation is either
futile (the builder already controls the Makefile its commands invoke)
or mechanically caught (lying globs and paths fail preflight/verify).
Judging, gating, and loop *authority* — judge models, tool allowlists,
vault locations, iteration budgets — must never be read from this file;
they belong to the operator-side configuration (arriving with the
orchestration releases). The ``[defaults]`` table is advisory only and
is overridden by operator config once an orchestrator exists.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on 3.10
    import tomli as tomllib

CURRENT_ADAPTER_SCHEMA_VERSION = "1.0"
ADAPTER_FILENAME = "darkroom.toml"

CAPTURE_COMMAND = "capture"
"""The command that produces the evidence run a judge scores."""

LEGACY_CAPTURE_COMMAND = "test"
"""What the capture hook used to be called. Still honored, because a
project whose hook silently stopped being read would hit the very defect
the rename prevents -- a passing suite, no evidence, and a judge scoring
whatever run was already on disk."""


@dataclass(frozen=True)
class ServiceSpec:
    """A dependency container the app needs (declared fact, not policy)."""

    name: str
    image: str
    port: int | None = None
    env: tuple[tuple[str, str], ...] = ()
    command: tuple[str, ...] = ()
    # an HTTP path to poll until the service answers; TCP-open alone is
    # not ready for a JVM store that accepts connections before it serves
    ready_path: str | None = None
    # how a scenario gets its own namespace on a service the run shares:
    # "database" (a database created and dropped per scenario, reaching
    # the serve template as {name.database}) or "name" (a unique token,
    # {name.name}, for an app that creates its own bucket); None shares
    # the service as-is
    fresh: str | None = None


@dataclass(frozen=True)
class ProjectAdapter:
    root: Path
    name: str
    schema_version: str = CURRENT_ADAPTER_SCHEMA_VERSION
    commands: dict[str, str] = field(default_factory=dict)
    evidence_dir: Path = Path("evidence")
    contract_path: Path | None = None
    gates_path: Path = Path("evidence-gates.json")
    spec_glob: str = ""
    defaults: dict = field(default_factory=dict)
    app_image: str = ""
    app_port: int = 8000
    environment_build: str = ""
    app_env: tuple[tuple[str, str], ...] = ()
    services: tuple[ServiceSpec, ...] = ()
    # [serve.defaults]: serve-table values every exam starts from; an
    # exam's own [serve] overrides key by key. [serve.env]: environment
    # the engine sets on the served process, templates interpolated like
    # the serve command. [browser.defaults]: the same for [browser].
    serve_defaults: dict = field(default_factory=dict)
    serve_env: tuple[tuple[str, str], ...] = ()
    browser_defaults: dict = field(default_factory=dict)
    # whether the tenant declared [evidence] gates itself; undeclared, the
    # ratchet lives in the operator home's state, not beside the code
    gates_declared: bool = True
    # [evidence] keep_runs: prune the evidence run directories to the newest
    # N after each drive, keeping any run a gate cites; unset keeps everything
    keep_runs: int | None = None
    # [evidence] workers: scenarios run side by side in this many worker
    # processes; 1 (the default) is the serial run. The CLI's --workers wins.
    workers: int = 1

    def serve_vars(self, overrides: dict | None = None) -> dict:
        merged = dict(self.serve_defaults)
        merged.update(overrides or {})
        return merged

    def browser_options(self, overrides: dict | None = None) -> dict:
        merged = dict(self.browser_defaults)
        merged.update(overrides or {})
        return merged

    def resolve(self, relative: Path) -> Path:
        relative = Path(relative)
        return relative if relative.is_absolute() else self.root / relative

    def command(self, name: str, **substitutions) -> str:
        """The named command with its ``{placeholders}`` substituted."""
        if name not in self.commands:
            raise KeyError(f"command '{name}' is not declared in {ADAPTER_FILENAME}")
        template = self.commands[name]
        try:
            return template.format(**substitutions)
        except KeyError as exc:
            raise ValueError(
                f"command '{name}' needs a value for {{{exc.args[0]}}}"
            ) from None

    @property
    def capture_key(self) -> str | None:
        """Which declared command is the capture hook, or None.

        The hook produces the evidence run a judge scores. It was called
        ``test``, which named the wrong thing: every project already has
        a thing called test and it is the unit suite, so the natural
        mapping -- ``test = "make test"`` -- is wrong in a way that costs
        a whole campaign, because the suite passes, writes no evidence,
        and the judge re-scores whatever run was already on disk.

        ``capture`` is the name now. ``test`` still works, because a
        silent stop would reproduce the exact failure this rename exists
        to prevent, and preflight says so.
        """
        for key in (CAPTURE_COMMAND, LEGACY_CAPTURE_COMMAND):
            if key in self.commands:
                return key
        return None

    @property
    def capture_template(self) -> str:
        """The capture hook's unsubstituted template, empty if undeclared."""
        key = self.capture_key
        return self.commands[key] if key else ""

    def capture_command(self, **substitutions) -> str:
        """The capture hook with its ``{placeholders}`` substituted."""
        key = self.capture_key
        if key is None:
            raise KeyError(
                f"no '{CAPTURE_COMMAND}' command is declared in "
                f"{ADAPTER_FILENAME}; nothing can produce evidence"
            )
        return self.command(key, **substitutions)

    def spec_files(self) -> list[Path]:
        return sorted(self.root.glob(self.spec_glob)) if self.spec_glob else []

    def behavior_of(self, scenario: str) -> str:
        """The scenario's ``Feature:`` line — product's own sentence for
        what the scenario is about.

        Used where a machine has to name a behavior to a person (a
        checkpoint subject, a closing commit) and would otherwise print a
        snake_case identifier. Product already wrote the sentence; nothing
        here rewrites it, because de-snake-casing and re-voicing arbitrary
        English with string rules goes wrong on the fourth scenario.

        Falls back to the scenario name itself when there is no spec glob,
        no spec whose stem matches, or no ``Feature:`` line in it — so a
        project with no specs still gets a usable label rather than an
        error.
        """
        if not scenario:
            return ""
        for spec in self.spec_files():
            if spec.stem != scenario:
                continue
            try:
                text = spec.read_text()
            except OSError:
                break
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("Feature:"):
                    title = stripped[len("Feature:"):].strip()
                    if title:
                        return title
            break
        return scenario


def _keep_runs(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("[evidence] keep_runs must be a positive integer")
    return value


def _workers(value) -> int:
    if value is None:
        return 1
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("[evidence] workers must be a positive integer")
    return value


def loads_adapter(text: str, root: Path) -> ProjectAdapter:
    data = tomllib.loads(text)
    project = data.get("project", {})
    name = project.get("name", "")
    if not name:
        raise ValueError("adapter is missing [project] name")

    evidence = data.get("evidence", {})
    scenarios = data.get("scenarios", {})
    contract = evidence.get("contract")

    commands = data.get("commands", {})
    for cmd_name, cmd in commands.items():
        if not isinstance(cmd, str) or not cmd.strip():
            raise ValueError(f"command '{cmd_name}' must be a non-empty string")

    environment = data.get("environment", {})
    services = tuple(
        ServiceSpec(
            name=svc.get("name", ""),
            image=svc.get("image", ""),
            port=svc.get("port"),
            env=tuple(sorted((svc.get("env") or {}).items())),
            command=tuple(svc.get("command") or ()),
            ready_path=svc.get("ready_path"),
            fresh=svc.get("fresh"),
        )
        for svc in environment.get("services", [])
    )
    for svc in services:
        if not svc.name or not svc.image:
            raise ValueError("[[environment.services]] entries need name and image")
        if svc.fresh not in (None, "database", "name"):
            raise ValueError(
                f"[[environment.services]] {svc.name}: fresh must be \"database\" or \"name\""
            )
        if not all(isinstance(part, str) for part in svc.command):
            raise ValueError(
                f"[[environment.services]] {svc.name}: command must be an array of strings"
            )
        if svc.ready_path is not None and (
            not isinstance(svc.ready_path, str)
            or not svc.ready_path.startswith("/")
            or svc.port is None
        ):
            raise ValueError(
                f"[[environment.services]] {svc.name}: ready_path must be an HTTP path "
                "starting with '/' on a service that declares a port"
            )

    serve_table = data.get("serve", {})
    serve_env = serve_table.get("env") or {}
    for key, template in serve_env.items():
        if not isinstance(template, str):
            raise ValueError(f"[serve.env] {key} must be a string template")
    browser_table = data.get("browser", {})

    return ProjectAdapter(
        root=Path(root),
        name=name,
        serve_defaults=dict(serve_table.get("defaults") or {}),
        serve_env=tuple(sorted(serve_env.items())),
        browser_defaults=dict(browser_table.get("defaults") or {}),
        app_image=environment.get("app_image", ""),
        app_port=int(environment.get("app_port", 8000)),
        environment_build=environment.get("build", ""),
        app_env=tuple(sorted((environment.get("app_env") or {}).items())),
        services=services,
        schema_version=str(
            data.get("schema_version", CURRENT_ADAPTER_SCHEMA_VERSION)
        ),
        commands=dict(commands),
        evidence_dir=Path(evidence.get("dir", "evidence")),
        contract_path=Path(contract) if contract else None,
        gates_path=Path(evidence.get("gates", "evidence-gates.json")),
        gates_declared="gates" in evidence,
        keep_runs=_keep_runs(evidence.get("keep_runs")),
        workers=_workers(evidence.get("workers")),
        spec_glob=scenarios.get("spec_glob", ""),
        defaults=dict(data.get("defaults", {})),
    )


def load_adapter(path: Path) -> ProjectAdapter:
    path = Path(path)
    return loads_adapter(path.read_text(), root=path.parent)


def find_adapter(start: Path | None = None) -> Path | None:
    """Locate ``darkroom.toml`` in ``start`` or its parents (pyproject-style)."""
    current = Path(start) if start else Path.cwd()
    for candidate in [current, *current.parents]:
        adapter = candidate / ADAPTER_FILENAME
        if adapter.is_file():
            return adapter
    return None
