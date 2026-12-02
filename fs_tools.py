"""
fs_tools.py - Core file system tools for resume processing.

Tools:
    read_file(filepath)                 -> dict
    list_files(directory, extension)    -> list[dict]
    write_file(filepath, content)       -> dict
    search_in_file(filepath, keyword)   -> dict

Dependencies:
    pip install pypdf python-docx
"""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".docx"}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")


def _normalize_ext(extension: Optional[str]) -> Optional[str]:
    """Accept 'pdf' or '.PDF' and normalise to '.pdf'."""
    if not extension:
        return None
    ext = extension.strip().lower()
    return ext if ext.startswith(".") else f".{ext}"


def _read_txt(path: Path) -> tuple[str, dict]:
    # utf-8-sig strips BOM; fall back to latin-1 which never fails to decode
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = path.read_text(encoding=encoding)
            return text, {"encoding": encoding}
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise ValueError("Could not decode text file")  # pragma: no cover


def _read_pdf(path: Path) -> tuple[str, dict]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ImportError("pypdf is required for PDFs: pip install pypdf") from exc

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        # Many PDFs are "encrypted" with an empty user password
        if not reader.decrypt(""):
            raise ValueError("PDF is password protected")

    pages = [(page.extract_text() or "") for page in reader.pages]
    text = "\n\n".join(pages).strip()

    info = reader.metadata
    meta = {
        "page_count": len(reader.pages),
        "title": getattr(info, "title", None) if info else None,
        "author": getattr(info, "author", None) if info else None,
    }
    if not text:
        meta["warning"] = (
            "No extractable text found. The PDF may be a scanned image (needs OCR)."
        )
    return text, meta


def _read_docx(path: Path) -> tuple[str, dict]:
    try:
        import docx  # python-docx
    except ImportError as exc:
        raise ImportError(
            "python-docx is required for DOCX: pip install python-docx"
        ) from exc

    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs if p.text.strip()]

    # Resumes often use tables for layout, so include table cell text too
    for table in document.tables:
        for row in table.rows:
            cells = []
            for cell in row.cells:
                value = cell.text.strip()
                if value and value not in cells:  # merged cells repeat text
                    cells.append(value)
            if cells:
                parts.append(" | ".join(cells))

    props = document.core_properties
    meta = {
        "paragraph_count": len(document.paragraphs),
        "table_count": len(document.tables),
        "title": props.title or None,
        "author": props.author or None,
    }
    return "\n".join(parts), meta


_READERS = {".txt": _read_txt, ".pdf": _read_pdf, ".docx": _read_docx}


# --------------------------------------------------------------------------- #
# Tool 1: read_file
# --------------------------------------------------------------------------- #
def read_file(filepath: str) -> dict:
    """
    Read a resume file (PDF, TXT, DOCX) and extract its text.

    Returns:
        {
          "success": bool,
          "filepath": str,
          "content": str,            # "" on failure
          "metadata": {...},         # filename, extension, size_bytes, modified,
                                     # word_count, char_count + format specifics
          "error": str | None
        }
    """
    result = {
        "success": False,
        "filepath": str(filepath),
        "content": "",
        "metadata": {},
        "error": None,
    }

    try:
        path = Path(filepath).expanduser()

        if not path.exists():
            result["error"] = f"File not found: {filepath}"
            return result
        if not path.is_file():
            result["error"] = f"Not a file: {filepath}"
            return result

        ext = path.suffix.lower()
        if ext not in _READERS:
            result["error"] = (
                f"Unsupported file type '{ext}'. "
                f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
            )
            return result

        stat = path.stat()
        content, format_meta = _READERS[ext](path)

        result["content"] = content
        result["metadata"] = {
            "filename": path.name,
            "extension": ext,
            "size_bytes": stat.st_size,
            "modified": _iso(stat.st_mtime),
            "char_count": len(content),
            "word_count": len(content.split()),
            **format_meta,
        }
        result["success"] = True

    except PermissionError:
        result["error"] = f"Permission denied: {filepath}"
    except Exception as exc:  # corrupted files, missing libs, etc.
        logger.exception("read_file failed for %s", filepath)
        result["error"] = f"{type(exc).__name__}: {exc}"

    return result


