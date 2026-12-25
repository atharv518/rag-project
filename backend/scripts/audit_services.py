"""Opt-in, read-only checks. Run from backend with python -m scripts.audit_services."""

import asyncio
import re
from urllib.parse import quote

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.session import create_async_db_engine


async def check_supabase(client: httpx.AsyncClient) -> bool:
    base = settings.SUPABASE_URL.rstrip("/")
    bucket = settings.STORAGE_BUCKET_DOCUMENTS
    url = make_url(settings.DATABASE_URL)
    if (
        settings.APP_ENV != "development"
        or not re.fullmatch(r"https://[a-z0-9]+\.supabase\.co", base)
        or not (url.host or "").endswith((".supabase.co", ".pooler.supabase.com"))
        or not re.fullmatch(r"[a-zA-Z0-9_-]+", bucket)
    ):
        raise ValueError("Only development Supabase settings are supported")
    ref = base.split("//")[1].split(".")[0]
    if url.host != f"db.{ref}.supabase.co" and url.username != f"postgres.{ref}":
        raise ValueError("Project identity mismatch")
    engine = create_async_db_engine(settings.DATABASE_URL)
    try:
        async with engine.begin() as db:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            version = await db.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname='vector'")
            )
            public = await db.scalar(
                text("SELECT public FROM storage.buckets WHERE id=:b"), {"b": bucket}
            )
            print(
                "Database connected. pgvector:",
                version or "missing",
                "Bucket:",
                {True: "public", False: "private", None: "missing"}[public],
            )
            if public is not False:
                return False
            key = await db.scalar(
                text("SELECT name FROM storage.objects WHERE bucket_id=:b LIMIT 1"), {"b": bucket}
            )
    finally:
        await engine.dispose()

    # Never download a file or log its path. With an empty bucket, check the
    # authenticated route for an explicit auth denial, not a missing-object 404.
    path = quote(key or "nova-audit-missing", safe="/")
    async with client.stream("GET", f"{base}/storage/v1/object/authenticated/{bucket}/{path}") as r:
        denied = r.status_code in (401, 403)
        if r.status_code == 400:
            await r.aread()
            error = r.json()
            # Supabase Storage also wraps authorization errors in HTTP 400.
            denied = (
                str(error.get("statusCode")) in {"401", "403"}
                or error.get("code")
                in {
                    "AccessDenied",
                    "InvalidJWT",
                    "MissingAuthorizationHeader",
                }
                or (
                    error.get("code") == "InvalidRequest"
                    and error.get("message")
                    == "headers must have required property 'authorization'"
                )
            )
            print("Authentication denial confirmed:", denied)
        print(
            "Unauthenticated request:",
            r.status_code,
            "(existing object)" if key else "(empty bucket)",
        )
    return bool(version and denied)


async def check_models(client: httpx.AsyncClient) -> bool:
    if not settings.GEMINI_API_KEY:
        return False
    ok = True
    for model, method in [
        (settings.GEMINI_LLM_MODEL, "generateContent"),
        (settings.GEMINI_EMBEDDING_MODEL, "embedContent"),
    ]:
        if not re.fullmatch(r"gemini-[a-z0-9.-]+", model):
            raise ValueError("Invalid model name")
        r = await client.get(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
            headers={"x-goog-api-key": settings.GEMINI_API_KEY},
        )
        supported = r.is_success and method in r.json().get("supportedGenerationMethods", [])
        print(model, "metadata:", r.status_code, method, supported)
        ok &= supported
    return ok


async def main() -> int:
    passed = True
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        for check in (check_supabase, check_models):
            try:
                passed &= await asyncio.wait_for(check(client), timeout=30)
            except Exception as exc:  # noqa: BLE001 - never print connection details or payloads
                print(check.__name__, "unverified:", type(exc).__name__)
                passed = False
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
