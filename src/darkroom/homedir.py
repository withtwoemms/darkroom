"""The darkroom home: one protected place for all operator-side material.

``~/.darkroom`` (override: ``DARKROOM_HOME``), mode 700 — the ``~/.ssh``
precedent — partitioned per project by the adapter's declared name:

    ~/.darkroom/projects/<name>/
    ├── operator.toml     auto-discovered by agent mode
    ├── backdrops.toml    shared step sequences exposures are posed against
    ├── proofs/           one folder per scenario: exposure.toml + rubric.toml
    ├── vault/            the audit log
    └── state/            loop state: evaluations, feedback, builder-log,
                          tickets, gates — outside every builder-addressable path

Relocating loop state here closes a real leak: it previously defaulted
inside the tenant, leaving judge evaluations (scores) readable by the
builder between iterations. The home is a *default*, not a cage —
explicit flags always override — but it is a default that is
structurally guaranteed to live outside every tenant.

The usual ceiling applies: mode 700 protects against other users, not a
same-UID escaped builder; secret-manager vault backends remain the
graduation path for adversarial infrastructure.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


def darkroom_home() -> Path:
    override = os.environ.get("DARKROOM_HOME")
    return Path(override).expanduser() if override else Path.home() / ".darkroom"


def project_home(project_name: str) -> Path:
    if not project_name:
        raise ValueError("a project name is required to resolve its home")
    return darkroom_home() / "projects" / project_name


def ensure_project_home(project_name: str) -> Path:
    home = darkroom_home()
    home.mkdir(parents=True, exist_ok=True)
    home.chmod(0o700)
    project = project_home(project_name)
    for sub in ("vault", "proofs", "state"):
        (project / sub).mkdir(parents=True, exist_ok=True)
    project.chmod(0o700)
    return project


def find_operator_config(project_name: str) -> Path | None:
    candidate = project_home(project_name) / "operator.toml"
    return candidate if candidate.is_file() else None


def default_vault(project_name: str) -> Path:
    return project_home(project_name) / "vault"


def exam_is_operator_side(project_name: str) -> bool:
    """Has this project's exam moved out of the tenant — an operator config,
    proofs, or sealed rubrics in the home? The home directory itself is no
    signal: ``auto`` creates it for loop state even in the quickstart's free
    stage."""
    if not project_name:
        return False
    home = project_home(project_name)
    if (home / "operator.toml").is_file():
        return True
    return _holds_proofs(home / "proofs")


def _holds_proofs(proofs: Path) -> bool:
    from darkroom.proof import proof_dirs

    return bool(proof_dirs(proofs))


def default_proofs(project_name: str) -> Path:
    return project_home(project_name) / "proofs"


def default_backdrops(project_name: str) -> Path:
    from darkroom.backdrops import BACKDROPS_FILE

    return project_home(project_name) / BACKDROPS_FILE


OLD_LAYOUT_HINT = (
    "the home holds the pre-0.20 pair (drives/*.drive.toml and vault/*.rubric.toml) "
    "and no proofs; run `darkroom migrate` to carry it into proofs/"
)


def old_layout_present(project_name: str) -> bool:
    """A home still on the pre-0.20 pair — drive scripts or vaulted rubrics
    and no proofs. Every command but ``migrate`` refuses it by name."""
    if not project_name:
        return False
    home = project_home(project_name)
    if _holds_proofs(home / "proofs"):
        return False
    return any((home / "drives").glob("*.drive.toml")) or any(
        (home / "vault").glob("*.rubric.toml")
    )


def old_layout_message(project_name: str) -> str | None:
    return OLD_LAYOUT_HINT if old_layout_present(project_name) else None


def default_state(project_name: str) -> Path:
    return project_home(project_name) / "state"


def gates_file(adapter) -> Path:
    """Where the score ratchet lives: the tenant's declared [evidence] gates
    path, else the operator home's state — loop output beside the loop's
    other state, not beside the code the builder edits."""
    if adapter.gates_declared:
        return adapter.resolve(adapter.gates_path)
    return default_state(adapter.name) / "gates.json"


# --- whether the exam has a history ---------------------------------------

#: What the exam *is*, relative to a project's home. ``state/`` is loop
#: output that changes every iteration and ``vault/`` holds the audit log;
#: counting either would make the warning below fire after every run, and a
#: warning that always fires is one the operator learns to read past.
EXAM_MATERIAL = ("proofs", "backdrops.toml")

#: ``state`` is one of: ``versioned`` (a git history holds the exam, with
#: nothing outstanding), ``uncommitted`` (a history, but not of all of it),
#: ``unversioned`` (no history at all), ``unknown`` (git could not answer).
VERSIONED, UNCOMMITTED, UNVERSIONED, UNKNOWN = (
    "versioned",
    "uncommitted",
    "unversioned",
    "unknown",
)


@dataclass(frozen=True)
class ExamVersioning:
    """What version control holds of one project's exam.

    The tenant's specs and surfaces go out in reviewed pull requests; the
    exposures and rubrics that enforce them sit in the home, where for most
    of 0.25 nothing looked. An uncommitted scratch edit in the tenant is
    recoverable — an unversioned exposure is the exam itself.
    """

    home: Path
    state: str
    uncommitted: tuple[str, ...] = ()

    @property
    def proofs(self) -> tuple[str, ...]:
        """The proof folders among the outstanding paths, named."""
        names: list[str] = []
        for path in self.uncommitted:
            parts = PurePosixPath(path).parts
            if len(parts) >= 2 and parts[0] == "proofs" and parts[1] not in names:
                names.append(parts[1])
        return tuple(names)

    def warning(self) -> str | None:
        """What to tell the operator, or ``None`` when there is no concern."""
        if self.state == UNVERSIONED:
            return (
                f"the operator home has no history ({self.home}); the exam that "
                "gates this project is versioned nowhere, so a converged gate "
                "cannot be reproduced from it"
            )
        if self.state != UNCOMMITTED:
            return None
        proofs = self.proofs
        what = (
            f"{len(proofs)} proof(s) uncommitted in the operator home — "
            + ", ".join(proofs)
            if proofs
            else f"{len(self.uncommitted)} exam path(s) uncommitted in the operator home"
        )
        return (
            f"{what} ({self.home}); a converged gate whose exposure is "
            "unversioned cannot be reproduced"
        )

    def as_dict(self) -> dict:
        return {
            "home": str(self.home),
            "state": self.state,
            "uncommitted": list(self.uncommitted),
            "proofs": list(self.proofs),
            "warning": self.warning(),
        }


def _porcelain_path(line: str) -> str:
    """The path out of one ``git status --porcelain`` line."""
    path = line[3:]
    # a rename reads "old -> new"; the new name is the one that exists
    if " -> " in path:
        path = path.split(" -> ")[-1]
    return path.strip().strip('"')


def exam_versioning(project_name: str) -> ExamVersioning:
    """Ask git what it holds of this project's exam.

    Reports rather than refuses: the loop commits in the tenant, so a dirty
    tenant would mix its checkpoints with someone's work-in-progress, while
    an unversioned home costs reproducibility and nothing else. The two
    deserve different answers.
    """
    import subprocess

    home = project_home(project_name) if project_name else None
    if home is None or not home.is_dir():
        return ExamVersioning(home=home or Path(), state=UNVERSIONED)

    def _git(*args: str) -> subprocess.CompletedProcess | None:
        try:
            return subprocess.run(
                ["git", "-C", str(home), *args], capture_output=True, text=True
            )
        except OSError:
            return None

    inside = _git("rev-parse", "--is-inside-work-tree")
    if inside is None:
        return ExamVersioning(home=home, state=UNKNOWN)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return ExamVersioning(home=home, state=UNVERSIONED)

    # porcelain paths are repo-root-relative, and a home can sit anywhere
    # inside a repo — a folder per project, or one repo over the whole home
    prefix = ""
    toplevel = _git("rev-parse", "--show-toplevel")
    if toplevel is not None and toplevel.returncode == 0:
        try:
            rel = home.resolve().relative_to(Path(toplevel.stdout.strip()).resolve())
        except ValueError:
            rel = None
        if rel is not None and str(rel) != ".":
            prefix = rel.as_posix() + "/"

    # -uall, because the collapsed form reports a whole untracked proofs/
    # directory as one line and the warning wants the proofs named
    dirty = _git(
        "status", "--porcelain", "--untracked-files=all", "--", *EXAM_MATERIAL
    )
    if dirty is None or dirty.returncode != 0:
        return ExamVersioning(home=home, state=UNKNOWN)
    paths = []
    for line in dirty.stdout.splitlines():
        if not line.strip():
            continue
        path = _porcelain_path(line)
        if prefix and path.startswith(prefix):
            path = path[len(prefix) :]
        if path not in paths:
            paths.append(path)
    outstanding = tuple(sorted(paths))
    return ExamVersioning(
        home=home,
        state=UNCOMMITTED if outstanding else VERSIONED,
        uncommitted=outstanding,
    )
