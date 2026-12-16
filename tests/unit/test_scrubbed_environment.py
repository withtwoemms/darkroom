"""What a subprocess darkroom starts is allowed to see.

Darkroom runs code it did not write, as the operator: the tenant's
capture hook, its ``serve`` command, its ``environment`` build, every
command an exposure names, and the agent CLIs. Scrubbing only the agent
boundary left the others inheriting the operator's shell whole, vault
token included -- and ``darkroom.toml`` is builder-writable, so a
builder holding only Read, Write and Edit reached host execution with
the operator's authority one iteration later. The OpenBao backend's
stated purpose, that a builder cannot read the exam, did not survive it.
"""

import ast
import pathlib
import subprocess

from darkroom.adapter import loads_adapter
from darkroom.environ import SCRUBBED_ENV, scrubbed_environment
from darkroom.loop import LoopContext
from darkroom.roles import AdapterAssessor

# darkroom's own tooling, invoked by a fixed program name with no tenant
# say in what runs: git needs the operator's HOME and SSH agent, docker
# needs DOCKER_HOST, and the agent CLI needs its own credential. These
# are the operator calling the operator's tools, so they inherit.
OPERATOR_TOOLS = ("git", "docker", "lsof", "claude")

SOURCE_ROOT = pathlib.Path(__file__).resolve().parents[2] / "src" / "darkroom"


def _launches() -> list[tuple[str, int, str, bool]]:
    """Every ``subprocess.run``/``Popen`` in the engine: where it is,
    what it launches, and whether it passes an explicit environment."""
    found = []
    for path in sorted(SOURCE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
                continue
            if f"{func.value.id}.{func.attr}" not in ("subprocess.run", "subprocess.Popen"):
                continue
            argv = ast.unparse(node.args[0]) if node.args else ""
            explicit = any(kw.arg == "env" for kw in node.keywords)
            found.append((path.name, node.lineno, argv, explicit))
    return found


def _is_operator_tool(argv: str) -> bool:
    """A literal list whose first element is one of darkroom's own
    programs. Anything else -- a shell, or an argv assembled elsewhere --
    can carry what the tenant wrote."""
    try:
        node = ast.parse(argv, mode="eval").body
    except SyntaxError:
        return False
    if not isinstance(node, (ast.List, ast.Tuple)) or not node.elts:
        return False
    first = node.elts[0]
    return isinstance(first, ast.Constant) and first.value in OPERATOR_TOOLS


class TestWhatTheScrubRemoves:
    def test_it_strips_the_credentials_darkroom_issues(self):
        env = scrubbed_environment({"VAULT_TOKEN": "t", "BAO_TOKEN": "t", "PATH": "/usr/bin"})
        assert env == {"PATH": "/usr/bin"}

    def test_it_keeps_everything_a_tenant_command_legitimately_needs(self):
        base = {"PATH": "/usr/bin", "HOME": "/home/op", "DATABASE_URL": "postgres://x"}
        assert scrubbed_environment(base) == base

    def test_it_reads_the_operator_s_own_environment_by_default(self, monkeypatch):
        monkeypatch.setenv("VAULT_TOKEN", "secret")
        monkeypatch.setenv("DARKROOM_TEST_MARKER", "present")
        env = scrubbed_environment()
        assert "VAULT_TOKEN" not in env
        assert env["DARKROOM_TEST_MARKER"] == "present"

    def test_the_agent_cli_s_own_credential_is_not_on_the_list(self):
        # the roles are the operator's agents and authenticate as such:
        # the trust boundary is the exam, not the model
        assert SCRUBBED_ENV == ("BAO_TOKEN", "VAULT_TOKEN")


class TestEveryBoundaryThatRunsCodeDarkroomDidNotWrite:
    def test_no_launch_inherits_the_operator_s_environment(self):
        inheriting = [
            f"{name}:{line} launches {argv}"
            for name, line, argv, explicit in _launches()
            if not explicit and not _is_operator_tool(argv)
        ]
        assert inheriting == [], (
            "these launch code the operator did not write and pass no env=, so "
            "they inherit the operator's shell whole: " + "; ".join(inheriting)
        )

    def test_the_guard_can_tell_an_operator_tool_from_a_shell(self):
        assert _is_operator_tool("['git', *args]")
        assert _is_operator_tool("['docker', 'exec', container_id, *argv]")
        assert not _is_operator_tool("['/bin/sh', '-c', command]")
        assert not _is_operator_tool("argv")


class TestTheCaptureHookInParticular:
    def test_the_tenant_s_own_command_never_sees_the_vault_token(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("VAULT_TOKEN", "the-operator-s-token")
        monkeypatch.setenv("BAO_TOKEN", "the-operator-s-token")
        leaked = tmp_path / "leaked.txt"
        adapter = loads_adapter(
            "[project]\nname = 'p'\n"
            f'[commands]\ncapture = "printenv VAULT_TOKEN BAO_TOKEN > {leaked} || true"\n'
            "[evidence]\ndir = 'evidence'\n",
            root=tmp_path,
        )
        AdapterAssessor().assess(LoopContext(adapter=adapter, scenario=None))
        assert leaked.exists(), "the capture hook did not run"
        assert leaked.read_text().strip() == ""

    def test_a_command_that_needs_the_path_still_runs(self, tmp_path):
        marker = tmp_path / "ran.txt"
        adapter = loads_adapter(
            "[project]\nname = 'p'\n"
            f'[commands]\ncapture = "touch {marker}"\n'
            "[evidence]\ndir = 'evidence'\n",
            root=tmp_path,
        )
        AdapterAssessor().assess(LoopContext(adapter=adapter, scenario=None))
        assert marker.exists()


class TestTheScrubAsAnInvariantOfTheEngine:
    def test_subprocess_is_never_reached_through_an_alias(self):
        # the guard reads `subprocess.run(...)`; a `from subprocess import
        # run` would slip past it, so the engine must not do that
        offenders = []
        for path in sorted(SOURCE_ROOT.rglob("*.py")):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "subprocess":
                    names = [a.name for a in node.names]
                    if any(n in ("run", "Popen", "call", "check_output") for n in names):
                        offenders.append(f"{path.name}:{node.lineno} imports {names}")
        assert offenders == [], "; ".join(offenders)


def test_the_module_under_test_is_the_one_the_engine_uses():
    # a second copy of the scrub list would drift; there is exactly one
    assert subprocess  # the import above is what the boundaries use
    sources = [
        p
        for p in SOURCE_ROOT.rglob("*.py")
        if "SCRUBBED_ENV = (" in p.read_text()
    ]
    assert [p.name for p in sources] == ["environ.py"]
