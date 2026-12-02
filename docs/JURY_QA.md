# Jury Q&A — difficult questions, honest answers

**1. Isn't this just a scraper with alerts? What's novel?**
The novelty is the discipline around the scraper: verified product identity before any comparison, versioned approved references and rules, evidence kept per observation, findings that deduplicate and reopen, and regulatory items that cannot become violations without a person. Scraping is the cheap part; trustworthy findings are the product.

**2. Who pays ₹4,999/month and why?**
Growing D2C packaged-food brands with several listings across channels and no compliance team. The price is an **unvalidated hypothesis**; we have no customer data. The first step after the hackathon is five customer interviews, not a pricing page.

**3. Can you tell me a product is compliant?**
No, and we never say so. The result categories are *check passed, potential discrepancy, needs human review, insufficient evidence, upcoming obligation, not applicable*. "Check passed" means the listing matches the brand's own approved reference.

**4. Where do the compliance rules come from? Did you invent thresholds?**
No thresholds or legal limits are encoded. The three checks compare a listing to the company's own approved label. A new claim is flagged *for verification*, because absence from a reference is not a legal violation. Real FSSAI criteria would be added only after verification against official text, with source and effective date recorded.

**5. How do you handle new regulations?**
They land as *pending review* with status "requires verification" or "proposed". Only a person can mark them reviewed (press-sourced items need a note naming the primary source), and even then future or proposed items can only show as *upcoming obligation*. The monitor never sets "effective" or creates findings itself.

**6. Which regulatory development did you verify, and how well?**
The 26 Nov 2026 Supreme Court direction on front-of-pack warnings, from two press reports. We could **not** retrieve the Court order or an FSSAI notification (FSSAI's page needs JavaScript), so it is marked *primary source not yet verified*. See `docs/REGULATORY_VERIFICATION.md`.

**7. Why do you need Olostep? Couldn't `requests` + BeautifulSoup do it?**
For simple static pages, partly. Brand sites and the FSSAI portal are JavaScript-heavy, block datacentre traffic and change often; Olostep returns rendered markdown through one API with documented retry semantics. Our parser works on that markdown, so the extraction layer is swappable.

**8. Why Crustdata? Brands could just be typed in.**
Onboarding speed and enrichment: find lookalike brands, show headcount and HQ, avoid typos in domains. It is deliberately not on the monitoring path: if Crustdata is down, previously verified products keep being monitored. Its output is a lead, never proof of ownership or licensing.

**9. What does n8n add over cron?**
Scheduling, retries, credentials management, Telegram delivery, and a visual execution history non-engineers can read. Python owns correctness (idempotency, claiming, dedupe); n8n owns orchestration. n8n reports its executions back, so the System page shows real runs.

**10. What happens if n8n fires the same request five times?**
One logical run: `run_key` is unique, so the other four are acknowledged as duplicates. If five *different* runs see the same problem, there is still one finding (stable key per product + check) and one notification (unique dedupe key). Tested, including under concurrent threads.

**11. Do you guarantee exactly-once notifications?**
No. Telegram has no idempotency key. We guarantee at-least-once: events are created atomically with the finding, claimed with a lease, retried with exponential backoff, and dead-lettered after a bound. Duplicates are possible only if a worker crashes between sending and confirming.

**12. What if extraction fails or returns garbage?**
The failure is recorded; the last good snapshot stays and is shown with its original timestamp and a "stale" label. Bot-block pages and near-empty pages are rejected as evidence. A failed extraction can never resolve a finding.

**13. How do you avoid comparing the wrong product?**
Identity comes from a human-verified URL mapping plus GTIN/SKU/pack-version checks. If the page now shows a different pack version or GTIN, comparison is withheld (*insufficient evidence*) and an identity finding goes to review. Name similarity alone never confirms identity.

**14. What about prompt injection in scraped pages?**
Page text is data. No LLM reads it; checks are deterministic code. Instruction-like text is detected, flagged on the snapshot and ignored. The demo includes such a line.

**15. How does this scale beyond 5 products?**
SQLite with WAL handles a pilot; every table is tenant-scoped, so moving to Postgres is a driver change. n8n already iterates per product. We have not load-tested; no performance claims are made.

**16. Can you be wrongly accused of "accusing competitors"?**
The product monitors a customer's own listings against its own approved references. It is not designed to monitor competitors, and findings are framed as items to verify.

**17. What's your data-access risk? Are you allowed to scrape?**
Customers register their own product pages; sources are validated against the confirmed company domain and an allow-list, private IP ranges are refused, and there is no anti-bot bypass or quick-commerce scraping. Marketplace terms vary; that needs legal review before going live.

**18. Is the demo real?**
The demo uses fictional companies and pages, labelled everywhere, and never silently replaces live data. Live Olostep/Crustdata paths are implemented against their documentation but were **not tested against the real APIs** in this build (no credentials). Tests use mocked transports and check the documented request shapes.

**19. What would you build next?**
Verified FSSAI rule encodings with sources, more channels, label-image comparison, user accounts and roles, Postgres, and a customer pilot to validate the price.
