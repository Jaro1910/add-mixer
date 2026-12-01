"""Reading documents given by the user: PDF, Word, SRT subtitles, plain text (SPEC 3: a core function)."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .errors import AppError

KINDS = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"},
    "video": {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"},
    "audio": {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac"},
    "pdf": {".pdf"},
    "docx": {".docx"},
    "srt": {".srt"},
    "text": {".txt", ".md"},
}


def kind_of(name: str) -> str | None:
    suffix = Path(name).suffix.lower()
    return next((k for k, s in KINDS.items() if suffix in s), None)


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1250"):
        try:
            return raw.decode(enc)
        except UnicodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_pdf(path: Path, max_pages: int = 60) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    try:
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages[:max_pages]]
    except (PyPdfError, OSError, ValueError) as e:
        raise AppError("document_unreadable", f"{path.name}: {e}", file=path.name) from e
    return "\n\n".join(p for p in pages if p)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read_docx(path: Path) -> str:
    """The text of a Word document, paragraph by paragraph (tables included, in reading order)."""
    try:
        with zipfile.ZipFile(path) as z:
            root = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError) as e:
        raise AppError("document_unreadable", f"{path.name}: {e}", file=path.name) from e
    breaks = {_W + "tab": "\t", _W + "br": "\n", _W + "cr": "\n"}
    paragraphs = ("".join(x.text or "" if x.tag == _W + "t" else breaks.get(x.tag, "") for x in p.iter())
                  for p in root.iter(_W + "p"))
    return "\n".join(p for p in paragraphs if p.strip())


_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})")


def parse_srt(text: str) -> list[dict]:
    """[{start, end, text}] in seconds. Kept exact: a ready SRT is used without changes (SPEC 11)."""
    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        lines = [x for x in block.splitlines() if x.strip()]
        at = next((i for i, x in enumerate(lines) if _TIME.search(x)), None)
        if at is None:
            continue
        g = [int(x) for x in _TIME.search(lines[at]).groups()]
        ms = lambda h, m, s, f: h * 3600 + m * 60 + s + f / 1000  # noqa: E731
        cues.append({"start": ms(*g[:4]), "end": ms(*g[4:]), "text": " ".join(x.strip() for x in lines[at + 1:])})
    return cues


def read_srt(path: Path) -> str:
    return "\n".join(c["text"] for c in parse_srt(read_text(path)))


def read_document(path: Path, kind: str) -> str:
    if kind == "pdf":
        return read_pdf(path)
    if kind == "docx":
        return read_docx(path)
    if kind == "srt":
        return read_srt(path)
    return read_text(path)
