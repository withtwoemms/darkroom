"""Addresses that belong to the exam, not to the build.

The audit holds an exposure to what the build published in `.surfaces`,
which is the right check for a product address and the wrong one for the
exam's own plumbing -- and a tenant could not silence it, because the
only way to clear the warning was to publish the plumbing as though the
product exposed it. Measured on a tenant whose exam declares a collector
service, 28 of 94 `surface-unpublished` warnings were exam machinery: a
reader script in the operator home, and a declared service's own
`/__admin` control plane. The real warnings in the same run were then a
minority of the output, which teaches an operator to skim all of them.
"""

from pathlib import Path

from darkroom.adapter import loads_adapter
from darkroom.surfaces import (
    ExamMachinery,
    cross_check,
    draft_from_exposure,
    exam_machinery,
    merge_addresses,
    parse_surfaces,
    touched_surfaces,
)

HOME = Path("/home/op/.darkroom/projects/relay")

MACHINERY = ExamMachinery(services=frozenset({"collector"}), home=HOME)


def _script(*steps) -> dict:
    return {"scenario": "a_note_reaches_the_relay", "step": list(steps)}


def _codes(published_text: str, script: dict, machinery=MACHINERY) -> list[str]:
    return [
        f"{code}: {message.split(chr(39))[1]}"
        for code, message in cross_check(parse_surfaces(published_text), script, machinery)
    ]


class TestADeclaredServicesOwnAddress:
    def test_a_route_on_a_declared_service_is_the_environment_s(self):
        script = _script(
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            }
        )
        assert touched_surfaces(script, MACHINERY) == []

    def test_the_same_route_is_the_build_s_when_no_service_is_declared(self):
        script = _script(
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            }
        )
        assert [str(s) for s in touched_surfaces(script)] == ["POST /__admin/mappings"]

    def test_a_page_on_a_declared_service_is_the_environment_s(self):
        script = _script(
            {"name": "look", "kind": "goto", "url": "http://{collector.host}:{collector.port}/ui"}
        )
        assert touched_surfaces(script, MACHINERY) == []

    def test_the_build_s_own_routes_are_untouched_by_the_exclusion(self):
        script = _script(
            {
                "name": "post_a_note",
                "kind": "http",
                "method": "POST",
                "url": "{base_url}/notes",
            },
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            },
        )
        assert [str(s) for s in touched_surfaces(script, MACHINERY)] == ["POST /notes"]

    def test_a_service_name_is_matched_in_the_authority_not_the_path(self):
        # a product route that merely spells a service's name is the
        # build's: only the host says whose address it is
        script = _script(
            {
                "name": "read_the_collector_settings",
                "kind": "http",
                "method": "GET",
                "url": "{base_url}/settings/collector",
            }
        )
        assert [str(s) for s in touched_surfaces(script, MACHINERY)] == [
            "GET /settings/collector"
        ]


class TestTheOperatorsOwnScripts:
    def test_a_command_run_from_the_home_is_the_operator_s(self):
        script = _script(
            {"name": "read_what_was_sent", "kind": "command", "cmd": f"{HOME}/read_journal.py"}
        )
        assert touched_surfaces(script, MACHINERY) == []

    def test_an_interpreter_is_not_the_program_it_runs(self):
        script = _script(
            {
                "name": "read_what_was_sent",
                "kind": "command",
                "cmd": f"python {HOME}/read_journal.py --since 0",
            }
        )
        assert touched_surfaces(script, MACHINERY) == []

    def test_a_build_script_handed_an_operator_fixture_is_still_the_build_s(self):
        # measured: the tenant loads a fixture out of the operator home
        # with its own script, and publishes that command. Reading an
        # operator file is not the same as being an operator file, and an
        # any-word rule turned this published interface into a false note.
        script = _script(
            {
                "name": "load_the_prod_shape",
                "kind": "command",
                "cmd": (
                    f".venv/bin/python scripts/sqlite_to_postgres.py "
                    f"{HOME}/proofs/fixtures/prod-shape.sqlite postgresql://x"
                ),
            }
        )
        assert [str(s) for s in touched_surfaces(script, MACHINERY)] == [
            f".venv/bin/python scripts/sqlite_to_postgres.py "
            f"{HOME}/proofs/fixtures/prod-shape.sqlite postgresql://x"
        ]

    def test_a_flag_before_the_program_is_skipped(self):
        script = _script(
            {"name": "run_it", "kind": "command", "cmd": f"python -u {HOME}/read_journal.py"}
        )
        assert touched_surfaces(script, MACHINERY) == []

    def test_a_tilde_is_how_an_exposure_spells_the_home(self):
        # the measured tenant writes `~/.darkroom/projects/<name>/bin/...`,
        # so an unexpanded comparison matched none of its fifteen commands
        machinery = ExamMachinery(
            services=frozenset({"collector"}), home=Path.home() / ".darkroom/projects/relay"
        )
        script = _script(
            {
                "name": "read_what_was_sent",
                "kind": "command",
                "cmd": ".venv/bin/python ~/.darkroom/projects/relay/bin/read_journal.py posts",
            }
        )
        assert touched_surfaces(script, machinery) == []

    def test_the_build_s_own_cli_is_still_a_surface(self):
        script = _script(
            {"name": "seed", "kind": "command", "cmd": "app.cli seed seeds/catalog.yaml"}
        )
        assert [str(s) for s in touched_surfaces(script, MACHINERY)] == [
            "app.cli seed seeds/catalog.yaml"
        ]

    def test_without_a_home_a_command_is_read_as_the_build_s(self):
        script = _script(
            {"name": "read_what_was_sent", "kind": "command", "cmd": f"{HOME}/read_journal.py"}
        )
        assert len(touched_surfaces(script, ExamMachinery())) == 1


