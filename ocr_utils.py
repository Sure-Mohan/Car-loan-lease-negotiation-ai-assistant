"""In-memory text extraction for PDFs (digital + scanned OCR), images, DOCX, and TXT."""

from __future__ import annotations

import io
import os
from dataclasses import dataclass, field
from pathlib import Path

import fitz  # PyMuPDF
import pytesseract
from PIL import Image, ImageEnhance, ImageOps, UnidentifiedImageError

from config import ALLOWED_EXTENSIONS, Settings, load_settings

MIN_NATIVE_PAGE_CHARS = 50
MIN_EXTRACTED_TEXT_CHARS = 20
OCR_RENDER_DPI = 250


class ExtractionError(ValueError):
    """Base error for document extraction failures."""


class UnsupportedFileError(ExtractionError):
    """Raised when the uploaded file extension is not supported."""


class EmptyFileError(ExtractionError):
    """Raised when a file or its extracted text is empty."""


class UnreadableFileError(ExtractionError):
    """Raised when a file is corrupt, encrypted, or OCR is unavailable."""


@dataclass
class ExtractionResult:
    text: str
    method: str
    page_count: int
    ocr_pages: int = 0
    truncated: bool = False
    warnings: list[str] = field(default_factory=list)


def _configure_tesseract(settings: Settings) -> str:
    if not settings.tesseract_cmd:
        raise UnreadableFileError(
            "OCR is required for this scanned document, but Tesseract OCR was not found. "
            "Install Tesseract OCR or set TESSERACT_CMD in your .env file."
        )
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    return settings.tesseract_cmd


def _preprocess_for_ocr(img: Image.Image) -> Image.Image:
    """Gentle preprocessing that keeps punctuation, symbols ($, %, ₹), and light text intact."""
    img = ImageOps.exif_transpose(img)
    gray = img.convert("L")
    gray = ImageOps.autocontrast(gray, cutoff=1)
    gray = ImageEnhance.Contrast(gray).enhance(1.5)
    gray = ImageEnhance.Sharpness(gray).enhance(1.3)
    return gray


def _run_ocr(img: Image.Image, settings: Settings) -> str:
    _configure_tesseract(settings)
    processed = _preprocess_for_ocr(img)
    try:
        # No restrictive char whitelist so $, %, currency marks, quotes, and @ are preserved.
        return pytesseract.image_to_string(processed, config="--oem 3 --psm 3").strip()
    except pytesseract.TesseractNotFoundError as exc:
        raise UnreadableFileError(
            "Tesseract executable could not be run. Check TESSERACT_CMD in your .env file."
        ) from exc
    except Exception as exc:
        raise UnreadableFileError(f"OCR failed on this document: {exc}") from exc


def _extract_pdf(data: bytes, settings: Settings) -> ExtractionResult:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise UnreadableFileError("Could not read PDF file. It may be corrupted or invalid.") from exc

    try:
        if doc.is_encrypted:
            # Try empty password for owner-protected PDFs before giving up.
            if not doc.authenticate(""):
                raise UnreadableFileError(
                    "This PDF is password-protected. Please unlock it before uploading."
                )

        total_pages = doc.page_count
        if total_pages == 0:
            raise EmptyFileError("This PDF contains no pages.")

        warnings: list[str] = []
        truncated = False
        pages_to_process = total_pages
        if total_pages > settings.max_pdf_pages:
            pages_to_process = settings.max_pdf_pages
            truncated = True
            warnings.append(
                f"Document has {total_pages} pages; only the first {pages_to_process} pages were extracted."
            )

        page_chunks: list[str] = []
        native_pages = 0
        ocr_pages = 0

        for idx in range(pages_to_process):
            page = doc.load_page(idx)
            native_text = (page.get_text("text") or "").strip()

            if len("".join(native_text.split())) >= MIN_NATIVE_PAGE_CHARS:
                page_text = native_text
                native_pages += 1
            else:
                pix = page.get_pixmap(dpi=OCR_RENDER_DPI, colorspace=fitz.csGRAY)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                ocr_text = _run_ocr(img, settings)
                if ocr_text:
                    page_text = ocr_text
                    ocr_pages += 1
                else:
                    page_text = native_text
                    if not page_text:
                        warnings.append(f"Page {idx + 1} appears blank or unreadable.")

            if page_text:
                page_chunks.append(f"--- Page {idx + 1} ---\n{page_text}")

        combined = "\n\n".join(page_chunks).strip()
        if ocr_pages and native_pages:
            method = "pdf_hybrid"
        elif ocr_pages:
            method = "pdf_ocr"
        else:
            method = "pdf_text"

        if ocr_pages:
            warnings.append(
                f"OCR was used on {ocr_pages} scanned page(s). Double-check numbers and rates against the original."
            )

        return ExtractionResult(
            text=combined,
            method=method,
            page_count=total_pages,
            ocr_pages=ocr_pages,
            truncated=truncated,
            warnings=warnings,
        )
    finally:
        doc.close()


