"""Structured Groq LLM contract analyzer with strict Pydantic validation and chunking."""

from __future__ import annotations

import json
import re
import time

from groq import (
    APIConnectionError,
    APIError,
    APIStatusError,
    AuthenticationError,
    BadRequestError,
    Groq,
    RateLimitError,
)
from pydantic import ValidationError

from config import Settings, load_settings
from schemas import NOT_FOUND, ContractAnalysis, FeeItem, NegotiationPoint, RiskItem

MAX_CHUNKS = 4
CHUNK_OVERLAP_CHARS = 600


class LLMError(RuntimeError):
    """Base error for LLM analysis failures."""


class LLMConfigError(LLMError):
    """Raised when GROQ_API_KEY is missing or invalid."""


class LLMAnalysisError(LLMError):
    """Raised when the LLM call fails or returns invalid structured output."""


_SYSTEM_PROMPT = """You are an expert consumer auto-finance contract reviewer.
Your job is to accurately extract key terms, spot risky clauses and hidden conditions,
write a short plain-language summary, and suggest negotiation points with polite, copy-ready wording.

STRICT RULES:
1. First decide whether the document is actually a car/vehicle lease, car/auto loan, car rental agreement, or NOT a car contract (e.g., resume, recipe, article, generic receipt, unrelated contract).
   - If it is NOT a car contract, set "is_car_contract": false, "contract_type": "non_contract", explain what it appears to be in "plain_language_summary", set all term values and source_clause to "not found", and leave risks/negotiation_points empty.
2. NEVER guess, invent, extrapolate, or fabricate values. If a term is not explicitly stated in the contract text, set BOTH "value" and "source_clause" to "not found".
3. For EVERY extracted term that IS found, include a concise verbatim "source_clause" copied directly from the contract (mention the page number if a "--- Page N ---" marker is visible).
4. For EVERY risk or hidden condition, include:
   - "title": short label
   - "severity": "high", "medium", or "low"
   - "reason": plain-language explanation of why this could cost or trap the signer
   - "source_clause": verbatim quote from the contract supporting the risk (or "not found" if the risk is an *omission* such as missing APR/mileage/cancellation rights)
5. Look specifically for:
   - Hidden fees (acquisition, disposition, doc, prep, dealer add-ons, market adjustments, excessive late fees)
   - High APR / interest rate, high late-payment interest, balloon payments, prepayment penalties
   - Unfavorable early termination (paying all remaining payments + fees, unilateral lessor termination)
   - Strict mileage caps & steep excess mileage charges, vague "excess wear and tear" definitions
   - Auto-renewal, mandatory binding arbitration, waiver of jury trial/class action, broad indemnity, repossession without notice, unilateral modification rights, blank fill-in fields
6. For "negotiation_points", give specific, practical asks with polite, ready-to-send "suggested_wording" a buyer/lessee can email or say to the dealer/lender. Do not give generic fluff.
7. Output ONLY valid JSON matching the exact schema requested. No markdown fences or commentary."""


_SCHEMA_EXAMPLE = """{
  "is_car_contract": true,
  "contract_type": "lease|loan|rental|unknown|non_contract",
  "plain_language_summary": "3-5 short sentences on the deal, costs, and watch-outs.",
  "key_terms": {
    "monthly_payment": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "down_payment": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "interest_rate_or_apr": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "money_factor": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "duration": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "mileage_limit": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "fees": [{"name": "fee", "amount": "or 'not found'", "source_clause": "quote or 'not found'"}],
    "penalties": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "early_termination": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "residual_value": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "total_of_payments": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "purchase_option_price": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "start_date": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "end_date": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "lessor_or_lender": {"value": "or 'not found'", "source_clause": "quote or 'not found'"},
    "lessee_or_borrower": {"value": "or 'not found'", "source_clause": "quote or 'not found'"}
  },
  "vehicle": {"make": "or 'not found'", "model": "or 'not found'", "year": "or 'not found'", "color": "or 'not found'", "vin": "17-char or 'not found'", "registration_number": "or 'not found'"},
  "risks": [{"title": "short label", "severity": "high|medium|low", "reason": "why risky", "source_clause": "quote or 'not found'"}],
  "negotiation_points": [{"topic": "topic", "priority": "high|medium|low", "why": "why ask", "suggested_wording": "polite email wording", "source_clause": "quote or 'not found'"}],
  "missing_critical_info": ["missing critical term"]
}"""


