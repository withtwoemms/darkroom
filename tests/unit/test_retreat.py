"""Whether a gate's retreat point can still be reached.

Every case here is built by doing to a real repository what the delivery
workflow does to one: reword a checkpoint, squash a branch, delete a
merged branch, collect garbage. The sha the gate wrote down is the thing
those operations are least careful with.
"""

import subprocess
from datetime import datetime
from pathlib import Path

from darkroom.gates import PeakRecord
from darkroom.retreat import (
    CONTENT_HELD,
    GONE,
    HELD,
    UNKNOWN,
    UNREACHABLE,
    UNRECORDED,
    reachability,
)


def _peak(commit="", tree="", scenario="flow") -> PeakRecord:
    return PeakRecord(
        scenario=scenario,
        score=100.0,
        run_id="r",
        recorded_at=datetime(2026, 12, 2),
        rubric_version="1",
        commit=commit,
        tree=tree,
    )


class _Repo:
    """A tenant repository, built the way the workflow treats one."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        for args in (
            ["init", "-q", "-b", "main"],
            ["config", "user.email", "t@example.com"],
            ["config", "user.name", "t"],
            ["config", "commit.gpgsign", "false"],
            ["config", "tag.gpgsign", "false"],
        ):
            self.git(*args)

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def commit(self, content: str, message: str) -> tuple[str, str]:
        (self.root / "app.py").write_text(content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD^{tree}")


class TestWhatIsLeftOfARetreatPoint:
    def test_a_commit_on_a_branch_is_held(self, tmp_path):
        repo = _Repo(tmp_path / "tenant")
        commit, tree = repo.commit("x = 1", "the behavior")
        (left,) = reachability(repo.root, [_peak(commit, tree)])
        assert left.state == HELD
        assert left.held_by == "refs/heads/main"
        assert not left.at_risk

    def test_a_reworded_checkpoint_leaves_the_content_held(self, tmp_path):
        """The case that orphaned two retreat points in the field, one of
        them before its pull request was open. `auto: iteration 1 (90.0%)`
        is not a subject anyone merges, so it gets reworded -- and the
        gate wrote the pre-reword sha down before that happened."""
        repo = _Repo(tmp_path / "tenant")
        commit, tree = repo.commit("x = 1", "auto: iteration 1 (90.0%)")
        repo.git("commit", "-q", "--amend", "-m", "names the behavior that changed")

        (left,) = reachability(repo.root, [_peak(commit, tree)])
        assert left.state == CONTENT_HELD
        assert left.held_by == "refs/heads/main"
        assert not left.at_risk, "the content is on a ref; nothing is at risk"
        assert repo.git("rev-parse", "HEAD") != commit, "the sha did move"
        assert repo.git("rev-parse", "HEAD^{tree}") == tree, "the tree did not"

    def test_a_squash_merge_leaves_the_content_held(self, tmp_path):
        """A squash merge of a branch main has not moved under produces a
        commit with the branch tip's content and a different sha."""
        repo = _Repo(tmp_path / "tenant")
        repo.commit("x = 0", "the storefront")
        repo.git("checkout", "-q", "-b", "feature")
        commit, tree = repo.commit("x = 1", "auto: iteration 2 (100.0%)")
        repo.git("checkout", "-q", "main")
        repo.git("merge", "-q", "--squash", "feature")
        repo.git("commit", "-q", "-m", "ships the behavior")
        repo.git("branch", "-q", "-D", "feature")

        (left,) = reachability(repo.root, [_peak(commit, tree)])
        assert left.state == CONTENT_HELD
        assert left.held_by == "refs/heads/main"

    def test_an_orphaned_commit_whose_content_is_nowhere_is_unreachable(
        self, tmp_path
    ):
        """A rewrite that also changed the content: the sha is on no ref
        and no ref carries the tree either. Reflog only, and `git gc` is
        the clock on it -- which is the whole reason to report."""
        repo = _Repo(tmp_path / "tenant")
        commit, tree = repo.commit("x = 1", "auto: iteration 1 (90.0%)")
        (repo.root / "app.py").write_text("x = 2")
        repo.git("add", "-A")
        repo.git("commit", "-q", "--amend", "-m", "names the behavior")

        (left,) = reachability(repo.root, [_peak(commit, tree)])
        assert left.state == UNREACHABLE
        assert left.held_by == ""
        assert left.at_risk

    def test_a_collected_commit_is_gone(self, tmp_path):
        """What `git gc` does once the reflog no longer holds it. The gate
        still asserts its floor; there is simply nothing behind it."""
        repo = _Repo(tmp_path / "tenant")
        commit, tree = repo.commit("x = 1", "auto: iteration 1 (90.0%)")
        (repo.root / "app.py").write_text("x = 2")
        repo.git("add", "-A")
        repo.git("commit", "-q", "--amend", "-m", "names the behavior")
        repo.git("reflog", "expire", "--expire=now", "--all")
        repo.git("gc", "-q", "--prune=now")

        (left,) = reachability(repo.root, [_peak(commit, tree)])
        assert left.state == GONE
        assert left.at_risk

    def test_a_peak_with_neither_is_unrecorded(self, tmp_path):
        repo = _Repo(tmp_path / "tenant")
        repo.commit("x = 1", "the behavior")
        (left,) = reachability(repo.root, [_peak()])
        assert left.state == UNRECORDED
        assert left.at_risk

    def test_a_tree_alone_still_locates_the_content(self, tmp_path):
        """Every peak recorded before the tree existed carries only a sha,
        and a peak recorded by an older engine against a dirty tree
        carries neither. A tree without a commit is the better half: the
        content is named, and a ref carrying it is the way back."""
        repo = _Repo(tmp_path / "tenant")
        _, tree = repo.commit("x = 1", "the behavior")
        (left,) = reachability(repo.root, [_peak(tree=tree)])
        assert left.state == CONTENT_HELD
        assert left.held_by == "refs/heads/main"
        assert not left.at_risk

    def test_a_tag_is_a_ref_like_any_other(self, tmp_path):
        """The manual repair: tag the orphan and the retreat point holds.
        Reported as held, because it is."""
        repo = _Repo(tmp_path / "tenant")
        commit, tree = repo.commit("x = 1", "auto: iteration 1 (90.0%)")
        (repo.root / "app.py").write_text("x = 2")
        repo.git("add", "-A")
        repo.git("commit", "-q", "--amend", "-m", "names the behavior")
        repo.git("tag", "retreat/flow", commit)

        (left,) = reachability(repo.root, [_peak(commit, tree)])
        assert left.state == HELD
        assert left.held_by == "refs/tags/retreat/flow"

    def test_no_repository_answers_unknown_rather_than_gone(self, tmp_path):
        """A tenant that is not a git repository is not a tenant whose
        retreat points have been lost, and reporting them lost would send
        an operator looking for something that was never there."""
        plain = tmp_path / "not-a-repo"
        plain.mkdir()
        (left,) = reachability(plain, [_peak("abc123", "def456")])
        assert left.state == UNKNOWN
        assert not left.at_risk

    def test_every_peak_is_answered_once_and_in_order(self, tmp_path):
        repo = _Repo(tmp_path / "tenant")
        first, first_tree = repo.commit("x = 1", "one")
        second, second_tree = repo.commit("x = 2", "two")
        left = reachability(
            repo.root,
            [
                _peak(first, first_tree, scenario="older"),
                _peak(second, second_tree, scenario="newer"),
                _peak(scenario="blank"),
            ],
        )
        assert [r.scenario for r in left] == ["older", "newer", "blank"]
        # an ancestor of main is reachable from main, so both are held --
        # a retreat point does not need to be a tip to be a retreat point
        assert [r.state for r in left] == [HELD, HELD, UNRECORDED]
        assert [r.held_by for r in left[:2]] == ["refs/heads/main"] * 2
