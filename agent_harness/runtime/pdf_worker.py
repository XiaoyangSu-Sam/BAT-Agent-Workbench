"""Isolated text-only PDF reader. Receives document bytes on stdin and returns UTF-8 JSON."""
import base64
import hashlib
import importlib.metadata
import io
import json
from pathlib import Path
import sys


VERSION = "7.2.0"
WHEEL = f"pypdf-{VERSION}-py3-none-any.whl"
WHEEL_SHA256 = "5edb9b033dd55cecead9303370e6854c1a3b979669bde1c46024cde0228405b1"
VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "pypdf"


def _extract(raw, max_pages, max_chars):
    from pypdf import PdfReader, apply_configuration
    from pypdf.errors import DependencyError, FileNotDecryptedError, LimitReachedError

    stream_bytes = 4 * 1024 * 1024
    encrypted = {"error": "document_encrypted", "message": "Save a password-free PDF copy and try again."}
    limited = {"error": "document_limit", "message": "The PDF exceeds the extraction limits. Split it and try again."}
    try:
        with apply_configuration(
            jbig2dec_binary=None, disable_legacy_handling=True, page_tree_maximum_entries=max_pages * 4,
            zlib_maximum_output_length=stream_bytes, lzw_maximum_output_length=stream_bytes,
            run_length_maximum_output_length=stream_bytes, brotli_maximum_output_length=stream_bytes,
            array_based_stream_maximum_output_length=stream_bytes, stream_parsing_work_maximum_count=250_000,
            stream_decoding_work_maximum_length=4 * stream_bytes, xform_maximum_invocations_per_extraction=500,
        ):
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted:
                return encrypted
            if len(reader.pages) > max_pages:
                return limited
            pages = []
            decoded = characters = 0
            for page in reader.pages:
                contents = page.get_contents()
                size = len(contents.get_data()) if contents is not None else 0
                decoded += size
                if size > stream_bytes or decoded > 32 * 1024 * 1024:
                    return limited
                text = page.extract_text().strip() if size else ""
                characters += len(text)
                if characters > max_chars:
                    return limited
                pages.append(text)
            if not any(pages):
                return {"error": "document_needs_ocr", "message": "No extractable PDF text. Supply a searchable OCR copy or a text export."}
            return {"pages": pages}
    except FileNotDecryptedError:
        return encrypted
    except (MemoryError, RecursionError, LimitReachedError):
        return limited
    except DependencyError:
        return {"error": "invalid_document", "message": "This PDF needs an optional decoder. Re-export an unencrypted text PDF."}
    except Exception:
        # Parser exceptions can contain fragments of the source document.
        return {"error": "invalid_document", "message": "Could not read this PDF. Re-export it as a text PDF and try again."}


def _run(raw, max_pages, max_chars, folder):
    try:
        if importlib.metadata.version("pypdf") == VERSION:
            return _extract(raw, max_pages, max_chars)
    except (importlib.metadata.PackageNotFoundError, ImportError):
        pass
    try:
        encoded = (VENDOR / (WHEEL + ".b64")).read_bytes()
        data = base64.b64decode(b"".join(encoded.split()), validate=True)
        if hashlib.sha256(data).hexdigest() != WHEEL_SHA256:
            raise ValueError("checksum")
        wheel = folder / WHEEL
        wheel.write_bytes(data)
        # Only this short-lived isolated process sees the verified pure-Python wheel.
        sys.path.insert(0, str(wheel))
        return _extract(raw, max_pages, max_chars)
    except (OSError, ImportError, ValueError):
        return {"error": "pdf_reader_unavailable", "message": "Restore the bundled pypdf wheel or install Agentlab's pinned documents extra in the approved interpreter."}


if __name__ == "__main__":
    result = _run(sys.stdin.buffer.read(), int(sys.argv[1]), int(sys.argv[2]), Path.cwd())
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=True).encode("ascii"))
