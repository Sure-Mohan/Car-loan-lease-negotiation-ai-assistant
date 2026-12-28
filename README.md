# AI Car Lease & Loan Contract Reviewer

Upload a car lease or loan contract and get a clear review before you sign:

- **Key terms** with the exact source quote (`not found` when missing, never guessed)
- **Risky clauses & hidden conditions** with severity (`high`, `medium`, `low`) and reason
- **Plain-language summary** of the deal
- **Negotiation points** with copy-ready wording

Supports digital PDFs, scanned PDFs (OCR), images (`.png`, `.jpg`, `.jpeg`, `.webp`), `.docx`, and `.txt`.

> **Notice:** This is AI-generated informational analysis only, not legal or financial advice.

---

## Setup

### 1. Clone and install dependencies

```bash
git clone https://github.com/Sure-Mohan/Car-loan-lease-negotiation-ai-assistant.git
cd Car-loan-lease-negotiation-ai-assistant

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Install Tesseract OCR (only for scanned PDFs and photos)

- **Windows:** Install from https://github.com/UB-Mannheim/tesseract/wiki
- **macOS:** `brew install tesseract`
- **Ubuntu/Debian:** `sudo apt-get install -y tesseract-ocr`

### 3. Add your Groq API key

```bash
# Windows
copy .env.example .env
# macOS / Linux
cp .env.example .env
```

Open `.env` and set `GROQ_API_KEY` (get a key at https://console.groq.com/keys). `.env` is ignored by Git.

### 4. Run the app

```bash
uvicorn main:app --reload
```

Open **http://127.0.0.1:8000** in your browser.

---

## Run Tests

```bash
python -m unittest discover -s tests -v
```

Synthetic sample files with fake personal data are in `tests/fixtures/` (`sample_lease.txt`, `sample_loan.txt`, `sample_non_contract.txt`).

---

## Privacy

- Files are processed in memory and never saved to disk or a database.
- Contract text, VINs, and API keys are never logged.
- Optional VIN lookup (`ENABLE_VIN_LOOKUP=false` by default) only sends the 17-character VIN.

---

## Files

- `main.py` — FastAPI server (`/`, `/api/health`, `/api/analyze`)
- `config.py` — `.env` settings and Tesseract detection
- `ocr_utils.py` — text extraction and OCR
- `llm_utils.py` — Groq analysis, chunking, retry, and JSON validation
- `schemas.py` — Pydantic response models
- `fairness_utils.py` — rule-based fairness checks
- `vin_utils.py` — VIN extraction and optional NHTSA lookup
- `static/` — web UI (`index.html`, `styles.css`, `app.js`)
- `tests/` — tests and sample fixtures
