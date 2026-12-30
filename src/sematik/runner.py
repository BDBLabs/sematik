"""Conversion runner — deterministic execution, exceptions, reconciliation
into a Conversion Run (spec §29/§30/§36).

Fail-closed: a run refuses an unapproved mapping or a plan that is no longer
bound to it; every converted record must carry source provenance and yields a
lineage assertion on the real execution path; every record ends up either
converted or rejected-with-reason (``converted + rejected == total``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .approval import VerifiedApproval, is_issued_token
from .compiler import (
    CompilationError,
    ConversionUngecognizable,
    LineageError,
    TransformationPlan,
    assertion_from_plan_output,
)
from .identity import IdentityConflictError
from .mapping import Mapping
from .model import Assertion, Provenance, TemporalContext
from .temporal import temporal_coverage, temporal_uncertainty_flags


def _digest(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class RunException:
    record_id: str
    reason: str
    phase: str
    provenance_ref: str = ""


@dataclass
class ConversionRun:
    source_snapshot: str
    mapping_version: str
    domain_pack_version: str
    engine_version: str
    plan_digest: str = ""
    source_digest: str = ""
    total_records: int = 0
    converted: int = 0
    rejected: int = 0
    exceptions: list[RunException] = field(default_factory=list)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    assertions: list[Assertion] = field(default_factory=list)
    # ADR-0024 §9 identity run report. Derived from the ledger-bound
    # resolutions; not part of the manifest digest (assertion fingerprints
    # bind canonical identity via assertion-fingerprint-v2, §8).
    identity_registered: int = 0
    identity_resolved: int = 0
    identity_details: list[dict[str, Any]] = field(default_factory=list)
    # P1.1 structural temporal report (derived from assertions; not part of
    # the manifest digest, which binds plan/outputs/exceptions/assertions).
    temporal_coverage: dict[str, int] = field(default_factory=dict)
    temporal_uncertainty: list[dict] = field(default_factory=list)
    golden: dict[str, Any] | None = None
    approval_digest: str = ""

    def manifest_hash(self) -> str:
        """Content-bound manifest: covers the executed plan, the source rows
        actually read, every output, every exception and every lineage
        assertion — not merely run metadata and counts (#25)."""
        payload = {
            "snapshot": self.source_snapshot, "mapping": self.mapping_version,
            "pack": self.domain_pack_version, "engine": self.engine_version,
            "plan": self.plan_digest, "source": self.source_digest,
            "total": self.total_records, "converted": self.converted,
            "rejected": self.rejected,
            "outputs": _digest(self.outputs),
            "exceptions": _digest([vars(e) for e in self.exceptions]),
            "assertions": _digest([a.fingerprint() for a in self.assertions]),
            "golden_ok": None if self.golden is None else self.golden.get("ok"),
            "approval_digest": self.approval_digest,
        }
        return _digest(payload)


def _enforce_golden_gate(plan: TransformationPlan,
                         golden: list[dict[str, Any]] | None) -> None:
    """Fail the run before any conversion if required regression evidence
    is missing, empty, or failing (spec §61)."""
    if not golden:
        raise CompilationError(
            "require_golden is set but no golden records were supplied; "
            "refusing to convert without required regression evidence")
    from .golden import run_golden_records
    gate = run_golden_records(plan, golden)
    if not gate["ok"]:
        raise CompilationError(
            "golden regression failed before conversion; refusing to run: "
            + "; ".join(f["name"] for f in gate["failures"]))


def run_conversion(rows: Iterable[dict[str, Any]], plan: TransformationPlan,
                   mapping: Mapping, *, source_snapshot: str,
                   domain_pack_version: str, engine_version: str,
                   provenance_of: Callable[[dict[str, Any]], Provenance | None],
                   identity_registry: Any = None,
                   source_namespace: str | None = None,
                   temporal_of: Callable[[dict[str, Any]], TemporalContext | None] | None = None,
                   approval: Any = None,
                   demo: bool = False,
                   golden: list[dict[str, Any]] | None = None,
                   require_golden: bool = False) -> ConversionRun:
    if approval is not None and (
        not isinstance(approval, VerifiedApproval)
        or not is_issued_token(approval)
    ):
        raise CompilationError("verified approval token is required")
    if approval is None and not demo:
        raise CompilationError("verified approval token is required for governed execution")
    if approval is not None and approval.mapping_digest != mapping.digest():
        raise CompilationError("approval is not bound to the current mapping")
    if approval is not None and approval.plan_digest != plan.digest():
        raise CompilationError("approval is not bound to the current plan")
    problems = mapping.structural_problems()
    if problems:
        raise CompilationError("cannot run an unapproved mapping: " + "; ".join(problems))
    if not plan.bound_to(mapping):
        raise CompilationError(
            "plan is not bound to the current approved mapping "
            "(mapping or approval changed after compilation); recompile and re-approve")
    if not callable(provenance_of):
        raise CompilationError(
            "provenance_of is required: every converted record must carry source lineage")
    if identity_registry is not None:
        # ADR-0024 §7.2/§9: governed execution never proceeds without durable
        # identity recording, and never guesses an installation namespace.
        if not isinstance(source_namespace, str) or not source_namespace:
            raise CompilationError(
                "source_namespace is required when an identity registry is configured")
        if any(ch <= "\x1f" or ch == "\x7f" for ch in source_namespace):
            raise CompilationError(
                "source_namespace must not contain NUL or control characters")
    if temporal_of is not None and not callable(temporal_of):
        raise CompilationError("temporal_of must be callable when provided")
    if require_golden:
        # The exact immutable plan proves itself against required evidence
        # BEFORE any source row converts — a failing anchor means the
        # mapping changed meaning, and converting anyway would launder it.
        _enforce_golden_gate(plan, golden)

    run = ConversionRun(
        source_snapshot=source_snapshot,
        mapping_version=mapping.digest(),
        domain_pack_version=domain_pack_version,
        engine_version=engine_version,
        plan_digest=plan.digest(),
        approval_digest=approval.approval_digest if approval is not None else "",
    )
    # The mapping's level-6 authority statement, cited by every assertion
    # (empty when the mapping records no authority level — never invented).
    authority = mapping.authority_statement()
    source_hash = hashlib.sha256()
    identity_registered = 0
    identity_resolved = 0

    def reject(
        record_id: str,
        reason: str,
        phase: str,
        provenance: Provenance | None = None,
    ) -> None:
        run.rejected += 1
        run.exceptions.append(
            RunException(
                record_id=record_id,
                reason=reason,
                phase=phase,
                provenance_ref="" if provenance is None else provenance.ref(),
            )
        )

    for row in rows:
        run.total_records += 1
        source_hash.update(json.dumps(row, sort_keys=True, default=str).encode() + b"\n")
        if not isinstance(row, dict):
            reject("?", f"record is {type(row).__name__}, not a mapping", "input")
            continue
        rid = str(row.get("_id", "?"))
        try:
            provenance = provenance_of(row)
        except Exception as e:  # noqa: BLE001 - a provenance hook failure rejects
            # the record, never aborts the batch; the reason names the type.
            reject(rid, f"provenance lookup failed: {type(e).__name__}", "lineage")
            continue
        if (
            not isinstance(provenance, Provenance)
            or not provenance.source_system
            or not provenance.source_record
        ):
            reject(
                rid,
                "record-level source provenance is required; "
                "source_system and source_record must both be present",
                "lineage",
                provenance if isinstance(provenance, Provenance) else None,
            )
            continue
        # ADR-0024 §7.2/§9: identity resolution precedes conversion. A
        # per-record conflict after bounded retry rejects the record; any
        # other registry/infrastructure failure aborts the run (governed
        # execution never proceeds without durable identity recording).
        identity = None
        identity_detail = None
        if identity_registry is not None:
            try:
                identity = identity_registry.register_source(
                    source_namespace=source_namespace,
                    source_system=provenance.source_system,
                    source_key=provenance.source_record,
                )
            except IdentityConflictError as exc:
                reject(rid, f"identity conflict: {str(exc)[:200]}",
                       "identity", provenance)
                continue
            # Buffered until the record actually converts (§9: identity
            # reporting is per converted record). A record rejected after
            # the identity step keeps its ledger decision in the
            # authoritative log but does not inflate the run report.
            identity_detail = {
                "record_id": rid,
                "source_namespace": source_namespace,
                "source_system": provenance.source_system,
                "source_key": provenance.source_record,
                "source_identity_id": identity.source_identity_id,
                "canonical_entity_id": identity.canonical_entity_id,
                "relationship_id": identity.relationship_id,
                "strategy": identity.strategy,
                "decision_event_id": identity.decision_event_id,
                "created": identity.created,
            }
        # P1.1 structural temporal scope (ADR-0024 §9 ordering: provenance →
        # identity → temporal → execute). A declared-but-unparseable value
        # is a record-level integrity failure (reject, never default); an
        # absent/blank value stays an honest unknown surfaced by the run
        # report's uncertainty flags.
        temporal = None
        if temporal_of is not None:
            try:
                temporal = temporal_of(row)
            except ValueError as e:
                reject(rid, str(e), "temporal", provenance)
                continue
            except Exception as e:  # noqa: BLE001 - unexpected hook failure:
                # reject the record, keep the batch; the reason names the type.
                reject(
                    rid,
                    f"unexpected {type(e).__name__}: {str(e)[:200]}",
                    "temporal",
                    provenance,
                )
                continue
        try:
            out = plan.execute(row)
        except ConversionUngecognizable as e:
            reject(rid, str(e), "execution", provenance)
            continue
        except CompilationError:
            raise  # a defective plan is not a bad record — fail the run loudly
        except Exception as e:  # noqa: BLE001 - unexpected data shape: reject
            # the record, keep the batch; the reason names the type.
            reject(
                rid,
                f"unexpected {type(e).__name__}: {str(e)[:200]}",
                "execution",
                provenance,
            )
            continue
        try:
            assertion = assertion_from_plan_output(
                plan, out, provenance, mapping,
                canonical_identity=(identity.canonical_entity_id
                                    if identity is not None else ""),
                temporal=temporal, authority=authority,
            )
        except LineageError as e:
            reject(rid, str(e), "lineage", provenance)
            continue
        # Converted: commit the buffered identity reporting (§9).
        if identity is not None and identity_detail is not None:
            if identity.created:
                identity_registered += 1
            else:
                identity_resolved += 1
            run.identity_details.append(identity_detail)
        run.outputs.append(out)
        run.assertions.append(assertion)
        run.converted += 1

    run.source_digest = source_hash.hexdigest()
    if run.converted + run.rejected != run.total_records:
        raise RuntimeError("run accounting invariant violated: "
                           "converted + rejected != total_records")
    run.identity_registered = identity_registered
    run.identity_resolved = identity_resolved
    # P1.1: surface structural temporal coverage and uncertainty in the run
    # report (previously an orphaned module — assertions always had zero
    # temporal dimensions and nothing computed coverage/flags).
    run.temporal_coverage = temporal_coverage(run.assertions)
    run.temporal_uncertainty = temporal_uncertainty_flags(run.assertions)
    if golden is not None:
        from .golden import run_golden_records
        # With require_golden the same evidence already gated this run
        # above; re-running keeps the recorded result identical to the gate.
        run.golden = run_golden_records(plan, golden)
    return run
