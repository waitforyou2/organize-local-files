#!/usr/bin/env python3
"""Download and save the skill's default embedding model for offline use."""

from __future__ import annotations

import argparse
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_MODEL_ID = "BAAI/bge-m3"
DEFAULT_OUTPUT = SKILL_DIR / "models" / "bge-m3"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download a sentence-transformers model into the skill directory.")
    parser.add_argument("--model", default=DEFAULT_MODEL_ID, help="Hugging Face model id to download.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Local output directory.")
    parser.add_argument("--device", default=None, help="Optional device, e.g. cpu or cuda.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise SystemExit(
            "Missing dependency: sentence-transformers\n"
            "Install with: python -m pip install -r scripts/requirements-embedding.txt"
        ) from exc

    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {args.model} ...")
    model = SentenceTransformer(args.model, device=args.device) if args.device else SentenceTransformer(args.model)
    model.save(str(output))
    print(f"Saved model to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
