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


def _evidence(store: SQLiteControlStore, *, kind: EventKind = EventKind.EVIDENCE_ATTACHED, actor: str = "reviewer") -> str:
    event = ControlEvent(kind=kind, subject="mapping:map-a", actor=actor, payload={"stance": "SUPPORTS"})
    return store.append(event)


def _question(store: SQLiteControlStore, *, resolved: bool = True) -> str:
    kind = EventKind.QUESTION_RESOLVED if resolved else EventKind.QUESTION_RAISED
    event = ControlEvent(kind=kind, subject="parcel", actor="reviewer", payload={"mapping_digest": "map-a"})
    return store.append(event)


def _golden(store: SQLiteControlStore, plan_digest: str, result: str = "PASS") -> str:
    event = ControlEvent(
        kind=EventKind.GOLDEN_RUN_RECORDED,
        subject=f"plan:{plan_digest}",
        actor="golden-engine",
        payload={"plan_digest": plan_digest, "result": result},
    )
    return store.append(event)


def _approval(store: SQLiteControlStore, plan_digest: str = "plan-a", *, revoked: bool = False, golden_result: str = "PASS", evidence: bool = True, question: bool = True) -> str:
    evidence_id = _evidence(store) if evidence else ""
    question_id = _question(store, resolved=question) if question else ""
    golden_id = _golden(store, plan_digest, golden_result)
    approval = MappingApproved.create(
        mapping_digest="map-a",
        plan_digest=plan_digest,
        golden_run_id=golden_id,
        evidence_ids=(evidence_id,) if evidence_id else (),
        resolved_question_ids=(question_id,) if question_id else (),
        approver="approver-a",
        policy_id="policy-a",
        actor="approver-a",
    )
    approval_id = store.append(approval)
    if revoked:
        revocation = ControlEvent(
            kind=EventKind.APPROVAL_REVOKED,
            subject=f"approval:{approval_id}",
            actor="reviewer",
            payload={"approval_id": approval_id, "reason": "test"},
        )
        store.append(revocation)
    return approval_id


@pytest.fixture
def store(tmp_path: Path) -> SQLiteControlStore:
    control = SQLiteControlStore(tmp_path / "control.db")
    yield control
    control.close()


def test_save_read_round_trip_preserves_approval_id(store: SQLiteControlStore):
    approval = MappingApproved.create(
        mapping_digest="map-a", plan_digest="plan-a", golden_run_id="golden-a",
        evidence_ids=("ev-a",), resolved_question_ids=("q-a",), actor="actor-a",
    )
    approval_id = store.append(approval)

    from_get = store.get(approval_id)
    from_latest = store.latest_approval("map-a")

    assert from_get is not None
    assert from_get.id() == approval_id
    assert from_latest is not None
    assert from_latest.id() == approval_id


def test_unknown_approval_refused(store: SQLiteControlStore):
    token, problems = verify_approval(store, "missing", "map-a", "plan-a")
    assert token is None
    assert "approval event not found" in problems


def test_revoked_approval_refused(store: SQLiteControlStore):
    approval_id = _approval(store, revoked=True)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a")
    assert token is None
    assert any("revoked" in problem for problem in problems)


def test_missing_golden_run_refused(store: SQLiteControlStore):
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id="", evidence_ids=("ev-a",), resolved_question_ids=("q-a",), actor="a")
    approval_id = store.append(approval)
    store.append(ControlEvent(EventKind.EVIDENCE_ATTACHED, "map-a", "a", {"stance": "SUPPORTS"}))
    store.append(ControlEvent(EventKind.QUESTION_RESOLVED, "parcel", "a", {}))
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a")
    assert token is None
    assert any("golden" in problem for problem in problems)


def test_failed_golden_run_refused(store: SQLiteControlStore):
    approval_id = _approval(store, golden_result="FAIL")
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a")
    assert token is None
    assert any("did not pass" in problem for problem in problems)


def test_golden_run_for_another_plan_refused(store: SQLiteControlStore):
    evidence_id = _evidence(store)
    question_id = _question(store)
    wrong_golden = _golden(store, "plan-b", "PASS")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=wrong_golden, evidence_ids=(evidence_id,), resolved_question_ids=(question_id,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a")
    assert token is None
    assert any("different plan" in problem for problem in problems)


def test_missing_evidence_refused(store: SQLiteControlStore):
    golden = _golden(store, "plan-a")
    question = _question(store)
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=("missing-evidence",), resolved_question_ids=(question,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a")
    assert token is None
    assert any("evidence" in problem for problem in problems)


def test_wrong_event_kind_refused(store: SQLiteControlStore):
    wrong_kind = ControlEvent(EventKind.EVIDENCE_ATTACHED, "map-a", "a", {"not": "a mapping approval"})
    wrong_kind_id = store.append(wrong_kind)
    token, problems = verify_approval(store, wrong_kind_id, "map-a", "plan-a")
    assert token is None
    assert any("MappingApproved" in problem or "kind" in problem for problem in problems)


def test_unresolved_question_refused(store: SQLiteControlStore):
    evidence = _evidence(store)
    question = _question(store, resolved=False)
    golden = _golden(store, "plan-a")
    approval = MappingApproved.create(mapping_digest="map-a", plan_digest="plan-a", golden_run_id=golden, evidence_ids=(evidence,), resolved_question_ids=(question,), actor="a")
    approval_id = store.append(approval)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-a")
    assert token is None
    assert any("not resolved" in problem for problem in problems)


def test_wrong_mapping_refused(store: SQLiteControlStore):
    approval_id = _approval(store)
    token, problems = verify_approval(store, approval_id, "map-b", "plan-a")
    assert token is None
    assert any("mapping digest mismatch" in problem for problem in problems)


def test_compile_refuses_mismatched_approval_plan():
    from helpers import approved_mapping

    from sematik.approval import VerifiedApproval
    from sematik.compiler import CompilationError, PlanStep, compile_mapping

    mapping = approved_mapping()
    wrong = VerifiedApproval(
        approval_id="approval-a",
        mapping_digest=mapping.digest(),
        plan_digest="different-plan",
        approver="approver",
        policy_id="policy-a",
        approval_digest="approval-digest",
    )

    with pytest.raises(CompilationError, match="plan digest mismatch"):
        compile_mapping(mapping, [PlanStep("copy", {"from": "a", "to": "b"})], approval=wrong)


def test_wrong_plan_refused(store: SQLiteControlStore):
    approval_id = _approval(store)
    token, problems = verify_approval(store, approval_id, "map-a", "plan-b")
    assert token is None
    assert any("plan digest mismatch" in problem for problem in problems)