class TestWhatTheAuditSays:
    def test_the_exam_s_machinery_raises_no_unpublished_warning(self):
        script = _script(
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            },
            {"name": "read_what_was_sent", "kind": "command", "cmd": f"{HOME}/read_journal.py"},
            {
                "name": "post_a_note",
                "kind": "http",
                "method": "POST",
                "url": "{base_url}/notes",
            },
        )
        published = "[routes]\nPOST /notes    a note is accepted\n"
        assert _codes(published, script) == []

    def test_a_genuinely_unpublished_product_route_still_warns(self):
        script = _script(
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            },
            {"name": "list_notes", "kind": "http", "method": "GET", "url": "{base_url}/notes"},
        )
        assert _codes("[routes]\n", script) == ["surface-unpublished: GET /notes"]

    def test_a_tenant_that_published_the_control_plane_hears_about_it(self):
        # not silence: the note says the build publishes an address no
        # step reaches, which is what a published control plane now is
        script = _script(
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            }
        )
        published = "[routes]\nPOST /__admin/mappings    wiremock's own\n"
        assert _codes(published, script) == ["surface-untouched: POST /__admin/mappings"]


class TestWhatPublishingWrites:
    def test_a_draft_does_not_declare_the_exam_s_machinery(self):
        script = _script(
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            },
            {"name": "read_what_was_sent", "kind": "command", "cmd": f"{HOME}/read_journal.py"},
            {
                "name": "post_a_note",
                "kind": "http",
                "method": "POST",
                "url": "{base_url}/notes",
            },
        )
        text = draft_from_exposure(script, MACHINERY)
        assert "POST /notes" in text
        assert "__admin" not in text
        assert "read_journal" not in text

    def test_a_merge_does_not_add_the_exam_s_machinery(self):
        script = _script(
            {
                "name": "arm_the_collector",
                "kind": "http",
                "method": "POST",
                "url": "http://{collector.host}:{collector.port}/__admin/mappings",
            },
            {
                "name": "post_a_note",
                "kind": "http",
                "method": "POST",
                "url": "{base_url}/notes",
            },
        )
        text, added = merge_addresses("[routes]\n\n[commands]\n\n[pages]\n", script, MACHINERY)
        assert added == ["POST /notes"]
        assert "__admin" not in text


class TestReadingTheMachineryOffTheProject:
    def test_it_takes_the_declared_services_and_the_project_home(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        adapter = loads_adapter(
            "[project]\nname = 'relay'\n"
            "[[environment.services]]\nname = 'Collector'\nimage = 'wiremock/wiremock'\n"
            "[[environment.services]]\nname = 'postgres'\nimage = 'postgres:16'\n",
            root=tmp_path,
        )
        machinery = exam_machinery(adapter)
        assert machinery.services == frozenset({"collector", "postgres"})
        assert machinery.home == tmp_path / "home" / "projects" / "relay"

    def test_a_project_with_no_services_excludes_nothing_by_host(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DARKROOM_HOME", str(tmp_path / "home"))
        adapter = loads_adapter("[project]\nname = 'relay'\n", root=tmp_path)
        machinery = exam_machinery(adapter)
        assert machinery.services == frozenset()
        assert not machinery.addresses_a_service("http://{collector.host}:9/x")