def _build_user_prompt(text: str, chunk_note: str = "") -> str:
    prefix = f"{chunk_note}\n\n" if chunk_note else ""
    return (
        f"{prefix}Return ONLY valid JSON matching this schema:\n"
        f"{_SCHEMA_EXAMPLE}\n\n"
        f"Document text:\n\"\"\"\n{text}\n\"\"\""
    )


def _strip_json_fences(raw: str) -> str:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return cleaned
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    return match.group(0) if match else cleaned


def split_into_chunks(text: str, max_chars: int, max_chunks: int = MAX_CHUNKS) -> tuple[list[str], bool]:
    """Split very long text cleanly on page/paragraph boundaries."""
    if len(text) <= max_chars:
        return [text], False

    chunks: list[str] = []
    start = 0
    length = len(text)

    while start < length and len(chunks) < max_chunks:
        end = min(start + max_chars, length)
        if end < length:
            # Prefer cutting on a page marker or blank line near the end of the chunk
            for sep in ("\n\n--- Page ", "\n\n", "\n"):
                cut = text.rfind(sep, start + int(max_chars * 0.6), end)
                if cut != -1:
                    end = cut
                    break
        chunks.append(text[start:end].strip())
        if end >= length:
            break
        start = max(end - CHUNK_OVERLAP_CHARS, start + 1)

    truncated = start < length and len(chunks) >= max_chunks and (
        sum(len(c) for c in chunks) < length and end < length
    )
    return chunks, truncated


def _merge_analyses(parts: list[ContractAnalysis]) -> ContractAnalysis:
    """Merge multi-chunk analyses, keeping first found values and deduplicating lists."""
    if len(parts) == 1:
        return parts[0]

    base = parts[0].model_copy(deep=True)
    for part in parts[1:]:
        if not base.is_car_contract and part.is_car_contract:
            base.is_car_contract = True
        if base.contract_type in {"unknown", "non_contract"} and part.contract_type not in {"unknown", "non_contract"}:
            base.contract_type = part.contract_type

        # Merge key term ExtractedFields
        for field_name in base.key_terms.model_fields:
            if field_name == "fees":
                continue
            cur = getattr(base.key_terms, field_name)
            nxt = getattr(part.key_terms, field_name)
            if cur.value == NOT_FOUND and nxt.value != NOT_FOUND:
                setattr(base.key_terms, field_name, nxt)

        # Merge fees (deduplicated by name + amount)
        seen_fees = {(f.name.lower(), f.amount.lower()) for f in base.key_terms.fees}
        for fee in part.key_terms.fees:
            key = (fee.name.lower(), fee.amount.lower())
            if key not in seen_fees:
                base.key_terms.fees.append(FeeItem(**fee.model_dump()))
                seen_fees.add(key)

        # Merge vehicle fields
        for vfield in base.vehicle.model_fields:
            if getattr(base.vehicle, vfield) == NOT_FOUND and getattr(part.vehicle, vfield) != NOT_FOUND:
                setattr(base.vehicle, vfield, getattr(part.vehicle, vfield))

        # Merge risks
        seen_risks = {r.title.lower() for r in base.risks}
        for risk in part.risks:
            if risk.title.lower() not in seen_risks:
                base.risks.append(RiskItem(**risk.model_dump()))
                seen_risks.add(risk.title.lower())

        # Merge negotiation points
        seen_neg = {n.topic.lower() for n in base.negotiation_points}
        for neg in part.negotiation_points:
            if neg.topic.lower() not in seen_neg:
                base.negotiation_points.append(NegotiationPoint(**neg.model_dump()))
                seen_neg.add(neg.topic.lower())

        # Merge missing critical info
        seen_missing = {m.lower() for m in base.missing_critical_info}
        for item in part.missing_critical_info:
            if item.lower() not in seen_missing:
                base.missing_critical_info.append(item)
                seen_missing.add(item.lower())

    return base


def _retry_after_seconds(exc: RateLimitError, default: float = 15.0) -> float:
    try:
        raw = exc.response.headers.get("retry-after")
        if raw:
            return min(65.0, max(2.0, float(raw)))
    except Exception:
        pass
    msg = str(exc)
    match = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*s", msg, re.IGNORECASE)
    if match:
        return min(65.0, max(2.0, float(match.group(1)) + 1.0))
    return default


