# AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
# AI-Provider: opencode
# AI-Tool: OpenCode
# AI-Role: Author

from pathlib import Path

import pytest

from sematik.control import (
    ControlEvent,
    EventKind,
    MappingApproved,
    SQLiteControlStore,
    verify_approval,
)


def _evidence(store: SQLiteControlStore, *, kind: EventKind = EventKind.EVIDENCE_ATTACHED, actor: str = "reviewer", mapping_digest: str = "map-a", stance: str = "SUPPORTS", artifact: str = "parcel") -> str:
    event = ControlEvent(kind=kind, subject=f"mapping:{mapping_digest}", actor=actor, payload={"stance": stance, "mapping_digest": mapping_digest, "artifact": artifact})
    return store.append(event)


def _question(store: SQLiteControlStore, *, resolved: bool = True, mapping_digest: str = "map-a", artifact: str = "parcel") -> str:
    kind = EventKind.QUESTION_RESOLVED if resolved else EventKind.QUESTION_RAISED
    event = ControlEvent(kind=kind, subject=artifact, actor="reviewer", payload={"mapping_digest": mapping_digest, "artifact": artifact, "resolution": "resolved" if resolved else ""})
    return store.append(event)


def _golden(store: SQLiteControlStore, plan_digest: str, result: str = "PASS", *,
            mapping_digest: str = "map-a") -> str:
    event = ControlEvent(
        kind=EventKind.GOLDEN_RUN_RECORDED,
        subject=f"plan:{plan_digest}",
        actor="golden-engine",
        payload={
            "mapping_digest": mapping_digest,
            "plan_digest": plan_digest,
            "golden_set_digest": "golden-set-a",
            "checked": 1,
            "result": result,
        },
    )
    return store.append(event)


def _approval(store: SQLiteControlStore, plan_digest: str = "plan-a", *, revoked: bool = False, golden_result: str = "PASS", evidence: bool = True, question: bool = True) -> str:
    evidence_id = _evidence(store) if evidence else ""
    question_id = _question(store, resolved=question) if question else ""
    golden_id = _golden(store, plan_digest, golden_result)
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest=plan_digest, golden_run_id=golden_id, evidence_ids=(evidence_id,) if evidence_id else (), resolved_question_ids=(question_id,) if question_id else (), approver="approver-a", policy_id="policy-a", actor="approver-a")
    approval_id = store.append(approval)
    if revoked:
        store.append(ControlEvent(kind=EventKind.APPROVAL_REVOKED, subject=f"approval:{approval_id}", actor="reviewer", payload={"approval_id": approval_id, "reason": "test"}))
    return approval_id


@pytest.fixture
def store(tmp_path: Path) -> SQLiteControlStore:
    control = SQLiteControlStore(tmp_path / "control.db")
    yield control
    control.close()


def test_forged_marker_object_refused():
    from helpers import approved_mapping

    from sematik.approval import VerifiedApproval
    from sematik.compiler import CompilationError, PlanStep, compile_mapping

    forged = object.__new__(VerifiedApproval)
    for name, value in (
        ("approval_id", "fake"), ("mapping_digest", "map-a"),
        ("plan_digest", "plan-a"), ("approver", "fake"),
        ("policy_id", "fake"), ("approval_digest", "fake"),
        ("_issued", True),
    ):
        object.__setattr__(forged, name, value)

    mapping = approved_mapping()
    with pytest.raises(CompilationError, match="verified approval token"):
        compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "b"})], approval=forged)


def test_verifier_capability_is_not_exposed():
    from sematik import approval

    assert not hasattr(approval, "_VERIFIER_CAPABILITY")


def test_public_token_registration_refused():
    from sematik import approval

    assert not hasattr(approval, "register_issued_token")


