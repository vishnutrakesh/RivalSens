"""Product identity resolution.

Identity is established by a *human-verified source mapping* (URL -> product + packaging version) and strengthened /
contradicted by hard identifiers (GTIN, SKU, pack version). Name similarity can only RAISE doubt, never create trust:
two products are never treated as identical merely because their names look alike.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from backend.services.normalize import norm_text


@dataclass
class IdentityResult:
    status: str                      # VERIFIED | AMBIGUOUS | UNMAPPED
    reasons: list[str] = field(default_factory=list)
    signals: dict[str, Any] = field(default_factory=dict)

    @property
    def verified(self) -> bool:
        return self.status == "VERIFIED"


def name_similarity(a: str, b: str) -> float:
    ta = set(re.findall(r"[a-z0-9]+", norm_text(a)))
    tb = set(re.findall(r"[a-z0-9]+", norm_text(b)))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def resolve_identity(product: dict, source: dict, label: dict | None, extraction: dict,
                     name_floor: float = 0.5) -> IdentityResult:
    reasons: list[str] = []
    signals: dict[str, Any] = {}

    if not source.get("verified_mapping"):
        return IdentityResult("UNMAPPED", ["Source URL has not been human-verified as this product's listing."], signals)
    if not label:
        return IdentityResult("UNMAPPED", ["No approved label reference exists for this product."], signals)

    # Hard identifiers: a contradiction makes the match ambiguous.
    obs_gtin, reg_gtin = extraction.get("gtin"), product.get("gtin")
    if obs_gtin and reg_gtin:
        signals["gtin"] = "match" if obs_gtin == reg_gtin else "mismatch"
        if obs_gtin != reg_gtin:
            reasons.append(f"GTIN on page ({obs_gtin}) differs from registry ({reg_gtin}).")
    obs_sku, reg_sku = extraction.get("sku"), product.get("sku")
    if obs_sku and reg_sku:
        signals["sku"] = "match" if obs_sku.lower() == reg_sku.lower() else "mismatch"
        if obs_sku.lower() != reg_sku.lower():
            reasons.append(f"SKU on page ({obs_sku}) differs from registry ({reg_sku}).")

    # Packaging version: a different pack on the same URL means the reference may no longer apply.
    obs_pack = extraction.get("pack_version")
    ref_pack = label.get("packaging_version") or source.get("packaging_version")
    if obs_pack and ref_pack:
        signals["pack_version"] = "match" if obs_pack == ref_pack else "mismatch"
        if obs_pack != ref_pack:
            reasons.append(f"Page shows packaging version {obs_pack}; approved reference is for {ref_pack}.")

    # Name drift can only raise doubt.
    strong_id_match = signals.get("gtin") == "match" or signals.get("sku") == "match"
    obs_name = extraction.get("name") or ""
    if obs_name:
        sim = name_similarity(obs_name, product.get("name", ""))
        signals["name_similarity"] = round(sim, 2)
        if sim < name_floor and not strong_id_match:
            reasons.append(f"Page title '{obs_name}' no longer resembles registered product '{product.get('name')}'.")

    if reasons:
        return IdentityResult("AMBIGUOUS", reasons, signals)
    return IdentityResult("VERIFIED", ["Verified source mapping; no contradicting identifiers."], signals)
