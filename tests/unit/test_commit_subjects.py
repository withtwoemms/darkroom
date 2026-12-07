"""What a checkpoint and a closing commit say about themselves.

The engine names a behavior to a person twice: in an iteration
checkpoint, and in the commit a converged run closes with. Before these,
a subject carried the score the build was *answering* -- which reads as
what the commit achieved -- named no scenario, and never appeared at all
on convergence, so the tip of a campaign that reached 100.0 was labelled
with the score that prompted its last build.
"""

import pytest

from darkroom.adapter import ProjectAdapter
from darkroom.loop import (
    CHECKPOINT_MARKER,
    checkpoint_label,
    closing_label,
)


def _tenant(tmp_path, spec: str | None, name="a_quote_opens"):
    root = tmp_path / "tenant"
    (root / "scenarios").mkdir(parents=True)
    if spec is not None:
        (root / "scenarios" / f"{name}.feature").write_text(spec)
    return ProjectAdapter(
        root=root, name="t", scenario_options={"specs": "scenarios/*.feature"}
    )


class TestTheBehaviorAScenarioNames:
    def test_the_feature_line_is_product_s_own_sentence(self, tmp_path):
        adapter = _tenant(
            tmp_path,
            "Feature: A quote can be opened from where it is listed\n\n"
            "  Scenario: it opens\n",
        )
        assert adapter.behavior_of("a_quote_opens") == (
            "A quote can be opened from where it is listed"
        )

    def test_indentation_and_blank_lines_before_it_are_tolerated(self, tmp_path):
        adapter = _tenant(tmp_path, "\n\n   Feature:   A quote opens   \n")
        assert adapter.behavior_of("a_quote_opens") == "A quote opens"

    @pytest.mark.parametrize(
        "spec",
        [
            pytest.param(None, id="no spec file"),
            pytest.param("Scenario: no feature line at all\n", id="no Feature:"),
            pytest.param("Feature:   \n", id="an empty Feature:"),
        ],
    )
    def test_without_a_sentence_a_scenario_names_itself(self, tmp_path, spec):
        # a project with no specs still gets a usable label, never an error
        adapter = _tenant(tmp_path, spec)
        assert adapter.behavior_of("a_quote_opens") == "a_quote_opens"

    def test_a_project_with_no_specs_at_all_names_itself(self, tmp_path):
        adapter = ProjectAdapter(root=tmp_path, name="t")
        assert adapter.behavior_of("a_quote_opens") == "a_quote_opens"

    def test_another_scenario_s_spec_is_not_borrowed(self, tmp_path):
        adapter = _tenant(tmp_path, "Feature: Something else entirely\n")
        assert adapter.behavior_of("a_different_scenario") == (
            "a_different_scenario"
        )

    def test_no_scenario_names_nothing(self, tmp_path):
        assert _tenant(tmp_path, "Feature: A quote opens\n").behavior_of("") == ""


class TestAnIterationCheckpoint:
    def test_it_names_the_scenario_and_keeps_the_marker(self, tmp_path):
        adapter = _tenant(tmp_path, "Feature: A quote can be opened\n")
        label = checkpoint_label(
            adapter,
            scenario="a_quote_opens",
            number=2,
            score=90.0,
            action="built",
        )
        subject, _, body = label.partition("\n\n")
        # the marker is specified in docs/spec/dossier.md and the dossier
        # greps for it, so it cannot drift
        assert subject.startswith(CHECKPOINT_MARKER)
        assert subject == "auto: a quote can be opened, iteration 2"
        assert body == "scored 90.0% before this build; built"

    def test_the_score_says_which_score_it_is(self, tmp_path):
        # the number available at checkpoint time is the score that
        # prompted the work in the commit, not the work's own score
        label = checkpoint_label(
            _tenant(tmp_path, "Feature: A quote can be opened\n"),
            scenario="a_quote_opens",
            number=1,
            score=0.0,
            action="built",
        )
        assert "(0.0%)" not in label.partition("\n\n")[0]
        assert "scored 0.0% before this build" in label

    def test_the_action_the_loop_computed_is_carried(self, tmp_path):
        label = checkpoint_label(
            _tenant(tmp_path, "Feature: A quote can be opened\n"),
            scenario="a_quote_opens",
            number=3,
            score=40.0,
            action="reprinted-from-best",
        )
        assert label.endswith("scored 40.0% before this build; reprinted-from-best")

    def test_without_a_scenario_the_subject_is_the_iteration_alone(self, tmp_path):
        label = checkpoint_label(
            ProjectAdapter(root=tmp_path, name="t"),
            scenario=None,
            number=4,
            score=10.0,
            action="built",
        )
        assert label.partition("\n\n")[0] == "auto: iteration 4"


class TestAClosingCommit:
    def test_it_reads_as_the_project_s_own_history(self, tmp_path):
        adapter = _tenant(
            tmp_path, "Feature: A quote can be opened from where it is listed\n"
        )
        label = closing_label(
            adapter,
            scenario="a_quote_opens",
            score=100.0,
            iterations=2,
            rubric_version="2",
        )
        subject, _, body = label.partition("\n\n")
        # no marker: this is the commit an operator turns into a pull
        # request, and the dossier must not collect it as loop exhaust
        assert not subject.startswith(CHECKPOINT_MARKER)
        assert subject == "a quote can be opened from where it is listed"
        assert body == "converged at 100.0% after 2 iterations against rubric v2"

    def test_one_iteration_is_not_pluralized(self, tmp_path):
        label = closing_label(
            _tenant(tmp_path, "Feature: A quote can be opened\n"),
            scenario="a_quote_opens",
            score=100.0,
            iterations=1,
            rubric_version="1",
        )
        assert "after 1 iteration against" in label

    def test_an_unversioned_rubric_is_not_claimed(self, tmp_path):
        label = closing_label(
            _tenant(tmp_path, "Feature: A quote can be opened\n"),
            scenario="a_quote_opens",
            score=100.0,
            iterations=2,
            rubric_version="",
        )
        assert label.endswith("converged at 100.0% after 2 iterations")

    def test_the_sentence_is_lowered_and_not_otherwise_rewritten(self, tmp_path):
        # deliberately not re-voiced into the verb-first form the house
        # style uses: product wrote the sentence, and rewriting arbitrary
        # English with string rules goes wrong on the fourth scenario
        adapter = _tenant(tmp_path, "Feature: A quote can be opened\n")
        assert closing_label(
            adapter, scenario="a_quote_opens", score=100.0, iterations=1
        ).startswith("a quote can be opened\n")
