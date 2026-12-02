-- RivalSens AI schema (SQLite). All timestamps are UTC ISO-8601 strings with microseconds and a trailing Z.
-- Every business table carries tenant_id; uniqueness constraints include it.

CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  name TEXT NOT NULL,
  domain TEXT NOT NULL,
  industry TEXT,
  description TEXT,
  employee_count INTEGER,
  headquarters TEXT,
  crustdata_company_id TEXT,
  match_basis TEXT,                 -- how WE matched (e.g. exact_domain); not a Crustdata score
  crustdata_confidence TEXT,        -- only if the API supplied one; otherwise NULL
  data_source TEXT NOT NULL CHECK (data_source IN ('live','demo','manual')),
  confirmed INTEGER NOT NULL DEFAULT 0,
  enriched_at TEXT,
  raw_json TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (tenant_id, domain)
);

CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  brand TEXT,
  sku TEXT NOT NULL,
  gtin TEXT,
  category TEXT,
  packaging_version TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  UNIQUE (tenant_id, company_id, sku)
);
CREATE INDEX IF NOT EXISTS idx_products_company ON products(company_id);

CREATE TABLE IF NOT EXISTS product_sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  verified_mapping INTEGER NOT NULL DEFAULT 0,   -- human confirmed: this URL shows this product + packaging version
  packaging_version TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  UNIQUE (product_id, url)
);

CREATE TABLE IF NOT EXISTS approved_label_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  net_quantity_value TEXT NOT NULL,          -- decimal as text
  net_quantity_unit TEXT NOT NULL,           -- 'g' or 'ml'
  net_quantity_count INTEGER NOT NULL DEFAULT 1,
  ingredients_text TEXT NOT NULL,
  approved_claims_json TEXT NOT NULL DEFAULT '[]',
  nutrition_json TEXT,
  packaging_version TEXT,
  is_current INTEGER NOT NULL DEFAULT 1,
  approved_by TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (product_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_label_current ON approved_label_versions(product_id) WHERE is_current = 1;

CREATE TABLE IF NOT EXISTS monitoring_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  run_key TEXT NOT NULL,                     -- stable execution identifier (idempotency key)
  trigger TEXT NOT NULL,                     -- manual | n8n | demo | api
  mode TEXT NOT NULL CHECK (mode IN ('live','demo')),
  status TEXT NOT NULL CHECK (status IN ('running','success','partial','failed')),
  started_at TEXT NOT NULL,
  finished_at TEXT,
  targets INTEGER NOT NULL DEFAULT 0,
  snapshots_ok INTEGER NOT NULL DEFAULT 0,
  snapshots_failed INTEGER NOT NULL DEFAULT 0,
  findings_opened INTEGER NOT NULL DEFAULT 0,
  findings_reopened INTEGER NOT NULL DEFAULT 0,
  findings_resolved INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  UNIQUE (tenant_id, run_key)
);
CREATE INDEX IF NOT EXISTS idx_runs_started ON monitoring_runs(tenant_id, started_at);

CREATE TABLE IF NOT EXISTS evidence_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  source_id INTEGER NOT NULL REFERENCES product_sources(id) ON DELETE CASCADE,
  run_id INTEGER NOT NULL REFERENCES monitoring_runs(id) ON DELETE CASCADE,
  observed_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ok','failed')),
  mode TEXT NOT NULL CHECK (mode IN ('live','demo')),
  url TEXT NOT NULL,
  extraction_json TEXT,
  quality_json TEXT,
  completeness REAL,
  content_hash TEXT,
  raw_content TEXT,
  error TEXT,
  UNIQUE (run_id, source_id)
);
CREATE INDEX IF NOT EXISTS idx_snap_product ON evidence_snapshots(product_id, observed_at);

CREATE TABLE IF NOT EXISTS rule_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  check_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  params_json TEXT NOT NULL DEFAULT '{}',
  source_note TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  UNIQUE (check_id, version)
);