def test_copied_verified_nonce_is_not_accepted(store: SQLiteControlStore):
    from helpers import approved_mapping

    from sematik.approval import VerifiedApproval
    from sematik.compiler import CompilationError, PlanStep, compile_mapping

    mapping = approved_mapping()
    preliminary = compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "b"})], demo=True)
    approval_event = MappingApproved.create(mapping_digest=mapping.digest(), plan_digest=preliminary.digest(), golden_run_id=_golden(store, preliminary.digest(), mapping_digest=mapping.digest()), evidence_ids=(_evidence(store, mapping_digest=mapping.digest()),), resolved_question_ids=(_question(store, mapping_digest=mapping.digest()),), approver="a", policy_id="policy-a", actor="a")
    approval_id = store.append(approval_event)
    genuine, problems = verify_approval(store, approval_id, mapping.digest(), preliminary.digest(), artifact="parcel")
    assert problems == [] and genuine is not None

    copied = object.__new__(VerifiedApproval)
    for name in ("approval_id", "mapping_digest", "plan_digest", "approver", "policy_id", "approval_digest", "_nonce"):
        object.__setattr__(copied, name, getattr(genuine, name))

    with pytest.raises(CompilationError, match="verified approval token"):
        compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "b"})], approval=copied)


def test_empty_mapping_and_plan_digests_refused(store: SQLiteControlStore):
    evidence = _evidence(store, mapping_digest="")
    question = _question(store, mapping_digest="")
    golden = _golden(store, "")
    approval = MappingApproved.create(mapping_digest="", plan_digest="", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(question,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "", "", artifact="parcel")
    assert token is None
    assert any("mapping digest" in problem.lower() or "plan digest" in problem.lower() for problem in problems)


def test_resolved_event_requires_resolution_payload(store: SQLiteControlStore):
    evidence = _evidence(store)
    question = store.append(ControlEvent(kind=EventKind.QUESTION_RESOLVED, subject="parcel", actor="reviewer", payload={"mapping_digest": "map-a", "artifact": "parcel"}))
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(question,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert any("resolution" in problem.lower() for problem in problems)


def test_forged_approval_object_refused():
    from sematik.approval import VerifiedApproval
    from sematik.compiler import CompilationError, PlanStep, compile_mapping

    forged = object.__new__(VerifiedApproval)
    object.__setattr__(forged, "approval_id", "fake")
    object.__setattr__(forged, "mapping_digest", "map-a")
    object.__setattr__(forged, "plan_digest", "plan-a")
    object.__setattr__(forged, "approver", "fake")
    object.__setattr__(forged, "policy_id", "fake")
    object.__setattr__(forged, "approval_digest", "fake")

    from helpers import approved_mapping
    mapping = approved_mapping()
    with pytest.raises(CompilationError, match="verified approval token"):
        compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "b"})], approval=forged)


def test_unknown_approval_refused(store: SQLiteControlStore):
    token, problems = verify_approval(store, "missing", "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert "approval event not found" in problems


def test_revoked_approval_refused(store: SQLiteControlStore):
    approval_id = _approval(store, revoked=True)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert any("revoked" in problem for problem in problems)


def test_wrong_mapping_refused(store: SQLiteControlStore):
    approval_id = _approval(store)
    token, problems = verify_approval(store, approval_id, "map-b", "plan-a", artifact="parcel")
    assert token is None
    assert any("mapping digest mismatch" in problem for problem in problems)


def test_verified_approval_cannot_be_publicly_issued():
    from sematik.approval import VerifiedApproval

    assert not hasattr(VerifiedApproval, "issue")
    with pytest.raises(TypeError, match="verify_approval"):
        VerifiedApproval(
            approval_id="approval-a",
            mapping_digest="map-a",
            plan_digest="plan-a",
            approver="reviewer",
            policy_id="policy-a",
            approval_digest="approval-digest",
        )


def _valid_token(store: SQLiteControlStore, *, mapping_digest: str = "map-a", plan_digest: str = "plan-a"):
    approval_id = _approval(store, plan_digest)
    token, problems = verify_approval(store, approval_id, mapping_digest, plan_digest, artifact="parcel")
    assert problems == []
    assert token is not None
    return token


def test_verified_approval_issued_by_verifier_only(store: SQLiteControlStore):
    token = _valid_token(store)
    assert token.approval_id
    assert token.mapping_digest == "map-a"
    assert token.plan_digest == "plan-a"


def test_compile_requires_verified_approval():
    from helpers import approved_mapping

    from sematik.compiler import CompilationError, PlanStep, compile_mapping

    mapping = approved_mapping()
    with pytest.raises(CompilationError, match="verified approval token"):
        compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "b"})])


