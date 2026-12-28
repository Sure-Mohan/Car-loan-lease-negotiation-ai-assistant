"""Automated tests for extraction, OCR, structured validation, fairness, privacy, and API endpoints.

Works with both:
  pytest
  python -m unittest discover -s tests
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from config import DISCLAIMER_TEXT, Settings
from fairness_utils import evaluate_fairness
from llm_utils import analyze_contract, split_into_chunks
from ocr_utils import (
    EmptyFileError,
    UnreadableFileError,
    UnsupportedFileError,
    extract_text_from_bytes,
)
from schemas import NOT_FOUND, ContractAnalysis
from vin_utils import extract_vin_from_text, is_valid_vin

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _make_mock_groq_client(payload_sequence: list[str]):
    """Build a minimal fake Groq client returning queued JSON strings."""
    calls = {"count": 0}

    def create(**kwargs):
        idx = min(calls["count"], len(payload_sequence) - 1)
        calls["count"] += 1
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=payload_sequence[idx]))]
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return client, calls


def _sample_lease_response() -> dict:
    return {
        "is_car_contract": True,
        "contract_type": "lease",
        "plain_language_summary": "A 36-month Toyota RAV4 lease at $389/month with $3,000 due at signing and strict early exit terms.",
        "key_terms": {
            "monthly_payment": {"value": "$389.00", "source_clause": "Base Monthly Lease Payment: $389.00 per month"},
            "down_payment": {"value": "$3,000.00", "source_clause": "Capitalized Cost Reduction (Down Payment): $3,000.00 due at signing."},
            "interest_rate_or_apr": {"value": None, "source_clause": None},
            "money_factor": {"value": "0.00245", "source_clause": "Money Factor: 0.00245"},
            "duration": {"value": "36 months", "source_clause": "The term of this Lease is 36 months"},
            "mileage_limit": {"value": "10,000 miles/year (30,000 total)", "source_clause": "Annual Mileage Allowance: 10,000 miles per year"},
            "fees": [
                {"name": "Acquisition Fee", "amount": "$695.00", "source_clause": "Acquisition Fee: $695.00"},
                {"name": "Disposition Fee", "amount": "$395.00", "source_clause": "Disposition Fee: $395.00"},
            ],
            "penalties": {"value": "5% or $25 late fee; $0.25/mi excess mileage", "source_clause": "Late Payment Fee: 5% of any payment more than 10 days past due"},
            "early_termination": {"value": "All remaining lease payments + $750 fee", "source_clause": "shall pay all remaining lease payments plus an early termination fee of $750.00"},
            "residual_value": {"value": "$19,800.00", "source_clause": "Residual Value at Lease End: $19,800.00"},
            "total_of_payments": {"value": "$14,004.00", "source_clause": "Total of Monthly Payments: $14,004.00"},
            "purchase_option_price": {"value": "$19,800.00 + $300 fee", "source_clause": "Purchase Option Price at scheduled lease end: $19,800.00 plus a $300.00"},
            "start_date": {"value": "March 1, 2026", "source_clause": "commencing on March 1, 2026"},
            "end_date": {"value": "February 28, 2029", "source_clause": "ending on February 28, 2029"},
            "lessor_or_lender": {"value": "Summit Auto Leasing LLC", "source_clause": "Lessor: Summit Auto Leasing LLC"},
            "lessee_or_borrower": {"value": "Jordan Rivera", "source_clause": "Lessee: Jordan Rivera"},
        },
        "vehicle": {
            "make": "Toyota",
            "model": "RAV4 XLE",
            "year": "2025",
            "color": "Silver",
            "vin": "1HGBH41JXMN109186",
            "registration_number": "SAMPLE-42",
        },
        "risks": [
            {
                "title": "Harsh early termination fee",
                "severity": "high",
                "reason": "Exiting early requires paying all remaining lease payments plus $750.",
                "source_clause": "shall pay all remaining lease payments plus an early termination fee of $750.00",
            },
            {
                "title": "Subjective excess wear inspection",
                "severity": "medium",
                "reason": "Costs are determined solely by the lessor's inspector.",
                "source_clause": "as determined solely by Lessor's inspector",
            },
        ],
        "negotiation_points": [
            {
                "topic": "Increase mileage allowance",
                "priority": "medium",
                "why": "10,000 miles/year is tight and overage is $0.25/mile.",
                "suggested_wording": "Could we quote this lease with 12,000 miles/year or reduce the excess mileage rate to $0.15/mile?",
                "source_clause": "Excess Mileage Charge: $0.25 per mile",
            }
        ],
        "missing_critical_info": [],
    }


def _sample_loan_response() -> dict:
    return {
        "is_car_contract": True,
        "contract_type": "loan",
        "plain_language_summary": "A 60-month Honda Civic auto loan at 13.49% APR with $2,794 in add-ons/GAP and a 2% prepayment penalty.",
        "key_terms": {
            "monthly_payment": {"value": "$563.75", "source_clause": "Monthly Payment: $563.75 due on the 15th"},
            "down_payment": {"value": "$4,500.00", "source_clause": "Down Payment: $4,500.00"},
            "interest_rate_or_apr": {"value": "13.49%", "source_clause": "Annual Percentage Rate (APR): 13.49%"},
            "money_factor": {"value": "N/A", "source_clause": ""},
            "duration": {"value": "60 months", "source_clause": "60 monthly payments"},
            "mileage_limit": {"value": None, "source_clause": None},
            "fees": [
                {"name": "Documentation Fee", "amount": "$495.00", "source_clause": "Documentation Fee: $495.00"},
                {"name": "VIN Etching & Paint Protection", "amount": "$1,899.00", "source_clause": "mandatory dealer package): $1,899.00"},
            ],
            "penalties": {"value": "$35 late fee; 18% default interest", "source_clause": "Unpaid overdue amounts accrue interest at 18% per annum."},
            "early_termination": {"value": "2% prepayment penalty in first 24 months", "source_clause": "prepayment penalty equal to 2% of the remaining principal balance"},
            "residual_value": {"value": None, "source_clause": None},
            "total_of_payments": {"value": "$33,825.00", "source_clause": "Total of Payments: $33,825.00"},
            "start_date": {"value": "April 15, 2026", "source_clause": "Agreement Date: April 15, 2026"},
            "end_date": {"value": "April 15, 2031", "source_clause": "Maturity Date: April 15, 2031"},
            "lessor_or_lender": {"value": "Harborview Auto Finance Corp.", "source_clause": "Harborview Auto Finance Corp."},
            "lessee_or_borrower": {"value": "Casey Patel", "source_clause": "Borrower / Buyer: Casey Patel"},
        },
        "vehicle": {
            "make": "Honda",
            "model": "Civic Touring",
            "year": "2024",
            "color": "Blue",
            "vin": "5YJSA1E26HF174920",
            "registration_number": "TEST-991",
        },
        "risks": [
            {
                "title": "High APR (13.49%)",
                "severity": "high",
                "reason": "High borrowing cost compared to typical prime credit union rates.",
                "source_clause": "Annual Percentage Rate (APR): 13.49%",
            },
            {
                "title": "Mandatory dealer add-on",
                "severity": "high",
                "reason": "$1,899 VIN etching and paint package inflates the financed amount.",
                "source_clause": "VIN Etching & Paint Protection Add-on (mandatory dealer package): $1,899.00",
            },
        ],
        "negotiation_points": [
            {
                "topic": "Remove dealer add-on package",
                "priority": "high",
                "why": "Saves $1,899 plus interest over 60 months.",
                "suggested_wording": "I would like to remove the $1,899 VIN etching and paint protection add-on from the contract.",
                "source_clause": "VIN Etching & Paint Protection Add-on (mandatory dealer package): $1,899.00",
            }
        ],
        "missing_critical_info": [],
    }


def _non_contract_response() -> dict:
    return {
        "is_car_contract": False,
        "contract_type": "non_contract",
        "plain_language_summary": "This document appears to be a sourdough bread recipe rather than a car lease or loan contract.",
        "key_terms": {},
        "vehicle": {},
        "risks": [],
        "negotiation_points": [],
        "missing_critical_info": [],
    }


class TestExtraction(unittest.TestCase):
    def test_digital_pdf_preserves_vin_and_currency(self):
        pdf = REPO_ROOT / "sample2.pdf"
        res = extract_text_from_bytes(pdf.read_bytes(), pdf.name)
        self.assertEqual(res.method, "pdf_text")
        self.assertEqual(res.ocr_pages, 0)
        self.assertIn("1FDXE45F1YHB85477", res.text)
        self.assertIn("$1,000.00", res.text)

    def test_scanned_pdf_uses_ocr_and_preserves_symbols(self):
        pdf = REPO_ROOT / "sample3.pdf"
        res = extract_text_from_bytes(pdf.read_bytes(), pdf.name)
        self.assertEqual(res.method, "pdf_ocr")
        self.assertEqual(res.ocr_pages, 3)
        self.assertIn("24%", res.text)
        self.assertIn("28,000", res.text)
        self.assertIn("1HGCM82633A004352", res.text)

    def test_error_cases(self):
        with self.assertRaises(EmptyFileError):
            extract_text_from_bytes(b"", "empty.pdf")
        with self.assertRaises(EmptyFileError):
            extract_text_from_bytes(b"short", "tiny.txt")
        with self.assertRaises(UnsupportedFileError):
            extract_text_from_bytes(b"hello world", "malware.exe")
        with self.assertRaises(UnreadableFileError):
            extract_text_from_bytes(b"not a pdf", "corrupt.pdf")
        with self.assertRaises(UnreadableFileError):
            extract_text_from_bytes(b"abc\x00def\x00ghi\x00" * 5, "binary.txt")


class TestValidationAndFairness(unittest.TestCase):
    def test_vin_extraction_avoids_false_positives(self):
        self.assertEqual(extract_vin_from_text("VIN: 1FDXE45F1YHB85477"), "1FDXE45F1YHB85477")
        self.assertIsNone(extract_vin_from_text("This clause describes mutual agreement obligations."))
        self.assertFalse(is_valid_vin("ABCDEFGHIJKLMNOPQ"))

    def test_chunking_handles_very_long_contracts(self):
        long_text = "\n\n--- Page 1 ---\n" + ("Standard contract clause. " * 2500)
        chunks, truncated = split_into_chunks(long_text, max_chars=5000, max_chunks=3)
        self.assertEqual(len(chunks), 3)
        self.assertTrue(truncated)

    def test_llm_retry_on_invalid_json_then_valid(self):
        client, calls = _make_mock_groq_client(["not valid json", json.dumps(_sample_lease_response())])
        analysis, _, chunks, truncated = analyze_contract("Sample lease text", client=client)
        self.assertEqual(calls["count"], 2)
        self.assertEqual(chunks, 1)
        self.assertFalse(truncated)
        self.assertEqual(analysis.key_terms.interest_rate_or_apr.value, NOT_FOUND)
        self.assertEqual(analysis.key_terms.interest_rate_or_apr.source_clause, NOT_FOUND)

    def test_fairness_loan_and_lease(self):
        lease_text = (FIXTURES / "sample_lease.txt").read_text(encoding="utf-8")
        lease_res = evaluate_fairness(ContractAnalysis.model_validate(_sample_lease_response()), lease_text)
        self.assertLess(lease_res.score, 90)
        self.assertTrue(any("Repossession" in f.title for f in lease_res.flags))
        self.assertFalse(any("No insurance" in f.title for f in lease_res.flags))

        loan_text = (FIXTURES / "sample_loan.txt").read_text(encoding="utf-8")
        loan_res = evaluate_fairness(ContractAnalysis.model_validate(_sample_loan_response()), loan_text)
        self.assertTrue(any("High APR" in f.title for f in loan_res.flags))
        self.assertTrue(any("18.0%" in f.title for f in loan_res.flags))


class TestAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_home_and_health_have_disclaimer_and_no_secret_leak(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Not Legal or Financial Advice", home.text)

        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertIn("llm_configured", body)
        self.assertNotIn("groq_api_key", body)
        self.assertEqual(body["storage"], "none (in-memory only)")
        self.assertEqual(body["disclaimer"], DISCLAIMER_TEXT)

    def test_analyze_rejects_bad_files(self):
        r_empty = self.client.post("/api/analyze", files={"file": ("empty.txt", b"", "text/plain")})
        self.assertEqual(r_empty.status_code, 400)

        r_ext = self.client.post("/api/analyze", files={"file": ("x.exe", b"abc", "application/octet-stream")})
        self.assertEqual(r_ext.status_code, 400)

        r_corrupt = self.client.post("/api/analyze", files={"file": ("bad.pdf", b"broken", "application/pdf")})
        self.assertEqual(r_corrupt.status_code, 400)

    def test_analyze_rejects_oversized_file(self):
        tiny_settings = Settings(
            groq_api_key="test",
            groq_model="llama-3.3-70b-versatile",
            tesseract_cmd=None,
            max_upload_mb=1,
            max_pdf_pages=10,
            max_contract_chars=10000,
            enable_vin_lookup=False,
        )
        with patch("main.load_settings", return_value=tiny_settings):
            big = b"a" * (1024 * 1024 + 5)
            r = self.client.post("/api/analyze", files={"file": ("big.txt", big, "text/plain")})
            self.assertEqual(r.status_code, 413)

    def test_analyze_sample_lease_loan_and_non_contract_no_storage(self):
        cases = [
            ("sample_lease.txt", _sample_lease_response(), "lease", True),
            ("sample_loan.txt", _sample_loan_response(), "loan", True),
            ("sample_non_contract.txt", _non_contract_response(), "non_contract", False),
        ]
        for fname, mock_json, expected_type, expected_is_contract in cases:
            content = (FIXTURES / fname).read_bytes()
            mock_analysis = ContractAnalysis.model_validate(mock_json)
            with patch("main.analyze_contract", return_value=(mock_analysis, [], 1, False)):
                r = self.client.post(
                    "/api/analyze",
                    files={"file": (fname, content, "text/plain")},
                    data={"lookup_vin": "false"},
                )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("no-store", r.headers.get("cache-control", ""))
            self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
            data = r.json()
            self.assertEqual(data["analysis"]["contract_type"], expected_type)
            self.assertEqual(data["analysis"]["is_car_contract"], expected_is_contract)
            self.assertEqual(data["disclaimer"], DISCLAIMER_TEXT)
            if not expected_is_contract:
                self.assertEqual(data["fairness"]["verdict"], "Not Applicable")
                self.assertTrue(len(data["warnings"]) >= 1)

        # Ensure no contract storage artifacts exist
        self.assertFalse((REPO_ROOT / "uploads").exists())
        self.assertFalse((REPO_ROOT / "test.db").exists())

    def test_missing_api_key_returns_503(self):
        no_key_settings = Settings(
            groq_api_key="",
            groq_model="llama-3.3-70b-versatile",
            tesseract_cmd=None,
            max_upload_mb=15,
            max_pdf_pages=40,
            max_contract_chars=48000,
            enable_vin_lookup=False,
        )
        content = (FIXTURES / "sample_lease.txt").read_bytes()
        with patch("main.load_settings", return_value=no_key_settings):
            r = self.client.post("/api/analyze", files={"file": ("sample_lease.txt", content, "text/plain")})
        self.assertEqual(r.status_code, 503)


if __name__ == "__main__":
    unittest.main()
