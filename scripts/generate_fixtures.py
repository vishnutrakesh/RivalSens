"""Regenerate data/fixtures/* from data/demo_catalog.py.  Usage: python scripts/generate_fixtures.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from data.demo_catalog import COMPANIES, PRODUCTS, render_page  # noqa: E402

FIX = ROOT / "data" / "fixtures"
(FIX / "pages").mkdir(parents=True, exist_ok=True)
index = {"pages": {}, "regulatory_page": "regulatory_listing.md"}

for p in PRODUCTS:
    base = FIX / "pages" / f"{p['key']}_baseline.md"
    base.write_text(render_page(p), encoding="utf-8")
    if p["key"] == "choco_almond":
        (FIX / "pages" / "choco_almond_changed.md").write_text(
            render_page(p, qty="45 g", extra_bullets=["No added sugar, naturally sweetened with dates"], injection_comment=True), encoding="utf-8")
        (FIX / "pages" / "choco_almond_corrected.md").write_text(render_page(p), encoding="utf-8")
        (FIX / "pages" / "choco_almond_layout_noise.md").write_text(render_page(p, noisy=True), encoding="utf-8")
        index["pages"][p["url"]] = {"title": p["name"], "scenario": {
            "baseline": "choco_almond_baseline.md", "changed": "choco_almond_changed.md", "corrected": "choco_almond_corrected.md"}}
    else:
        index["pages"][p["url"]] = {"title": p["name"], "file": f"{p['key']}_baseline.md"}

(FIX / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
(FIX / "crustdata_demo.json").write_text(json.dumps({"_note": "FICTIONAL companies for DEMO MODE only", "companies": COMPANIES}, indent=2), encoding="utf-8")
(FIX / "pages" / "regulatory_listing.md").write_text("""# DEMO — FICTIONAL regulator notifications listing

*Everything on this page is invented for the RivalSens demo. It is not an FSSAI page.*

| Date | Notification |
|---|---|
| 20/11/2026 | [DEMO FICTIONAL: Draft Food Safety and Standards (Labelling and Display) Amendment Regulations, 2099](https://demo-regulator.example/notices/fictional-labelling-draft.pdf) |
| 12/11/2026 | [DEMO FICTIONAL: Direction on claim substantiation for packaged protein products](https://demo-regulator.example/notices/fictional-claims-direction.pdf) |
""", encoding="utf-8")
print("fixtures written to", FIX)
