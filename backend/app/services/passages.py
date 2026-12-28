"""File boundary and page-local, normalized character offsets."""

import asyncio
import json
import re
import sys
from collections import deque
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from app.core.errors import AppValidationError

MEDIA = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/markdown",
}


def validate_name(name: str, media: str) -> str:
    kind = name.rsplit(".", 1)[-1].lower()
    allowed = {MEDIA.get(kind), "application/octet-stream"}
    if kind == "md":
        allowed.add("text/plain")
    if (
        kind not in MEDIA
        or media.partition(";")[0].lower() not in allowed
        or not re.fullmatch(r"[^/\\:\x00-\x1f\x7f]{1,249}\.[a-zA-Z]+", name)
        or len(name) > 255
        or name.startswith(".")
    ):
        raise AppValidationError("Choose a PDF, DOCX, TXT or Markdown file with a matching type.")
    return kind


async def extract(data: bytes, kind: str, *, check=False) -> list:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        str(Path(__file__).with_name("parser.py")),
        kind,
        "check" if check else "extract",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(data), timeout=30)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise AppValidationError(
            "The file is unsafe, damaged or unsupported.", error_code="UNSAFE_FILE"
        )
    return json.loads(output)


@dataclass(frozen=True)
class Passage:
    page: int | None
    section: str | None
    start: int
    end: int
    content: str


def split(blocks: list, size: int, overlap: int) -> list[Passage]:
    # Approximate tokens with words (split long strings) and punctuation.
    chunks = []
    for page, section, offset, text in blocks:
        spans = deque()
        tokens = re.finditer(r"\w{1,12}|[^\w\s]", text)
        for token in tokens:
            spans.append(token.span())
            spans.extend(match.span() for match in islice(tokens, size - len(spans)))
            if len(chunks) >= 2048:
                raise AppValidationError("Too many passages.", error_code="TOO_MANY_CHUNKS")
            start = spans[0][0]
            end = spans[-1][1]
            chunks.append(Passage(page, section, offset + start, offset + end, text[start:end]))
            while len(spans) > overlap:
                spans.popleft()
    if not chunks:
        raise AppValidationError("No extractable text.", error_code="NO_EXTRACTABLE_TEXT")
    return chunks
