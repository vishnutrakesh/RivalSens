"""Turn scraped page markdown into a structured, *untrusted* product observation, and validate its quality.

Nothing here executes or obeys page content. Embedded instruction-like text is only flagged as a warning.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from backend.services.normalize import norm_text, parse_quantity

LABEL_STOP = re.compile(r"^\W*[A-Z][A-Za-z /&]{2,32}\s*:\s*\S")      # a new "Label: value" line
INJECTION_RE = re.compile(
    r"ignore (?:all |any |the )?(?:previous|prior|above) instructions|disregard (?:all |any )?(?:previous|prior|the above)"
    r"|system prompt|you are now an? |as an ai (?:model|assistant)|do not (?:flag|report) this",
    re.I,
)
BLOCK_RE = re.compile(r"captcha|access denied|verify you are (?:a )?human|enable javascript to continue|403 forbidden", re.I)

TRACKED = ("name", "brand", "net_quantity_text", "ingredients_text", "nutrition", "fssai_license")


def content_hash(raw: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", raw or "").strip().encode()).hexdigest()


def _first(pattern: str, text: str, flags: int = re.I) -> str | None:
    m = re.search(pattern, text, flags)
    return m.group(1).strip(" *|\t") if m else None


def _section_lines(lines: list[str], start: int) -> tuple[str, int]:
    """Collect an ingredient-style value: remainder of the line plus continuation lines until blank/label/heading."""
    first = re.sub(r"^\W*[A-Za-z ]+?\s*[:\-]\s*", "", lines[start], count=1).strip(" *")
    buf, end = [first], start
    for j in range(start + 1, len(lines)):
        ln = lines[j]
        if not ln.strip() or ln.lstrip().startswith("#") or ln.lstrip().startswith("|") or LABEL_STOP.match(ln):
            break
        buf.append(ln.strip(" *"))
        end = j
    return " ".join(buf).strip(), end


def _parse_nutrition(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    in_section = False
    for ln in lines:
        if re.match(r"^\W*(nutrition|nutritional)", ln, re.I):
            in_section = True
            continue
        if in_section:
            if ln.strip().startswith("|"):
                cells = [c.strip(" *") for c in ln.strip().strip("|").split("|")]
                if len(cells) >= 2 and cells[0] and not re.fullmatch(r":?-{2,}:?", cells[0]):
                    if cells[0].lower() not in ("nutrient", "nutrition", "per 100 g"):
                        out[cells[0]] = cells[1]
            elif ln.strip() and not ln.strip().startswith("|") and out:
                break
    return out


def extract_product(markdown: str, page_title: str | None = None) -> dict[str, Any]:
    text = markdown or ""
    lines = text.splitlines()

    name = None
    for ln in lines:
        m = re.match(r"^\s*#\s+(.+)$", ln)
        if m:
            name = m.group(1).strip()
            break
    name = name or (page_title or None)

    ing_text, ing_idx, ing_end = None, None, None
    for i, ln in enumerate(lines):
        if re.match(r"^\W*ingredients?\s*[:\-]", ln, re.I):
            ing_text, ing_end = _section_lines(lines, i)
            ing_idx = i
            break

    nq_line = None
    for ln in lines:
        if re.search(r"net\s*(?:quantity|qty|weight|wt\.?|content)", ln, re.I):
            nq_line = ln
            break
    nq_text = None
    if nq_line:
        nq_text = re.sub(r"^.*?net\s*(?:quantity|qty|weight|wt\.?|content)\s*[:\-]?\s*", "", nq_line, flags=re.I).strip(" *|")

    evidence: dict[str, str] = {}
    if nq_line:
        evidence["net_quantity"] = nq_line.strip()
    if ing_idx is not None:
        evidence["ingredients"] = " ".join(x.strip() for x in lines[ing_idx: (ing_end or ing_idx) + 1])

    lic = _first(r"FSSAI[^\n\d]{0,40}(\d{14})", text)
    sku = _first(r"\bSKU\s*[:\-]\s*([A-Za-z0-9\-_.]+)", text)
    gtin = _first(r"\b(?:GTIN|EAN|Barcode)\s*[:\-]\s*(\d{8,14})", text)
    pack_version = _first(r"\bpack(?:aging)?\s*(?:version|ver\.?|id)\s*[:\-]\s*([A-Za-z0-9\-_.]+)", text)
    brand = _first(r"^\W*brand\s*[:\-]\s*(.+)$", text, re.I | re.M)

    # Marketing text = everything except the ingredient block and nutrition table (claims are not ingredient lists).
    skip: set[int] = set()
    if ing_idx is not None:
        skip.update(range(ing_idx, (ing_end or ing_idx) + 1))
    for i, ln in enumerate(lines):
        if ln.strip().startswith("|"):
            skip.add(i)
    marketing_text = "\n".join(l for i, l in enumerate(lines) if i not in skip)

    warnings: list[str] = []
    if INJECTION_RE.search(text):
        warnings.append("embedded_instruction_like_text_ignored")

    return {
        "name": name,
        "brand": brand,
        "net_quantity_text": nq_text or None,
        "ingredients_text": ing_text or None,
        "nutrition": _parse_nutrition(lines) or None,
        "fssai_license": lic,
        "sku": sku,
        "gtin": gtin,
        "pack_version": pack_version,
        "marketing_text": marketing_text,
        "evidence": evidence,
        "warnings": warnings,
    }


def validate_scrape(status_code: int | None, markdown: str | None) -> str | None:
    """Return an error string if the *page itself* is unusable evidence, else None."""
    if status_code is not None and status_code != 200:
        return f"source returned HTTP {status_code}"
    if not markdown or len(markdown.strip()) < 150:
        return "extracted content is empty or too short to be a product page"
    if BLOCK_RE.search(markdown[:4000]):
        return "page looks like a bot-check / access-denied page, not a product page"
    return None


def assess_quality(extraction: dict[str, Any]) -> dict[str, Any]:
    present = [f for f in TRACKED if extraction.get(f)]
    missing = [f for f in TRACKED if not extraction.get(f)]
    parsed_qty = parse_quantity(extraction.get("net_quantity_text"))
    problems = []
    if extraction.get("net_quantity_text") and not parsed_qty:
        problems.append("net_quantity_unparseable")
    required = ("name", "net_quantity_text", "ingredients_text")
    status = "COMPLETE" if all(extraction.get(f) for f in required) and not problems else "PARTIAL"
    return {
        "status": status,
        "completeness": round(len(present) / len(TRACKED), 3),
        "fields_present": present,
        "fields_missing": missing,
        "problems": problems,
        "normalised_name": norm_text(extraction.get("name") or ""),
    }
