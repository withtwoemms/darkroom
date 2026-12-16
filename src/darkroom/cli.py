"""The darkroom command-line interface.

Installed as both ``darkroom`` and its terse alias ``darkrm``.

Subcommands:
    verify  — check manifests structurally and against an evidence contract
    show    — human-readable summary of a run's manifest
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from darkroom.contract import load_contract
from darkroom.environ import scrubbed_environment
from darkroom.manifest import load_manifest
from darkroom.verify import VerificationResult, verify

DEFAULT_CONTRACT = Path("evidence-contract.toml")


def _finding_line(finding) -> str:
    scope = f" [{finding.scenario}]" if finding.scenario else ""
    return f"{finding.severity}{scope}: {finding.message}"


def _result_json(result: VerificationResult) -> dict:
    return {
        "ok": result.ok,
        "manifests": [str(p) for p in result.manifests],
        "findings": [
            {
                "severity": f.severity,
                "code": f.code,
                "message": f.message,
                "scenario": f.scenario,
                "manifest": str(f.manifest) if f.manifest else None,
            }
            for f in result.findings
        ],
    }


def _cmd_verify(args) -> int:
    contract = None
    contract_path = args.contract
    if contract_path is None and DEFAULT_CONTRACT.exists():
        contract_path = DEFAULT_CONTRACT
    if contract_path is not None:
        try:
            contract = load_contract(contract_path)
        except (OSError, ValueError) as exc:
            print(f"error: could not load contract {contract_path}: {exc}")
            return 2

    result = verify(args.manifests, contract)

    if args.json:
        print(json.dumps(_result_json(result), indent=2))
    else:
        for finding in result.findings:
            print(_finding_line(finding))
        checked = "structure only" if contract is None else f"contract: {contract_path}"
        print(
            f"{'ok' if result.ok else 'FAILED'}: {len(result.manifests)} "
            f"manifest(s), {len(result.errors)} error(s), "
            f"{len(result.warnings)} warning(s) ({checked})"
        )
    return 0 if result.ok else 1


def _cmd_show(args) -> int:
    try:
        manifest = load_manifest(args.manifest)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: could not load manifest: {exc}")
        return 2

    project = f" · project: {manifest.project}" if manifest.project else ""
    print(f"run: {manifest.run_id}{project}")
    print(f"schema: {manifest.schema_version} · written: {manifest.timestamp}")
    total = 0
    for bundle in manifest.scenarios:
        print(f"\n  {bundle.scenario}")
        for item in bundle.items:
            total += 1
            print(f"    {item.kind:<20} {item.step:<28} {item.path}")
    print(f"\n{len(manifest.scenarios)} scenario(s), {total} item(s)")
    return 0


def _cmd_gallery(args) -> int:
    from darkroom.gallery import write_gallery

    try:
        out = write_gallery(
            args.manifest,
            out=args.out,
            evaluation_path=args.evaluation,
            embed=args.embed,
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: could not render gallery: {exc}")
        return 2
    print(f"gallery written: {out}")
    return 0


DEFAULT_GATES = Path("evidence-gates.json")


def _load_gates_or_empty(path: Path):
    from darkroom.gates import GateFile, load_gates

    if path.exists():
        return load_gates(path)
    return GateFile()


def _load_evaluation_arg(path: Path):
    from darkroom.gallery import load_evaluation_lenient

    return load_evaluation_lenient(path)


def _cmd_gate(args) -> int:
    from darkroom.gates import (
        check_gates,
        dump_gates,
        has_regressions,
        provenance_findings,
        retreat_point,
        retreat_tree,
        update_gates,
    )

    gates_path = args.gates or DEFAULT_GATES
    try:
        evaluation = _load_evaluation_arg(args.evaluation)
        gates = _load_gates_or_empty(gates_path)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}")
        return 2

    if args.gate_command == "check":
        findings = check_gates(gates, evaluation)
        for finding in findings:
            print(f"{finding.kind} [{finding.scenario}]: {finding.message}")
        regressed = has_regressions(findings)
        print(f"{'FAILED' if regressed else 'ok'}: {len(findings)} scenario(s) checked")
        return 1 if regressed else 0

    commit = retreat_point(evaluation, args.commit)
    tree = retreat_tree(evaluation, commit)
    if commit and not args.commit:
        print(f"retreat point: {commit[:12]} (from the evaluation's provenance)")

    mismatches = provenance_findings(evaluation, commit=commit)
    for mismatch in mismatches:
        print(f"provenance {mismatch.kind}: {mismatch.message}")
    if mismatches and getattr(args, "strict_provenance", False):
        print(
            f"REFUSED: {len(mismatches)} provenance finding(s); "
            f"{gates_path} unchanged"
        )
        return 2

    new_gates, findings = update_gates(gates, evaluation, commit=commit, tree=tree)
    dump_gates(new_gates, gates_path)
    for finding in findings:
        print(f"{finding.kind} [{finding.scenario}]: {finding.message}")
    print(f"gates written: {gates_path} ({len(new_gates.peaks)} peak(s))")
    return 0


def _cmd_diff(args) -> int:
    from darkroom.rundiff import diff_runs

    try:
        old = load_manifest(args.old)
        new = load_manifest(args.new)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: could not load manifest: {exc}")
        return 2

    diff = diff_runs(old, new)
    if diff.unchanged:
        print(f"no differences: {old.run_id} -> {new.run_id}")
        return 0
    print(f"diff: {old.run_id} -> {new.run_id}")
    for name in diff.scenarios_added:
        print(f"  + scenario {name}")
    for name in diff.scenarios_removed:
        print(f"  - scenario {name}")
    for name, items in diff.items_added.items():
        for item in items:
            print(f"  + {name}: {item}")
    for name, items in diff.items_removed.items():
        for item in items:
            print(f"  - {name}: {item}")
    return 0


def _inside_tenant(path: Path, adapter) -> bool:
    """Would this write land where the builder can read it? Scores must
    not: a builder that can see the number optimizes the number."""
    try:
        Path(path).resolve().relative_to(Path(adapter.root).resolve())
    except ValueError:
        return False
    return True


def _find_adapter_or_error(project_dir: Path | None):
    from darkroom.adapter import find_adapter

    adapter_path = find_adapter(project_dir)
    if adapter_path is None:
        where = project_dir or Path.cwd()
        print(f"error: no darkroom.toml found in {where} or its parents")
    return adapter_path


def _cmd_preflight(args) -> int:
    from darkroom.preflight import preflight

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    result = preflight(adapter_path, run_capture=not args.no_capture)

    if args.json:
        print(json.dumps({
            "ok": result.ok,
            "adapter": str(result.adapter_path),
            "findings": [
                {"severity": f.severity, "code": f.code, "message": f.message}
                for f in result.findings
            ],
        }, indent=2))
    else:
        for finding in result.findings:
            print(f"{finding.severity}: {finding.message}")
        print(
            f"{'ok' if result.ok else 'FAILED'}: {result.adapter_path} "
            f"({len(result.errors)} error(s), {len(result.warnings)} warning(s))"
        )
    return 0 if result.ok else 1


def _cmd_run(args) -> int:
    import subprocess

    from darkroom.adapter import load_adapter

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    try:
        adapter = load_adapter(adapter_path)
        substitutions = {
            key: value
            for key, value in (
                ("scenario", args.scenario),
                ("seed", args.seed),
                ("run_id", args.run_id),
            )
            if value is not None
        }
        command = adapter.command(args.name, **substitutions)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}")
        return 2

    argv = ["/bin/sh", "-c", command]
    if args.capture:
        from darkroom.capture import EvidenceCapture

        capture = EvidenceCapture(args.scenario or adapter.name)
        path = capture.command(args.name, argv, timeout=args.timeout)
        transcript = json.loads(path.read_text())
        print(f"transcript: {path}")
        code = transcript.get("exit_code")
        return code if isinstance(code, int) else 1

    completed = subprocess.run(
        argv, cwd=adapter.root, env=scrubbed_environment()
    )
    return completed.returncode


def _ticket_store(args):
    from darkroom.adapter import find_adapter, load_adapter
    from darkroom.tickets import TicketStore

    if args.state is not None:
        return TicketStore(args.state)
    adapter_path = find_adapter(None)
    if adapter_path is not None:
        adapter = load_adapter(adapter_path)
        if "state" in adapter.defaults:
            return TicketStore(adapter.root / adapter.defaults["state"])
        from darkroom.homedir import default_state, ensure_project_home

        ensure_project_home(adapter.name)
        return TicketStore(default_state(adapter.name))
    return TicketStore(Path(".darkroom/state"))


def _cmd_ticket(args) -> int:
    from darkroom.tickets import TicketError

    store = _ticket_store(args)
    try:
        if args.ticket_command == "new":
            fields = dict(pair.split("=", 1) for pair in args.field)
            ticket = store.enqueue(args.role, args.title, body=args.body, **fields)
            print(f"enqueued: {args.role}/{ticket.id}")
            return 0
        if args.ticket_command == "list":
            roles = [args.role] if args.role else store.roles()
            total = 0
            for role in roles:
                for ticket in store.queue(role):
                    total += 1
                    claimed = " [claimed]" if store.is_claimed(ticket.id) else ""
                    print(f"{role}/{ticket.id}{claimed}: {ticket.title}")
            print(f"{total} open ticket(s)")
            return 0
        # resolve
        ticket = store.get(args.role, args.id)
        destination = store.resolve(ticket, args.disposition, note=args.note)
        print(f"resolved: {destination}")
        return 0
    except (TicketError, ValueError) as exc:
        print(f"error: {exc}")
        return 2


def _cmd_audit(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.audit import audit, has_errors
    from darkroom.homedir import find_operator_config
    from darkroom.operator import build_vault, load_operator
    from darkroom.vault import VaultError

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)

    operator_path = args.operator or find_operator_config(adapter.name)
    if operator_path is None:
        print(
            "error: no operator config found (the audit reads the vault; "
            "pass --operator or create the project home)"
        )
        return 2
    try:
        operator = load_operator(operator_path)
        vault = build_vault(operator, adapter.name)
    except (OSError, ValueError, VaultError) as exc:
        print(f"error: {exc}")
        return 2

    from darkroom.backdrops import BackdropError, backdrops_for, load_backdrops
    from darkroom.homedir import default_proofs, old_layout_message

    drives = Path(args.drives) if args.drives else default_proofs(adapter.name)
    if args.drives is None and (stale := old_layout_message(adapter.name)):
        print(f"error: {stale}")
        return 2
    try:
        backdrops = load_backdrops(backdrops_for(adapter.name, drives))
    except BackdropError as exc:
        print(f"error: {exc}")
        return 2
    only = None
    if args.tag or args.touching:
        from darkroom.drive import DriveError, select_proofs
        from darkroom.proof import ProofError, exposure, load_proof, proof_dirs

        try:
            kept, selection = select_proofs(
                proof_dirs(drives), lambda p: exposure(load_proof(p), backdrops),
                tags=args.tag, touching=args.touching,
            )
        except (DriveError, ProofError) as exc:
            print(f"error: {exc}")
            return 2
        only = {p.name for p in kept}
        print(f"selection: {selection}")
    if getattr(args, "redundant", False):
        from darkroom.audit import dumps_redundancy, redundancy

        report = redundancy(vault, drives, backdrops, adapter.spec_files(), only=only)
        print(dumps_redundancy(report), end="")
        return 0
    from darkroom.surfaces import exam_machinery

    findings = audit(
        vault,
        drives,
        backdrops,
        adapter.spec_files(),
        only=only,
        machinery=exam_machinery(adapter),
    )
    from collections import Counter

    by_scenario: dict[str, list] = {}
    for f in findings:
        by_scenario.setdefault(f.scenario, []).append(f)
    for scenario in sorted(by_scenario):
        print(f"{scenario}:")
        for f in by_scenario[scenario]:
            code = f" ({f.code})" if f.code else ""
            print(f"  {f.severity}{code}: {f.message}")
    errors = sum(1 for f in findings if f.severity == "error")
    warnings = sum(1 for f in findings if f.severity == "warning")
    infos = len(findings) - errors - warnings
    if findings:
        print(
            f"audit: {errors} error(s), {warnings} warning(s), {infos} note(s) "
            f"across {len(by_scenario)} scenario(s)"
        )
        by_code = Counter(f.code or f"{f.severity} (uncoded)" for f in findings)
        print("  by code: " + ", ".join(f"{code} {n}" for code, n in by_code.most_common()))
    else:
        print("audit: every criterion is witnessable, every step addresses a published surface")
    return 1 if has_errors(findings) else 0


def _cmd_status(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.homedir import default_state
    from darkroom.status import assemble_status, dumps_status_markdown

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)
    state = Path(args.state) if args.state is not None else default_state(adapter.name)
    bundle = assemble_status(
        adapter, state, scenario=args.scenario, stale_after=args.stale_after
    )
    if args.format == "json":
        import json as json_module

        print(json_module.dumps(bundle, indent=2))
    else:
        print(dumps_status_markdown(bundle), end="")
    return 0


def _cmd_dossier(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.dossier import assemble_dossier, dumps_dossier_markdown
    from darkroom.homedir import default_state

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)
    state = Path(args.state) if args.state is not None else default_state(adapter.name)

    if args.out is not None and _inside_tenant(args.out, adapter):
        print(
            "error: refusing to write the dossier inside the tenant — "
            "it carries scores; write it to the operator home or elsewhere"
        )
        return 2

    bundle = assemble_dossier(adapter, state, scenario=args.scenario)
    if args.format == "json":
        import json as json_module

        text = json_module.dumps(bundle, indent=2)
    else:
        text = dumps_dossier_markdown(bundle)

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n" if not text.endswith("\n") else text)
        print(f"dossier written: {args.out}")
    else:
        print(text)
    return 0


def _warn_unversioned_exam(project_name: str) -> None:
    """Say so when the exam this run is about to spend against — or has just
    gated — is not in version control. The tenant's dirty tree is refused;
    this one is reported, because the cost is a gate nobody can reproduce
    rather than checkpoints mixed with someone's work in progress."""
    from darkroom.homedir import exam_is_operator_side, exam_versioning

    if not exam_is_operator_side(project_name):
        # the quickstart's free stages keep the exam in the tenant, where the
        # tenant's own clean-tree refusal already covers it
        return
    notice = exam_versioning(project_name).warning()
    if notice:
        print(f"warning: {notice}")


