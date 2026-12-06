"""Unit tests for the darkroom home."""

import subprocess
from pathlib import Path

import pytest

from darkroom.cli import main
from darkroom.homedir import (
    darkroom_home,
    default_state,
    default_vault,
    ensure_project_home,
    exam_versioning,
    find_operator_config,
    project_home,
)


class TestResolution:
    def test_env_override(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "custom"))
        assert darkroom_home() == tmp_path / "custom"
        assert project_home("p") == tmp_path / "custom" / "projects" / "p"

    def test_default_under_user_home(self, monkeypatch):
        monkeypatch.delenv("DARKROOM_HOME", raising=False)
        assert darkroom_home() == Path.home() / ".darkroom"

    def test_project_name_required(self):
        with pytest.raises(ValueError, match="project name"):
            project_home("")

    def test_defaults_partition_by_project(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path))
        assert default_vault("a") != default_vault("b")
        assert default_state("a").parts[-2:] == ("a", "state")


class TestEnsure:
    def test_creates_partitioned_tree_mode_700(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        project = ensure_project_home("watch")
        for sub in ("vault", "proofs", "state"):
            assert (project / sub).is_dir()
        assert ((tmp_path / "home").stat().st_mode & 0o777) == 0o700
        assert (project.stat().st_mode & 0o777) == 0o700

    def test_operator_discovery(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path))
        assert find_operator_config("p") is None
        project = ensure_project_home("p")
        (project / "operator.toml").write_text('[judge]\nmodel = "m"')
        assert find_operator_config("p") == project / "operator.toml"


class TestHomeCLI:
    def test_init_and_path(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        (tmp_path / "darkroom.toml").write_text('[project]\nname = "press"')
        monkeypatch.chdir(tmp_path)

        assert main(["home", "init"]) == 0
        out = capsys.readouterr().out
        assert "home initialized:" in out and "vault/" in out
        assert (tmp_path / "home" / "projects" / "press" / "state").is_dir()

        assert main(["home", "path"]) == 0
        assert capsys.readouterr().out.strip().endswith("projects/press")


class TestHomeDefaultsInCommands:
    def test_vault_seal_defaults_to_home(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        root = tmp_path / "tenant"
        root.mkdir()
        (root / "darkroom.toml").write_text('[project]\nname = "press"')
        proof = tmp_path / "home" / "projects" / "press" / "proofs" / "a"
        proof.mkdir(parents=True)
        (proof / "exposure.toml").write_text(
            'scenario = "a"\n[[step]]\nname = "hit"\nurl = "{base_url}/"\n'
            'expect = { status = 200 }\n'
        )
        (proof / "rubric.toml").write_text(
            'version = "1"\n[[criterion]]\nid = "c"\npoints = 1\n'
            'description = "d"\nwitnesses = ["hit"]\n'
        )
        monkeypatch.chdir(root)
        assert main(["vault", "seal"]) == 0
        assert "sealed 1 proof(s)" in capsys.readouterr().out
        assert "sealed 1 proof(s)" in (
            tmp_path / "home" / "projects" / "press" / "vault" / "audit.log"
        ).read_text()

    def test_old_layout_is_refused_by_name(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        root = tmp_path / "tenant"
        root.mkdir()
        (root / "darkroom.toml").write_text('[project]\nname = "press"')
        home = tmp_path / "home" / "projects" / "press"
        (home / "drives").mkdir(parents=True)
        (home / "drives" / "a.drive.toml").write_text('scenario = "a"\n')
        monkeypatch.chdir(root)
        for argv in (["vault", "seal"], ["expose"], ["surfaces"]):
            assert main(argv) == 2, argv
            assert "darkroom migrate" in capsys.readouterr().out

    def test_ticket_store_defaults_to_home(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        root = tmp_path / "tenant"
        root.mkdir()
        (root / "darkroom.toml").write_text('[project]\nname = "press"')
        monkeypatch.chdir(root)
        assert main(["ticket", "new", "builder", "hello"]) == 0
        capsys.readouterr()
        queue = tmp_path / "home" / "projects" / "press" / "state" / "queue" / "builder"
        assert queue.is_dir() and list(queue.glob("*.md"))
        assert not (root / ".darkroom").exists()  # nothing leaks into the tenant

class TestExamVersioning:
    """The home's own hygiene: issue #133. The tenant's dirty tree is
    refused; an unversioned exam was not even looked at, which is backwards
    — a scratch edit in the tenant is recoverable, and an uncommitted
    exposure is the exam itself."""

    def _home(self, tmp_path, monkeypatch) -> Path:
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        home = ensure_project_home("p")
        (home / "proofs" / "flow").mkdir(parents=True, exist_ok=True)
        (home / "proofs" / "flow" / "exposure.toml").write_text('name = "flow"\n')
        return home

    def _repo(self, home: Path) -> None:
        for args in (
            ["init", "-q"],
            ["config", "user.email", "t@example.com"],
            ["config", "user.name", "t"],
            ["config", "commit.gpgsign", "false"],
        ):
            subprocess.run(["git", "-C", str(home), *args], check=True)

    def _commit(self, home: Path, message: str = "exam") -> None:
        subprocess.run(["git", "-C", str(home), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(home), "commit", "-q", "-m", message], check=True
        )

    def test_a_home_with_no_repository_has_no_history(self, tmp_path, monkeypatch):
        home = self._home(tmp_path, monkeypatch)
        versioning = exam_versioning("p")
        assert versioning.state == "unversioned"
        assert versioning.home == home
        assert "versioned nowhere" in versioning.warning()

    def test_an_uncommitted_proof_is_named(self, tmp_path, monkeypatch):
        self._repo(self._home(tmp_path, monkeypatch))
        versioning = exam_versioning("p")
        assert versioning.state == "uncommitted"
        assert versioning.proofs == ("flow",)
        assert "1 proof(s) uncommitted" in versioning.warning()
        assert "flow" in versioning.warning()

    def test_a_committed_exam_says_nothing(self, tmp_path, monkeypatch):
        home = self._home(tmp_path, monkeypatch)
        self._repo(home)
        self._commit(home)
        versioning = exam_versioning("p")
        assert versioning.state == "versioned"
        assert versioning.warning() is None

    def test_loop_state_does_not_count_as_the_exam(self, tmp_path, monkeypatch):
        # state/ changes every iteration; counting it would make the warning
        # fire after every run, and one that always fires is read past
        home = self._home(tmp_path, monkeypatch)
        self._repo(home)
        self._commit(home)
        (home / "state" / "gates.json").write_text("{}")
        (home / "vault" / "audit.log").write_text("x\n")
        assert exam_versioning("p").warning() is None

    def test_a_home_nested_in_a_wider_repository(self, tmp_path, monkeypatch):
        # one repo over the whole darkroom home, rather than one per project:
        # porcelain paths then arrive repo-root-relative
        home = self._home(tmp_path, monkeypatch)
        root = tmp_path / "home"
        self._repo(root)
        versioning = exam_versioning("p")
        assert versioning.state == "uncommitted"
        assert versioning.proofs == ("flow",)
        assert all(not p.startswith("projects/") for p in versioning.uncommitted)
        assert home.is_relative_to(root)

    def test_a_home_that_does_not_exist_yet(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        assert exam_versioning("p").state == "unversioned"