# --------------------------------------------------------------------------- #
# Tool 2: list_files
# --------------------------------------------------------------------------- #
def list_files(directory: str, extension: str = None) -> list:
    """
    List files in a directory (non-recursive), optionally filtered by extension.

    Returns a list of dicts sorted by name:
        [{"name": str, "path": str, "size_bytes": int, "modified": str}, ...]

    Returns an empty list if the directory is missing, unreadable, or empty.
    """
    ext = _normalize_ext(extension)

    try:
        base = Path(directory).expanduser()
        if not base.is_dir():
            logger.warning("Not a directory: %s", directory)
            return []

        files = []
        for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            if ext and entry.suffix.lower() != ext:
                continue
            try:
                stat = entry.stat()
            except OSError:  # broken symlink, race with deletion, etc.
                continue
            files.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                    "size_bytes": stat.st_size,
                    "modified": _iso(stat.st_mtime),
                }
            )
        return files

    except PermissionError:
        logger.warning("Permission denied: %s", directory)
        return []
    except Exception:
        logger.exception("list_files failed for %s", directory)
        return []


# --------------------------------------------------------------------------- #
# Tool 3: write_file
# --------------------------------------------------------------------------- #
def write_file(filepath: str, content: str) -> dict:
    """
    Write text content to a file (UTF-8), creating parent directories as needed.
    Overwrites the file if it already exists.

    Returns:
        {"success": bool, "filepath": str, "bytes_written": int,
         "created_directories": bool, "error": str | None}
    """
    result = {
        "success": False,
        "filepath": str(filepath),
        "bytes_written": 0,
        "created_directories": False,
        "error": None,
    }

    try:
        if not isinstance(content, str):
            result["error"] = f"content must be str, got {type(content).__name__}"
            return result

        path = Path(filepath).expanduser()
        if path.is_dir():
            result["error"] = f"Path is a directory: {filepath}"
            return result

        if not path.parent.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            result["created_directories"] = True

        data = content.encode("utf-8")
        path.write_bytes(data)

        result["bytes_written"] = len(data)
        result["success"] = True

    except PermissionError:
        result["error"] = f"Permission denied: {filepath}"
    except OSError as exc:
        result["error"] = f"OS error: {exc}"
    except Exception as exc:
        logger.exception("write_file failed for %s", filepath)
        result["error"] = f"{type(exc).__name__}: {exc}"

    return result


# --------------------------------------------------------------------------- #
# Tool 4: search_in_file
# --------------------------------------------------------------------------- #
def search_in_file(
    filepath: str, keyword: str, context_chars: int = 50
) -> dict:
    """
    Case-insensitive keyword search with surrounding context.

    Args:
        filepath: file to search (PDF, TXT, DOCX)
        keyword: text to find (matched literally, not as regex)
        context_chars: characters of context to include on each side

    Returns:
        {
          "success": bool,
          "filepath": str,
          "keyword": str,
          "total_matches": int,
          "matches": [{"line": int, "position": int, "match": str,
                       "context": str}, ...],
          "error": str | None
        }
    """
    result = {
        "success": False,
        "filepath": str(filepath),
        "keyword": keyword,
        "total_matches": 0,
        "matches": [],
        "error": None,
    }

    if not isinstance(keyword, str) or not keyword.strip():
        result["error"] = "keyword must be a non-empty string"
        return result

    read = read_file(filepath)
    if not read["success"]:
        result["error"] = read["error"]
        return result

    try:
        text = read["content"]
        pattern = re.compile(re.escape(keyword.strip()), re.IGNORECASE)

        for m in pattern.finditer(text):
            start = max(0, m.start() - context_chars)
            end = min(len(text), m.end() + context_chars)

            snippet = text[start:end].replace("\n", " ")
            snippet = re.sub(r"\s+", " ", snippet).strip()
            if start > 0:
                snippet = "..." + snippet
            if end < len(text):
                snippet = snippet + "..."

            result["matches"].append(
                {
                    "line": text.count("\n", 0, m.start()) + 1,
                    "position": m.start(),
                    "match": m.group(0),  # original casing from the file
                    "context": snippet,
                }
            )

        result["total_matches"] = len(result["matches"])
        result["success"] = True

    except Exception as exc:
        logger.exception("search_in_file failed for %s", filepath)
        result["error"] = f"{type(exc).__name__}: {exc}"

    return result
