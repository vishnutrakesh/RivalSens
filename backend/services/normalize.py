"""Deterministic normalisation of quantities, ingredient lists and claims.

Design rule: normalisation may remove *formatting* (case, whitespace, punctuation variants, unit spelling)
but never *meaning* (negations, allergen wording, qualifiers such as "may contain" or "free from").
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

# --------------------------------------------------------------------------- text

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace(" ", " ").translate(_DASHES)
    s = re.sub(r"[*_`#>]+", " ", s)          # markdown emphasis noise only
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


# --------------------------------------------------------------------------- quantity

_UNIT_TO_BASE: dict[str, tuple[str, Decimal]] = {
    "g": ("g", Decimal(1)), "gm": ("g", Decimal(1)), "gms": ("g", Decimal(1)),
    "gram": ("g", Decimal(1)), "grams": ("g", Decimal(1)),
    "kg": ("g", Decimal(1000)), "kgs": ("g", Decimal(1000)),
    "mg": ("g", Decimal("0.001")),
    "ml": ("ml", Decimal(1)), "l": ("ml", Decimal(1000)), "ltr": ("ml", Decimal(1000)),
    "litre": ("ml", Decimal(1000)), "liter": ("ml", Decimal(1000)),
}
_QTY_RE = re.compile(
    r"(?:(?P<count>\d{1,3})\s*[x×]\s*)?(?P<val>\d+(?:[.,]\d+)?)\s*(?P<unit>kgs?|mg|gms?|grams?|g|ml|ltr|litres?|liters?|l)\b",
    re.I,
)


@dataclass(frozen=True)
class Quantity:
    value: Decimal      # per unit, in base unit (g or ml)
    unit: str           # 'g' | 'ml'
    count: int = 1
    raw: str = ""

    def display(self) -> str:
        v = format(self.value.normalize(), "f")
        base = f"{v} {self.unit}"
        return f"{self.count} x {base}" if self.count != 1 else base

    def same_as(self, other: "Quantity") -> bool:
        return self.unit == other.unit and self.value == other.value and self.count == other.count


def parse_quantity(text: str | None) -> Quantity | None:
    if not text:
        return None
    m = _QTY_RE.search(unicodedata.normalize("NFKC", text))
    if not m:
        return None
    unit_key = m.group("unit").lower()
    base_unit, factor = _UNIT_TO_BASE[unit_key]
    try:
        val = Decimal(m.group("val").replace(",", ".")) * factor
    except InvalidOperation:
        return None
    count = int(m.group("count") or 1)
    return Quantity(value=val, unit=base_unit, count=count, raw=m.group(0).strip())


def quantity_from_parts(value: str, unit: str, count: int = 1) -> Quantity:
    base_unit, factor = _UNIT_TO_BASE[unit.lower()]
    return Quantity(Decimal(value) * factor, base_unit, count, f"{value} {unit}")


# --------------------------------------------------------------------------- ingredients

_ALLERGEN_SPLIT = re.compile(r"\b(may contain|contains)\b", re.I)


def _split_top_level(text: str) -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch in ",;" and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _clean_item(item: str) -> str:
    item = norm_text(item)
    item = re.sub(r"\s*%", "%", item)
    item = re.sub(r"\s*([(),:])\s*", lambda m: m.group(1) + (" " if m.group(1) in ",:" else ""), item)
    item = re.sub(r"\(\s+", "(", item)
    item = re.sub(r"\s+\)", ")", item)
    return item.strip(" .;:-")


@dataclass(frozen=True)
class IngredientList:
    items: tuple[str, ...]
    allergen_statements: tuple[str, ...]   # e.g. "contains: milk, soy", "may contain: peanuts"


def parse_ingredients(text: str | None) -> IngredientList:
    t = norm_text(text or "")
    t = re.sub(r"^ingredients?\s*[:\-]?\s*", "", t)
    # Separate allergen statements ("contains ...", "may contain ...") from the ingredient list itself.
    pieces = _ALLERGEN_SPLIT.split(t)
    ingredient_part = pieces[0]
    allergens: list[str] = []
    for i in range(1, len(pieces), 2):
        qualifier = pieces[i].lower()
        body = pieces[i + 1] if i + 1 < len(pieces) else ""
        body_items = [_clean_item(x) for x in _split_top_level(body) if _clean_item(x)]
        allergens.append(f"{qualifier}: {', '.join(sorted(body_items))}")
    items = tuple(x for x in (_clean_item(p) for p in _split_top_level(ingredient_part)) if x)
    return IngredientList(items=items, allergen_statements=tuple(sorted(allergens)))


@dataclass(frozen=True)
class IngredientDiff:
    identical: bool
    reordered_only: bool
    added: tuple[str, ...]
    removed: tuple[str, ...]
    allergen_changed: bool
    allergen_expected: tuple[str, ...]
    allergen_observed: tuple[str, ...]


def compare_ingredients(approved: str, observed: str) -> IngredientDiff:
    a, o = parse_ingredients(approved), parse_ingredients(observed)
    added = tuple(x for x in o.items if x not in a.items)
    removed = tuple(x for x in a.items if x not in o.items)
    allergen_changed = a.allergen_statements != o.allergen_statements
    same_set = sorted(a.items) == sorted(o.items)
    identical = a.items == o.items and not allergen_changed
    reordered_only = same_set and a.items != o.items and not allergen_changed
    return IngredientDiff(identical, reordered_only, added, removed, allergen_changed,
                          a.allergen_statements, o.allergen_statements)


# --------------------------------------------------------------------------- claims

_NEGATION_BEFORE = re.compile(r"(?:\bnot\b|\bnever\b|\bisn'?t\b|\bnon\b|\bno longer\b)[\s,:-]*$", re.I)


def detect_claims(text: str, vocabulary: dict[str, dict]) -> dict[str, str]:
    """Return {claim_key: matched_text}. A match preceded by a negation ("not sugar free") is ignored."""
    found: dict[str, str] = {}
    norm = unicodedata.normalize("NFKC", text or "").replace(" ", " ")
    for key, spec in vocabulary.items():
        for pattern in spec["patterns"]:
            for m in re.finditer(pattern, norm, re.I):
                if _NEGATION_BEFORE.search(norm[max(0, m.start() - 14): m.start()]):
                    continue
                found.setdefault(key, m.group(0))
    return found
