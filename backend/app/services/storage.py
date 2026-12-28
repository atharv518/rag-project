"""Private objects are addressed exclusively by server-generated UUIDs."""

import asyncio
import re
from pathlib import Path
from typing import Protocol
from uuid import UUID

import httpx

from app.core.config import Settings
from app.db.models import Source


class Storage(Protocol):
    async def put(self, key: UUID, data: bytes) -> None: ...
    async def read(self, key: UUID, size: int) -> bytes: ...
    async def delete(self, key: UUID) -> None: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root

    async def put(self, key: UUID, data: bytes) -> None:
        def write():
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with (self.root / key.hex).open("xb") as file:
                file.write(data)

        await asyncio.to_thread(write)

    async def read(self, key: UUID, size: int) -> bytes:
        def read():
            with (self.root / key.hex).open("rb") as file:
                return file.read(size + 1)

        return await asyncio.to_thread(read)

    async def delete(self, key: UUID) -> None:
        await asyncio.to_thread((self.root / key.hex).unlink, missing_ok=True)


class SupabaseStorage:
    def __init__(self, config: Settings, bucket: str):
        if not (config.SUPABASE_URL.startswith("https://") and config.SUPABASE_SERVICE_ROLE_KEY):
            raise ValueError("Missing private storage configuration")
        self.url = config.SUPABASE_URL.rstrip("/") + "/storage/v1/"
        self.bucket = bucket
        key = config.SUPABASE_SERVICE_ROLE_KEY
        self.headers = {"Authorization": f"Bearer {key}", "apikey": key}

    def client(self):
        return httpx.AsyncClient(base_url=self.url, headers=self.headers, timeout=20)

    async def private(self, client: httpx.AsyncClient):
        response = await client.get("bucket/" + self.bucket)
        response.raise_for_status()
        if response.json().get("public") is not False:
            raise ValueError("Private bucket required")

    async def put(self, key: UUID, data: bytes) -> None:
        async with self.client() as client:
            await self.private(client)
            response = await client.post(
                f"object/{self.bucket}/{key.hex}",
                content=data,
                headers={"Content-Type": "application/octet-stream", "x-upsert": "false"},
            )
            response.raise_for_status()

    async def read(self, key: UUID, size: int) -> bytes:
        async with self.client() as client:
            await self.private(client)
            async with client.stream(
                "GET", f"object/authenticated/{self.bucket}/{key.hex}"
            ) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > size:
                        raise ValueError("Invalid object size")
                    data.extend(chunk)
                return bytes(data)

    async def delete(self, key: UUID) -> None:
        async with self.client() as client:
            response = await client.request(
                "DELETE", f"object/{self.bucket}", json={"prefixes": [key.hex]}
            )
            response.raise_for_status()


def storage(config: Settings, source: Source) -> Storage:
    if not re.fullmatch(r"[\w-]{1,100}", source.bucket):
        raise ValueError("Invalid bucket")
    if source.backend == "local":
        return LocalStorage(config.LOCAL_STORAGE_PATH / source.bucket)
    if source.backend == "supabase":
        return SupabaseStorage(config, source.bucket)
    raise ValueError("Unknown storage backend")