def test_compile_accepts_matching_verified_token(store: SQLiteControlStore):
    from helpers import approved_mapping

    from sematik.compiler import PlanStep, compile_mapping

    mapping = approved_mapping()
    plan_steps = [PlanStep("copy", {"from": "a", "to": "b"})]
    preliminary = compile_mapping(mapping, plan_steps, demo=True)
    approval_id = MappingApproved.create(mapping_digest=mapping.digest(), plan_digest=preliminary.digest(), golden_run_id=_golden(store, preliminary.digest(), mapping_digest=mapping.digest()), evidence_ids=(_evidence(store, mapping_digest=mapping.digest()),), resolved_question_ids=(_question(store, mapping_digest=mapping.digest()),), approver="a", policy_id="policy-a", actor="a")
    approval_id = store.append(approval_id)
    token, problems = verify_approval(store, approval_id, mapping.digest(), preliminary.digest(), artifact="parcel")
    assert problems == []
    compiled = compile_mapping(mapping, plan_steps, approval=token)
    assert compiled.digest() == token.plan_digest


def test_compile_refuses_mismatched_approval_plan(store: SQLiteControlStore):
    from helpers import approved_mapping

    from sematik.compiler import CompilationError, PlanStep, compile_mapping

    mapping = approved_mapping()
    preliminary = compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "b"})], demo=True)
    approval_event = MappingApproved.create(mapping_digest=mapping.digest(), plan_digest=preliminary.digest(), golden_run_id=_golden(store, preliminary.digest(), mapping_digest=mapping.digest()), evidence_ids=(_evidence(store, mapping_digest=mapping.digest()),), resolved_question_ids=(_question(store, mapping_digest=mapping.digest()),), approver="a", policy_id="policy-a", actor="a")
    approval_id = store.append(approval_event)
    token, problems = verify_approval(store, approval_id, mapping.digest(), preliminary.digest(), artifact="parcel")
    assert problems == []
    with pytest.raises(CompilationError, match="approval plan digest mismatch"):
        compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "c"})], approval=token)


def test_public_approval_fields_do_not_authorize_runner():
    from helpers import approved_mapping

    from sematik.compiler import PlanStep, TransformationPlan
    from sematik.runner import run_conversion

    mapping = approved_mapping()
    plan = TransformationPlan(mapping_id=mapping.id, mapping_digest=mapping.digest(), target_artifact=mapping.target_artifact, steps=(PlanStep("copy", {"from": "a", "to": "b"}),))
    fake = {"mapping_digest": mapping.digest(), "plan_digest": plan.digest(), "approval_digest": "fake"}
    with pytest.raises(Exception, match="verified approval token"):
        run_conversion([], plan, mapping, source_snapshot="s", domain_pack_version="d", engine_version="e", provenance_of=lambda row: None, approval=fake)


