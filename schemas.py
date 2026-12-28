"""Pydantic schemas for strict LLM JSON validation and API responses."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

NOT_FOUND = "not found"

_EMPTY_MARKERS = {"", "null", "none", "n/a", "na", "unknown", "unspecified", "not specified", "not mentioned", "not available"}


def normalize_not_found(value: object) -> str:
    if value is None:
        return NOT_FOUND
    text = str(value).strip()
    if text.lower() in _EMPTY_MARKERS:
        return NOT_FOUND
    return text


class ExtractedField(BaseModel):
    value: str = Field(default=NOT_FOUND, description="Exact value from contract or 'not found'.")
    source_clause: str = Field(
        default=NOT_FOUND,
        description="Short verbatim quote from the contract supporting value, or 'not found'.",
    )

    @field_validator("value", "source_clause", mode="before")
    @classmethod
    def _clean(cls, v: object) -> str:
        return normalize_not_found(v)


class FeeItem(BaseModel):
    name: str = Field(..., min_length=1)
    amount: str = Field(default=NOT_FOUND)
    source_clause: str = Field(default=NOT_FOUND)

    @field_validator("name", "amount", "source_clause", mode="before")
    @classmethod
    def _clean(cls, v: object) -> str:
        return normalize_not_found(v)


class KeyTerms(BaseModel):
    monthly_payment: ExtractedField = Field(default_factory=ExtractedField)
    down_payment: ExtractedField = Field(default_factory=ExtractedField)
    interest_rate_or_apr: ExtractedField = Field(default_factory=ExtractedField)
    money_factor: ExtractedField = Field(default_factory=ExtractedField)
    duration: ExtractedField = Field(default_factory=ExtractedField)
    mileage_limit: ExtractedField = Field(default_factory=ExtractedField)
    fees: list[FeeItem] = Field(default_factory=list)
    penalties: ExtractedField = Field(default_factory=ExtractedField)
    early_termination: ExtractedField = Field(default_factory=ExtractedField)
    residual_value: ExtractedField = Field(default_factory=ExtractedField)
    # Helpful secondary fields often needed in car lease/loan reviews
    total_of_payments: ExtractedField = Field(default_factory=ExtractedField)
    purchase_option_price: ExtractedField = Field(default_factory=ExtractedField)
    start_date: ExtractedField = Field(default_factory=ExtractedField)
    end_date: ExtractedField = Field(default_factory=ExtractedField)
    lessor_or_lender: ExtractedField = Field(default_factory=ExtractedField)
    lessee_or_borrower: ExtractedField = Field(default_factory=ExtractedField)


class VehicleInfo(BaseModel):
    make: str = NOT_FOUND
    model: str = NOT_FOUND
    year: str = NOT_FOUND
    color: str = NOT_FOUND
    vin: str = NOT_FOUND
    registration_number: str = NOT_FOUND

    @field_validator("make", "model", "year", "color", "vin", "registration_number", mode="before")
    @classmethod
    def _clean(cls, v: object) -> str:
        return normalize_not_found(v)


class RiskItem(BaseModel):
    title: str = Field(..., min_length=1)
    severity: Literal["high", "medium", "low"]
    reason: str = Field(..., min_length=1)
    source_clause: str = Field(default=NOT_FOUND)

    @field_validator("severity", mode="before")
    @classmethod
    def _norm_severity(cls, v: object) -> str:
        s = str(v or "medium").strip().lower()
        if s in {"critical", "severe", "major"}:
            return "high"
        if s in {"moderate", "warn", "warning"}:
            return "medium"
        if s in {"minor", "info", "informational"}:
            return "low"
        return s if s in {"high", "medium", "low"} else "medium"

    @field_validator("source_clause", mode="before")
    @classmethod
    def _clean_source(cls, v: object) -> str:
        return normalize_not_found(v)


class NegotiationPoint(BaseModel):
    topic: str = Field(..., min_length=1)
    priority: Literal["high", "medium", "low"] = "medium"
    why: str = Field(..., min_length=1)
    suggested_wording: str = Field(..., min_length=1)
    source_clause: str = Field(default=NOT_FOUND)

    @field_validator("priority", mode="before")
    @classmethod
    def _norm_priority(cls, v: object) -> str:
        s = str(v or "medium").strip().lower()
        return s if s in {"high", "medium", "low"} else "medium"

    @field_validator("source_clause", mode="before")
    @classmethod
    def _clean_source(cls, v: object) -> str:
        return normalize_not_found(v)


class ContractAnalysis(BaseModel):
    is_car_contract: bool = True
    contract_type: Literal["lease", "loan", "rental", "unknown", "non_contract"] = "unknown"
    plain_language_summary: str = Field(..., min_length=1)
    key_terms: KeyTerms = Field(default_factory=KeyTerms)
    vehicle: VehicleInfo = Field(default_factory=VehicleInfo)
    risks: list[RiskItem] = Field(default_factory=list)
    negotiation_points: list[NegotiationPoint] = Field(default_factory=list)
    missing_critical_info: list[str] = Field(default_factory=list)

    @field_validator("contract_type", mode="before")
    @classmethod
    def _norm_type(cls, v: object) -> str:
        s = str(v or "unknown").strip().lower().replace("-", "_").replace(" ", "_")
        mapping = {
            "car_lease": "lease",
            "vehicle_lease": "lease",
            "auto_lease": "lease",
            "car_loan": "loan",
            "auto_loan": "loan",
            "vehicle_loan": "loan",
            "financing": "loan",
            "finance": "loan",
            "car_rental": "rental",
            "vehicle_rental": "rental",
            "not_a_contract": "non_contract",
            "noncontract": "non_contract",
        }
        s = mapping.get(s, s)
        return s if s in {"lease", "loan", "rental", "unknown", "non_contract"} else "unknown"


class FairnessFlag(BaseModel):
    title: str
    severity: Literal["high", "medium", "low"]
    reason: str
    source_clause: str = NOT_FOUND


class FairnessResult(BaseModel):
    score: int = Field(ge=0, le=100)
    verdict: Literal["Fair", "Moderate", "Risky", "Not Applicable"]
    flags: list[FairnessFlag] = Field(default_factory=list)


class ExtractionMeta(BaseModel):
    method: str
    page_count: int
    ocr_pages: int
    char_count: int
    truncated: bool = False
    chunks_analyzed: int = 1


class AnalyzeResponse(BaseModel):
    filename: str
    analysis: ContractAnalysis
    fairness: FairnessResult
    extraction: ExtractionMeta
    vehicle_api_data: dict | None = None
    warnings: list[str] = Field(default_factory=list)
    disclaimer: str
