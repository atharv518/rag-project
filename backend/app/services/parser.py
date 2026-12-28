"""Isolated child process for untrusted inputs. No file extraction or URL resolution."""

import io
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import PurePosixPath

from defusedxml import ElementTree as xml

# Each parser yields pages of (line, is_heading). Unpaginated sources use None.
Page = tuple[int | None, list[tuple[str, bool]]]
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_TEXT = 8_000_000


def require(valid):
    if not valid:
        raise ValueError("unsafe or unsupported")


def plain(data: bytes, markdown: bool) -> list[Page]:
    text = data.decode("utf-8-sig")
    require(not text.lstrip().startswith(("%PDF-", "MZ\x90", "PK\x03\x04", "#!")))
    require(
        not re.search(
            r"[\x00-\x08\x0b\x0e-\x1f\x7f]|<\s*(script|iframe|object|html)\b", text, re.IGNORECASE
        )
    )
    require("EICAR-STANDARD-ANTIVIRUS-TEST-FILE" not in text)
    require(bool(text.strip()))
    return [
        (
            None,
            [
                (line, markdown and bool(re.match(r"^#{1,6}\s+", line)))
                for line in text.splitlines()
            ],
        )
    ]


def docx(data: bytes) -> list[Page]:
    require(data.startswith(b"PK\x03\x04"))
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = archive.infolist()
        require(len(files) <= 2048 and sum(f.file_size for f in files) <= 40_000_000)
        require(len({f.filename.lower() for f in files}) == len(files))
        for item in files:
            name = item.filename.lower()
            require(
                not name.startswith("/")
                and "\\" not in name
                and ".." not in PurePosixPath(name).parts
            )
            require(not item.flag_bits & 1 and item.file_size <= 16_000_000)
            require(
                not re.search(
                    r"vbaproject|activex|embeddings/|\.(exe|bin|dll|js|cmd|ps1|bat|vbs|zip)$", name
                )
            )
            if name.endswith(".rels"):
                for rel in xml.fromstring(archive.read(item)):
                    if rel.get("TargetMode") == "External":
                        require(
                            rel.get("Type", "").endswith("/hyperlink")
                            and rel.get("Target", "").startswith(("https:", "http:", "mailto:"))
                        )
        types = xml.fromstring(archive.read("[Content_Types].xml"))
        require(
            any(
                item.get("PartName") == "/word/document.xml"
                and item.get("ContentType")
                == "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                for item in types
            )
        )
        root = xml.fromstring(archive.read("word/document.xml"))
        require(root.tag == WORD + "document")
        require(
            not any(
                el.tag in {WORD + "object", WORD + "altChunk"}
                or (el.tag == WORD + "instrText" and "DDE" in (el.text or "").upper())
                for el in root.iter()
            )
        )
        lines = []
        for paragraph in root.iter(WORD + "p"):
            style = paragraph.find(f"{WORD}pPr/{WORD}pStyle")
            heading = style is not None and style.get(WORD + "val", "").lower().startswith(
                ("heading", "title")
            )
            text = "".join(
                el.text or "" if el.tag == WORD + "t" else " "
                for el in paragraph.iter()
                if el.tag in {WORD + "t", WORD + "br", WORD + "tab"}
            )
            lines.append((text, heading))
        return [(None, lines)]


def pdf(data: bytes, inspect_only: bool) -> list[Page]:
    from pypdf import PdfReader
    from pypdf.generic import IndirectObject

    require(data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF"))
    reader = PdfReader(io.BytesIO(data), strict=True)
    require(not reader.is_encrypted and len(reader.pages) <= 500)
    # Walk resolved objects, including compressed dictionaries and escaped names.
    stack = [reader.trailer]
    seen = set()
    while stack:
        obj = stack.pop()
        if isinstance(obj, IndirectObject):
            if obj in seen:
                continue
            seen.add(obj)
            require(len(seen) < 100000)
            obj = obj.get_object()
        if isinstance(obj, dict):
            require(
                not obj.keys()
                & {"/JS", "/JavaScript", "/AA", "/EmbeddedFiles", "/EF", "/RichMedia", "/XFA"}
            )
            require(
                obj.get("/S")
                not in ("/Launch", "/JavaScript", "/SubmitForm", "/ImportData", "/GoToR")
            )
            stack.extend(obj.values())
        elif isinstance(obj, list):
            stack.extend(obj)
    if inspect_only:
        return []
    pages = []
    total = 0
    for index, page in enumerate(reader.pages, 1):
        text = page.extract_text()
        total += len(text)
        require(total <= MAX_TEXT)
        pages.append((index, [(line, False) for line in text.splitlines()]))
    return pages


def clean(pages: list[Page]):
    normalized = []
    for page, lines in pages:
        cleaned = [(" ".join(line.split()), heading) for line, heading in lines if line.strip()]
        normalized.append((page, cleaned))
    headers = Counter(lines[0][0] for _, lines in normalized if len(lines) > 1)
    section = None
    for page, lines in normalized:
        if len(lines) > 1 and headers[lines[0][0]] >= max(2, len(pages) * 0.6):
            lines = lines[1:]
        offset = 0
        buffer = []
        for line, heading in lines:
            require("\x00" not in line)
            if heading or (page and len(line) <= 100 and line.isupper()):
                if buffer:
                    text = "\n".join(buffer)
                    yield page, section, offset, text
                    offset += len(text) + 1
                    buffer.clear()
                section = line.lstrip("# ").strip()[:255]
            buffer.append(line)
        if buffer:
            yield page, section, offset, "\n".join(buffer)


def parse(data: bytes, kind: str, inspect_only: bool):
    if kind == "pdf":
        pages = pdf(data, inspect_only)
    elif kind == "docx":
        pages = docx(data)
    else:
        require(kind in ("txt", "md"))
        pages = plain(data, kind == "md")
    if inspect_only:
        return []
    blocks = list(clean(pages))
    require(len(blocks) <= 4096 and sum(len(b[3]) for b in blocks) <= MAX_TEXT)
    return blocks


if __name__ == "__main__":
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    try:
        result = parse(sys.stdin.buffer.read(), sys.argv[1], sys.argv[2] == "check")
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode())
    except Exception:  # noqa: BLE001 - never echo untrusted input to stderr
        sys.exit(1)
