"""Operator-approved, anonymous snapshots. No user-supplied network locations or crawling."""

import asyncio
import hashlib
import ipaddress
import re
import socket
from html.parser import HTMLParser

import httpx
import structlog
from sqlalchemy import select

from app.core.config import Connector, Settings
from app.core.errors import AppValidationError, ConflictError, ExternalServiceError, NotFoundError
from app.db.models import Document, Source
from app.repositories.documents import managed
from app.repositories.evidence import CompanyScope
from app.services import documents, workspace
from app.services.identity import active_user


class Article(HTMLParser):
    excluded = ("script", "style", "head", "nav", "footer", "template", "noscript", "svg")
    blocks = ("p", "div", "br", "li", "h1", "h2", "h3", "tr", "article", "section")

    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.excluded:
            self.hidden += 1
        if not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.excluded and self.hidden:
            self.hidden -= 1
        if not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def website(url: httpx.URL, media: str, text: str):
    if media != "text/html":
        raise AppValidationError("Expected an HTML page.")
    parser = Article()
    parser.feed(text)
    parser.close()
    return "txt", "".join(parser.parts).strip()


def github_file(url: httpx.URL) -> httpx.URL:
    if url.host != "github.com" or not re.fullmatch(
        r"/[\w.-]+/[\w.-]+/blob/[\w.-]+/[\w./-]+\.(md|txt)", url.path
    ):
        raise AppValidationError("Expected a public GitHub Markdown or text file.")
    _, owner, repo, _, ref, path = url.path.split("/", 5)
    return httpx.URL(
        f"https://api.github.com/repos/{owner}/{repo}/contents/{path}", params={"ref": ref}
    )


def github(url: httpx.URL, media: str, text: str):
    if media not in {
        "text/plain",
        "text/markdown",
        "application/vnd.github.raw+json",
        "application/vnd.github.raw",
        "application/octet-stream",
    }:
        raise AppValidationError("Expected raw GitHub content.")
    return url.path.rsplit(".", 1)[1], text


REGISTRY = {"website": website, "github": github}


async def public_address(host: str) -> str:
    records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(row[4][0]) for row in records]
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise AppValidationError("The approved source must use a public address.")
    # Prefer IPv4 on development hosts that advertise IPv6 without a working route.
    return str(min(addresses, key=lambda ip: ip.version))


async def fetch(source: Connector, limit: int) -> tuple[str, bytes] | None:
    adapter = REGISTRY.get(source.kind)
    url = httpx.URL(source.url)
    if not adapter or str(url) != source.url:
        raise AppValidationError("Check the configured source.")
    target = github_file(url) if source.kind == "github" else url
    headers = {"Host": target.host, "Accept-Encoding": "identity"}
    if source.kind == "github":
        headers["Accept"] = "application/vnd.github.raw+json"
    try:
        async with (
            asyncio.timeout(20),
            httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=10) as client,
        ):
            # Connect only to the checked address. Verify the certificate for the original host.
            address = await public_address(target.host)
            async with client.stream(
                "GET",
                target.copy_with(host=address),
                headers=headers,
                extensions={"sni_hostname": target.host},
            ) as response:
                if response.status_code == 403 and (
                    response.headers.get("x-ratelimit-remaining") == "0"
                    or "retry-after" in response.headers
                ):
                    raise ExternalServiceError("The source rate limit was reached. Retry later.")
                if response.status_code in {401, 403, 404, 410, 451}:
                    return None
                if (
                    response.status_code != 200
                    or response.headers.get("content-encoding", "identity") != "identity"
                ):
                    raise ExternalServiceError("Could not refresh this source.")
                data = bytearray()
                async for chunk in response.aiter_raw():
                    if len(data) + len(chunk) > limit:
                        raise AppValidationError("Connected source exceeds the upload limit.")
                    data.extend(chunk)
                media = response.headers.get("content-type", "").split(";")[0].strip().lower()
        kind, content = await asyncio.to_thread(adapter, url, media, data.decode("utf-8-sig"))
        encoded = content.encode()
        if not content.strip() or len(encoded) > limit:
            raise AppValidationError("No usable document at this location.")
        return kind, encoded
    except (OSError, TimeoutError, httpx.HTTPError, ValueError) as exc:
        structlog.get_logger(__name__).warning(
            "connector_fetch_failed", kind=source.kind, failure=type(exc).__name__
        )
        raise ExternalServiceError("Could not refresh this source.") from None


async def sync(db, config: Settings, scope: CompanyScope, access: str, request_id: str, key: str):
    org = scope.organization_id
    source = config.CONNECTORS.get(org, {}).get(key)
    query = select(Document).where(Document.organization_id == org, Document.connector == key)
    doc = await db.scalar(query)
    if not source and not doc:
        raise NotFoundError("Unknown source.")
    if doc and source and doc.origin != source.url:
        raise ConflictError("Delete the previous source before changing its location.")
    doc_id = doc.id if doc else None
    version = doc.version if doc else None
    await db.commit()
    result = await fetch(source, min(config.MAX_UPLOAD_SIZE_MB << 20, 2 << 20)) if source else None
    actor = await active_user(db, access)
    await workspace.resolve(db, actor.id, org, admin=True, write=True)
    if actor.id != scope.user_id:
        raise NotFoundError("Account changed.")
    if result is None:
        if doc_id:
            await documents.remove(db, scope, doc_id)
        return {"status": "removed", "id": doc_id}
    kind, data = result
    if doc_id:
        current, candidate = await managed(db, scope, doc_id)
        if current.version != version:
            raise ConflictError("Another sync published a new version.")
        if not candidate and current.status == "indexed":
            digest = await db.scalar(
                select(Source.digest).where(Source.document_id == doc_id, Source.active)
            )
            if digest == hashlib.sha256(data).hexdigest():
                return {"status": "unchanged", "id": doc_id}
    await db.commit()
    identifier = await documents.submit(
        db,
        config,
        scope,
        access,
        request_id,
        f"{key}.{kind}",
        kind,
        data,
        "admins",
        doc_id,
        connector=key,
        origin=source.url,
        expected_version=version,
    )
    return {"status": "pending", "id": identifier}