def _cmd_auto(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.hooks import CommandBuilder, CommandJudge
    from darkroom.loop import (
        TIMED_OUT,
        ConvergenceLoop,
        LoopContext,
        LoopError,
        LoopPolicy,
    )
    from darkroom.roles import AdapterAssessor, GitCheckpointer

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    from darkroom.homedir import (
        default_state,
        ensure_project_home,
        find_operator_config,
    )

    adapter = load_adapter(adapter_path)

    hook_mode = bool(args.judge_cmd and args.build_cmd)
    operator_path = args.operator
    if operator_path is None and not hook_mode:
        operator_path = find_operator_config(adapter.name)

    # state: agent mode ignores the tenant's advisory default — loop state
    # carries scores, and the home is guaranteed outside the tenant
    if args.state is not None:
        state = Path(args.state)
    elif operator_path is None and "state" in adapter.defaults:
        state = adapter.root / adapter.defaults["state"]
    else:
        ensure_project_home(adapter.name)
        state = default_state(adapter.name)
    ctx = LoopContext(adapter=adapter, scenario=args.scenario, state_dir=state)
    _warn_unversioned_exam(adapter.name)

    if operator_path is not None and not hook_mode:
        from darkroom.agents import AgentBuilder, AgentJudge
        from darkroom.operator import load_operator

        try:
            operator = load_operator(operator_path)
        except (OSError, ValueError) as exc:
            print(f"error: could not load operator config: {exc}")
            return 2
        import os

        from darkroom.operator import build_vault
        from darkroom.vault import VaultError

        policy = operator.loop
        os.environ["DARKROOM_CONTAINERS"] = operator.containers_mode
        # A campaign's limit is how much a builder learns per iteration, and
        # halting at the first failure caps that at one fact. The exam runs as
        # the tenant's own test command, so this travels as an environment
        # default rather than an argument. Not operator-configurable: with it
        # off you get a flat trajectory and a builder that looks weak, which
        # is a misdiagnosis rather than an error. An exposure that must not be
        # continued says so itself with halt_on_failure.
        os.environ["DARKROOM_ALL_STEPS"] = "1"
        try:
            vault = build_vault(operator, adapter.name)
        except VaultError as exc:
            print(f"error: {exc}")
            return 2
        judge = AgentJudge(operator.judge, vault)
        builder = AgentBuilder(operator.builder)
        from darkroom.agents import human_duration

        # the wall clocks are a spend cap and a stopping condition, so
        # they are stated before the first call rather than discovered
        # when one fires — including the ceiling they imply, since a
        # tolerated timeout means a campaign can spend more than one
        print(
            f"limits: {policy.max_iterations} iteration(s) · judge "
            f"{human_duration(judge.timeout)}/call, "
            f"{operator.judge.max_timeouts} consecutive timeout(s) ends it · "
            f"builder {human_duration(builder.timeout)}/call, "
            f"{operator.builder.max_timeouts} consecutive timeout(s) ends it"
        )
        print(
            "ceiling: "
            + human_duration(
                policy.max_iterations * (judge.timeout + builder.timeout)
            )
            + " of agent wall clock"
        )
    elif hook_mode:
        policy = LoopPolicy(
            max_iterations=args.max_iter,
            target_score=args.target,
            diagnostic_after=args.diagnostic_after,
            escalate_model_after=args.escalate_after,
            reprint_on_regression=not args.no_reprint,
        )
        judge = CommandJudge(args.judge_cmd)
        builder = CommandBuilder(args.build_cmd)
    else:
        print(
            "error: provide both --judge-cmd and --build-cmd, or an operator "
            "config (--operator, or operator.toml in the project's darkroom home)"
        )
        return 2

    def _report(record) -> None:
        def _score(value) -> str:
            return "-" if value is None else f"{value:.1f}"

        line = (
            f"iteration {record.number}: {_score(record.score)} "
            f"(best {_score(record.best_score)}) "
            f"stagnation={record.stagnation} {record.action}"
        )
        if record.timeout:
            line += f" - {record.timeout}"
        if record.blocker_raised:
            line += " BLOCKER RAISED - the builder disputes the exam"
        print(line)

    checkpointer = GitCheckpointer()
    loop = ConvergenceLoop(
        policy=policy,
        assessor=AdapterAssessor(),
        judge=judge,
        builder=builder,
        checkpointer=checkpointer,
        on_iteration=_report,
    )

    try:
        result = loop.run(ctx)
    except LoopError as exc:
        print(f"error: {exc}")
        return 2

    if result.converged and judge.last_evaluation is not None:
        from darkroom.gates import dump_gates, retreat_tree, update_gates
        from darkroom.homedir import gates_file

        gates_path = gates_file(adapter)
        gates_path.parent.mkdir(parents=True, exist_ok=True)
        gates = _load_gates_or_empty(gates_path)
        # The checkpoint is the commit the loop made; the provenance names
        # the commit the judge scored. They are the same commit in the
        # ordinary case, and `retreat_tree` records a tree only when they
        # are -- a tree paired with a commit it does not belong to would
        # describe two states and read as one.
        checkpoint = result.iterations[-1].checkpoint
        new_gates, _ = update_gates(
            gates, judge.last_evaluation,
            commit=checkpoint,
            tree=retreat_tree(judge.last_evaluation, checkpoint),
        )
        dump_gates(new_gates, gates_path)
        print(f"gates updated: {gates_path}")
        _warn_unversioned_exam(adapter.name)
        if not checkpointer.is_clean(ctx):
            # the gate write is loop output; the loop leaves a clean tree
            checkpointer.checkpoint(
                ctx, f"auto: records gate ({args.scenario or 'all'})"
            )

    print(
        f"{result.reason.upper()} after "
        f"{len(result.iterations)} iteration(s), final score "
        f"{result.final_score if result.final_score is not None else '-'}"
    )
    if result.reason == TIMED_OUT:
        print(
            "the campaign stopped on consecutive timeouts of one role: the "
            "work it had done is checkpointed, and `darkroom status` names "
            "the iterations. The work per call does not fit the clock — "
            "raise that role's timeout in the operator config, or narrow "
            "the scenario, before relaunching."
        )
    return 0 if result.converged else 1


def _cmd_judge(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.homedir import (
        default_state,
        ensure_project_home,
        find_operator_config,
        old_layout_message,
    )
    from darkroom.judging import (
        JudgingError,
        judge_run,
        resolve_manifest,
        scorecard,
    )
    from darkroom.operator import build_vault, load_operator
    from darkroom.vault import VaultError

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)
    if stale := old_layout_message(adapter.name):
        print(f"error: {stale}")
        return 2

    operator_path = args.operator or find_operator_config(adapter.name)
    if operator_path is None:
        print(
            "error: judging needs an operator config (--operator, or "
            "operator.toml in the project's darkroom home): the judge's "
            "model and the vault holding the rubrics are operator authority"
        )
        return 2

    if args.state is not None:
        state = Path(args.state)
        if _inside_tenant(state, adapter):
            print(
                "error: refusing to write an evaluation inside the tenant — "
                "it carries scores; leave --state unset for the operator home"
            )
            return 2
    else:
        ensure_project_home(adapter.name)
        state = default_state(adapter.name)

    try:
        operator = load_operator(operator_path)
        vault = build_vault(operator, adapter.name)
        manifest_path = resolve_manifest(adapter, args.run)
        judging = judge_run(
            adapter,
            operator,
            vault,
            manifest_path=manifest_path,
            scenario=args.scenario,
            state_dir=state,
        )
    except (JudgingError, VaultError) as exc:
        print(f"error: {exc}")
        return 2
    except (OSError, ValueError) as exc:
        print(f"error: could not judge {args.run or 'the newest run'}: {exc}")
        return 2

    scope = f" · scenario {args.scenario}" if args.scenario else ""
    print(f"judged run {judging.run_id}{scope} (evidence: {manifest_path})")
    print(
        f"harness: steps_passed={judging.tests_passed} "
        f"evidence_verified={judging.verify_ok}"
    )
    for line in scorecard(judging, args.scenario):
        print(line)
    print(f"score: {judging.score:.1f}")
    print(f"evaluation written: {judging.evaluation_path}")
    if judging.feedback_path is not None:
        print(f"feedback written: {judging.feedback_path}")
    print(f"next: darkroom gate check {judging.evaluation_path}")
    return 0


def _cmd_vault(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.contract import loads_contract
    from darkroom.vault import (
        FilesystemVault,
        VaultError,
        derive_contract,
        dumps_contract,
        seal_proofs,
    )

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)
    operator = None
    if getattr(args, "operator", None) is not None:
        from darkroom.operator import load_operator

        try:
            operator = load_operator(args.operator)
        except (OSError, ValueError) as exc:
            print(f"error: could not load operator config: {exc}")
            return 2

    if operator is not None and operator.vault_backend != "filesystem":
        from darkroom.operator import build_vault

        vault = build_vault(operator, adapter.name)
    elif args.vault is not None:
        from darkroom.homedir import default_backdrops, default_proofs

        vault = FilesystemVault(
            args.vault,
            proofs=default_proofs(adapter.name),
            backdrops=default_backdrops(adapter.name),
        )
    else:
        from darkroom.homedir import default_vault, ensure_project_home

        ensure_project_home(adapter.name)
        vault = FilesystemVault(default_vault(adapter.name))

    try:
        if args.vault_command == "seal":
            from darkroom.homedir import old_layout_message

            if stale := old_layout_message(adapter.name):
                print(f"error: {stale}")
                return 2
            if isinstance(vault, FilesystemVault):
                sealed = seal_proofs(vault)
                print(f"sealed {len(sealed)} proof(s) in {vault.proofs}:")
            else:
                # a secret-manager backend holds the rubric half of every
                # proof; the proofs in the home stay the exposures' home
                from darkroom.homedir import default_vault

                source = FilesystemVault(default_vault(adapter.name))
                sealed = seal_proofs(source)
                for feature_id in sealed:
                    vault.write(feature_id, source.read(feature_id))
                print(f"sealed {len(sealed)} proof(s) into the {operator.vault_backend} vault:")
            for feature_id in sealed:
                print(f"  {feature_id}")
            return 0

        # derive-contract
        contract = derive_contract(vault, project=adapter.name)
        derived = dumps_contract(contract)
        target = adapter.resolve(adapter.contract_path or Path("evidence-contract.toml"))
        if args.check:
            current = target.read_text() if target.exists() else ""
            matches = bool(current) and (
                loads_contract(current) == loads_contract(derived)
            )
            if matches:
                print(f"ok: {target} matches the vault-derived contract")
                return 0
            print(f"DRIFT: {target} does not match the vault-derived contract")
            return 1
        target.write_text(derived)
        print(f"contract derived from {len(contract.scenarios)} rubric(s): {target}")
        return 0
    except (VaultError, OSError, ValueError) as exc:
        print(f"error: {exc}")
        return 2


def _cmd_drive(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.drive import DriveError, drive
    from darkroom.homedir import ensure_project_home
    from darkroom.roles import AdapterAssessor

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)
    if args.drives is not None:
        drives_dir = args.drives
    else:
        from darkroom.homedir import default_proofs, old_layout_message

        ensure_project_home(adapter.name)
        if stale := old_layout_message(adapter.name):
            print(f"error: {stale}")
            return 2
        drives_dir = default_proofs(adapter.name)

    import os

    mode = args.containers or os.environ.get("DARKROOM_CONTAINERS", "auto")
    try:
        workers = args.workers if args.workers is not None else adapter.workers
        if workers < 1:
            print("error: --workers must be a positive integer")
            return 2
        report = drive(
            adapter, drives_dir, scenario=args.scenario, containers_mode=mode,
            workers=workers, tags=args.tag, touching=args.touching,
            all_steps=(
                getattr(args, "all_steps", False)
                or os.environ.get("DARKROOM_ALL_STEPS", "") not in ("", "0", "false")
            ),
        )
    except DriveError as exc:
        print(f"error: {exc}")
        return 2

    if report.selection != "all":
        print(f"selection: {report.selection}")
    for result in report.results:
        # Three marks, not two. A skipped step reported as FAIL with no
        # detail -- which is what two marks produces -- reads as a defect
        # with no explanation, when it is a consequence of one above it.
        def _mark(step):
            if step.status == "skipped":
                return "SKIP"
            return "✓" if step.ok else "FAIL"

        marks = " · ".join(f"{s.name} {_mark(s)}" for s in result.steps)
        print(f"{result.scenario}: {marks}")
        for step in result.steps:
            if step.status == "skipped":
                print(f"  {step.name}: skipped — {step.skipped_because}")
            elif not step.ok:
                print(f"  {step.name}: {step.detail}")

    verify_ok = True
    manifest_path = AdapterAssessor._newest_manifest(adapter)
    if manifest_path is not None:
        from darkroom.contract import scoped_contract
        from darkroom.vault import VaultError, runtime_contract

        try:
            scope = (
                [r.scenario for r in report.results] if report.selection != "all" else None
            )
            contract = scoped_contract(
                runtime_contract(adapter, proofs_dir=Path(drives_dir)), scope
            )
        except VaultError as exc:
            print(f"error: {exc}")
            return 2
        result = verify([manifest_path], contract)
        verify_ok = result.ok
        checked = "structure only" if contract is None else "contract"
        print(f"verify: {'ok' if result.ok else 'FAILED'} ({checked})")
        for finding in result.errors[:5]:
            print(f"  {finding.message}")

    green = sum(1 for r in report.results if r.ok)
    print(f"{green}/{len(report.results)} scenario(s) green")
    return 0 if report.ok and verify_ok else 1


def _cmd_migrate(args) -> int:
    from darkroom.adapter import load_adapter
    from darkroom.backdrops import BackdropError, load_backdrops
    from darkroom.homedir import default_backdrops, default_proofs, default_vault
    from darkroom.migrate import (
        MigrateError,
        apply_serve_defaults,
        defaults_block,
        old_drives,
        plan_migration,
        write_migration,
    )
    from darkroom.surfaces import draft_surfaces, surfaces_path

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)
    drives = args.drives or old_drives(adapter.name)
    vault = args.vault or default_vault(adapter.name)
    out = args.out or default_proofs(adapter.name)
    try:
        backdrops = load_backdrops(default_backdrops(adapter.name))
        plan = plan_migration(drives, vault, backdrops=backdrops)
    except (OSError, ValueError, BackdropError) as exc:
        print(f"error: {exc}")
        return 2

    # a Build: note in a spec was engineering's half written in product's
    # file; it becomes a draft .surfaces beside the spec, for the builder
    # to make true. Specs are never edited; existing .surfaces never replaced.
    drafts: list[tuple[Path, str]] = []
    for spec in adapter.spec_files():
        target = surfaces_path(spec)
        if target.exists():
            continue
        draft = draft_surfaces(spec.read_text())
        if draft:
            drafts.append((target, draft))

    for scenario in plan.unpaired_drives:
        print(f"warning [{scenario}]: drive has no rubric in {vault}; not migrated")
    for feature_id in plan.unpaired_rubrics:
        print(f"warning [{feature_id}]: rubric has no drive in {drives}; not migrated")
    for scenario, why in plan.problems.items():
        print(f"error [{scenario}]: {why}")

    block = defaults_block(plan.serve_defaults)
    if block:
        shared = {k: v for k, v in adapter.serve_defaults.items()}
        if all(repr(shared.get(k)) == repr(v) for k, v in plan.serve_defaults.items()):
            apply_serve_defaults(plan)
            print("serve keys matching darkroom.toml's [serve.defaults] dropped from each proof")
        else:
            print(
                "serve keys identical across the corpus — add this to darkroom.toml and "
                "re-run to drop them from each proof:\n" + block.rstrip()
            )

    print(
        f"migrate: {len(plan.proofs)} proof(s) from {drives} + {vault}"
        + (" (check only)" if args.check else f" -> {out}")
    )
    if drafts:
        print(
            f"  {len(drafts)} draft .surfaces from Build: notes"
            + (" (check only)" if args.check else "")
        )
    if args.check:
        return 0 if plan.ok else 1
    try:
        written = write_migration(plan, out, force=args.force)
    except MigrateError as exc:
        print(f"error: {exc}")
        return 2
    for path in written:
        print(f"  {path.name}/")
    for target, draft in drafts:
        target.write_text(draft)
        print(f"  {target.relative_to(adapter.root)} (draft — engineering makes it true)")
    print(
        "proofs are the exam; drives/ and the vault rubrics are no longer read: "
        "run `darkroom vault seal` and `darkroom audit`, then retire the old pair"
    )
    return 0 if plan.ok else 1