def _extract_image(data: bytes, settings: Settings) -> ExtractionResult:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            text = _run_ocr(img, settings)
    except UnidentifiedImageError as exc:
        raise UnreadableFileError("Could not read image file. It may be corrupted or unsupported.") from exc
    except ExtractionError:
        raise
    except Exception as exc:
        raise UnreadableFileError(f"Could not process image file: {exc}") from exc

    warnings = [
        "OCR was used on an uploaded image. Double-check numbers, dates, and rates against the original."
    ]
    return ExtractionResult(
        text=text,
        method="image_ocr",
        page_count=1,
        ocr_pages=1,
        warnings=warnings,
    )


def _extract_docx(data: bytes) -> ExtractionResult:
    try:
        from docx import Document

        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise UnreadableFileError("Could not read DOCX file. It may be corrupted or invalid.") from exc

    parts: list[str] = []
    for para in document.paragraphs:
        if para.text.strip():
            parts.append(para.text.strip())

    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))

    text = "\n".join(parts).strip()
    return ExtractionResult(text=text, method="docx", page_count=1)


def _extract_txt(data: bytes) -> ExtractionResult:
    # Reject obvious binary payloads renamed to .txt
    if b"\x00" in data[:4096]:
        raise UnreadableFileError("Text file appears to contain binary data and cannot be read.")

    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding).strip()
            return ExtractionResult(text=text, method="txt", page_count=1)
        except UnicodeDecodeError:
            continue

    raise UnreadableFileError("Could not decode text file encoding.")


def extract_text_from_bytes(
    data: bytes,
    filename: str,
    settings: Settings | None = None,
) -> ExtractionResult:
    """Extract text strictly in memory without saving contract bytes to disk."""
    cfg = settings or load_settings()
    safe_name = os.path.basename(filename or "")
    ext = Path(safe_name).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        supported = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise UnsupportedFileError(f"Unsupported file type '{ext or 'unknown'}'. Supported formats: {supported}.")

    if not data:
        raise EmptyFileError("The uploaded file is empty.")

    if len(data) > cfg.max_upload_bytes:
        raise UnreadableFileError(
            f"File is too large ({len(data) / (1024 * 1024):.1f} MB). "
            f"Maximum allowed size is {cfg.max_upload_mb} MB."
        )

    if ext == ".pdf":
        result = _extract_pdf(data, cfg)
    elif ext in {".png", ".jpg", ".jpeg", ".webp"}:
        result = _extract_image(data, cfg)
    elif ext == ".docx":
        result = _extract_docx(data)
    else:
        result = _extract_txt(data)

    compact_len = len("".join(result.text.split()))
    if compact_len < MIN_EXTRACTED_TEXT_CHARS:
        raise EmptyFileError(
            "Little or no readable text could be extracted from this file. "
            "Check that it is not blank or too blurry to read."
        )

    return result


def extract_text(file_path: str, settings: Settings | None = None) -> str:
    """Convenience wrapper for local file paths (used by tests/CLI)."""
    path = Path(file_path)
    return extract_text_from_bytes(path.read_bytes(), path.name, settings=settings).text