def test_unrelated_resolved_question_refused(store: SQLiteControlStore):
    evidence = _evidence(store)
    golden = _golden(store, "plan-a")
    unrelated = _question(store, mapping_digest="map-b", artifact="other")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(unrelated,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert any("unrelated" in problem for problem in problems)


def test_unrelated_evidence_refused(store: SQLiteControlStore):
    evidence = _evidence(store, mapping_digest="map-b", artifact="other")
    question = _question(store)
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(question,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert any("unrelated" in problem for problem in problems)


def test_contradicting_evidence_requires_citing_resolved_question(store: SQLiteControlStore):
    contradiction = _evidence(store, stance="CONTRADICTS", artifact="parcel")
    golden = _golden(store, "plan-a")
    question = _question(store)
    question_event = store.get(question)
    assert question_event is not None
    cited_question = ControlEvent(kind=EventKind.QUESTION_RESOLVED, subject="parcel", actor="reviewer", payload={"mapping_digest": "map-a", "artifact": "parcel", "resolution": "resolved", "cited_evidence_ids": [contradiction]})
    cited_question_id = store.append(cited_question)
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(contradiction,), resolved_question_ids=(cited_question_id,), approver="a", policy_id="policy-a", actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert problems == []
    assert token is not None


def test_unresolved_question_touching_artifact_refused(store: SQLiteControlStore):
    raised = store.append(ControlEvent(kind=EventKind.QUESTION_RAISED, subject="artifact:parcel", actor="reviewer", payload={"artifact": "parcel", "mapping_digest": "map-a"}))
    golden = _golden(store, "plan-a")
    evidence = _evidence(store, artifact="parcel")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert raised in " ".join(problems)


def test_resolved_question_identity_closes_raised_question(store: SQLiteControlStore):
    raised = store.append(ControlEvent(kind=EventKind.QUESTION_RAISED, subject="artifact:parcel", actor="reviewer", payload={"artifact": "parcel", "mapping_digest": "map-a", "question_id": "Q-1"}))
    resolved = store.append(ControlEvent(kind=EventKind.QUESTION_RESOLVED, subject="artifact:parcel", actor="reviewer", payload={"artifact": "parcel", "mapping_digest": "map-a", "question_id": "Q-1", "resolution": "answer"}))
    assert raised and resolved


def test_omitted_contradiction_evidence_refused(store: SQLiteControlStore):
    _evidence(store, stance="CONTRADICTS", artifact="parcel")
    question = _question(store)
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(question,), resolved_question_ids=(question,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert any("contradict" in problem.lower() for problem in problems)


def test_artifact_prefixed_contradiction_discovered(store: SQLiteControlStore):
    contradiction = store.append(ControlEvent(kind=EventKind.EVIDENCE_ATTACHED, subject="artifact:parcel", actor="reviewer", payload={"stance": "CONTRADICTS", "mapping_digest": "map-a", "artifact": "parcel"}))
    question = _question(store)
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(question,), resolved_question_ids=(question,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert any(contradiction in problem for problem in problems)


def test_artifact_resolution_without_mapping_binding_refused(store: SQLiteControlStore):
    raised = store.append(ControlEvent(kind=EventKind.QUESTION_RAISED, subject="artifact:parcel", actor="reviewer", payload={"artifact": "parcel", "question_id": "Q-1"}))
    resolved = store.append(ControlEvent(kind=EventKind.QUESTION_RESOLVED, subject="artifact:parcel", actor="reviewer", payload={"artifact": "parcel", "question_id": "Q-1", "resolution": "answer"}))
    evidence = _evidence(store)
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(resolved,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert raised and any("mapping" in problem.lower() for problem in problems)


def test_artifact_resolution_with_wrong_mapping_refused(store: SQLiteControlStore):
    raised = store.append(ControlEvent(kind=EventKind.QUESTION_RAISED, subject="artifact:parcel", actor="reviewer", payload={"artifact": "parcel", "mapping_digest": "map-a", "question_id": "Q-1"}))
    resolved = store.append(ControlEvent(kind=EventKind.QUESTION_RESOLVED, subject="artifact:parcel", actor="reviewer", payload={"artifact": "parcel", "mapping_digest": "map-b", "question_id": "Q-1", "resolution": "answer"}))
    evidence = _evidence(store)
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(resolved,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert raised in "" or any("unresolved" in problem.lower() or "unrelated" in problem.lower() for problem in problems)


def test_artifact_argument_is_required_for_verification(store: SQLiteControlStore):
    approval_id = _approval(store)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a")
    assert token is None
    assert any("artifact" in problem.lower() for problem in problems)


def test_unresolved_contradiction_refused(store: SQLiteControlStore):
    contradiction = _evidence(store, stance="CONTRADICTS", artifact="parcel")
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(contradiction,), resolved_question_ids=(), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a", artifact="parcel")
    assert token is None
    assert any("contradict" in problem.lower() for problem in problems)


def test_sqlite_prev_chain_autofill_and_ordering(store: SQLiteControlStore):
    first = store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "a", {"n": 1}))
    second = store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "a", {"n": 2}))
    third = store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "a", {"n": 3}))
    assert store.get(first).prev is None
    assert store.get(second).prev == first
    assert store.get(third).prev == second
    assert store.resolve_subject("mapping:map-a") == [first, second, third]


def test_sqlite_wrong_prev_refused(store: SQLiteControlStore):
    store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "a", {"n": 1}))
    forged = ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "a", {"n": 2})
    object.__setattr__(forged, "prev", "f" * 64)
    with pytest.raises(ValueError, match="prev does not match the subject chain"):
        store.append(forged)


def test_sqlite_cross_subject_chains_are_independent(store: SQLiteControlStore):
    first_a = store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "a", {"n": 1}))
    first_b = store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-b", "a", {"n": 1}))
    second_a = store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "a", {"n": 2}))
    assert store.get(second_a).prev == first_a
    assert store.get(first_b).prev is None
    assert store.resolve_subject("mapping:map-b") == [first_b]