def _cmd_surfaces(args) -> int:
    """Publish a baseline ``.surfaces`` for scenarios whose builder has not:
    drafted from the exposure's addresses, or merged into a file that lacks
    them. The tenant gains only files beside its specs."""
    from darkroom.adapter import load_adapter
    from darkroom.audit import _drive_scripts
    from darkroom.backdrops import BackdropError, backdrops_for, load_backdrops
    from darkroom.homedir import default_proofs, old_layout_message
    from darkroom.surfaces import (
        SurfacesError,
        draft_from_exposure,
        exam_machinery,
        merge_addresses,
        surfaces_path,
    )

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    adapter = load_adapter(adapter_path)
    drives = Path(args.drives) if args.drives else default_proofs(adapter.name)
    if args.drives is None and (stale := old_layout_message(adapter.name)):
        print(f"error: {stale}")
        return 2
    try:
        scripts = _drive_scripts(drives, load_backdrops(backdrops_for(adapter.name, drives)))
    except BackdropError as exc:
        print(f"error: {exc}")
        return 2
    machinery = exam_machinery(adapter)
    drafted = merged = untouched = 0
    for spec in adapter.spec_files():
        stem = spec.name.split(".", 1)[0]
        if args.scenario and stem != args.scenario:
            continue
        script = scripts.get(stem)
        if script is None:
            continue
        target = surfaces_path(spec)
        if not target.exists():
            text = draft_from_exposure(script, machinery)
            if not args.check:
                target.write_text(text)
            drafted += 1
            print(f"  {target.relative_to(adapter.root)} drafted")
        elif args.merge:
            try:
                text, added = merge_addresses(target.read_text(), script, machinery)
            except SurfacesError as exc:
                print(f"error [{stem}]: {target.name}: {exc}")
                continue
            if added:
                if not args.check:
                    target.write_text(text)
                merged += 1
                print(f"  {target.relative_to(adapter.root)} +{len(added)}: {', '.join(added)}")
            else:
                untouched += 1
        else:
            untouched += 1
    print(
        f"surfaces: {drafted} drafted, {merged} merged, {untouched} left as published"
        + (" (check only)" if args.check else "")
    )
    if drafted or merged:
        print(
            "drafts carry addresses only — engineering describes each and prunes "
            "what the build does not expose"
        )
    return 0


