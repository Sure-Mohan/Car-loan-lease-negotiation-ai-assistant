"""VIN extraction (label-aware, low false positive) and optional NHTSA vPIC lookup."""

from __future__ import annotations

import re

import requests

# Standard 17-char VIN alphabet excludes I, O, and Q.
_VIN_CHARS = r"[A-HJ-NPR-Z0-9]{17}"

_LABELED_VIN_RE = re.compile(
    rf"(?i)(?:vehicle\s+identification\s+(?:no\.?|number)|v\.?i\.?n\.?)\s*[:#\-]?\s*([A-HJ-NPR-Z0-9\s\-]{{17,24}})"
)

_TOKEN_VIN_RE = re.compile(rf"(?<![A-Za-z0-9])({_VIN_CHARS})(?![A-Za-z0-9])")


def is_valid_vin(candidate: str | None) -> bool:
    if not candidate:
        return False
    vin = candidate.strip().upper()
    if len(vin) != 17 or not re.fullmatch(_VIN_CHARS, vin):
        return False
    # Reject strings that are all letters or all digits (very unlikely real VINs)
    if vin.isalpha() or vin.isdigit():
        return False
    return True


def extract_vin_from_text(text: str) -> str | None:
    """Extract a 17-char VIN without matching ordinary concatenated English words."""
    # Prefer VINs appearing directly after a VIN label (tolerates OCR spaces/dashes)
    for match in _LABELED_VIN_RE.finditer(text):
        compact = re.sub(r"[\s\-]+", "", match.group(1)).upper()
        for i in range(max(0, len(compact) - 16)):
            sub = compact[i : i + 17]
            if is_valid_vin(sub):
                return sub

    # Fallback: standalone 17-char alphanumeric token (must contain both letters and digits)
    for match in _TOKEN_VIN_RE.finditer(text.upper()):
        candidate = match.group(1)
        if is_valid_vin(candidate):
            return candidate

    return None


def decode_vin(vin: str, timeout: int = 10) -> dict:
    """Look up vehicle metadata from the public NHTSA vPIC API (no contract text sent)."""
    if not is_valid_vin(vin):
        raise ValueError("Invalid 17-character VIN format.")

    clean_vin = vin.strip().upper()
    url = f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVin/{clean_vin}?format=json"
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()

    data = response.json()
    result: dict[str, str] = {}
    for item in data.get("Results", []):
        var = item.get("Variable")
        val = item.get("Value")
        if var and val:
            result[var] = val

    return {
        "vin": clean_vin,
        "make": result.get("Make"),
        "model": result.get("Model"),
        "model_year": result.get("Model Year"),
        "body_class": result.get("Body Class"),
        "fuel_type": result.get("Fuel Type - Primary"),
        "engine_model": result.get("Engine Model"),
        "plant_country": result.get("Plant Country"),
        "manufacturer": result.get("Manufacturer Name"),
    }
