"""Typed request/response models (Pydantic v2). They also drive the generated OpenAPI docs."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class DiscoverRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=200, examples=["Indian protein bar D2C brand"])
    limit: int = Field(10, ge=1, le=50)
    country: Optional[str] = Field(None, description="Optional Crustdata `locations.country` value; omit unless you have verified the valid value.")


class CompanyIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    domain: str = Field(..., min_length=3, max_length=200)
    industry: Optional[str] = None
    description: Optional[str] = None
    employee_count: Optional[int] = None
    headquarters: Optional[str] = None
    crustdata_company_id: Optional[str] = None
    match_basis: Optional[str] = None
    crustdata_confidence: Optional[str] = None
    enrich: bool = Field(False, description="Call Crustdata to enrich by domain (failure never blocks onboarding).")

    @field_validator("domain")
    @classmethod
    def _domain(cls, v: str) -> str:
        v = v.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
        if " " in v or "." not in v:
            raise ValueError("domain must look like example.com")
        return v


class ApprovedLabelIn(BaseModel):
    net_quantity: str = Field(..., examples=["50 g"])
    ingredients: str = Field(..., min_length=3)
    approved_claims: list[str] = Field(default_factory=list, description="claim keys, e.g. high_protein")
    packaging_version: Optional[str] = None


class ProductIn(BaseModel):
    company_id: int
    name: str = Field(..., min_length=2, max_length=200)
    brand: Optional[str] = None
    sku: str = Field(..., min_length=1, max_length=64)
    gtin: Optional[str] = Field(None, pattern=r"^\d{8,14}$")
    category: Optional[str] = "protein bar"
    packaging_version: Optional[str] = None
    source_url: str
    verified_mapping: bool = Field(False, description="A human confirms this URL shows exactly this product and pack version.")
    approved_label: ApprovedLabelIn


class MonitorRunRequest(BaseModel):
    run_key: str = Field(..., min_length=3, max_length=120, description="Stable execution identifier; repeating it is a no-op.")
    product_ids: Optional[list[int]] = None
    trigger: Literal["manual", "n8n", "demo", "api"] = "api"


class FindingPatch(BaseModel):
    action: Literal["acknowledge", "resolve", "reopen"]
    actor: str = Field("analyst", max_length=80)
    note: Optional[str] = Field(None, max_length=1000)


class RegulationPatch(BaseModel):
    review_status: Optional[Literal["PENDING_REVIEW", "REVIEWED", "REJECTED"]] = None
    status: Optional[Literal["proposed", "announced", "upcoming", "effective", "superseded", "requires_verification"]] = None
    effective_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    verification_note: Optional[str] = Field(None, max_length=1000)


class ClaimRequest(BaseModel):
    limit: int = Field(10, ge=1, le=50)
    worker: str = "n8n"
    event_types: Optional[list[str]] = None


class AckRequest(BaseModel):
    claim_token: str
    outcome: Literal["sent", "failed"]
    error: Optional[str] = None
    retryable: bool = True
    provider_message_id: Optional[str] = None


class N8nExecutionReport(BaseModel):
    workflow: str
    execution_id: str
    status: str
    run_key: Optional[str] = None
    summary: Optional[str] = None


class DemoSet(BaseModel):
    state: Literal["baseline", "changed", "corrected", "failure"]


class Health(BaseModel):
    status: str
    mode: Literal["demo", "live"]
    version: str
    time: str