def _cmd_home(args) -> int:
    from darkroom.homedir import ensure_project_home, project_home

    adapter_path = _find_adapter_or_error(args.project)
    if adapter_path is None:
        return 2
    from darkroom.adapter import load_adapter

    adapter = load_adapter(adapter_path)
    if args.home_command == "init":
        home = ensure_project_home(adapter.name)
        print(f"home initialized: {home}")
        for sub in (
            "operator.toml (place yours here)",
            "backdrops.toml (shared setup, when you have some)",
            "proofs/",
            "vault/",
            "state/",
        ):
            print(f"  {sub}")
        return 0
    print(project_home(adapter.name))
    return 0


def _cmd_skills(args) -> int:
    from darkroom import skills as _skills

    if args.skills_command == "path":
        print(_skills.packaged_root())
        return 0
    if args.skills_command == "install":
        written = _skills.install(link=not args.copy, force=args.force)
        for path in written:
            print(f"installed {path.name} -> {path}")
        if not written:
            print("nothing installed (already present; use --force to replace)")
        return 0
    findings = _skills.check()
    for f in findings:
        where = f" at {f.path}" if f.path else ""
        print(f"{f.status:8s} {f.skill}{where} — {f.detail}")
    drift = [f for f in findings if not f.ok]
    print(
        "skills: every installed copy matches this engine"
        if not drift
        else f"skills: {len(drift)} drift finding(s) — installed skills do not match this engine"
    )
    return 1 if drift else 0


