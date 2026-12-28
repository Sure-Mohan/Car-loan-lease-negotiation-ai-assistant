# AI Car Lease & Loan Contract Reviewer

Upload a car lease or loan contract (digital PDF, scanned PDF, image, DOCX, or TXT) and receive:

1. **Key terms** with exact source clauses (`not found` when absent — never guessed): monthly payment, down payment, APR / interest rate, money factor, duration, mileage limit, itemized fees, penalties, early termination, residual value, and secondary details (parties, dates, totals, buyout option).
2. **Risky clauses & hidden conditions** sorted by severity (`high` / `medium` / `low`), with plain-language reasoning and verbatim quotes, plus automated deterministic fairness checks.
3. **Plain-language summary** explaining the deal and main watch-outs.
4. **Negotiation points with copy-ready suggested wording** and a combined email draft.

> **Disclaimer:** This tool provides AI-generated informational analysis only and is **not legal, financial, or tax advice**. Always verify figures against your signed contract and consult a qualified professional before signing.

---

## Privacy & Security

- Uploaded contracts are processed **strictly in memory** — no `uploads/` folder and no database storage (`test.db` is not created).
- Contract text, VINs, and API keys are **never logged**.
- API responses for `/api/analyze` include `Cache-Control: no-store`.
- VIN lookup via the public NHTSA vPIC API is **disabled by default** (`ENABLE_VIN_LOOKUP=false`). If you opt in, only the 17-character VIN is sent over HTTPS.
- API keys live in `.env` (gitignored); copy `.env.example` to get started.

---

## Tech Stack

- **Backend:** FastAPI, Uvicorn, Pydantic v2, `python-dotenv`
- **Extraction & OCR:** PyMuPDF (`fitz`) for digital PDFs and scanned page rendering (no Poppler required), Tesseract OCR via `pytesseract` + Pillow, `python-docx`
- **LLM:** Groq API (JSON mode with strict Pydantic schema validation + retry + chunking for long contracts)
- **Frontend:** Vanilla HTML/CSS/JS served directly from FastAPI (`static/`) — zero extra build step

---

## Quick Start (Fresh Clone)

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/Sure-Mohan/Car-loan-lease-negotiation-ai-assistant.git
cd Car-loan-lease-negotiation-ai-assistant

python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate
```

### 2. Install Python dependencies

```bash
pip install -r requirements.txt
```

### 3. Install Tesseract OCR (needed only for scanned PDFs and photos)

- **Windows:** Install from [UB Mannheim Tesseract](https://github.com/UB-Mannheim/tesseract/wiki). The app auto-detects `C:\Program Files\Tesseract-OCR\tesseract.exe` or you can set `TESSERACT_CMD` in `.env`.
- **macOS:** `brew install tesseract`
- **Ubuntu / Debian:** `sudo apt-get install -y tesseract-ocr`

Digital PDFs, DOCX, and TXT files work even without Tesseract installed.

### 4. Configure environment variables

```bash
# Windows (PowerShell):
Copy-Item .env.example .env
# macOS / Linux:
cp .env.example .env
```

Edit `.env` and set your `GROQ_API_KEY` (get one from https://console.groq.com/keys). Optional settings (`GROQ_MODEL`, `TESSERACT_CMD`, `MAX_UPLOAD_MB`, `MAX_PDF_PAGES`, `MAX_CONTRACT_CHARS`, `ENABLE_VIN_LOOKUP`) are documented in `.env.example`.

### 5. Run the app

```bash
uvicorn main:app --reload
```

Open **http://127.0.0.1:8000** in your browser. Interactive API docs are at **http://127.0.0.1:8000/docs**.

---

## Running Tests

Synthetic sample contracts with **fake personal data** are included under `tests/fixtures/`:
- `sample_lease.txt` (fake car lease)
- `sample_loan.txt` (fake car loan)
- `sample_non_contract.txt` (unrelated document check)

Plus the repository's sample PDFs (`sample1.pdf`, `sample2.pdf`, scanned `sample3.pdf`).

Run the test suite with:

```bash
pytest
```

(Or without pytest: `python -m unittest discover -s tests`)

---

## Project Structure

```text
├── main.py              # FastAPI app, /api/health, stateless /api/analyze, UI serving
├── config.py            # .env loading, limits, Tesseract auto-detection
├── ocr_utils.py         # In-memory extraction (PyMuPDF + Tesseract OCR + DOCX + TXT)
├── schemas.py           # Strict Pydantic schemas & "not found" normalization
├── llm_utils.py         # Groq JSON mode analyzer, retry, chunking
├── fairness_utils.py    # Deterministic lease/loan checks supplementing LLM risks
├── vin_utils.py         # Label-aware VIN extraction & optional NHTSA vPIC lookup
├── static/              # Responsive web UI (index.html, styles.css, app.js)
├── tests/               # Unit/API tests & synthetic lease/loan/non-contract fixtures
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## API Overview

- `GET /` — Web UI
- `GET /api/health` — Readiness status (API key configured, OCR available, limits, disclaimer)
- `POST /api/analyze` — Multipart upload (`file`, optional `lookup_vin` form field). Returns validated JSON with `analysis`, `fairness`, `extraction`, `warnings`, optional `vehicle_api_data`, and `disclaimer`.
  - `400` — Empty, unreadable, encrypted, corrupted, or unsupported file
  - `413` — File exceeds `MAX_UPLOAD_MB`
  - `502` — Upstream LLM error or invalid JSON after retry
  - `503` — `GROQ_API_KEY` missing or rejected
