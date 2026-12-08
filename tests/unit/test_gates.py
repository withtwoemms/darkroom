"""Unit tests for peak gates and run diffing."""

from datetime import datetime
from pathlib import Path

from darkroom.evaluation import CriterionResult, Evaluation, ScenarioEvaluation
from darkroom.gates import (
    GateFile,
    PeakRecord,
    check_gates,
    dumps_gates,
    has_regressions,
    loads_gates,
    provenance_findings,
    retreat_point,
    retreat_tree,
    update_gates,
)
from darkroom.model import EvidenceItem, RunManifest, ScenarioBundle
from darkroom.rundiff import diff_runs


def _evaluation(score_pairs, rubric_version="1", run_id="r2") -> Evaluation:
    """score_pairs: list of (scenario, earned, possible)."""
    return Evaluation(
        run_id=run_id,
        evaluated_at=datetime(2026, 9, 19),
        rubric_version=rubric_version,
        scenarios=[
            ScenarioEvaluation(
                scenario=name,
                criteria=[
                    CriterionResult(
                        criterion="c",
                        passed=earned >= possible,
                        points_earned=earned,
                        points_possible=possible,
                    )
                ]
                if possible
                else [],
            )
            for name, earned, possible in score_pairs
        ],
    )


def _peak(scenario, score, rubric_version="1") -> PeakRecord:
    return PeakRecord(
        scenario=scenario,
        score=score,
        run_id="r1",
        recorded_at=datetime(2026, 9, 18),
        rubric_version=rubric_version,
        commit="abc1234",
        tree="7ee1234",
    )


class TestCheckGates:
    def test_held_at_or_above_peak(self):
        gates = GateFile(peaks=[_peak("flow", 80.0)])
        findings = check_gates(gates, _evaluation([("flow", 9, 10)]))
        assert findings[0].kind == "held"
        assert not has_regressions(findings)

    def test_regression_below_peak(self):
        gates = GateFile(peaks=[_peak("flow", 95.0)])
        findings = check_gates(gates, _evaluation([("flow", 8, 10)]))
        assert findings[0].kind == "regression"
        assert "below peak 95.0" in findings[0].message
        assert "run r1" in findings[0].message
        assert "commit abc1234" in findings[0].message
        assert has_regressions(findings)

    def test_rubric_mismatch_is_stale_not_regression(self):
        gates = GateFile(peaks=[_peak("flow", 95.0, rubric_version="1")])
        findings = check_gates(
            gates, _evaluation([("flow", 5, 10)], rubric_version="2")
        )
        assert findings[0].kind == "stale-peak"
        assert not has_regressions(findings)

    def test_ungated_and_unscored(self):
        gates = GateFile()
        findings = check_gates(
            gates, _evaluation([("new_flow", 5, 10), ("empty", 0, 0)])
        )
        kinds = {f.scenario: f.kind for f in findings}
        assert kinds == {"new_flow": "ungated", "empty": "ungated"}


class TestUpdateGates:
    def test_first_evaluation_sets_peaks(self):
        new_gates, _ = update_gates(GateFile(), _evaluation([("flow", 9, 10)]), commit="def5678")
        peak = new_gates.peak_for("flow")
        assert peak.score == 90.0
        assert peak.run_id == "r2"
        assert peak.commit == "def5678"

    def test_ratchets_upward(self):
        gates = GateFile(peaks=[_peak("flow", 80.0)])
        new_gates, _ = update_gates(gates, _evaluation([("flow", 9, 10)]))
        assert new_gates.peak_for("flow").score == 90.0

    def test_regression_keeps_old_peak(self):
        gates = GateFile(peaks=[_peak("flow", 95.0)])
        new_gates, findings = update_gates(gates, _evaluation([("flow", 8, 10)]))
        assert new_gates.peak_for("flow").score == 95.0
        assert has_regressions(findings)

    def test_rubric_mismatch_rebaselines(self):
        gates = GateFile(peaks=[_peak("flow", 95.0, rubric_version="1")])
        new_gates, _ = update_gates(
            gates, _evaluation([("flow", 5, 10)], rubric_version="2")
        )
        peak = new_gates.peak_for("flow")
        assert peak.score == 50.0
        assert peak.rubric_version == "2"

    def test_absent_scenarios_keep_peaks(self):
        gates = GateFile(peaks=[_peak("other", 70.0)])
        new_gates, _ = update_gates(gates, _evaluation([("flow", 9, 10)]))
        assert new_gates.peak_for("other").score == 70.0


