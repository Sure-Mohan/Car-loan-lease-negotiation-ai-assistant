"""Stateless, privacy-preserving FastAPI backend for the AI Car Lease/Loan Contract Reviewer."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from config import ALLOWED_EXTENSIONS, DISCLAIMER_TEXT, load_settings
from fairness_utils import evaluate_fairness
from llm_utils import LLMAnalysisError, LLMConfigError, analyze_contract
from ocr_utils import (
    EmptyFileError,
    UnreadableFileError,
    UnsupportedFileError,
    extract_text_from_bytes,
)
from schemas import NOT_FOUND, AnalyzeResponse, ExtractionMeta
from vin_utils import decode_vin, extract_vin_from_text, is_valid_vin

# Keep logging minimal and never log contract contents, VINs, or API keys.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("contract_reviewer")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="AI Car Lease & Loan Contract Reviewer",
    description="Upload a car lease or loan contract for structured term extraction, risk analysis, plain-language summary, and negotiation help. Contracts are processed in memory and never stored.",
    version="2.0.0",
)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/")
def serve_home():
    index_path = STATIC_DIR / "index.html"
    if index_path.is_file():
        return FileResponse(str(index_path))
    return {
        "message": "AI Car Lease & Loan Contract Reviewer API is running",
        "disclaimer": DISCLAIMER_TEXT,
    }


@app.get("/api/health")
def health_check():
    settings = load_settings()
    api_key_ready = bool(settings.groq_api_key and settings.groq_api_key != "your_groq_api_key_here")
    return {
        "status": "ok",
        "llm_configured": api_key_ready,
        "llm_model": settings.groq_model,
        "ocr_available": bool(settings.tesseract_cmd),
        "supported_extensions": sorted(ALLOWED_EXTENSIONS),
        "max_upload_mb": settings.max_upload_mb,
        "vin_lookup_default": settings.enable_vin_lookup,
        "storage": "none (in-memory only)",
        "disclaimer": DISCLAIMER_TEXT,
    }


async def _read_upload_with_limit(file: UploadFile, max_bytes: int) -> bytes:
    """Read uploaded bytes strictly in memory while enforcing a hard size limit."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024  # 1 MB

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
            )
        chunks.append(chunk)

    return b"".join(chunks)


@app.post("/api/analyze", response_model=AnalyzeResponse)
async def analyze_uploaded_contract(
    response: Response,
    file: UploadFile = File(...),
    lookup_vin: bool | None = Form(default=None),
):
    """Extract text (with OCR fallback), run structured LLM review, and return JSON without storing anything."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    settings = load_settings()

    safe_filename = os.path.basename(file.filename or "contract")
    ext = Path(safe_filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        supported = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext or 'unknown'}'. Supported formats: {supported}.",
        )

    data = await _read_upload_with_limit(file, settings.max_upload_bytes)
    await file.close()

    try:
        extraction = extract_text_from_bytes(data, safe_filename, settings=settings)
    except UnsupportedFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except EmptyFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UnreadableFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    logger.info("Extracted document text (method=%s, pages=%d, ocr_pages=%d)", extraction.method, extraction.page_count, extraction.ocr_pages)

    try:
        analysis, llm_warnings, chunks_used, llm_truncated = analyze_contract(
            extraction.text, settings=settings
        )
    except LLMConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMAnalysisError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # Backfill VIN with label-aware regex only if LLM missed it
    vin: str | None = None
    if analysis.is_car_contract:
        llm_vin = analysis.vehicle.vin
        if llm_vin != NOT_FOUND and is_valid_vin(llm_vin):
            vin = llm_vin.upper()
        else:
            fallback_vin = extract_vin_from_text(extraction.text)
            if fallback_vin:
                vin = fallback_vin
                analysis.vehicle.vin = fallback_vin

    # Optional external VIN lookup (only if explicitly enabled)
    vehicle_api_data: dict | None = None
    should_lookup = settings.enable_vin_lookup if lookup_vin is None else lookup_vin
    warnings = list(extraction.warnings) + list(llm_warnings)
    if should_lookup and vin and analysis.is_car_contract:
        try:
            vehicle_api_data = decode_vin(vin)
        except Exception:
            warnings.append("VIN lookup via NHTSA vPIC failed; continuing with contract data only.")

    fairness = evaluate_fairness(analysis, full_text=extraction.text)

    if not analysis.is_car_contract or analysis.contract_type == "non_contract":
        warnings.append(
            "This document does not appear to be a car lease, loan, or rental contract. "
            "Please upload the full vehicle finance or lease agreement."
        )

    return AnalyzeResponse(
        filename=safe_filename,
        analysis=analysis,
        fairness=fairness,
        extraction=ExtractionMeta(
            method=extraction.method,
            page_count=extraction.page_count,
            ocr_pages=extraction.ocr_pages,
            char_count=len(extraction.text),
            truncated=extraction.truncated or llm_truncated,
            chunks_analyzed=chunks_used,
        ),
        vehicle_api_data=vehicle_api_data,
        warnings=warnings,
        disclaimer=DISCLAIMER_TEXT,
    )
