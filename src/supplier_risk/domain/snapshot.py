"""Evidence identity, versioned validations and run snapshots. Pure: no I/O.

Stored evidence is immutable. What can change over time is the *verdict* on it (accepted or
rejected, its warning, its source tier), so verdicts live in Validation records, one per
(evidence, rules_version). A run's snapshot is the ordered list of (evidence, supplier) it scored,
read under the run's rules_version: apply_validation() turns a stored record plus its validation
back into the Evidence the engine scores.

An evidence record's id is a hash of its content without the verdict fields, so the same record
always gets the same id, in any store, and importing it twice is a no-op.
"""

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from supplier_risk.domain.models import Evidence, Run
from supplier_risk.domain.policy.engine import LEVEL_WARNING_RULE

VERDICT_FIELDS = frozenset({"status", "rejection_reason", "level_warning", "source_tier"})
SUPPLIER_GRAIN = "supplier"  # the key of evidence derived from one supplier's master data (S1-S3, L3)
UNSCOPED = "unscoped"

RunStatus = Literal["COMPLETED", "COMPLETED_NO_BRIEF", "PARTIAL"]


def is_search(e: Evidence) -> bool:
    return not e.source.startswith("csv:")


def evidence_key(e: Evidence) -> tuple[str, tuple[str, ...]]:
    """(grain, key parts) the record was gathered for: "lane|Taiwan → India" -> ("lane", ("Taiwan → India",))."""
    if not is_search(e):
        return SUPPLIER_GRAIN, (e.supplier_id,)
    if not e.scope:
        return UNSCOPED, ()
    grain, *parts = e.scope.split("|")
    return grain, tuple(parts)


def key_scope(grain: str, parts: tuple[str, ...]) -> str:
    return "|".join((grain, *parts))


def key_hash(parts: tuple[str, ...]) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()


def evidence_content(e: Evidence) -> dict[str, Any]:
    """What the record says, without verdicts. Search records are shared by every supplier with the
    key, so their supplier is not part of the content."""
    exclude = set(VERDICT_FIELDS) | ({"supplier_id"} if is_search(e) else set())
    content = e.model_dump(mode="json", exclude=exclude)
    grain, parts = evidence_key(e)
    content["key"] = key_scope(grain, parts)
    return content


def evidence_id(e: Evidence) -> str:
    canonical = json.dumps(evidence_content(e), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def has_default_verdict(e: Evidence) -> bool:
    return e.status == "ok" and e.rejection_reason is None and e.level_warning is None and e.source_tier is None


class Validation(BaseModel):
    """The verdict on one evidence record under one rules_version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    evidence_id: str
    rules_version: str
    status: Literal["accepted", "rejected"]
    rule_ids: tuple[str, ...] = ()  # rules that rejected or warned (empty when not known, e.g. imported)
    reasons: tuple[str, ...] = ()  # rejection reasons
    warnings: tuple[str, ...] = ()
    source_tier: int | None = None
    level_warning: str | None = None


def imported_rules_version(run_id: str) -> str:
    """The label for verdicts imported from a run file, which doesn't say which rules produced them."""
    return f"imported:{run_id}"


def validation_from_record(e: Evidence, rules_version: str) -> Validation:
    """The verdict an Evidence carries (from record time, or from a run file), as a Validation."""
    rejected = e.status == "rejected"
    return Validation(
        evidence_id=evidence_id(e),
        rules_version=rules_version,
        status="rejected" if rejected else "accepted",
        rule_ids=(LEVEL_WARNING_RULE,) if e.level_warning else (),
        reasons=(e.rejection_reason,) if e.rejection_reason else (),
        warnings=(e.level_warning,) if e.level_warning else (),
        source_tier=e.source_tier,
        level_warning=e.level_warning,
    )


def apply_validation(e: Evidence, v: Validation | None) -> Evidence:
    """The record as judged by `v` (no validation: the defaults of a master-data record)."""
    if v is None:
        return stored_form(e)
    return e.model_copy(
        update={
            "status": "rejected" if v.status == "rejected" else "ok",
            "rejection_reason": v.reasons[0] if v.reasons else None,
            "level_warning": v.level_warning,
            "source_tier": v.source_tier,
        }
    )


def run_status(run: Run) -> RunStatus:
    if run.failed_scopes:
        return "PARTIAL"
    return "COMPLETED" if run.brief_draft is not None else "COMPLETED_NO_BRIEF"


def stored_form(e: Evidence) -> Evidence:
    """The record as a store keeps it: no verdict applied."""
    return e.model_copy(update={"status": "ok", "rejection_reason": None, "level_warning": None, "source_tier": None})


def verdict_problem(e: Evidence, v: Validation | None) -> str | None:
    """Why a run's record disagrees with the stored verdict it should be read under, or None if it agrees."""
    if is_search(e) and v is None:
        return f"{e.signal_id} for {e.scope}: no validation stored under this rules_version"
    if not is_search(e) and not has_default_verdict(e):
        return f"{e.signal_id} for {e.supplier_id}: a master-data record cannot carry a verdict"
    if apply_validation(stored_form(e), v) != e:
        return f"{e.signal_id} for {e.scope}: its verdict differs from the stored validation"
    return None
