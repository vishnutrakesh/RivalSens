"""Deterministic, side-effect-free compliance checks.

`evaluate()` is a pure function: (observed extraction, approved label, identity, rule versions) -> outcomes.
That purity is what makes historical evaluations reproducible. Persistence lives in findings_service.py.

Result vocabulary (never "compliant"/"certified"): CHECK_PASSED, POTENTIAL_DISCREPANCY, NEEDS_HUMAN_REVIEW,
INSUFFICIENT_EVIDENCE, UPCOMING_OBLIGATION, NOT_APPLICABLE.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from backend.rules.definitions import ENGINE_VERSION, RECOMMENDED_ACTIONS
from backend.services.normalize import (
    compare_ingredients, detect_claims, parse_quantity, quantity_from_parts,
)
from backend.services.product_matcher import IdentityResult

__all__ = ["Issue", "Outcome", "evaluate", "regulatory_outcomes", "ENGINE_VERSION"]


@dataclass
class Issue:
    subkey: str
    summary: str
    expected: str
    observed: str
    evidence: dict[str, Any]
    severity: str
    category: str                      # result category this issue represents
    action: str


@dataclass
class Outcome:
    check_id: str
    rule_version: int
    result: str
    expected: str | None = None
    observed: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    definitive: bool = False           # True only if the check ran with complete, identity-verified evidence

    def as_row(self) -> dict[str, Any]:
        return {"check_id": self.check_id, "rule_version": self.rule_version, "result": self.result,
                "expected": self.expected, "observed": self.observed, "detail": self.detail}


def _line_containing(raw: str, needle: str) -> str:
    for ln in (raw or "").splitlines():
        if needle.lower() in ln.lower():
            return ln.strip()
    return needle


def evaluate(extraction: dict, raw_content: str, identity: IdentityResult, label: dict | None,
             rules: dict[str, dict], today: date | None = None) -> list[Outcome]:
    """rules: {check_id: {"version": int, "params": dict}}"""
    outcomes: list[Outcome] = []
    ev = extraction.get("evidence", {})

    # ---- identity ---------------------------------------------------------------------
    r_id = rules["identity"]["version"]
    if identity.verified:
        outcomes.append(Outcome("identity", r_id, "CHECK_PASSED", "verified source mapping", "verified",
                                {"signals": identity.signals}, definitive=True))
    else:
        issue = Issue(
            subkey="", summary="Product identity could not be verified for this observation",
            expected=f"Verified listing of the registered product (pack {label.get('packaging_version') if label else '?'})",
            observed="; ".join(identity.reasons), evidence={"reasons": identity.reasons, "signals": identity.signals,
                                                          "page_name": extraction.get("name")},
            severity="medium", category="NEEDS_HUMAN_REVIEW", action=RECOMMENDED_ACTIONS["identity"])
        outcomes.append(Outcome("identity", r_id, "NEEDS_HUMAN_REVIEW", issue.expected, issue.observed,
                                {"signals": identity.signals, "reasons": identity.reasons}, [issue], definitive=True))

    def blocked(check_id: str, why: str) -> Outcome:
        return Outcome(check_id, rules[check_id]["version"], "INSUFFICIENT_EVIDENCE", None, None, {"reason": why})

    # Without verified identity no comparison is attempted at all.
    if not identity.verified or label is None:
        for cid in ("net_quantity", "ingredients", "claims"):
            outcomes.append(blocked(cid, "Product identity not verified; comparison withheld to avoid comparing the wrong product."))
        return outcomes

    # ---- net quantity -----------------------------------------------------------------
    rv = rules["net_quantity"]["version"]
    expected_q = quantity_from_parts(label["net_quantity_value"], label["net_quantity_unit"], label.get("net_quantity_count", 1))
    obs_text = extraction.get("net_quantity_text")
    obs_q = parse_quantity(obs_text)
    if not obs_text:
        outcomes.append(blocked("net_quantity", "Net quantity not found on the page."))
    elif not obs_q:
        outcomes.append(blocked("net_quantity", f"Net quantity text '{obs_text}' could not be parsed."))
    elif obs_q.same_as(expected_q):
        outcomes.append(Outcome("net_quantity", rv, "CHECK_PASSED", expected_q.display(), obs_q.display(),
                                {"evidence": ev.get("net_quantity")}, definitive=True))
    else:
        issue = Issue("", "Net quantity differs from approved reference", expected_q.display(), obs_q.display(),
                      {"excerpt": ev.get("net_quantity") or obs_text}, "high", "POTENTIAL_DISCREPANCY",
                      RECOMMENDED_ACTIONS["net_quantity"])
        outcomes.append(Outcome("net_quantity", rv, "POTENTIAL_DISCREPANCY", issue.expected, issue.observed,
                                {"evidence": ev.get("net_quantity")}, [issue], definitive=True))

    # ---- ingredients ------------------------------------------------------------------
    rv = rules["ingredients"]["version"]
    obs_ing = extraction.get("ingredients_text")
    if not obs_ing:
        outcomes.append(blocked("ingredients", "Ingredient list not found on the page."))
    else:
        d = compare_ingredients(label["ingredients_text"], obs_ing)
        if d.identical:
            outcomes.append(Outcome("ingredients", rv, "CHECK_PASSED", label["ingredients_text"], obs_ing,
                                    {"evidence": ev.get("ingredients")}, definitive=True))
        else:
            changes = []
            if d.added:
                changes.append("added: " + ", ".join(d.added))
            if d.removed:
                changes.append("removed: " + ", ".join(d.removed))
            if d.allergen_changed:
                changes.append(f"allergen wording changed: expected {list(d.allergen_expected)} / observed {list(d.allergen_observed)}")
            if d.reordered_only:
                changes.append("same ingredients in a different order")
            meaningful = bool(d.added or d.removed or d.allergen_changed)
            category = "POTENTIAL_DISCREPANCY" if meaningful else "NEEDS_HUMAN_REVIEW"
            issue = Issue("", "Ingredient information differs from approved reference" if meaningful
                          else "Ingredient order differs from approved reference",
                          label["ingredients_text"], obs_ing,
                          {"excerpt": ev.get("ingredients") or obs_ing, "changes": changes}, "high" if meaningful else "medium",
                          category, RECOMMENDED_ACTIONS["ingredients"])
            outcomes.append(Outcome("ingredients", rv, category, issue.expected, issue.observed,
                                    {"changes": changes, "evidence": ev.get("ingredients")}, [issue], definitive=True))

    # ---- claims -----------------------------------------------------------------------
    rv = rules["claims"]["version"]
    vocab = rules["claims"]["params"]["vocabulary"]
    marketing = extraction.get("marketing_text") or ""
    if not marketing.strip():
        outcomes.append(blocked("claims", "No marketing text available to scan for claims."))
    else:
        found = detect_claims(marketing, vocab)
        approved = set(label.get("approved_claims", []))
        new_claims = {k: v for k, v in found.items() if k not in approved}
        if not new_claims:
            outcomes.append(Outcome("claims", rv, "CHECK_PASSED", ", ".join(sorted(approved)) or "no claims approved",
                                    ", ".join(sorted(found)) or "no vocabulary claims detected", {}, definitive=True))
        else:
            issues = []
            for key, matched in sorted(new_claims.items()):
                lab = vocab[key]["label"]
                issues.append(Issue(
                    subkey=key, summary=f'New claim "{lab}" is not in the approved reference — verify before it stays live',
                    expected="Claim not present in approved reference" if key not in approved else "approved",
                    observed=f'"{matched}" appears on the page',
                    evidence={"excerpt": _line_containing(marketing, matched), "claim": lab},
                    severity="medium", category="NEEDS_HUMAN_REVIEW", action=RECOMMENDED_ACTIONS["claims"]))
            outcomes.append(Outcome("claims", rv, "NEEDS_HUMAN_REVIEW", "approved claims: " + (", ".join(sorted(approved)) or "none"),
                                    "new claims: " + ", ".join(vocab[k]["label"] for k in sorted(new_claims)),
                                    {"new_claims": sorted(new_claims)}, issues, definitive=True))
    return outcomes


UNIVERSAL_SCOPES = {"packaged foods", "all packaged foods", "all food products", "all"}


def regulatory_outcomes(product_category: str | None, regs: list[dict], today: date) -> list[Outcome]:
    """Surface reviewed regulatory developments without ever producing a violation.

    * Only human-REVIEWED developments are considered (unreviewed text can never become executable).
    * A future/upcoming/proposed/announced development yields UPCOMING_OBLIGATION, never POTENTIAL_DISCREPANCY.
    * An in-force development yields NEEDS_HUMAN_REVIEW: no machine-checkable criteria are encoded for it.
    """
    out: list[Outcome] = []
    for r in regs:
        if r.get("review_status") != "REVIEWED":
            continue
        cats = [c.lower() for c in r.get("affected_categories", [])]
        universal = not cats or any(c in UNIVERSAL_SCOPES for c in cats)
        if product_category and not universal and not any(c in product_category.lower() or product_category.lower() in c for c in cats):
            continue
        eff = r.get("effective_date")
        in_force = r.get("status") == "effective" or (eff and date.fromisoformat(eff) <= today and r.get("status") != "superseded")
        if r.get("status") == "superseded":
            result = "NOT_APPLICABLE"
        elif in_force:
            result = "NEEDS_HUMAN_REVIEW"
        else:
            result = "UPCOMING_OBLIGATION"
        out.append(Outcome(f"reg:{r['id']}", 1, result, r["title"], eff or "effective date not established",
                           {"status": r.get("status"), "source_url": r.get("source_url")}))
    return out