class TestProvenanceFindings:
    """A peak is a claim about a commit. These are the ways an evaluation
    can say, in its own provenance, that the claim would be false — the
    likeliest of them by accident rather than by cheating: scoring an old
    manifest and ratcheting it against today's code."""

    def _stamped(self, **provenance) -> Evaluation:
        evaluation = _evaluation([("flow", 10, 10)])
        evaluation.provenance = provenance
        return evaluation

    def test_clean_provenance_has_nothing_to_report(self):
        stamped = self._stamped(tenant_commit="abc", tenant_dirty=False)
        assert provenance_findings(stamped, commit="abc") == []

    def test_a_commit_the_evidence_was_not_judged_against(self):
        stamped = self._stamped(tenant_commit="aaaaaaaaaaaa")
        findings = provenance_findings(stamped, commit="bbbbbbbbbbbb")
        assert [f.kind for f in findings] == ["commit-mismatch"]
        assert "aaaaaaaaaaaa" in findings[0].message

    def test_a_dirty_tree_is_reported_without_a_commit_to_compare(self):
        stamped = self._stamped(tenant_dirty=True)
        assert [f.kind for f in provenance_findings(stamped)] == [
            "no-retreat-point",
            "dirty-tree",
        ]

    def test_a_rubric_version_the_judge_was_not_handed(self):
        stamped = self._stamped(tenant_commit="abc", rubric_versions={"flow": "3"})
        findings = provenance_findings(stamped, commit="abc")
        assert [f.kind for f in findings] == ["rubric-version-mismatch"]
        assert "'3'" in findings[0].message

    def test_an_unstamped_evaluation_claims_nothing_about_a_commit(self):
        """Evaluations written before schema 1.1 carry no provenance, so
        there is no claim for a recorded commit to contradict. The peak
        is still recorded either way, which is its own finding."""
        plain = _evaluation([("flow", 10, 10)])
        assert [f.kind for f in provenance_findings(plain)] == ["no-retreat-point"]
        assert [f.kind for f in provenance_findings(plain, commit="abc")] == [
            "no-provenance"
        ]

    def test_a_peak_with_no_commit_is_reported(self):
        """The case the guard was silent on: every other finding says a
        recorded commit is wrong about the evidence, and this one says
        there is no commit to be wrong. A gate whose peak records none
        asserts a floor with nothing to retreat to, so --strict-provenance
        has something to refuse."""
        stamped = self._stamped(tenant_commit="abc", tenant_dirty=False)
        assert [f.kind for f in provenance_findings(stamped)] == ["no-retreat-point"]
        assert provenance_findings(stamped, commit="abc") == []