def _send_groq_request(
    client: Groq,
    model: str,
    messages: list[dict],
    use_json_mode: bool = True,
):
    """Send a Groq chat completion with backoff on 429 and fallback if json_validate_failed."""
    for rate_attempt in range(2):
        kwargs = {
            "model": model,
            "messages": messages,
            "temperature": 0.0,
            "timeout": 60.0,
        }
        if use_json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            return client.chat.completions.create(**kwargs)
        except AuthenticationError as exc:
            raise LLMConfigError("GROQ_API_KEY was rejected by Groq. Check your .env file.") from exc
        except RateLimitError as exc:
            if rate_attempt == 0:
                time.sleep(_retry_after_seconds(exc))
                continue
            raise LLMAnalysisError(
                "Groq API token rate limit reached. Please wait a minute and try again."
            ) from exc
        except BadRequestError as exc:
            if use_json_mode and "json_validate_failed" in str(exc):
                # Retry once without Groq's strict server-side JSON validator so our
                # own JSON parser + Pydantic validator + repair loop can handle it.
                return _send_groq_request(client, model, messages, use_json_mode=False)
            raise LLMAnalysisError(f"Groq API error: {exc.message}") from exc
        except APIStatusError as exc:
            if exc.status_code == 413:
                raise LLMAnalysisError(
                    "This section is too large for the current Groq model token limit. "
                    "Lower MAX_CONTRACT_CHARS in your .env file (e.g., 8000) and retry."
                ) from exc
            raise LLMAnalysisError(f"Groq API error: {exc.message}") from exc
        except APIConnectionError as exc:
            raise LLMAnalysisError("Could not connect to Groq API. Check your internet connection.") from exc
        except APIError as exc:
            raise LLMAnalysisError(f"Groq API error: {exc.message}") from exc


def _call_groq_and_validate(client: Groq, model: str, user_prompt: str) -> ContractAnalysis:
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    last_error: str | None = None
    for attempt in range(2):
        response = _send_groq_request(client, model, messages, use_json_mode=(attempt == 0))

        raw = (response.choices[0].message.content or "").strip()
        cleaned = _strip_json_fences(raw)

        try:
            payload = json.loads(cleaned)
            return ContractAnalysis.model_validate(payload)
        except (json.JSONDecodeError, ValidationError) as exc:
            last_error = str(exc)
            if attempt == 0:
                # One focused repair pass without logging contract contents
                messages = [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"Your previous JSON output was invalid ({last_error[:300]}). "
                            "Return ONLY corrected, strictly valid JSON matching the required schema."
                        ),
                    },
                    {"role": "assistant", "content": cleaned[:6000]},
                    {"role": "user", "content": "Output the corrected JSON object only."},
                ]

    raise LLMAnalysisError(f"Model returned invalid structured JSON after retry: {last_error}")


def analyze_contract(
    text: str,
    settings: Settings | None = None,
    client: Groq | None = None,
) -> tuple[ContractAnalysis, list[str], int, bool]:
    """Analyze extracted contract text and return (ContractAnalysis, warnings, chunks_used, truncated)."""
    cfg = settings or load_settings()
    if client is None:
        if not cfg.groq_api_key or cfg.groq_api_key == "your_groq_api_key_here":
            raise LLMConfigError(
                "GROQ_API_KEY is not configured. Copy .env.example to .env and add your Groq API key."
            )
        client = Groq(api_key=cfg.groq_api_key)

    chunks, truncated = split_into_chunks(text, cfg.max_contract_chars)
    warnings: list[str] = []
    if truncated:
        warnings.append(
            f"Contract is very long ({len(text):,} characters). Analyzed the first "
            f"{len(chunks)} sections (~{len(chunks) * cfg.max_contract_chars:,} characters)."
        )
    elif len(chunks) > 1:
        warnings.append(f"Contract was analyzed across {len(chunks)} sections and merged.")

    parts: list[ContractAnalysis] = []
    for idx, chunk in enumerate(chunks, start=1):
        note = ""
        if len(chunks) > 1:
            note = f"This is section {idx} of {len(chunks)} of the same contract. Extract everything present in this section only; use 'not found' for items not in this section."
        parts.append(_call_groq_and_validate(client, cfg.groq_model, _build_user_prompt(chunk, note)))

    merged = _merge_analyses(parts)
    return merged, warnings, len(chunks), truncated


def analyze_lease(text: str) -> str:
    """Backward-compatible wrapper returning validated JSON string."""
    analysis, _, _, _ = analyze_contract(text)
    return analysis.model_dump_json(indent=2)
