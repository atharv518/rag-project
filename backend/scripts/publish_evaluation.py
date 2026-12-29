"""Build a static, prompt-free dashboard from a complete synthetic comparison."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VARIANTS = (
    "semantic",
    "hybrid25",
    "keyword",
    "hybrid75",
    "rerank",
    "spelling",
    "expansion",
    "top3",
    "threshold",
    "size",
    "overlap",
    "hash",
)


def publish(directory: Path):
    runs = {}
    labels = None
    for name in VARIANTS:
        report = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
        cases = report["cases"]
        keys = [(r["id"], r["actor"], r["kind"], r["held"]) for r in cases]
        if report["variant"] != name or len(keys) != 64 or len(set(keys)) != 64:
            raise ValueError("Incomplete comparison")
        if labels is None:
            labels = keys
            corpus = report["corpus"]
            date = report["date"][:10]
        if keys != labels or corpus != report["corpus"]:
            raise ValueError("Mixed evaluation sets")
        if any(
            report[field] for field in ("forbidden", "missing", "failed_attempts", "provider_usd")
        ):
            raise ValueError("Review this run before publishing")
        if any(r["cited"] != r["supported"] for r in cases):
            raise ValueError("Unsupported citation")
        runs[name] = {
            "k": report["k"],
            "rows": [
                [
                    r["expected"],
                    r["hits"],
                    r["correct"],
                    r["refused"],
                    r["cited"],
                    r["input"],
                    r["output"],
                    *r["ms"],
                ]
                for r in cases
            ],
        }
    payload = {"date": date, "corpus": corpus, "labels": labels, "runs": runs}
    data = json.dumps(payload, separators=(",", ":")).replace("<", "\\u003c")
    output = ROOT / "frontend/public/evaluation-data.js"
    output.write_text("window.evaluation = " + data + "\n", encoding="utf-8")


if __name__ == "__main__":
    publish(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "sources/phase7-results")