class TestRetreatPoint:
    """Which commit a peak records when the caller names none. The
    evaluation was judged against a commit and says so; asking the
    operator to retype it is how a gate ends up with none."""

    def _stamped(self, **provenance) -> Evaluation:
        evaluation = _evaluation([("flow", 10, 10)])
        evaluation.provenance = provenance
        return evaluation

    def test_an_explicit_commit_wins(self):
        stamped = self._stamped(tenant_commit="from_evidence")
        assert retreat_point(stamped, "from_operator") == "from_operator"

    def test_the_commit_the_evidence_was_judged_against_stands_in(self):
        stamped = self._stamped(tenant_commit="from_evidence", tenant_dirty=False)
        assert retreat_point(stamped) == "from_evidence"

    def test_a_dirty_tree_yields_no_retreat_point(self):
        """The uncommitted work is part of what scored, so the commit
        describes the evidence no better than any other sha. Recording
        nothing is reported; recording the sha would not be."""
        stamped = self._stamped(tenant_commit="from_evidence", tenant_dirty=True)
        assert retreat_point(stamped) == ""
        assert "no-retreat-point" in [
            f.kind for f in provenance_findings(stamped, retreat_point(stamped))
        ]

    def test_a_dirty_tree_does_not_override_an_explicit_commit(self):
        stamped = self._stamped(tenant_commit="from_evidence", tenant_dirty=True)
        assert retreat_point(stamped, "from_operator") == "from_operator"

    def test_an_unstamped_evaluation_offers_nothing(self):
        assert retreat_point(_evaluation([("flow", 10, 10)])) == ""

    def test_the_tree_comes_from_the_evidence_too(self):
        stamped = self._stamped(
            tenant_commit="c0ffee", tenant_tree="7ee", tenant_dirty=False
        )
        assert retreat_tree(stamped, "c0ffee") == "7ee"
        assert retreat_tree(stamped, "c0ffee", tree="explicit") == "explicit"

    def test_a_dirty_tree_yields_no_tree_either(self):
        stamped = self._stamped(
            tenant_commit="c0ffee", tenant_tree="7ee", tenant_dirty=True
        )
        assert retreat_tree(stamped, "c0ffee") == ""

    def test_a_tree_is_never_paired_with_a_commit_it_does_not_belong_to(self):
        """The whole point of the field is that the pair describes one
        state. An operator naming a different commit than the evidence
        was judged against gets no tree rather than the judged commit's
        -- which would read as a clean pair and be a lie about both."""
        stamped = self._stamped(
            tenant_commit="c0ffee", tenant_tree="7ee", tenant_dirty=False
        )
        assert retreat_tree(stamped, "something_else") == ""
        assert retreat_tree(stamped, "") == "7ee", (
            "with no commit named, the evidence's own pair stands"
        )

    def test_an_evaluation_from_before_the_tree_existed_offers_none(self):
        """Every provenance stamped before this release has a
        `tenant_commit` and no `tenant_tree`. The commit still resolves;
        the tree is simply absent, which is what an older peak looks
        like."""
        stamped = self._stamped(tenant_commit="c0ffee", tenant_dirty=False)
        assert retreat_point(stamped) == "c0ffee"
        assert retreat_tree(stamped, "c0ffee") == ""

    def test_a_ratcheted_peak_carries_it(self):
        """End to end through the pure pair the command composes: the
        peak written from an evaluation nobody typed a commit for still
        names the commit that earned it."""
        stamped = self._stamped(
            tenant_commit="deadbeef", tenant_tree="7ee", tenant_dirty=False
        )
        new_gates, _ = update_gates(
            GateFile(),
            stamped,
            commit=retreat_point(stamped),
            tree=retreat_tree(stamped, retreat_point(stamped)),
        )
        peak = new_gates.peak_for("flow")
        assert peak.commit == "deadbeef"
        assert peak.tree == "7ee"


class TestGatesRoundTrip:
    def test_a_file_written_before_the_tree_existed_still_loads(self):
        """Gates 1.0 files have no `tree`. Loading one is not a migration
        and must not be a failure: the peak keeps its score and its
        commit, and the tree is absent until the next ratchet."""
        one_oh = (
            '{"schema_version": "1.0", "project": "relay", "peaks": ['
            '{"scenario": "flow", "score": 88.5, "run_id": "r",'
            ' "recorded_at": "2026-09-18T00:00:00", "rubric_version": "1",'
            ' "commit": "abc1234"}]}'
        )
        peak = loads_gates(one_oh).peak_for("flow")
        assert peak.commit == "abc1234"
        assert peak.tree == ""

    def test_dumps_loads(self):
        gates = GateFile(project="bookbinder", peaks=[_peak("flow", 88.5)])
        loaded = loads_gates(dumps_gates(gates))
        assert loaded.project == "bookbinder"
        peak = loaded.peak_for("flow")
        assert peak.score == 88.5
        assert peak.rubric_version == "1"
        assert peak.commit == "abc1234"
        assert peak.tree == "7ee1234"


class TestRunDiff:
    def _manifest(self, spec) -> RunManifest:
        return RunManifest(
            run_id="r",
            scenarios=[
                ScenarioBundle(
                    scenario=name,
                    items=[
                        EvidenceItem(
                            kind=kind,
                            mime="application/octet-stream",
                            path=Path(f"{name}/{step}.bin"),
                            scenario=name,
                            step=step,
                            captured_at=datetime(2026, 1, 1),
                        )
                        for kind, step in items
                    ],
                )
                for name, items in spec.items()
            ],
        )

    def test_identical_runs(self):
        spec = {"flow": [("log", "state")]}
        assert diff_runs(self._manifest(spec), self._manifest(spec)).unchanged

    def test_scenario_and_item_changes(self):
        old = self._manifest({"flow": [("log", "a")], "gone": [("log", "x")]})
        new = self._manifest(
            {"flow": [("log", "a"), ("screenshot", "b")], "fresh": []}
        )
        diff = diff_runs(old, new)
        assert diff.scenarios_added == ["fresh"]
        assert diff.scenarios_removed == ["gone"]
        assert diff.items_added == {"flow": ["screenshot:b"]}
        assert diff.items_removed == {}
