"""Fetch the pinned, data-only semantic model at build time."""

import hashlib
from pathlib import Path
from urllib.request import urlopen

REVISION = "bf8b056651a2c21b8d2565580b8569da283cab23"
DESTINATION = Path(__file__).resolve().parents[1] / ".models" / "potion-base-8M"


CHECKSUMS = {
    "config.json": "2a6ac0e9aaa356a68a5688070db78fc3a464fefe85d2f06a1905ce3718687553",
    "tokenizer.json": "e67e803f624fb4d67dea1c730d06e1067e1b14d830e2c2202569e3ef0f70bb50",
    "model.safetensors": "f65d0f325faadc1e121c319e2faa41170d3fa07d8c89abd48ca5358d9a223de2",
}

if __name__ == "__main__":
    DESTINATION.mkdir(exist_ok=True, parents=True)
    for name, checksum in CHECKSUMS.items():
        url = f"https://huggingface.co/minishlab/potion-base-8M/resolve/{REVISION}/{name}"
        with urlopen(url, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != checksum:
            raise ValueError(f"Invalid model file: {name}")
        (DESTINATION / name).write_bytes(data)
        print(name, len(data))
