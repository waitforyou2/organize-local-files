#!/usr/bin/env python3
"""Apply agent-generated Chinese cluster names to an existing report."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
SCAN_SCRIPT = SCRIPT_DIR / "scan_local_files.py"


def load_scan_module():
    spec = importlib.util.spec_from_file_location("scan_local_files", SCAN_SCRIPT)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Could not load {SCAN_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Apply cluster_names.json to files.json and regenerate report.html.")
    parser.add_argument("report_dir", help="Report directory containing files.json and cluster_names.json.")
    parser.add_argument("--names", default="", help="Optional path to cluster_names.json.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    scan = load_scan_module()
    report_dir = Path(args.report_dir).expanduser().resolve()
    files_path = report_dir / "files.json"
    names_path = Path(args.names).expanduser().resolve() if args.names else report_dir / "cluster_names.json"
    if not files_path.exists():
        raise SystemExit(f"Missing {files_path}")
    if not names_path.exists():
        raise SystemExit(f"Missing {names_path}")

    data = json.loads(files_path.read_text(encoding="utf-8"))
    names = json.loads(names_path.read_text(encoding="utf-8"))
    scan.apply_cluster_names(data["clusters"], names, data.get("parent_clusters", []))
    scan.sync_parent_labels(data.get("parent_clusters", []), data["clusters"], data["files"])
    duplicate_groups = data.get("duplicate_groups", [])
    duplicate_path = report_dir / "duplicate_groups.json"
    if duplicate_path.exists():
        duplicate_groups = json.loads(duplicate_path.read_text(encoding="utf-8")).get("groups", duplicate_groups)
    files_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    scan.write_html(
        data["files"],
        data["clusters"],
        report_dir / "report.html",
        data.get("cluster_method", ""),
        data.get("embedding_model"),
        data.get("cluster_selection", {}),
        duplicate_groups,
        data.get("parent_clusters", []),
    )
    print(f"Applied names from {names_path}")
    print(f"Updated report: {report_dir / 'report.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
