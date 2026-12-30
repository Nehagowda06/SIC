"""Reads the text of each page of a PDF.

A PDF comes from outside, and a strange one can keep a reader busy for ever. So the reading runs in a process of its own
that is stopped after a while, and never in the process that answers people: python -m copilot.api.pdf_text <file>
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

MAX_BYTES, MAX_PAGES, MAX_CHARS, SECONDS = 30 * 1024 * 1024, 800, 20_000, 120
UNREADABLE = "This file could not be read as a PDF."


class BadPdf(ValueError):
    pass


def tidy(text: str) -> list[str]:
    """Lines as a person reads them: words that were cut at the end of a line are joined, and a sentence stays in one piece."""
    lines = [re.sub(r"\s+", " ", re.sub(r"[.…_]{5,}(\s*\d{1,3}$)?", " ", x.replace("\x00", "").replace("\u00ad", ""))).strip() for x in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if not line:
            continue
        last = out[-1] if out else ""
        if re.search(r"[a-z]-$", last) and line[0].islower():
            out[-1] = last[:-1] + line
        elif last and line[0].islower() and last[-1] not in ".!?:;" and len(last) + len(line) < 600:
            out[-1] = f"{last} {line}"
        else:
            out.append(line)
    return out


def _read(path: str) -> dict:
    from pypdf import PdfReader          # only here: nothing else needs it

    reader = PdfReader(path)
    try:
        locked = reader.is_encrypted and not reader.decrypt("")
    except Exception:                    # a kind of lock that needs one more library
        locked = True
    if locked:
        return {"error": "This PDF is locked. Save an unlocked copy and add that."}
    if len(reader.pages) > MAX_PAGES:
        return {"error": f"This PDF has more than {MAX_PAGES} pages."}
    pages = []
    for page in reader.pages:
        try:
            pages.append(tidy((page.extract_text() or "")[:MAX_CHARS]))
        except Exception:                # one broken page must not lose the others
            pages.append([])
    return {"pages": pages}


def read_pdf(path: Path) -> list[list[str]]:
    """The lines of each page. Raises BadPdf with a sentence for people."""
    if path.stat().st_size > MAX_BYTES:
        raise BadPdf(f"The file is larger than {MAX_BYTES // 1024 // 1024} MB.")
    try:
        done = subprocess.run([sys.executable, "-m", "copilot.api.pdf_text", str(path)], capture_output=True, timeout=SECONDS)
        got = json.loads(done.stdout) if done.returncode == 0 else {"error": UNREADABLE}
    except subprocess.TimeoutExpired:
        raise BadPdf("Reading this PDF took too long.") from None
    except ValueError:
        raise BadPdf(UNREADABLE) from None
    if "error" in got:
        raise BadPdf(got["error"])
    if sum(len(" ".join(p)) for p in got["pages"]) < 40:
        raise BadPdf("There is no text in this PDF, only pictures of pages. The app cannot read those.")
    return got["pages"]


if __name__ == "__main__":
    import logging
    logging.disable(logging.CRITICAL)
    try:
        result = _read(sys.argv[1])
    except Exception:
        result = {"error": UNREADABLE}
    sys.stdout.buffer.write(json.dumps(result).encode())
