"""Whether a gate's retreat point can still be reached.

A gate asserts that no future run ships a scenario below its recorded
peak, and the peak names the commit that cleared it so there is
somewhere to retreat to. That name is only as good as the repository's
willingness to keep it, and the ordinary workflow is not willing: a
squash merge replaces the branch's commits with one of its own, and
rewording a checkpoint -- which every converged branch wanted before
0.26 named its own closing commit -- rewrites the sha the gate had
already written down. Four retreat points in one tenant's ten gates
were measured unreachable or unrecorded, two of them orphaned before
their pull request was even opened.

So a peak records content as well as history (``tree``), and this
module reads the pair back. The tree is what survives a rewrite; the
commit is what survives nothing but is far easier to act on. Reading
them together is what lets the answer distinguish *the retreat point
is gone* from *the retreat point moved and here is where the content
is now*, which are the same sha and completely different news.

Nothing here keeps anything alive. A tree id prunes with the last
commit that reaches it, which is why the report exists: an operator
told that a retreat point is unreachable still has the two weeks
``gc.pruneExpire`` allows to tag it, and an operator told nothing has
until the next ``git gc`` and no warning that it mattered.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from darkroom.gates import PeakRecord

#: the recorded commit is reachable from a ref — nothing to do
HELD = "held"
#: the commit is not reachable, but a ref carries the content it held.
#: This is the rewrite case, and the reason the tree is recorded at all.
CONTENT_HELD = "content-held"
#: the commit object exists but no ref reaches it and no ref carries its
#: content: reflog only, and ``git gc`` is the clock on it
UNREACHABLE = "unreachable"
#: the commit object is gone and no ref carries its content
GONE = "gone"
#: the peak names neither a commit nor a tree
UNRECORDED = "unrecorded"
#: there is no repository to ask, or git could not be run
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Retreat:
    """What is left of one peak's retreat point."""

    scenario: str
    commit: str
    tree: str
    state: str
    held_by: str = ""  # the ref that holds it, when one does

    @property
    def at_risk(self) -> bool:
        """Whether an operator should act before the next ``git gc``.

        ``content-held`` is not at risk: the content is on a ref, so the
        peak describes something that still exists. It is worth
        repointing at leisure, not worth a warning.
        """
        return self.state in (UNREACHABLE, GONE, UNRECORDED)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True
        )
    except OSError:
        return None


def _ref_trees(root: Path) -> dict[str, str] | None:
    """Every ref's tree id, as ``{tree: refname}``.

    One ``for-each-ref`` and one ``rev-parse`` for the whole repository
    rather than a call per peak. The first ref named for a tree wins,
    which makes the answer stable rather than alphabetical-by-accident.
    """
    listed = _git(root, "for-each-ref", "--format=%(refname)")
    if listed is None or listed.returncode != 0:
        return None
    refs = [line for line in listed.stdout.splitlines() if line]
    if not refs:
        return {}
    resolved = _git(root, "rev-parse", *[f"{ref}^{{tree}}" for ref in refs])
    if resolved is None or resolved.returncode != 0:
        return None
    trees = resolved.stdout.split()
    if len(trees) != len(refs):
        # A ref that did not resolve shifts every pairing after it, and a
        # tree attributed to the wrong ref is a worse answer than none:
        # it would report content held where no ref carries it.
        return None
    by_tree: dict[str, str] = {}
    for ref, tree in zip(refs, trees, strict=True):
        by_tree.setdefault(tree, ref)
    return by_tree


def _reachable(root: Path) -> dict[str, str] | None:
    """Every commit any ref reaches, as ``{sha: a ref reaching it}``.

    One traversal for the whole repository. The obvious implementation
    -- ``for-each-ref --contains <sha>`` per peak -- walks history once
    per ref per peak, and measured 183ms per peak on a tenant with 101
    gates: 18 seconds to answer a question ``status`` asks every time it
    runs. This is one walk of the same repository's 573 commits in 48ms,
    and the per-peak answer is then a dict lookup.

    ``%S`` names the ref the traversal reached a commit from, so a
    retreat point held only by an undeleted merged branch can be told
    from one on the mainline -- the difference between a retreat point
    and a retreat point somebody is one ``git branch -d`` from losing.
    When several refs reach a commit the traversal names one of them, so
    this says *a* ref holds it, never *only* that ref.
    """
    walked = _git(root, "log", "--all", "--source", "--format=%H %S")
    if walked is None or walked.returncode != 0:
        return None
    reached: dict[str, str] = {}
    for line in walked.stdout.splitlines():
        sha, _, ref = line.partition(" ")
        if sha:
            reached.setdefault(sha, ref)
    return reached


def reachability(root: Path, peaks: list[PeakRecord]) -> list[Retreat]:
    """What is left of each peak's retreat point in the tenant at ``root``.

    Reports; refuses and repairs nothing. A gate whose retreat point has
    gone is still a gate, and the score it holds is still the score that
    was earned -- what is lost is the way back, which is the operator's
    to restore and not this function's to guess at.

    Four git calls for the whole file, plus one cheap call for each peak
    that names something other than a full sha or that no ref reaches.
    Nothing here walks history more than once.
    """
    root = Path(root)
    inside = _git(root, "rev-parse", "--is-inside-work-tree")
    if inside is None or inside.returncode != 0 or inside.stdout.strip() != "true":
        return [Retreat(p.scenario, p.commit, p.tree, UNKNOWN) for p in peaks]

    by_tree = _ref_trees(root)
    reached = _reachable(root)
    if by_tree is None or reached is None:
        return [Retreat(p.scenario, p.commit, p.tree, UNKNOWN) for p in peaks]

    return [_one(root, peak, by_tree, reached) for peak in peaks]


def _is_full_sha(value: str) -> bool:
    return len(value) == 40 and all(c in "0123456789abcdef" for c in value)


def _one(
    root: Path,
    peak: PeakRecord,
    by_tree: dict[str, str],
    reached: dict[str, str],
) -> Retreat:
    content_on = by_tree.get(peak.tree, "") if peak.tree else ""

    if not peak.commit:
        # No commit and no tree is a peak with no provenance at all. A
        # tree alone is the better half of one: the content is named,
        # and if a ref still carries it the way back is intact.
        if content_on:
            return Retreat(peak.scenario, "", peak.tree, CONTENT_HELD, content_on)
        return Retreat(peak.scenario, "", peak.tree, UNRECORDED)

    sha = peak.commit
    if not _is_full_sha(sha):
        # `--commit` takes any ref, so a peak may name a branch or an
        # abbreviated sha. Resolving it walks no history, and skipping it
        # would report a perfectly good retreat point as gone for the
        # sole reason that it was not spelled out in full.
        resolved = _git(root, "rev-parse", "--verify", f"{sha}^{{commit}}")
        if resolved is not None and resolved.returncode == 0:
            sha = resolved.stdout.strip() or sha

    held_by = reached.get(sha, "")
    if held_by:
        return Retreat(peak.scenario, peak.commit, peak.tree, HELD, held_by)
    if content_on:
        return Retreat(
            peak.scenario, peak.commit, peak.tree, CONTENT_HELD, content_on
        )

    # No ref reaches it. Whether the object is still there decides
    # between a retreat point there is still time to tag and one there
    # is not, so it is worth the one call that tells them apart.
    exists = _git(root, "cat-file", "-e", f"{sha}^{{commit}}")
    if exists is not None and exists.returncode == 0:
        return Retreat(peak.scenario, peak.commit, peak.tree, UNREACHABLE)
    return Retreat(peak.scenario, peak.commit, peak.tree, GONE)