CREATE TABLE IF NOT EXISTS evaluations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  snapshot_id INTEGER NOT NULL REFERENCES evidence_snapshots(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  check_id TEXT NOT NULL,
  rule_version INTEGER NOT NULL,
  engine_version TEXT NOT NULL,
  label_version_id INTEGER REFERENCES approved_label_versions(id),
  result TEXT NOT NULL CHECK (result IN ('CHECK_PASSED','POTENTIAL_DISCREPANCY','NEEDS_HUMAN_REVIEW',
                                         'INSUFFICIENT_EVIDENCE','UPCOMING_OBLIGATION','NOT_APPLICABLE')),
  expected TEXT,
  observed TEXT,
  detail_json TEXT,
  kind TEXT NOT NULL DEFAULT 'original' CHECK (kind IN ('original','retrospective')),
  evaluated_at TEXT NOT NULL,
  UNIQUE (snapshot_id, check_id, rule_version, kind)
);
CREATE INDEX IF NOT EXISTS idx_eval_product ON evaluations(product_id, evaluated_at);

CREATE TABLE IF NOT EXISTS findings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  finding_key TEXT NOT NULL,                 -- stable logical identity: product:check[:subkey]
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  check_id TEXT NOT NULL,
  subkey TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL,                    -- result category at last observation
  severity TEXT NOT NULL CHECK (severity IN ('high','medium','low')),
  summary TEXT NOT NULL,
  rule_ref TEXT NOT NULL,
  rule_version INTEGER NOT NULL,
  expected TEXT,
  observed TEXT,
  evidence_json TEXT NOT NULL,
  source_url TEXT NOT NULL,
  observed_at TEXT NOT NULL,                 -- timestamp of the latest observation that showed the issue
  last_snapshot_id INTEGER REFERENCES evidence_snapshots(id),
  recommended_action TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('OPEN','UNDER_REVIEW','RESOLVED')),
  open_count INTEGER NOT NULL DEFAULT 1,     -- 1 = first opening, +1 per reopening
  first_detected_at TEXT NOT NULL,
  last_observed_at TEXT NOT NULL,
  resolved_at TEXT,
  UNIQUE (tenant_id, finding_key)
);
CREATE INDEX IF NOT EXISTS idx_findings_status ON findings(tenant_id, status);

CREATE TABLE IF NOT EXISTS finding_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  finding_id INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
  event_type TEXT NOT NULL,                  -- opened | reobserved | value_changed | acknowledged | resolved | reopened | note
  from_status TEXT,
  to_status TEXT,
  actor TEXT NOT NULL,
  note TEXT,
  snapshot_id INTEGER REFERENCES evidence_snapshots(id),
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fevents_finding ON finding_events(finding_id, at);

CREATE TABLE IF NOT EXISTS regulatory_updates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  title TEXT NOT NULL,
  source_url TEXT NOT NULL,
  source_type TEXT NOT NULL CHECK (source_type IN ('official','press_report','demo_fixture')),
  notification_date TEXT,
  effective_date TEXT,
  affected_categories_json TEXT NOT NULL DEFAULT '[]',
  excerpt TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('proposed','announced','upcoming','effective','superseded','requires_verification')),
  review_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (review_status IN ('PENDING_REVIEW','REVIEWED','REJECTED')),
  business_impact TEXT,
  verification_note TEXT,
  content_hash TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('live','demo','reference')),
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  UNIQUE (tenant_id, source_url, title)
);

CREATE TABLE IF NOT EXISTS notification_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  dedupe_key TEXT NOT NULL,                  -- one logical notification per key
  event_type TEXT NOT NULL,                  -- finding_opened | finding_reopened | regulatory_review
  finding_id INTEGER REFERENCES findings(id) ON DELETE CASCADE,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PENDING','CLAIMED','SENT','DEAD')),
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT NOT NULL,
  claimed_at TEXT,
  claim_token TEXT,
  last_error TEXT,
  delivered_via TEXT,
  provider_message_id TEXT,
  created_at TEXT NOT NULL,
  sent_at TEXT,
  UNIQUE (tenant_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_outbox_status ON notification_outbox(status, next_attempt_at);

-- Operational tables ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS demo_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_cache (
  cache_key TEXT PRIMARY KEY,
  service TEXT NOT NULL,
  response_json TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_call_log (          -- real measurements of outbound calls, used by System Health
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  service TEXT NOT NULL,
  endpoint TEXT NOT NULL,
  ok INTEGER NOT NULL,
  status_code INTEGER,
  error TEXT,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_apilog ON api_call_log(service, at);

CREATE TABLE IF NOT EXISTS n8n_executions (        -- reported BY n8n workflows themselves (real, never invented)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL,
  workflow TEXT NOT NULL,
  execution_id TEXT NOT NULL,
  status TEXT NOT NULL,
  run_key TEXT,
  summary TEXT,
  reported_at TEXT NOT NULL,
  UNIQUE (tenant_id, workflow, execution_id)
);
