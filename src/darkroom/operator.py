"""Operator configuration: the authority-side counterpart to darkroom.toml.

Everything the trust rule bars from the tenant file lives here — judge
and builder models, tool allowlists, invocation templates, per-role
wall clocks, the vault location, and loop policy. This file must never
live inside the tenant repository; ``darkroom auto`` requires it
explicitly (no default location) precisely so it cannot be discovered
from builder-writable space.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on 3.10
    import tomli as tomllib

from darkroom.loop import DEFAULT_MAX_TIMEOUTS, LoopPolicy

# --output-format json makes the CLI report token usage and cost on
# stdout, which the loop meters into usage.jsonl; a custom template
# without it still works — its usage records are just partial.
DEFAULT_INVOKE = (
    "claude -p --model {model} --output-format json "
    '--allowed-tools "{tools}" {add_dirs} < {prompt}'
)

JUDGE_DEFAULT_TOOLS = ["Read", "Write", "Glob", "Grep"]
BUILDER_DEFAULT_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep"]
BUILDER_DIAGNOSTIC_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep", "Bash"]

# How long one call may run, per role: a judge reads evidence and writes
# a verdict, a builder reads a codebase and edits it, so their appetites
# differ. Reaching the limit is an outcome the loop records, not a crash
# — the campaign continues and the next call is told — and a run of
# them by one role is what ends it, so the operator owns both numbers.
JUDGE_DEFAULT_TIMEOUT = 1800.0
BUILDER_DEFAULT_TIMEOUT = 3600.0


@dataclass(frozen=True)
class RoleConfig:
    model: str
    tools: tuple[str, ...]
    invoke: str = DEFAULT_INVOKE
    template_path: Path | None = None
    escalated_model: str | None = None
    diagnostic_tools: tuple[str, ...] = ()
    timeout: float = JUDGE_DEFAULT_TIMEOUT
    # consecutive timeouts of this role that end the campaign; 1 stops
    # on the first
    max_timeouts: int = DEFAULT_MAX_TIMEOUTS


@dataclass(frozen=True)
class OperatorConfig:
    judge: RoleConfig
    builder: RoleConfig
    vault_backend: str = "filesystem"
    vault_path: Path | None = None
    vault_url: str = ""
    vault_mount: str = "secret"
    vault_kv_path: str = ""
    containers_mode: str = "auto"
    loop: LoopPolicy = field(default_factory=LoopPolicy)


def _timeout(raw: dict, role: str, default: float) -> float:
    """A role's wall clock in seconds. Refused rather than quietly
    accepted when it is not a positive number: ``timeout = 0`` would
    kill every call the moment it started, and the failure would read
    as an agent that cannot work."""
    value = raw.get("timeout", default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"[{role}] timeout must be a number of seconds")
    if value <= 0:
        raise ValueError(f"[{role}] timeout must be greater than zero")
    return float(value)


def _max_timeouts(raw: dict, role: str) -> int:
    """How many of this role's consecutive timeouts end the campaign.
    One timeout is tolerated by default because the next iteration
    re-drives and re-judges, so its feedback is new; 1 is the operator
    asking to stop on the first."""
    value = raw.get("max_timeouts", DEFAULT_MAX_TIMEOUTS)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"[{role}] max_timeouts must be a whole number")
    if value < 1:
        raise ValueError(f"[{role}] max_timeouts must be at least 1")
    return value


def loads_operator(text: str) -> OperatorConfig:
    data = tomllib.loads(text)

    judge_raw = data.get("judge", {})
    builder_raw = data.get("builder", {})
    vault_raw = data.get("vault", {})
    loop_raw = data.get("loop", {})

    judge = RoleConfig(
        model=judge_raw.get("model", "claude-opus-5"),
        tools=tuple(judge_raw.get("tools", JUDGE_DEFAULT_TOOLS)),
        invoke=judge_raw.get("invoke", {}).get("command", DEFAULT_INVOKE)
        if isinstance(judge_raw.get("invoke"), dict)
        else judge_raw.get("invoke", DEFAULT_INVOKE),
        template_path=Path(judge_raw["template"]) if "template" in judge_raw else None,
        timeout=_timeout(judge_raw, "judge", JUDGE_DEFAULT_TIMEOUT),
        max_timeouts=_max_timeouts(judge_raw, "judge"),
    )
    builder = RoleConfig(
        model=builder_raw.get("model", "claude-sonnet-5"),
        tools=tuple(builder_raw.get("tools", BUILDER_DEFAULT_TOOLS)),
        invoke=builder_raw.get("invoke", {}).get("command", DEFAULT_INVOKE)
        if isinstance(builder_raw.get("invoke"), dict)
        else builder_raw.get("invoke", DEFAULT_INVOKE),
        template_path=Path(builder_raw["template"])
        if "template" in builder_raw
        else None,
        escalated_model=builder_raw.get("escalated_model", "claude-opus-5"),
        diagnostic_tools=tuple(
            builder_raw.get("diagnostic_tools", BUILDER_DIAGNOSTIC_TOOLS)
        ),
        timeout=_timeout(builder_raw, "builder", BUILDER_DEFAULT_TIMEOUT),
        max_timeouts=_max_timeouts(builder_raw, "builder"),
    )

    defaults = LoopPolicy()
    loop = LoopPolicy(
        max_iterations=loop_raw.get("max_iterations", defaults.max_iterations),
        target_score=loop_raw.get("target_score", defaults.target_score),
        diagnostic_after=loop_raw.get("diagnostic_after", defaults.diagnostic_after),
        escalate_model_after=loop_raw.get(
            "escalate_model_after", defaults.escalate_model_after
        ),
        reprint_on_regression=loop_raw.get(
            "reprint_on_regression", defaults.reprint_on_regression
        ),
        pause_escalation_on_blocker=loop_raw.get(
            "pause_escalation_on_blocker", defaults.pause_escalation_on_blocker
        ),
    )

    backend = vault_raw.get("backend", "filesystem")
    path_raw = vault_raw.get("path")
    if backend == "openbao":
        vault_path, kv_path = None, (path_raw or "")
    else:
        vault_path = Path(path_raw).expanduser() if path_raw else None
        kv_path = ""
    return OperatorConfig(
        judge=judge,
        builder=builder,
        vault_backend=backend,
        vault_path=vault_path,
        vault_url=vault_raw.get("url", ""),
        vault_mount=vault_raw.get("mount", "secret"),
        vault_kv_path=kv_path,
        containers_mode=data.get("containers", {}).get("mode", "auto"),
        loop=loop,
    )


def load_operator(path: Path) -> OperatorConfig:
    return loads_operator(Path(path).read_text())


def build_vault(config: OperatorConfig, project_name: str):
    """The configured rubric vault backend for a project."""
    if config.vault_backend == "openbao":
        from darkroom.vault import VaultError
        from darkroom.vault_openbao import OpenBaoVault

        if not config.vault_url:
            raise VaultError("[vault] backend = 'openbao' needs a url")
        kv_path = config.vault_kv_path or f"darkroom/{project_name}/rubrics"
        return OpenBaoVault(
            url=config.vault_url, path=kv_path, mount=config.vault_mount
        )
    from darkroom.homedir import default_backdrops, default_proofs, default_vault
    from darkroom.vault import FilesystemVault

    return FilesystemVault(
        config.vault_path or default_vault(project_name),
        proofs=default_proofs(project_name),
        backdrops=default_backdrops(project_name),
    )