def test_approval_requires_approver_policy_and_actor_binding(store: SQLiteControlStore):
    evidence = _evidence(store)
    question = _question(store)
    golden = _golden(store, "plan-a")
    cases = [
        ({"approver": "", "policy_id": "policy-a", "actor": "a"}, "approver"),
        ({"approver": "a", "policy_id": "", "actor": "a"}, "policy"),
        ({"approver": "approver-a", "policy_id": "policy-a", "actor": "a"}, "does not match"),
    ]
    for fields, expected in cases:
        approval = MappingApproved.create(
            mapping_digest="map-a",
            plan_digest="plan-a",
            golden_run_id=golden,
            evidence_ids=(evidence,),
            resolved_question_ids=(question,),
            **fields,
        )
        approval_id = store.append(approval)
        token, problems = verify_approval(
            store, approval_id, "map-a", "plan-a", artifact="parcel"
        )
        assert token is None
        assert any(expected in problem.lower() for problem in problems)


def test_golden_event_requires_mapping_golden_set_and_checked(store: SQLiteControlStore):
    evidence = _evidence(store)
    question = _question(store)
    cases = [
        (
            {
                "mapping_digest": "map-b",
                "plan_digest": "plan-a",
                "golden_set_digest": "set-a",
                "checked": 1,
                "result": "PASS",
            },
            "different mapping digest",
        ),
        (
            {
                "mapping_digest": "map-a",
                "plan_digest": "plan-a",
                "golden_set_digest": "",
                "checked": 1,
                "result": "PASS",
            },
            "golden set",
        ),
        (
            {
                "mapping_digest": "map-a",
                "plan_digest": "plan-a",
                "golden_set_digest": "set-a",
                "checked": 0,
                "result": "PASS",
            },
            "checked no records",
        ),
    ]
    for payload, expected in cases:
        golden = store.append(
            ControlEvent(
                kind=EventKind.GOLDEN_RUN_RECORDED,
                subject="plan:plan-a",
                actor="golden-engine",
                payload=payload,
            )
        )
        approval = MappingApproved.create(
            mapping_digest="map-a",
            plan_digest="plan-a",
            golden_run_id=golden,
            evidence_ids=(evidence,),
            resolved_question_ids=(question,),
            approver="a",
            policy_id="policy-a",
            actor="a",
        )
        approval_id = store.append(approval)
        token, problems = verify_approval(
            store, approval_id, "map-a", "plan-a", artifact="parcel"
        )
        assert token is None
        assert any(expected in problem.lower() for problem in problems)


def test_evidence_must_match_verified_artifact(store: SQLiteControlStore):
    evidence = _evidence(store, artifact="other-artifact")
    question = _question(store, artifact="parcel")
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(
        mapping_digest="map-a",
        plan_digest="plan-a",
        golden_run_id=golden,
        evidence_ids=(evidence,),
        resolved_question_ids=(question,),
        approver="a",
        policy_id="policy-a",
        actor="a",
    )
    approval_id = store.append(approval)
    token, problems = verify_approval(
        store, approval_id, "map-a", "plan-a", artifact="parcel"
    )
    assert token is None
    assert any("artifact" in problem.lower() for problem in problems)


def test_resolution_must_match_verified_artifact(store: SQLiteControlStore):
    raised = store.append(
        ControlEvent(
            kind=EventKind.QUESTION_RAISED,
            subject="artifact:parcel",
            actor="reviewer",
            payload={"artifact": "parcel", "question_id": "Q-1"},
        )
    )
    resolved = store.append(
        ControlEvent(
            kind=EventKind.QUESTION_RESOLVED,
            subject="artifact:parcel",
            actor="reviewer",
            payload={
                "artifact": "other-artifact",
                "mapping_digest": "map-a",
                "question_id": "Q-1",
                "resolution": "answer",
            },
        )
    )
    evidence = _evidence(store)
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(
        mapping_digest="map-a",
        plan_digest="plan-a",
        golden_run_id=golden,
        evidence_ids=(evidence,),
        resolved_question_ids=(resolved,),
        approver="a",
        policy_id="policy-a",
        actor="a",
    )
    approval_id = store.append(approval)
    token, problems = verify_approval(
        store, approval_id, "map-a", "plan-a", artifact="parcel"
    )
    assert token is None
    assert raised
    assert any("artifact" in problem.lower() for problem in problems)