def _add_selection_flags(parser) -> None:
    parser.add_argument(
        "--tag", action="append", default=None, metavar="TAG",
        help="only proofs carrying this tag (repeatable: the union)",
    )
    parser.add_argument(
        "--touching", action="append", default=None, metavar="ADDRESS",
        help="only proofs whose own steps reach this surface, written as a .surfaces "
             "entry is (repeatable: any of them; 'kind:' prefix settles an ambiguous one)",
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="darkroom",
        description="Evidence capture and manifest management for autonomous software delivery.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    verify_parser = sub.add_parser(
        "verify", help="check manifests structurally and against a contract"
    )
    verify_parser.add_argument("manifests", nargs="+", type=Path)
    verify_parser.add_argument(
        "--contract",
        type=Path,
        default=None,
        help=f"contract file (default: {DEFAULT_CONTRACT} if present)",
    )
    verify_parser.add_argument("--json", action="store_true")
    verify_parser.set_defaults(func=_cmd_verify)

    show_parser = sub.add_parser("show", help="summarize a run's manifest")
    show_parser.add_argument("manifest", type=Path)
    show_parser.set_defaults(func=_cmd_show)

    gallery_parser = sub.add_parser(
        "gallery", help="render a run's contact sheet as static HTML"
    )
    gallery_parser.add_argument("manifest", type=Path)
    gallery_parser.add_argument(
        "--evaluation", type=Path, default=None,
        help="evaluation JSON to overlay scores from",
    )
    gallery_parser.add_argument(
        "--embed", action="store_true",
        help="inline media as data URIs for a single shareable file",
    )
    gallery_parser.add_argument(
        "-o", "--out", type=Path, default=None,
        help="output path (default: gallery.html beside the manifest)",
    )
    gallery_parser.set_defaults(func=_cmd_gallery)

    gate_parser = sub.add_parser(
        "gate", help="check or ratchet per-scenario peak-score gates"
    )
    gate_sub = gate_parser.add_subparsers(dest="gate_command", required=True)
    for name, help_text in (
        ("check", "compare an evaluation against recorded peaks (exit 1 on regression)"),
        ("update", "ratchet peaks upward from an evaluation"),
    ):
        p = gate_sub.add_parser(name, help=help_text)
        p.add_argument("evaluation", type=Path)
        p.add_argument(
            "--gates", type=Path, default=None,
            help=f"gates file (default: {DEFAULT_GATES})",
        )
        if name == "update":
            p.add_argument(
                "--commit", default="",
                help=(
                    "VCS ref achieving these scores (default: the commit the "
                    "evaluation says its evidence was judged against)"
                ),
            )
            p.add_argument(
                "--strict-provenance", action="store_true",
                help=(
                    "refuse to ratchet when the evaluation's provenance does "
                    "not describe what is being recorded (reported as "
                    "findings otherwise)"
                ),
            )
        p.set_defaults(func=_cmd_gate)

    diff_parser = sub.add_parser("diff", help="compare two runs' manifests")
    diff_parser.add_argument("old", type=Path)
    diff_parser.add_argument("new", type=Path)
    diff_parser.set_defaults(func=_cmd_diff)

    preflight_parser = sub.add_parser(
        "preflight", help="validate a project's darkroom wiring"
    )
    preflight_parser.add_argument(
        "--project", type=Path, default=None,
        help="directory to search for darkroom.toml (default: cwd, walking up)",
    )
    preflight_parser.add_argument("--json", action="store_true")
    preflight_parser.add_argument(
        "--no-capture", action="store_true",
        help="skip running the capture hook (for a stack that is down); "
             "every other check is static and still runs",
    )
    preflight_parser.set_defaults(func=_cmd_preflight)

    run_parser = sub.add_parser(
        "run", help="execute a command declared in darkroom.toml"
    )
    run_parser.add_argument("name", help="command name, e.g. test")
    run_parser.add_argument("--project", type=Path, default=None)
    run_parser.add_argument("--scenario", default=None)
    run_parser.add_argument("--seed", default=None)
    run_parser.add_argument("--run-id", dest="run_id", default=None)
    run_parser.add_argument(
        "--capture", action="store_true",
        help="capture the execution as command-transcript evidence",
    )
    run_parser.add_argument("--timeout", type=float, default=600)
    run_parser.set_defaults(func=_cmd_run)

    drive_parser = sub.add_parser(
        "drive",
        aliases=["expose"],
        help="run the exam against a black box (expose: the same, in the proof vocabulary)",
    )
    drive_parser.add_argument("--scenario", default=None)
    drive_parser.add_argument(
        "--drives", type=Path, default=None,
        help="the exam's directory: proof folders, or drive scripts (default: the project's home)",
    )
    drive_parser.add_argument("--project", type=Path, default=None)
    drive_parser.add_argument(
        "--containers", choices=["off", "auto", "required"], default=None,
        help="container mode (default: DARKROOM_CONTAINERS env or auto)",
    )
    drive_parser.add_argument(
        "--workers", type=int, default=None,
        help="run scenarios in this many worker processes (default: [evidence] workers, or 1)",
    )
    drive_parser.add_argument(
        "--all-steps", action="store_true",
        help="run every step and report every unmet expectation, instead of "
             "stopping at the first failure (default: DARKROOM_ALL_STEPS env; "
             "auto always sets it)",
    )
    _add_selection_flags(drive_parser)
    drive_parser.set_defaults(func=_cmd_drive)

    home_parser = sub.add_parser(
        "home", help="the project's operator home under ~/.darkroom"
    )
    home_sub = home_parser.add_subparsers(dest="home_command", required=True)
    for name, help_text in (
        ("init", "create the project's home (mode 700) from the adapter's name"),
        ("path", "print the project's home path"),
    ):
        p = home_sub.add_parser(name, help=help_text)
        p.add_argument("--project", type=Path, default=None)
        p.set_defaults(func=_cmd_home)

    vault_parser = sub.add_parser("vault", help="sealed rubric storage")
    vault_sub = vault_parser.add_subparsers(dest="vault_command", required=True)
    for name, help_text in (
        ("seal", "validate every proof in the home and record the sealing"),
        ("derive-contract", "regenerate the evidence contract from the proofs' rubrics"),
    ):
        p = vault_sub.add_parser(name, help=help_text)
        p.add_argument(
            "--vault", type=Path, default=None,
            help="vault directory (default: the project's darkroom home vault)",
        )
        p.add_argument("--project", type=Path, default=None)
        if name == "derive-contract":
            p.add_argument(
                "--check", action="store_true",
                help="compare instead of writing; exit 1 on drift",
            )
        p.add_argument(
            "--operator", type=Path, default=None,
            help="operator config; a non-filesystem [vault] backend is used when set",
        )
        p.set_defaults(func=_cmd_vault, check=False)

    auto_parser = sub.add_parser(
        "auto", help="run the convergence loop with shell-hook judge/builder"
    )
    auto_parser.add_argument("--scenario", default=None)
    auto_parser.add_argument(
        "--operator", type=Path, default=None,
        help="operator config enabling agent judge/builder roles "
             "(policy and vault come from this file; keep it outside the tenant)",
    )
    auto_parser.add_argument(
        "--judge-cmd", default=None,
        help="judge hook; placeholders: {manifest} {evaluation_out} "
             "{feedback_out} {scenario} {stagnation} {feedback_level}",
    )
    auto_parser.add_argument(
        "--build-cmd", default=None,
        help="builder hook; placeholders: {feedback} {scenario} "
             "{stagnation} {diagnostic} {escalate_model}",
    )
    auto_parser.add_argument("--max-iter", type=int, default=8)
    auto_parser.add_argument("--target", type=float, default=100.0)
    auto_parser.add_argument("--diagnostic-after", type=int, default=2)
    auto_parser.add_argument("--escalate-after", type=int, default=3)
    auto_parser.add_argument("--no-reprint", action="store_true")
    auto_parser.add_argument("--project", type=Path, default=None)
    auto_parser.add_argument("--state", type=Path, default=None)
    auto_parser.set_defaults(func=_cmd_auto)

    judge_parser = sub.add_parser(
        "judge",
        help="score a captured run against the sealed rubric, building nothing",
    )
    judge_parser.add_argument(
        "--run", default=None,
        help="run id under the evidence directory (default: the newest run)",
    )
    judge_parser.add_argument(
        "--scenario", default=None,
        help="score one scenario; its rubric alone reaches the judge",
    )
    judge_parser.add_argument(
        "--operator", type=Path, default=None,
        help="operator config naming the judge's model and the vault "
             "(default: operator.toml in the project's darkroom home)",
    )
    judge_parser.add_argument("--project", type=Path, default=None)
    judge_parser.add_argument(
        "--state", type=Path, default=None,
        help="where the evaluation is written (default: the home's state)",
    )
    judge_parser.set_defaults(func=_cmd_judge)

    audit_parser = sub.add_parser(
        "audit",
        help="witnessability lint: every rubric criterion's evidence kinds "
             "must be producible by its scenario's drive script",
    )
    audit_parser.add_argument("--operator", type=Path, default=None)
    audit_parser.add_argument("--drives", type=Path, default=None)
    _add_selection_flags(audit_parser)
    audit_parser.add_argument(
        "--redundant", action="store_true",
        help=(
            "report scenarios whose touched surfaces another already covers "
            "(a report, never a verdict)"
        ),
    )
    audit_parser.add_argument("--project", type=Path, default=None)
    audit_parser.set_defaults(func=_cmd_audit)

    surfaces_parser = sub.add_parser(
        "surfaces",
        help=(
            "publish a baseline .surfaces beside each spec from what its exposure "
            "reaches — a draft for engineering to make true"
        ),
    )
    surfaces_parser.add_argument("--scenario", default=None)
    surfaces_parser.add_argument(
        "--merge", action="store_true",
        help="also add unpublished addresses to existing .surfaces files",
    )
    surfaces_parser.add_argument("--check", action="store_true", help="report; write nothing")
    surfaces_parser.add_argument("--drives", type=Path, default=None)
    surfaces_parser.add_argument("--project", type=Path, default=None)
    surfaces_parser.set_defaults(func=_cmd_surfaces)

    migrate_parser = sub.add_parser(
        "migrate",
        help=(
            "turn each drive + rubric pair into a proof folder in the project home, "
            "and each spec's Build: note into a draft .surfaces"
        ),
    )
    migrate_parser.add_argument("--check", action="store_true", help="plan only; write nothing")
    migrate_parser.add_argument(
        "--force", action="store_true", help="overwrite existing proof folders"
    )
    migrate_parser.add_argument("--drives", type=Path, default=None)
    migrate_parser.add_argument("--vault", type=Path, default=None)
    migrate_parser.add_argument("--out", type=Path, default=None)
    migrate_parser.add_argument("--project", type=Path, default=None)
    migrate_parser.set_defaults(func=_cmd_migrate)

    dossier_parser = sub.add_parser(
        "dossier",
        help="assemble the cross-run record: iterations, scores, gates, spend",
    )
    dossier_parser.add_argument("--scenario", default=None)
    dossier_parser.add_argument(
        "--format", choices=("md", "json"), default="md"
    )
    dossier_parser.add_argument(
        "--out", type=Path, default=None,
        help="write to a file instead of stdout (never inside the tenant — "
             "the dossier carries scores)",
    )
    dossier_parser.add_argument("--project", type=Path, default=None)
    dossier_parser.add_argument("--state", type=Path, default=None)
    dossier_parser.set_defaults(func=_cmd_dossier)

    status_parser = sub.add_parser(
        "status",
        help="where every scenario's campaign stands now: state, trajectory, "
             "blocker, queue, spend",
    )
    status_parser.add_argument("--scenario", default=None)
    status_parser.add_argument("--format", choices=("md", "json"), default="md")
    status_parser.add_argument(
        "--stale-after", type=float, default=900.0, metavar="SECONDS",
        help="a campaign with no iteration this recent is 'stopped', not "
             "'running' (default 900)",
    )
    status_parser.add_argument("--project", type=Path, default=None)
    status_parser.add_argument("--state", type=Path, default=None)
    status_parser.set_defaults(func=_cmd_status)

    ticket_parser = sub.add_parser("ticket", help="filesystem ticket queues")
    ticket_sub = ticket_parser.add_subparsers(dest="ticket_command", required=True)

    ticket_new = ticket_sub.add_parser("new", help="enqueue a ticket")
    ticket_new.add_argument("role")
    ticket_new.add_argument("title")
    ticket_new.add_argument("--body", default="")
    ticket_new.add_argument(
        "--field", action="append", default=[], metavar="KEY=VALUE"
    )
    ticket_new.add_argument("--state", type=Path, default=None)
    ticket_new.set_defaults(func=_cmd_ticket)

    ticket_list = ticket_sub.add_parser("list", help="list open tickets")
    ticket_list.add_argument("role", nargs="?", default=None)
    ticket_list.add_argument("--state", type=Path, default=None)
    ticket_list.set_defaults(func=_cmd_ticket)

    ticket_resolve = ticket_sub.add_parser(
        "resolve", help="resolve a ticket into history"
    )
    ticket_resolve.add_argument("role")
    ticket_resolve.add_argument("id")
    ticket_resolve.add_argument("--disposition", required=True)
    ticket_resolve.add_argument("--note", default="")
    ticket_resolve.add_argument("--state", type=Path, default=None)
    ticket_resolve.set_defaults(func=_cmd_ticket)
    skills_parser = sub.add_parser(
        "skills", help="the packaged skills: where they are, install them, check for drift"
    )
    skills_sub = skills_parser.add_subparsers(dest="skills_command")
    skills_sub.add_parser("path", help="print the packaged skills directory")
    skills_install = skills_sub.add_parser(
        "install", help="link (or copy) the skills into ~/.claude/skills"
    )
    skills_install.add_argument("--copy", action="store_true", help="copy instead of symlink")
    skills_install.add_argument("--force", action="store_true", help="replace existing")
    skills_sub.add_parser(
        "check", help="compare installed skills against this engine's by hash; exit 1 on drift"
    )
    skills_parser.set_defaults(func=_cmd_skills, skills_command="check")


    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
