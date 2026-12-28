"""Deterministic rule-based fairness checks supplementing LLM risk analysis."""

from __future__ import annotations

import re

from schemas import NOT_FOUND, ContractAnalysis, FairnessFlag, FairnessResult


def _parse_money(raw: str | None) -> float | None:
    if not raw or raw == NOT_FOUND:
        return None
    cleaned = re.sub(r"(?i)(inr|rs\.?|usd|eur|gbp|₹|\$|€|£|,|/month|/mo|per month)", "", str(raw))
    match = re.search(r"\d+(?:\.\d+)?", cleaned)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _parse_percent(raw: str | None) -> float | None:
    if not raw or raw == NOT_FOUND:
        return None
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", str(raw))
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def evaluate_fairness(analysis: ContractAnalysis, full_text: str = "") -> FairnessResult:
    """Score contract transparency and consumer protections across leases and loans."""
    if not analysis.is_car_contract or analysis.contract_type == "non_contract":
        return FairnessResult(score=0, verdict="Not Applicable", flags=[])

    score = 100
    flags: list[FairnessFlag] = []
    terms = analysis.key_terms
    lower_text = full_text.lower()
    term_early = (terms.early_termination.value + " " + terms.early_termination.source_clause).lower()
    penalties_text = (terms.penalties.value + " " + terms.penalties.source_clause).lower()

    # 1. Missing core financial terms
    if terms.monthly_payment.value == NOT_FOUND:
        score -= 10
        flags.append(
            FairnessFlag(
                title="Monthly payment not specified",
                severity="high",
                reason="A car lease or loan should clearly state the recurring payment amount.",
            )
        )

    if analysis.contract_type == "loan" and terms.interest_rate_or_apr.value == NOT_FOUND:
        score -= 12
        flags.append(
            FairnessFlag(
                title="APR / interest rate not found",
                severity="high",
                reason="Without a stated APR, it is difficult to compare total borrowing cost.",
            )
        )

    if analysis.contract_type == "lease":
        if terms.money_factor.value == NOT_FOUND and terms.interest_rate_or_apr.value == NOT_FOUND:
            score -= 6
            flags.append(
                FairnessFlag(
                    title="Money factor / rent charge rate not disclosed",
                    severity="medium",
                    reason="Many leases omit the money factor, making financing cost harder to verify.",
                )
            )
        if terms.mileage_limit.value == NOT_FOUND:
            score -= 6
            flags.append(
                FairnessFlag(
                    title="Mileage limit not specified",
                    severity="medium",
                    reason="Confirm allowed mileage and overage rate before signing a lease.",
                )
            )
        if terms.residual_value.value == NOT_FOUND:
            score -= 6
            flags.append(
                FairnessFlag(
                    title="Residual value not disclosed",
                    severity="medium",
                    reason="Residual value determines depreciation charges and your buyout cost.",
                )
            )

    if terms.duration.value == NOT_FOUND and (
        terms.start_date.value == NOT_FOUND or terms.end_date.value == NOT_FOUND
    ):
        score -= 6
        flags.append(
            FairnessFlag(
                title="Contract duration or dates incomplete",
                severity="medium",
                reason="Start date, end date, or total term length is missing or unclear.",
            )
        )

    # 2. High interest rate / late interest check
    apr = _parse_percent(terms.interest_rate_or_apr.value)
    if apr is not None and apr >= 12.0:
        score -= 10
        flags.append(
            FairnessFlag(
                title=f"High APR ({apr:.2f}%)",
                severity="high",
                reason="An interest rate at or above 12% significantly increases total cost over the term.",
                source_clause=terms.interest_rate_or_apr.source_clause,
            )
        )
    elif apr is not None and apr >= 8.0:
        score -= 5
        flags.append(
            FairnessFlag(
                title=f"Above-average APR ({apr:.2f}%)",
                severity="medium",
                reason="Consider comparing financing offers from banks or credit unions.",
                source_clause=terms.interest_rate_or_apr.source_clause,
            )
        )

    late_pct = _parse_percent(penalties_text)
    if late_pct is not None and late_pct >= 18.0:
        score -= 10
        flags.append(
            FairnessFlag(
                title=f"High default/late interest ({late_pct:.1f}%)",
                severity="high",
                reason="Penalty interest rates this high can compound overdue balances quickly.",
                source_clause=terms.penalties.source_clause,
            )
        )

    # 3. Payment math consistency check (monthly * months vs total_of_payments)
    monthly = _parse_money(terms.monthly_payment.value)
    total = _parse_money(terms.total_of_payments.value)
    months_match = re.search(r"(\d+)\s*(?:month|mo\b)", terms.duration.value.lower())
    if monthly and total and months_match:
        months = int(months_match.group(1))
        expected = monthly * months
        if expected > 0 and total > expected * 1.15:
            score -= 8
            flags.append(
                FairnessFlag(
                    title="Total payments exceed monthly × term",
                    severity="medium",
                    reason=(
                        f"Total of payments ({total:,.2f}) is more than 15% above "
                        f"{months} × {monthly:,.2f} ({expected:,.2f}). Check for extra fees or balloon amounts."
                    ),
                    source_clause=terms.total_of_payments.source_clause,
                )
            )

    # 4. Termination & repossession checks
    if "sole discretion" in term_early or "may not terminate" in term_early:
        score -= 12
        flags.append(
            FairnessFlag(
                title="Restrictive or one-sided termination clause",
                severity="high",
                reason="Early exit appears heavily restricted or controlled unilaterally by the lessor/lender.",
                source_clause=terms.early_termination.source_clause,
            )
        )
    elif "remaining lease payments" in term_early or "balance of the lease" in term_early:
        score -= 8
        flags.append(
            FairnessFlag(
                title="Heavy early termination penalty",
                severity="high",
                reason="Exiting early requires paying remaining lease balance, possibly plus extra fees.",
                source_clause=terms.early_termination.source_clause,
            )
        )

    if "without further notice" in lower_text or "without prior notice" in lower_text:
        if "repossess" in lower_text:
            score -= 8
            flags.append(
                FairnessFlag(
                    title="Repossession without notice",
                    severity="high",
                    reason="The contract allows taking back the vehicle without additional notice after default.",
                )
            )

    # 5. Full-document consumer protection checks (fixed from termination_clause-only bug)
    if full_text:
        if "arbitration" in lower_text:
            score -= 5
            flags.append(
                FairnessFlag(
                    title="Binding arbitration clause present",
                    severity="low",
                    reason="Arbitration clauses can limit your ability to take disputes to court.",
                )
            )
        if "insurance" not in lower_text:
            score -= 5
            flags.append(
                FairnessFlag(
                    title="No insurance obligations mentioned",
                    severity="medium",
                    reason="Insurance requirements and loss-payee rules should be explicitly defined.",
                )
            )
        if "cooling" not in lower_text and "right to cancel" not in lower_text and "cancellation period" not in lower_text:
            score -= 4
            flags.append(
                FairnessFlag(
                    title="No cooling-off or cancellation window noted",
                    severity="low",
                    reason="Auto contracts rarely include cooling-off periods; verify local law before signing.",
                )
            )

    # 6. Incorporate LLM high-severity risk signal lightly so score stays intuitive
    high_llm_risks = sum(1 for r in analysis.risks if r.severity == "high")
    score -= min(15, high_llm_risks * 3)

    score = max(0, min(100, score))
    if score >= 80:
        verdict = "Fair"
    elif score >= 60:
        verdict = "Moderate"
    else:
        verdict = "Risky"

    return FairnessResult(score=score, verdict=verdict, flags=flags)


def calculate_fairness(analysis_json: dict) -> dict:
    """Backward-compatible wrapper accepting a dict matching the old or new shape."""
    try:
        analysis = ContractAnalysis.model_validate(analysis_json)
        res = evaluate_fairness(analysis)
        return {
            "fairness_score": res.score,
            "fairness_verdict": res.verdict,
            "red_flags": [f.reason for f in res.flags],
        }
    except Exception:
        return {"fairness_score": 0, "fairness_verdict": "Not Applicable", "red_flags": []}
