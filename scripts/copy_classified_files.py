#!/usr/bin/env python3
"""Copy files into category folders based on files.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path


INVALID_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Copy source files into an 智能分类 folder based on a scan report."
    )
    parser.add_argument("report_dir", help="Report directory containing files.json.")
    parser.add_argument(
        "--output",
        default="",
        help="Destination directory. Defaults to <report-dir>/智能分类.",
    )
    parser.add_argument(
        "--manifest",
        default="",
        help="Optional manifest path. Defaults to copy_manifest.json in the output directory.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the copy plan without creating directories or copying files.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite files already present at the planned destination.",
    )
    parser.add_argument(
        "--flat",
        action="store_true",
        help="Create only one category level instead of parent/category levels.",
    )
    parser.add_argument(
        "--preserve-source-folders",
        action="store_true",
        help="Keep each file's original relative parent folders inside its category folder.",
    )
    parser.add_argument(
        "--no-number-prefix",
        action="store_true",
        help="Do not prefix category folders with numeric ordering.",
    )
    return parser.parse_args()


def read_report(report_dir: Path) -> dict:
    files_path = report_dir / "files.json"
    if not files_path.exists():
        raise SystemExit(f"Missing {files_path}")
    return json.loads(files_path.read_text(encoding="utf-8"))


def sanitize_part(value: object, fallback: str, max_length: int = 80) -> str:
    text = str(value or "").strip()
    text = INVALID_PATH_CHARS.sub("_", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        text = fallback
    if text.upper() in RESERVED_WINDOWS_NAMES:
        text = f"{text}_"
    if len(text) > max_length:
        text = text[:max_length].rstrip(" .")
    return text or fallback


def category_label(item: dict | None, fallback: str) -> str:
    if not item:
        return fallback
    return (
        item.get("label_zh")
        or item.get("short_label")
        or item.get("label")
        or fallback
    )


def folder_name(label: str, number: int | None, width: int, use_prefix: bool) -> str:
    clean = sanitize_part(label, "未命名分类")
    if not use_prefix or number is None:
        return clean
    return f"{number:0{width}d}_{clean}"


def build_maps(data: dict) -> tuple[dict[str, dict], dict[str, dict], dict[str, str]]:
    clusters = {str(item.get("cluster")): item for item in data.get("clusters", [])}
    parents = {str(item.get("parent_cluster")): item for item in data.get("parent_clusters", [])}
    parent_by_cluster: dict[str, str] = {}
    for parent_id, parent in parents.items():
        for child_id in parent.get("child_clusters", []):
            parent_by_cluster[str(child_id)] = parent_id
    for cluster_id, cluster in clusters.items():
        parent_id = cluster.get("parent_cluster")
        if parent_id is not None:
            parent_by_cluster[cluster_id] = str(parent_id)
    return clusters, parents, parent_by_cluster


def record_sort_key(record: dict) -> tuple:
    return (
        int(record.get("parent_cluster") or 999999),
        int(record.get("cluster") or 999999),
        str(record.get("path", "")).lower(),
    )


def relative_source_parts(record: dict) -> list[str]:
    path_value = record.get("path")
    root_value = record.get("root")
    if not path_value or not root_value:
        return []
    try:
        source = Path(path_value).resolve()
        root = Path(root_value).resolve()
        parent = source.relative_to(root).parent
        return [sanitize_part(part, "source") for part in parent.parts]
    except Exception:
        return []


def planned_directory(
    record: dict,
    clusters: dict[str, dict],
    parents: dict[str, dict],
    parent_by_cluster: dict[str, str],
    output_dir: Path,
    use_parent_levels: bool,
    use_prefix: bool,
    preserve_source_folders: bool,
) -> Path:
    cluster_id = str(record.get("cluster", ""))
    cluster = clusters.get(cluster_id)
    cluster_label = category_label(cluster, f"类别{cluster_id or '未知'}")
    cluster_number = int(cluster_id) if cluster_id.isdigit() else None
    cluster_width = max(2, len(str(max([int(key) for key in clusters if key.isdigit()] or [1]))))

    parts: list[str] = []
    parent_id = str(record.get("parent_cluster") or parent_by_cluster.get(cluster_id) or "")
    if use_parent_levels and parent_id:
        parent = parents.get(parent_id)
        parent_label = category_label(parent, record.get("parent_label_zh") or f"大类{parent_id}")
        parent_number = int(parent_id) if parent_id.isdigit() else None
        parent_width = max(2, len(str(max([int(key) for key in parents if key.isdigit()] or [1]))))
        parts.append(folder_name(parent_label, parent_number, parent_width, use_prefix))

    parts.append(folder_name(cluster_label, cluster_number, cluster_width, use_prefix))
    if preserve_source_folders:
        parts.extend(relative_source_parts(record))

    destination = output_dir
    for part in parts:
        destination = destination / part
    return destination


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def same_content(left: Path, right: Path) -> bool:
    try:
        if left.stat().st_size != right.stat().st_size:
            return False
        return file_digest(left) == file_digest(right)
    except OSError:
        return False


def collision_key(directory: Path, filename: str) -> str:
    return f"{str(directory).lower()}::{filename.lower()}"


def destination_file(
    source: Path,
    directory: Path,
    record: dict,
    collision_counts: Counter,
    used_destinations: set[str],
    overwrite: bool,
) -> tuple[Path, str]:
    filename = sanitize_part(source.name, "unnamed-file", max_length=120)
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    key = collision_key(directory, filename)
    if collision_counts[key] > 1:
        filename = f"{stem}__{str(record.get('id', 'file'))[:8]}{suffix}"
    destination = directory / filename

    index = 2
    while str(destination).lower() in used_destinations:
        destination = directory / f"{Path(filename).stem}__{index}{Path(filename).suffix}"
        index += 1

    if destination.exists() and not overwrite:
        if same_content(source, destination):
            return destination, "exists"
        base = destination
        index = 2
        while destination.exists():
            destination = base.with_name(f"{base.stem}__{index}{base.suffix}")
            index += 1
        return destination, "renamed"

    return destination, "overwrite" if destination.exists() and overwrite else "copy"


def build_collision_counts(
    records: list[dict],
    clusters: dict[str, dict],
    parents: dict[str, dict],
    parent_by_cluster: dict[str, str],
    output_dir: Path,
    args: argparse.Namespace,
) -> Counter:
    counts: Counter = Counter()
    for record in records:
        path_value = record.get("path")
        if not path_value:
            continue
        source = Path(path_value)
        directory = planned_directory(
            record,
            clusters,
            parents,
            parent_by_cluster,
            output_dir,
            not args.flat,
            not args.no_number_prefix,
            args.preserve_source_folders,
        )
        counts[collision_key(directory, sanitize_part(source.name, "unnamed-file", max_length=120))] += 1
    return counts


def write_manifest(path: Path, manifest: dict, dry_run: bool) -> None:
    if dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    report_dir = Path(args.report_dir).expanduser().resolve()
    output_dir = Path(args.output).expanduser().resolve() if args.output else report_dir / "智能分类"
    data = read_report(report_dir)
    records = sorted(data.get("files", []), key=record_sort_key)
    clusters, parents, parent_by_cluster = build_maps(data)
    collision_counts = build_collision_counts(records, clusters, parents, parent_by_cluster, output_dir, args)
    manifest_path = (
        Path(args.manifest).expanduser().resolve()
        if args.manifest
        else (report_dir / "copy_manifest.dry-run.json" if args.dry_run else output_dir / "copy_manifest.json")
    )

    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "source_report": str(report_dir / "files.json"),
        "output_dir": str(output_dir),
        "dry_run": args.dry_run,
        "overwrite": args.overwrite,
        "flat": args.flat,
        "preserve_source_folders": args.preserve_source_folders,
        "summary": {"planned": 0, "copied": 0, "exists": 0, "missing": 0, "errors": 0},
        "items": [],
    }
    used_destinations: set[str] = set()

    if not args.dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)

    for record in records:
        source_value = record.get("path")
        if not source_value:
            manifest["summary"]["errors"] += 1
            manifest["items"].append({"status": "error", "reason": "missing path in record", "record": record})
            continue

        source = Path(source_value)
        directory = planned_directory(
            record,
            clusters,
            parents,
            parent_by_cluster,
            output_dir,
            not args.flat,
            not args.no_number_prefix,
            args.preserve_source_folders,
        )
        if not source.exists():
            manifest["summary"]["missing"] += 1
            manifest["items"].append({
                "status": "missing",
                "source": str(source),
                "cluster": record.get("cluster"),
                "parent_cluster": record.get("parent_cluster"),
            })
            continue

        destination, action = destination_file(
            source,
            directory,
            record,
            collision_counts,
            used_destinations,
            args.overwrite,
        )
        used_destinations.add(str(destination).lower())
        item = {
            "status": "planned" if args.dry_run else action,
            "source": str(source),
            "destination": str(destination),
            "parent_cluster": record.get("parent_cluster"),
            "parent_label_zh": record.get("parent_label_zh"),
            "cluster": record.get("cluster"),
            "confidence": record.get("confidence"),
            "confidence_zh": record.get("confidence_zh"),
        }

        if args.dry_run:
            manifest["summary"]["planned"] += 1
            manifest["items"].append(item)
            continue

        try:
            if action == "exists":
                manifest["summary"]["exists"] += 1
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                manifest["summary"]["copied"] += 1
            manifest["items"].append(item)
        except OSError as exc:
            manifest["summary"]["errors"] += 1
            item["status"] = "error"
            item["reason"] = str(exc)
            manifest["items"].append(item)

    write_manifest(manifest_path, manifest, args.dry_run)
    summary = manifest["summary"]
    print(f"输出目录: {output_dir}")
    print(f"复制清单: {manifest_path}")
    if args.dry_run:
        print(f"预演完成: 计划复制 {summary['planned']} 个文件，缺失 {summary['missing']} 个，错误 {summary['errors']} 个。")
    else:
        print(
            "复制完成: "
            f"新增 {summary['copied']} 个，已存在 {summary['exists']} 个，"
            f"缺失 {summary['missing']} 个，错误 {summary['errors']} 个。"
        )
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
