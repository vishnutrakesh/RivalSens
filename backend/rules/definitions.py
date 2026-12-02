"""Versioned check definitions. These rows are written to rule_versions; the engine reads parameters from the DB,
so changing a rule means inserting a NEW version (old evaluations stay attached to the version that produced them).

IMPORTANT: no nutritional thresholds or legal limits are encoded here. The three v1 checks compare an observed
listing against the company's own *approved reference* — they do not assert what the law requires.
New regulatory text never becomes an executable rule without human review (see regulatory_monitor.py).
"""
from __future__ import annotations

CLAIM_VOCABULARY_V1 = {
    "high_protein": {"label": "High Protein", "patterns": [r"\bhigh[\s-]+protein\b"]},
    "no_added_sugar": {"label": "No Added Sugar", "patterns": [r"\bno[\s-]+added[\s-]+sugars?\b"]},
    "sugar_free": {"label": "Sugar Free", "patterns": [r"\bsugar[\s-]*free\b"]},
    "zero_sugar": {"label": "Zero Sugar", "patterns": [r"\bzero[\s-]+sugars?\b"]},
    "gluten_free": {"label": "Gluten Free", "patterns": [r"\bgluten[\s-]*free\b"]},
    "hundred_percent_natural": {"label": "100% Natural", "patterns": [r"\b100\s*%\s*natural\b"]},
    "no_preservatives": {"label": "No Preservatives", "patterns": [r"\bno[\s-]+(?:added[\s-]+)?preservatives?\b"]},
    "vegan": {"label": "Vegan", "patterns": [r"\bvegan\b"]},
}

RULES_V1 = [
    {
        "check_id": "identity", "version": 1, "title": "Product identity resolution",
        "description": "Observed page must map to a human-verified product source; GTIN/SKU/packaging version must not contradict the registry.",
        "params": {"name_similarity_floor": 0.5},
        "source_note": "Internal data-quality gate; not a regulatory rule.",
    },
    {
        "check_id": "net_quantity", "version": 1, "title": "Net quantity vs approved reference",
        "description": "Observed net quantity (after unit normalisation) must equal the approved label reference.",
        "params": {"tolerance": "0"},
        "source_note": "Compares against the company's own approved reference. No legal tolerance is asserted.",
    },
    {
        "check_id": "ingredients", "version": 1, "title": "Ingredient list vs approved reference",
        "description": "Ordered ingredient list and allergen statements must match the approved reference after formatting normalisation. Negations and allergen wording are preserved.",
        "params": {},
        "source_note": "Compares against the company's own approved reference. No legal ordering rule is asserted.",
    },
    {
        "check_id": "claims", "version": 1, "title": "Newly introduced marketing claim",
        "description": "Claims from the vocabulary that are present on the page but absent from the approved reference are flagged for verification.",
        "params": {"vocabulary": CLAIM_VOCABULARY_V1},
        "source_note": "A new claim is a prompt for verification, not a finding of violation. No claim thresholds are encoded.",
    },
]

ENGINE_VERSION = "1.0.0"

RECOMMENDED_ACTIONS = {
    "identity": "Confirm the monitored URL still shows this exact product and pack version, then confirm the mapping or update the product registry.",
    "net_quantity": "Compare the listing with the approved label artwork. If the listing is wrong, correct it with the channel owner; if the pack changed, submit a new approved label version.",
    "ingredients": "Compare the listing text with the approved label. If the label legitimately changed, record a new approved label version; otherwise correct the listing.",
    "claims": "Verify the claim against your approved label and the applicable FSSAI requirements with your regulatory advisor before it stays live.",
}
