#!/usr/bin/env python3
"""Scan local folders and generate a non-destructive classification report."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import zipfile
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable


SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-m3"
DEFAULT_EMBEDDING_MODEL_DIR = SKILL_DIR / "models" / "bge-m3"
TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".html", ".htm",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".css", ".scss", ".java", ".kt", ".go",
    ".rs", ".c", ".h", ".cpp", ".hpp", ".cs", ".php", ".rb", ".sh", ".ps1",
    ".yaml", ".yml", ".toml", ".ini", ".log", ".sql",
}
OFFICE_EXTS = {".docx", ".xlsx", ".pptx"}
PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg"}
DEFAULT_EXTS = TEXT_EXTS | OFFICE_EXTS | PDF_EXTS | IMAGE_EXTS
SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", ".venv", "venv", "__pycache__", ".cache",
    "$recycle.bin", "system volume information",
}
PARENT_TOPICS = [
    {
        "key": "work_project",
        "label": "Work Projects",
        "label_zh": "工作项目",
        "keywords": {
            "client", "customer", "meeting", "project", "implementation", "requirements", "quotation",
            "contract", "crm", "scope", "delivery", "milestone", "support", "acceptance", "客户", "项目",
            "会议", "需求", "报价", "合同", "实施", "交付",
        },
    },
    {
        "key": "finance",
        "label": "Finance Records",
        "label_zh": "财务票据",
        "keywords": {
            "invoice", "reimbursement", "payment", "tax", "receipt", "finance", "accounting",
            "bank", "statement", "salary", "rent", "voucher", "expense", "hotel", "transport",
            "报销", "发票", "付款", "税务", "财务", "流水", "凭证", "金额", "差旅", "住宿", "餐饮",
        },
    },
    {
        "key": "study_research",
        "label": "Study And Research",
        "label_zh": "学习研究",
        "keywords": {
            "rag", "embedding", "vector", "retrieval", "rerank", "database", "knowledge",
            "sqlite", "index", "model", "ai", "notes", "study", "python", "chunking", "metadata",
            "向量", "检索", "知识库", "模型", "学习", "笔记", "索引", "重排序", "增量",
        },
    },
    {
        "key": "identity",
        "label": "Identity Documents",
        "label_zh": "身份凭证",
        "keywords": {
            "passport", "identity", "id", "card", "credential", "personal", "document",
            "scan", "证件", "身份证", "护照", "身份", "扫描", "签证",
        },
    },
    {
        "key": "travel_life",
        "label": "Travel And Life",
        "label_zh": "旅行生活",
        "keywords": {
            "travel", "budget", "itinerary", "hotel", "transport", "booking", "family",
            "osaka", "kyoto", "nara", "kansai", "旅行", "预算", "行程", "酒店", "交通",
        },
    },
    {
        "key": "code_tools",
        "label": "Code And Tools",
        "label_zh": "代码工具",
        "keywords": {
            "python", "scanner", "scan_files", "path", "rglob", "function", "script", "code",
            "local_file", "文件扫描", "脚本", "代码", "工具",
        },
    },
]
REVIEW_PARENT_KEY = "mixed_review"
TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]{2,}", re.UNICODE)
STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "into", "file", "files",
    "local", "folder", "folders", "users", "user", "code", "data", "temp", "tmp",
}
CONFIDENCE_ZH = {
    "high": "高",
    "medium": "中",
    "low": "低",
}
REASON_ZH = {
    "strong topic match": "主题匹配强，和其他类别区分明显",
    "reasonable topic match": "主题匹配较合理",
    "weak or ambiguous topic match": "主题匹配弱或容易混淆",
    "strong but close to another topic": "匹配分较高，但和另一个类别很接近",
}
METHOD_ZH = {
    "hybrid-embedding": "混合语义聚类",
    "tfidf": "关键词基线聚类",
    "review": "待人工复查",
}
EXTRACTION_ZH = {
    "text": "文本",
    "office-xml": "Office 文本",
    "pdf-heuristic": "PDF 粗提取",
    "pdf-pypdf": "PDF 文本",
    "pdf-empty": "PDF 未提取到文字",
    "docx-python-docx": "Word 文本",
    "docx-empty": "Word 未提取到文字",
    "xlsx-openpyxl": "Excel 文本",
    "xlsx-empty": "Excel 未提取到文字",
    "pptx-python-pptx": "PPT 文本",
    "pptx-empty": "PPT 未提取到文字",
    "image-metadata": "图片元数据",
    "image-ocr": "图片 OCR",
    "image-ocr-empty": "图片 OCR 未识别到文字",
    "image-too-large": "图片过大未 OCR",
    "metadata-only": "仅元数据",
    "too-large": "文件过大未提取",
    "read-error": "读取失败",
    "stat-error": "读取属性失败",
}


def zh_confidence(value: str) -> str:
    return CONFIDENCE_ZH.get(value, value or "")


def zh_reason(value: str) -> str:
    if value.startswith("mixed/review: "):
        tail = value.replace("mixed/review: ", "", 1)
        return "已放入待复查：" + REASON_ZH.get(tail, tail)
    return REASON_ZH.get(value, value or "")


def zh_method(value: str) -> str:
    return METHOD_ZH.get(value, value or "")


def zh_extraction(value: str) -> str:
    return EXTRACTION_ZH.get(value, value or "")


def relative_display_path(path_value: str, root_value: str) -> str:
    try:
        if root_value:
            return str(Path(path_value).resolve().relative_to(Path(root_value).resolve()))
    except (OSError, ValueError):
        pass
    return path_value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan folders and group local files into possible knowledge-base categories."
    )
    parser.add_argument("folders", nargs="+", help="Folders to scan.")
    parser.add_argument("--output", default="./file-inventory-report", help="Output directory.")
    parser.add_argument("--include-ext", nargs="*", default=None, help="Extensions to include, e.g. .pdf .docx .md")
    parser.add_argument("--max-files", type=int, default=5000, help="Maximum files to index.")
    parser.add_argument("--max-size-mb", type=float, default=50, help="Skip content extraction above this size.")
    parser.add_argument("--sample-chars", type=int, default=12000, help="Maximum extracted characters per file.")
    parser.add_argument("--clusters", default="auto", help="Number of clusters, or 'auto'.")
    parser.add_argument("--auto-min-clusters", type=int, default=0, help="Minimum K for automatic cluster selection.")
    parser.add_argument("--auto-max-clusters", type=int, default=0, help="Maximum K for automatic cluster selection.")
    parser.add_argument("--no-content", action="store_true", help="Use metadata only.")
    parser.add_argument("--cluster-method", choices=("embedding", "tfidf"), default="embedding", help="Clustering method.")
    parser.add_argument("--embedding-model", default="", help="Optional sentence-transformers model name/path. Defaults to the skill model.")
    parser.add_argument("--model-dir", default=str(DEFAULT_EMBEDDING_MODEL_DIR), help="Local directory for the default embedding model.")
    parser.add_argument("--no-auto-download-model", action="store_true", help="Do not download the default model if missing.")
    parser.add_argument("--embedding-device", default=None, help="Optional device for sentence-transformers, e.g. cpu or cuda.")
    parser.add_argument("--embedding-batch-size", type=int, default=32, help="Batch size for embedding generation.")
    parser.add_argument("--semantic-weight", type=float, default=0.72, help="Hybrid clustering weight for embedding similarity.")
    parser.add_argument("--filename-weight", type=float, default=0.14, help="Hybrid clustering weight for file-name token similarity.")
    parser.add_argument("--folder-weight", type=float, default=0.06, help="Hybrid clustering weight for relative-folder token similarity.")
    parser.add_argument("--extension-weight", type=float, default=0.04, help="Hybrid clustering weight for extension similarity.")
    parser.add_argument("--content-keyword-weight", type=float, default=0.04, help="Hybrid clustering weight for content keyword similarity.")
    parser.add_argument("--small-cluster-size", type=int, default=4, help="Maximum cluster size considered for item-level refinement.")
    parser.add_argument("--refine-margin", type=float, default=0.10, help="Minimum lexical score margin required to move an item out of a small cluster.")
    parser.add_argument("--no-small-cluster-refine", action="store_true", help="Disable item-level reassignment from small mixed clusters.")
    parser.add_argument("--no-mixed-review", action="store_true", help="Disable Mixed / Review reassignment for low-confidence files.")
    parser.add_argument("--low-confidence-score", type=float, default=0.48, help="Score below this is low confidence.")
    parser.add_argument("--low-confidence-margin", type=float, default=0.035, help="Best-vs-second margin below this is low confidence.")
    parser.add_argument("--high-confidence-score", type=float, default=0.62, help="Score at or above this can be high confidence.")
    parser.add_argument("--high-confidence-margin", type=float, default=0.08, help="Best-vs-second margin at or above this can be high confidence.")
    parser.add_argument("--no-duplicate-detect", action="store_true", help="Disable exact and near-duplicate detection.")
    parser.add_argument("--hash-max-size-mb", type=float, default=100, help="Maximum file size for exact byte hashing.")
    parser.add_argument("--name-duplicate-threshold", type=float, default=0.88, help="Filename similarity threshold for near duplicates.")
    parser.add_argument("--embedding-duplicate-threshold", type=float, default=0.93, help="Embedding cosine threshold for semantic near duplicates.")
    parser.add_argument("--simhash-distance", type=int, default=6, help="Maximum simhash Hamming distance for text near duplicates.")
    parser.add_argument("--ocr-images", action="store_true", help="Run local RapidOCR on image files.")
    parser.add_argument("--ocr-max-size-mb", type=float, default=12, help="Skip OCR above this image size.")
    parser.add_argument("--basic-extractors", action="store_true", help="Use lightweight built-in Office/PDF extraction instead of optional libraries.")
    parser.add_argument("--hierarchy-depth", type=int, default=2, choices=(1, 2), help="Report hierarchy depth. 1 = flat clusters, 2 = default parent/child topic groups.")
    parser.add_argument("--child-clusters-per-parent", default="auto", help="Fine cluster count inside each parent topic, or 'auto'.")
    parser.add_argument("--parent-topics", default="", help="Optional JSON file that overrides built-in parent topic definitions.")
    parser.add_argument("--parent-clusters", default="", help=argparse.SUPPRESS)
    return parser.parse_args()


def normalize_exts(values: Iterable[str] | None) -> set[str]:
    if not values:
        return DEFAULT_EXTS
    return {v.lower() if v.startswith(".") else f".{v.lower()}" for v in values}


def iter_files(roots: list[Path], include_exts: set[str], max_files: int) -> Iterable[Path]:
    count = 0
    for root in roots:
        if not root.exists():
            print(f"[warn] Missing folder: {root}", file=sys.stderr)
            continue
        for current, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
            for name in files:
                path = Path(current) / name
                if path.suffix.lower() not in include_exts:
                    continue
                yield path
                count += 1
                if count >= max_files:
                    return


def read_text_file(path: Path, limit: int) -> str:
    data = path.read_bytes()[: limit * 4]
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return data.decode(encoding, errors="ignore")[:limit]
        except LookupError:
            continue
    return data.decode("utf-8", errors="ignore")[:limit]


def strip_xml(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def read_office_xml(path: Path, limit: int) -> str:
    parts: list[str] = []
    wanted = {
        ".docx": ("word/document.xml",),
        ".xlsx": ("xl/sharedStrings.xml",),
        ".pptx": ("ppt/slides/",),
    }[path.suffix.lower()]
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            for name in names:
                if not any(name.startswith(prefix) for prefix in wanted):
                    continue
                if not name.endswith(".xml"):
                    continue
                try:
                    parts.append(strip_xml(zf.read(name).decode("utf-8", errors="ignore")))
                except (KeyError, RuntimeError, zipfile.BadZipFile):
                    continue
                if sum(len(p) for p in parts) >= limit:
                    break
    except (OSError, zipfile.BadZipFile):
        return ""
    return " ".join(parts)[:limit]


def read_pdf_heuristic(path: Path, limit: int) -> str:
    try:
        data = path.read_bytes()[: min(path.stat().st_size, limit * 10)]
    except OSError:
        return ""
    text = data.decode("latin-1", errors="ignore")
    chunks = re.findall(r"\(([^()]{3,})\)", text)
    if chunks:
        return strip_xml(" ".join(chunks))[:limit]
    return re.sub(r"\s+", " ", text)[:limit]


def read_pdf_text(path: Path, limit: int, basic: bool) -> tuple[str, str]:
    if basic:
        return read_pdf_heuristic(path, limit), "pdf-heuristic"
    try:
        from pypdf import PdfReader
    except ImportError:
        return read_pdf_heuristic(path, limit), "pdf-heuristic"
    try:
        reader = PdfReader(str(path))
        parts = []
        for page in reader.pages[:20]:
            parts.append(page.extract_text() or "")
            if sum(len(part) for part in parts) >= limit:
                break
        text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        return text[:limit], "pdf-pypdf" if text else "pdf-empty"
    except Exception:
        return read_pdf_heuristic(path, limit), "pdf-heuristic"


def read_docx_text(path: Path, limit: int, basic: bool) -> tuple[str, str]:
    if basic:
        return read_office_xml(path, limit), "office-xml"
    try:
        from docx import Document
    except ImportError:
        return read_office_xml(path, limit), "office-xml"
    try:
        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs if p.text]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text for cell in row.cells if cell.text))
        text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        return text[:limit], "docx-python-docx" if text else "docx-empty"
    except Exception:
        return read_office_xml(path, limit), "office-xml"


def read_xlsx_text(path: Path, limit: int, basic: bool) -> tuple[str, str]:
    if basic:
        return read_office_xml(path, limit), "office-xml"
    try:
        from openpyxl import load_workbook
    except ImportError:
        return read_office_xml(path, limit), "office-xml"
    try:
        wb = load_workbook(str(path), read_only=True, data_only=True)
        parts = []
        for sheet in wb.worksheets[:8]:
            parts.append(f"Sheet: {sheet.title}")
            for row in sheet.iter_rows(max_row=30, values_only=True):
                values = [str(value) for value in row if value is not None]
                if values:
                    parts.append(" | ".join(values))
                if sum(len(part) for part in parts) >= limit:
                    break
        text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        return text[:limit], "xlsx-openpyxl" if text else "xlsx-empty"
    except Exception:
        return read_office_xml(path, limit), "office-xml"


def read_pptx_text(path: Path, limit: int, basic: bool) -> tuple[str, str]:
    if basic:
        return read_office_xml(path, limit), "office-xml"
    try:
        from pptx import Presentation
    except ImportError:
        return read_office_xml(path, limit), "office-xml"
    try:
        prs = Presentation(str(path))
        parts = []
        for slide_index, slide in enumerate(prs.slides, 1):
            if slide_index > 30:
                break
            parts.append(f"Slide {slide_index}")
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text:
                    parts.append(shape.text)
            if sum(len(part) for part in parts) >= limit:
                break
        text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        return text[:limit], "pptx-python-pptx" if text else "pptx-empty"
    except Exception:
        return read_office_xml(path, limit), "office-xml"


_OCR_ENGINE = None


def get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise SystemExit(
            "Image OCR requires rapidocr-onnxruntime. Install it with:\n"
            "  python -m pip install rapidocr-onnxruntime"
        ) from exc
    _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def read_image_ocr(path: Path, limit: int) -> str:
    engine = get_ocr_engine()
    try:
        result, _ = engine(str(path))
    except Exception as exc:
        print(f"[warn] OCR failed for {path}: {exc}", file=sys.stderr)
        return ""
    if not result:
        return ""
    texts = []
    for item in result:
        if len(item) >= 2 and item[1]:
            texts.append(str(item[1]))
    return " ".join(texts)[:limit]


def extract_text(
    path: Path,
    sample_chars: int,
    max_size_mb: float,
    no_content: bool,
    ocr_images: bool,
    ocr_max_size_mb: float,
    basic_extractors: bool,
) -> tuple[str, str]:
    if no_content:
        return "", "metadata-only"
    try:
        size = path.stat().st_size
    except OSError:
        return "", "stat-error"
    if size > max_size_mb * 1024 * 1024:
        return "", "too-large"
    ext = path.suffix.lower()
    try:
        if ext in TEXT_EXTS:
            return read_text_file(path, sample_chars), "text"
        if ext == ".docx":
            return read_docx_text(path, sample_chars, basic_extractors)
        if ext == ".xlsx":
            return read_xlsx_text(path, sample_chars, basic_extractors)
        if ext == ".pptx":
            return read_pptx_text(path, sample_chars, basic_extractors)
        if ext in PDF_EXTS:
            return read_pdf_text(path, sample_chars, basic_extractors)
        if ext in IMAGE_EXTS:
            if ocr_images:
                if size > ocr_max_size_mb * 1024 * 1024:
                    return "", "image-too-large"
                text = read_image_ocr(path, sample_chars)
                return text, "image-ocr" if text else "image-ocr-empty"
            return "", "image-metadata"
    except OSError:
        return "", "read-error"
    return "", "metadata-only"


def tokenize(text: str) -> list[str]:
    tokens = [t.lower() for t in TOKEN_RE.findall(text)]
    return [t for t in tokens if not t.isdigit() and t not in STOPWORDS]


def normalized_name(value: str) -> str:
    text = value.lower()
    text = re.sub(r"\b(copy|副本|final|final版|v\d+|version\d+|修订|修改|new|old)\b", " ", text)
    text = re.sub(r"[-_()\[\]{}.,]+", " ", text)
    return " ".join(tokenize(text))


def content_sha256(path: Path, max_size_mb: float) -> str:
    try:
        if path.stat().st_size > max_size_mb * 1024 * 1024:
            return ""
        digest = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return ""


def token_simhash(tokens: list[str]) -> int | None:
    if not tokens:
        return None
    weights = Counter(tokens)
    bits = [0] * 64
    for token, weight in weights.items():
        value = int(hashlib.blake2b(token.encode("utf-8", "ignore"), digest_size=8).hexdigest(), 16)
        for i in range(64):
            bits[i] += weight if value & (1 << i) else -weight
    result = 0
    for i, score in enumerate(bits):
        if score >= 0:
            result |= 1 << i
    return result


def hamming_distance(a: int | None, b: int | None) -> int:
    if a is None or b is None:
        return 65
    return (a ^ b).bit_count()


def file_record(path: Path, roots: list[Path], args: argparse.Namespace) -> dict:
    stat = path.stat()
    root_name = ""
    relative_parent = Path()
    for root in roots:
        try:
            relative_parent = path.parent.relative_to(root)
            root_name = str(root)
            break
        except ValueError:
            continue
    text, extraction = extract_text(
        path,
        args.sample_chars,
        args.max_size_mb,
        args.no_content,
        args.ocr_images,
        args.ocr_max_size_mb,
        args.basic_extractors,
    )
    parent_parts = relative_parent.parts if root_name else path.parent.parts[-2:]
    parent_names = " ".join(part for part in parent_parts if part not in (".", ""))
    name_tokens = tokenize(path.stem)
    folder_tokens = tokenize(parent_names)
    content_tokens = tokenize(text)
    signal = " ".join([path.stem, path.suffix, parent_names, text])
    semantic_text = "\n".join([
        f"File name: {path.stem}",
        f"Extension: {path.suffix.lower()}",
        f"Folder: {parent_names}",
        f"Content sample: {text[: args.sample_chars]}",
    ])
    digest = hashlib.sha1(f"{path}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8", "ignore")).hexdigest()[:16]
    return {
        "id": digest,
        "path": str(path),
        "name": path.name,
        "folder": str(path.parent),
        "root": root_name,
        "extension": path.suffix.lower(),
        "size_bytes": stat.st_size,
        "modified_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
        "extraction": extraction,
        "text_sample": text[: args.sample_chars],
        "semantic_text": semantic_text,
        "name_tokens": name_tokens,
        "folder_tokens": folder_tokens,
        "content_tokens": content_tokens,
        "normalized_name": normalized_name(path.stem),
        "content_hash": content_sha256(path, args.hash_max_size_mb),
        "simhash": token_simhash(content_tokens),
        "tokens": tokenize(signal),
    }


def build_vectors(records: list[dict]) -> tuple[list[dict[str, float]], Counter]:
    df: Counter = Counter()
    term_counts = []
    for rec in records:
        counts = Counter(rec["tokens"])
        term_counts.append(counts)
        df.update(counts.keys())
    n = max(len(records), 1)
    vectors: list[dict[str, float]] = []
    for counts in term_counts:
        total = sum(counts.values()) or 1
        vec = {}
        for term, count in counts.items():
            idf = math.log((1 + n) / (1 + df[term])) + 1
            vec[term] = (count / total) * idf
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1
        vectors.append({k: v / norm for k, v in vec.items()})
    return vectors, df


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(k, 0.0) for k, v in a.items())


def add_vec(a: dict[str, float], b: dict[str, float]) -> dict[str, float]:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0.0) + v
    return out


def normalize(vec: dict[str, float]) -> dict[str, float]:
    norm = math.sqrt(sum(v * v for v in vec.values())) or 1
    return {k: v / norm for k, v in vec.items()}


def dense_cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def normalize_dense(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1
    return [v / norm for v in vec]


def mean_dense(vectors: list[list[float]]) -> list[float]:
    if not vectors:
        return []
    dim = len(vectors[0])
    sums = [0.0] * dim
    for vec in vectors:
        for i, value in enumerate(vec):
            sums[i] += value
    return normalize_dense([value / len(vectors) for value in sums])


def counter_cosine(tokens: list[str], profile: Counter) -> float:
    if not tokens or not profile:
        return 0.0
    counts = Counter(tokens)
    dot = sum(value * profile.get(term, 0) for term, value in counts.items())
    left = math.sqrt(sum(value * value for value in counts.values())) or 1
    right = math.sqrt(sum(value * value for value in profile.values())) or 1
    return dot / (left * right)


def extension_similarity(extension: str, profile: Counter) -> float:
    if not extension or not profile:
        return 0.0
    total = sum(profile.values()) or 1
    return profile.get(extension, 0) / total


def normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    clean = {name: max(0.0, value) for name, value in weights.items()}
    total = sum(clean.values()) or 1.0
    return {name: value / total for name, value in clean.items()}


def build_cluster_profiles(records: list[dict], assignments: list[int], k: int) -> list[dict]:
    profiles = []
    for cluster_id in range(k):
        indexes = [i for i, value in enumerate(assignments) if value == cluster_id]
        name_terms: Counter = Counter()
        folder_terms: Counter = Counter()
        content_terms: Counter = Counter()
        extensions: Counter = Counter()
        for i in indexes:
            name_terms.update(records[i].get("name_tokens", []))
            folder_terms.update(records[i].get("folder_tokens", []))
            content_terms.update(records[i].get("content_tokens", []))
            extensions.update([records[i].get("extension") or "(none)"])
        profiles.append({
            "name": name_terms,
            "folder": folder_terms,
            "content": Counter(dict(content_terms.most_common(80))),
            "extension": extensions,
        })
    return profiles


def build_profile_for_indexes(records: list[dict], indexes: list[int]) -> dict:
    name_terms: Counter = Counter()
    folder_terms: Counter = Counter()
    content_terms: Counter = Counter()
    extensions: Counter = Counter()
    for i in indexes:
        name_terms.update(records[i].get("name_tokens", []))
        folder_terms.update(records[i].get("folder_tokens", []))
        content_terms.update(records[i].get("content_tokens", []))
        extensions.update([records[i].get("extension") or "(none)"])
    return {
        "name": name_terms,
        "folder": folder_terms,
        "content": Counter(dict(content_terms.most_common(80))),
        "extension": extensions,
    }


def lexical_topic_similarity(record: dict, profile: dict) -> float:
    return (
        0.45 * counter_cosine(record.get("content_tokens", []), profile["content"])
        + 0.40 * counter_cosine(record.get("name_tokens", []), profile["name"])
        + 0.10 * extension_similarity(record.get("extension", ""), profile["extension"])
        + 0.05 * counter_cosine(record.get("folder_tokens", []), profile["folder"])
    )


def refine_small_cluster_assignments(
    records: list[dict],
    assignments: list[int],
    k: int,
    max_small_size: int,
    margin: float,
) -> list[int]:
    if max_small_size <= 0:
        return assignments
    refined = list(assignments)
    cluster_indexes = {cluster_id: [i for i, value in enumerate(assignments) if value == cluster_id] for cluster_id in range(k)}
    profiles = build_cluster_profiles(records, assignments, k)
    for cluster_id, indexes in cluster_indexes.items():
        if not indexes or len(indexes) > max_small_size:
            continue
        for i in indexes:
            current_peers = [j for j in indexes if j != i]
            current_profile = build_profile_for_indexes(records, current_peers) if current_peers else profiles[cluster_id]
            current_score = lexical_topic_similarity(records[i], current_profile)
            candidates = [
                (other_id, lexical_topic_similarity(records[i], profile))
                for other_id, profile in enumerate(profiles)
                if other_id != cluster_id and cluster_indexes.get(other_id)
            ]
            if not candidates:
                continue
            best_id, best_score = max(candidates, key=lambda item: item[1])
            if best_score >= 0.30 and best_score >= current_score + margin:
                refined[i] = best_id
    return refined


def single_record_profiles(records: list[dict], seeds: list[int]) -> list[dict]:
    assignments = list(range(len(seeds)))
    return build_cluster_profiles([records[i] for i in seeds], assignments, len(seeds))


def hybrid_similarity(
    record: dict,
    vector: list[float],
    centroid: list[float],
    profile: dict,
    weights: dict[str, float],
) -> float:
    return (
        weights["semantic"] * dense_cosine(vector, centroid)
        + weights["filename"] * counter_cosine(record.get("name_tokens", []), profile["name"])
        + weights["folder"] * counter_cosine(record.get("folder_tokens", []), profile["folder"])
        + weights["extension"] * extension_similarity(record.get("extension", ""), profile["extension"])
        + weights["content_keyword"] * counter_cosine(record.get("content_tokens", []), profile["content"])
    )


def score_against_clusters(
    records: list[dict],
    vectors: list[list[float]],
    assignments: list[int],
    k: int,
    weights: dict[str, float],
) -> tuple[list[dict], list[list[float]], list[dict]]:
    grouped_indexes = [[] for _ in range(k)]
    grouped = [[] for _ in range(k)]
    for i, (assignment, vec) in enumerate(zip(assignments, vectors)):
        if 0 <= assignment < k:
            grouped_indexes[assignment].append(i)
            grouped[assignment].append(vec)
    centroids = [mean_dense(group) if group else [] for group in grouped]
    profiles = build_cluster_profiles(records, assignments, k)
    score_rows: list[dict] = []
    for i, vec in enumerate(vectors):
        scores = []
        for cluster_id in range(k):
            centroid = centroids[cluster_id]
            profile = profiles[cluster_id]
            if assignments[i] == cluster_id:
                peer_indexes = [j for j in grouped_indexes[cluster_id] if j != i]
                if not peer_indexes:
                    scores.append(0.0)
                    continue
                centroid = mean_dense([vectors[j] for j in peer_indexes])
                profile = build_profile_for_indexes(records, peer_indexes)
            if not centroid:
                scores.append(float("-inf"))
                continue
            scores.append(hybrid_similarity(records[i], vec, centroid, profile, weights))
        ranked = sorted(range(k), key=lambda cluster_id: scores[cluster_id], reverse=True)
        best = ranked[0] if ranked else -1
        second = ranked[1] if len(ranked) > 1 else -1
        best_score = scores[best] if best >= 0 else 0.0
        second_score = scores[second] if second >= 0 else 0.0
        score_rows.append({
            "best_cluster": best,
            "second_cluster": second,
            "best_score": best_score,
            "second_score": second_score,
            "margin": best_score - second_score,
            "assigned_score": scores[assignments[i]] if 0 <= assignments[i] < k else 0.0,
        })
    return score_rows, centroids, profiles


def confidence_label(score: float, margin: float, args: argparse.Namespace) -> tuple[str, str]:
    if score >= args.high_confidence_score and margin >= args.high_confidence_margin:
        return "high", "strong topic match"
    if score < args.low_confidence_score or (score < args.high_confidence_score and margin < args.low_confidence_margin):
        return "low", "weak or ambiguous topic match"
    if margin < args.low_confidence_margin:
        return "medium", "strong but close to another topic"
    return "medium", "reasonable topic match"


def assign_confidence(records: list[dict], score_rows: list[dict], args: argparse.Namespace) -> None:
    for rec, row in zip(records, score_rows):
        score = row.get("assigned_score", row.get("best_score", 0.0))
        confidence, reason = confidence_label(score, row.get("margin", 0.0), args)
        rec["confidence"] = confidence
        rec["confidence_zh"] = zh_confidence(confidence)
        rec["confidence_score"] = round(score, 4)
        rec["confidence_margin"] = round(row.get("margin", 0.0), 4)
        rec["review_reason"] = reason
        rec["review_reason_zh"] = zh_reason(reason)
        rec["second_best_cluster"] = row.get("second_cluster", -1) + 1 if row.get("second_cluster", -1) >= 0 else None


def cluster_quality(assignments: list[int], score_rows: list[dict], k: int) -> float:
    if not assignments:
        return 0.0
    avg_score = sum(row["assigned_score"] for row in score_rows) / len(score_rows)
    avg_margin = sum(max(0.0, row["margin"]) for row in score_rows) / len(score_rows)
    counts = Counter(assignments)
    tiny_ratio = sum(count for count in counts.values() if count <= 1) / len(assignments)
    small_ratio = sum(count for count in counts.values() if count <= 2) / len(assignments)
    max_cluster_ratio = max(counts.values()) / len(assignments)
    empty_penalty = (k - len(counts)) / max(k, 1)
    balance = len(counts) / max(k, 1)
    granularity_bonus = 0.03 * math.log(max(k, 2))
    return (
        avg_score
        + 0.65 * avg_margin
        + 0.05 * balance
        + granularity_bonus
        - 0.22 * tiny_ratio
        - 0.10 * small_ratio
        - 0.30 * max_cluster_ratio
        - 0.25 * empty_penalty
    )


def apply_mixed_review(
    records: list[dict],
    assignments: list[int],
    score_rows: list[dict],
    k: int,
    args: argparse.Namespace,
) -> tuple[list[int], bool]:
    if args.no_mixed_review:
        assign_confidence(records, score_rows, args)
        return assignments, False
    refined = list(assignments)
    moved = False
    for i, row in enumerate(score_rows):
        score = row.get("assigned_score", 0.0)
        margin = row.get("margin", 0.0)
        confidence, reason = confidence_label(score, margin, args)
        if confidence == "low":
            refined[i] = k
            records[i]["confidence"] = "low"
            records[i]["confidence_zh"] = zh_confidence("low")
            records[i]["confidence_score"] = round(score, 4)
            records[i]["confidence_margin"] = round(margin, 4)
            records[i]["review_reason"] = "mixed/review: " + reason
            records[i]["review_reason_zh"] = zh_reason("mixed/review: " + reason)
            records[i]["second_best_cluster"] = row.get("second_cluster", -1) + 1 if row.get("second_cluster", -1) >= 0 else None
            moved = True
        else:
            records[i]["confidence"] = confidence
            records[i]["confidence_zh"] = zh_confidence(confidence)
            records[i]["confidence_score"] = round(score, 4)
            records[i]["confidence_margin"] = round(margin, 4)
            records[i]["review_reason"] = reason
            records[i]["review_reason_zh"] = zh_reason(reason)
            records[i]["second_best_cluster"] = row.get("second_cluster", -1) + 1 if row.get("second_cluster", -1) >= 0 else None
    return refined, moved


def parse_cluster_request(value: str) -> int | None:
    if str(value).lower() == "auto":
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise SystemExit("--clusters must be an integer or 'auto'.") from exc
    return max(0, parsed)


def parse_count_request(value: str, option_name: str) -> int | None:
    if str(value).lower() == "auto":
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise SystemExit(f"{option_name} must be an integer or 'auto'.") from exc
    return max(0, parsed)


def normalize_parent_topics(raw_topics: list[dict]) -> list[dict]:
    topics = []
    for index, topic in enumerate(raw_topics, 1):
        key = str(topic.get("key") or f"topic_{index}").strip()
        if not key:
            continue
        keywords = topic.get("keywords", [])
        if isinstance(keywords, str):
            keywords = re.split(r"[\s,;]+", keywords)
        topics.append({
            "key": key,
            "label": str(topic.get("label") or key.replace("_", " ").title()),
            "label_zh": str(topic.get("label_zh") or topic.get("label") or key),
            "keywords": {str(item).lower() for item in keywords if str(item).strip()},
        })
    if not topics:
        raise SystemExit("Parent topics config did not contain any usable topics.")
    return topics


def load_parent_topics(path_value: str) -> tuple[list[dict], str]:
    if not path_value:
        return normalize_parent_topics(PARENT_TOPICS), "built-in"
    path = Path(path_value).expanduser().resolve()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"Could not read parent topics file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Parent topics file is not valid JSON: {path}") from exc
    raw_topics = data.get("topics", data) if isinstance(data, dict) else data
    if not isinstance(raw_topics, list):
        raise SystemExit("Parent topics JSON must be a list or an object with a 'topics' list.")
    return normalize_parent_topics(raw_topics), str(path)


def default_cluster_count(n: int) -> int:
    return max(2, min(20, round(math.sqrt(n))))


def choose_cluster_count(records: list[dict], requested: int | None) -> int:
    k = requested or default_cluster_count(len(records))
    return min(k, len(records))


def candidate_cluster_counts(n: int, requested: int | None, min_k: int, max_k: int) -> list[int]:
    if n <= 0:
        return []
    if n == 1:
        return [1]
    if requested:
        return [min(requested, n)]
    center = default_cluster_count(n)
    low = min_k or max(3, center - 1)
    high = max_k or min(24, center + 5)
    low = max(2, min(low, n))
    high = max(low, min(high, n))
    return list(range(low, high + 1))


def choose_sparse_seeds(records: list[dict], vectors: list[dict[str, float]], k: int) -> list[int]:
    seeds = [max(range(len(records)), key=lambda i: len(records[i]["tokens"]))]
    while len(seeds) < k:
        next_seed = max(
            (i for i in range(len(records)) if i not in seeds),
            key=lambda i: 1 - max(cosine(vectors[i], vectors[s]) for s in seeds),
        )
        seeds.append(next_seed)
    return seeds


def choose_dense_seeds(records: list[dict], vectors: list[list[float]], k: int) -> list[int]:
    seeds = [max(range(len(records)), key=lambda i: len(records[i]["tokens"]))]
    while len(seeds) < k:
        next_seed = max(
            (i for i in range(len(records)) if i not in seeds),
            key=lambda i: 1 - max(dense_cosine(vectors[i], vectors[s]) for s in seeds),
        )
        seeds.append(next_seed)
    return seeds


def build_clusters_from_assignments(records: list[dict], assignments: list[int], k: int, method: str, review_cluster: int | None = None) -> list[dict]:
    clusters = []
    max_cluster = max(assignments, default=-1)
    for cluster_id in range(max(k - 1, max_cluster) + 1):
        indexes = [i for i, value in enumerate(assignments) if value == cluster_id]
        if not indexes:
            continue
        terms = Counter()
        extensions = Counter()
        for i in indexes:
            terms.update(records[i].get("name_tokens", []))
            terms.update(records[i].get("content_tokens", []))
            extensions.update([records[i]["extension"] or "(none)"])
            records[i]["cluster"] = cluster_id + 1
            records[i]["cluster_method"] = method
        label_terms = [term for term, _ in terms.most_common(6)]
        is_review = review_cluster is not None and cluster_id == review_cluster
        clusters.append({
            "cluster": cluster_id + 1,
            "label": "Mixed / Review" if is_review else (", ".join(label_terms[:4]) or f"Cluster {cluster_id + 1}"),
            "label_zh": "待人工复查 / 混杂文件" if is_review else (", ".join(label_terms[:4]) or f"类别 {cluster_id + 1}"),
            "top_terms": label_terms,
            "extensions": dict(extensions.most_common()),
            "count": len(indexes),
            "method": "review" if is_review else method,
            "review": is_review,
            "record_ids": [records[i]["id"] for i in indexes],
        })
    return sorted(clusters, key=lambda c: (1 if c.get("review") else 0, -c["count"], c["cluster"]))


def cluster_sparse_records(records: list[dict], vectors: list[dict[str, float]], requested: int) -> list[dict]:
    if not records:
        return []
    k = choose_cluster_count(records, requested)
    seeds = choose_sparse_seeds(records, vectors, k)
    centroids = [vectors[i] for i in seeds]
    assignments = [0] * len(records)
    for _ in range(12):
        changed = False
        for i, vec in enumerate(vectors):
            best = max(range(k), key=lambda c: cosine(vec, centroids[c]))
            if assignments[i] != best:
                assignments[i] = best
                changed = True
        sums = [defaultdict(float) for _ in range(k)]
        counts = [0] * k
        for assignment, vec in zip(assignments, vectors):
            counts[assignment] += 1
            for term, value in vec.items():
                sums[assignment][term] += value
        centroids = [normalize(dict(sums[i])) if counts[i] else centroids[i] for i in range(k)]
        if not changed:
            break
    return build_clusters_from_assignments(records, assignments, k, "tfidf")


def load_sentence_transformer(model_name: str, model_dir: Path, no_auto_download: bool, device: str | None):
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise SystemExit(
            "Embedding clustering requires sentence-transformers. Install it with:\n"
            "  python -m pip install sentence-transformers\n"
            "Then rerun with --embedding-model <model-name-or-local-path>."
        ) from exc

    if model_name:
        actual_model = model_name
        print(f"Loading embedding model: {actual_model}", file=sys.stderr)
        return SentenceTransformer(actual_model, device=device) if device else SentenceTransformer(actual_model), actual_model

    if model_dir.exists():
        actual_model = str(model_dir)
        print(f"Loading default embedding model from: {actual_model}", file=sys.stderr)
        return SentenceTransformer(actual_model, device=device) if device else SentenceTransformer(actual_model), actual_model

    if no_auto_download:
        raise SystemExit(
            f"Default embedding model is missing: {model_dir}\n"
            "Run scripts/download_embedding_model.py first, pass --embedding-model <path-or-id>, "
            "or omit --no-auto-download-model."
        )

    print(f"Downloading default embedding model {DEFAULT_EMBEDDING_MODEL} to {model_dir}", file=sys.stderr)
    model = SentenceTransformer(DEFAULT_EMBEDDING_MODEL, device=device) if device else SentenceTransformer(DEFAULT_EMBEDDING_MODEL)
    model_dir.parent.mkdir(parents=True, exist_ok=True)
    model.save(str(model_dir))
    return model, str(model_dir)


def build_embedding_vectors(
    records: list[dict],
    model_name: str,
    model_dir: Path,
    no_auto_download: bool,
    device: str | None,
    batch_size: int,
) -> tuple[list[list[float]], str]:
    model, actual_model = load_sentence_transformer(model_name, model_dir, no_auto_download, device)
    texts = [rec.get("semantic_text", "") for rec in records]
    embeddings = model.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=len(texts) > batch_size,
    )
    if hasattr(embeddings, "tolist"):
        embeddings = embeddings.tolist()
    return [normalize_dense([float(value) for value in vec]) for vec in embeddings], actual_model


def cluster_dense_records(
    records: list[dict],
    vectors: list[list[float]],
    requested: int | None,
    weights: dict[str, float],
    refine_small_clusters: bool,
    small_cluster_size: int,
    refine_margin: float,
    args: argparse.Namespace,
) -> tuple[list[dict], dict]:
    if not records:
        return [], {"selected_k": 0, "quality_score": 0.0}
    candidates = candidate_cluster_counts(len(records), requested, args.auto_min_clusters, args.auto_max_clusters)
    best_run = None
    for k in candidates:
        candidate_assignments = cluster_dense_assignments(records, vectors, k, weights, refine_small_clusters, small_cluster_size, refine_margin)
        candidate_scores, _, _ = score_against_clusters(records, vectors, candidate_assignments, k, weights)
        quality = cluster_quality(candidate_assignments, candidate_scores, k)
        if best_run is None or quality > best_run["quality_score"]:
            best_run = {
                "selected_k": k,
                "assignments": candidate_assignments,
                "score_rows": candidate_scores,
                "quality_score": quality,
            }
    assert best_run is not None
    k = best_run["selected_k"]
    assignments = best_run["assignments"]
    score_rows, _, _ = score_against_clusters(records, vectors, assignments, k, weights)
    assignments, review_created = apply_mixed_review(records, assignments, score_rows, k, args)
    if review_created:
        review_cluster = k
    else:
        review_cluster = None
        assign_confidence(records, score_rows, args)
    return build_clusters_from_assignments(records, assignments, k, "hybrid-embedding", review_cluster), {
        "selected_k": k,
        "candidate_ks": candidates,
        "quality_score": round(best_run["quality_score"], 4),
        "mixed_review_created": review_created,
    }


def parent_topic_score(record: dict, topic: dict) -> float:
    keywords = topic["keywords"]
    score = 0.0
    for token in record.get("name_tokens", []):
        if token in keywords:
            score += 2.2
    for token in record.get("folder_tokens", []):
        if token in keywords:
            score += 2.0
    for token in record.get("content_tokens", [])[:240]:
        if token in keywords:
            score += 1.0
    ext = record.get("extension", "")
    if topic["key"] == "code_tools" and ext in {".py", ".js", ".ts", ".tsx", ".java", ".go", ".rs", ".sh", ".ps1"}:
        score += 3.0
    if topic["key"] == "identity" and ext in IMAGE_EXTS:
        score += 0.8
    if topic["key"] == "finance" and ext in {".xlsx", ".csv"}:
        score += 0.8
    return score


def assign_parent_topic(record: dict, parent_topics: list[dict]) -> tuple[str, float, float]:
    scored = [(topic["key"], parent_topic_score(record, topic)) for topic in parent_topics]
    scored.sort(key=lambda item: item[1], reverse=True)
    best_key, best_score = scored[0]
    second_score = scored[1][1] if len(scored) > 1 else 0.0
    margin = best_score - second_score
    if best_score < 2.0 or (best_score < 4.0 and margin < 0.6):
        return REVIEW_PARENT_KEY, best_score, margin
    return best_key, best_score, margin


def build_parent_summary(
    parent_id: int,
    parent_key: str,
    children: list[dict],
    records: list[dict],
    parent_topic_by_key: dict[str, dict],
    review: bool = False,
) -> dict:
    topic = parent_topic_by_key.get(parent_key, {})
    terms: Counter = Counter()
    extensions: Counter = Counter()
    for child in children:
        terms.update(child.get("top_terms", []))
        extensions.update(child.get("extensions", {}))
    top_terms = [term for term, _ in terms.most_common(8)]
    label = topic.get("label", "Mixed / Review" if review else f"Parent {parent_id}")
    label_zh = topic.get("label_zh", "待人工复查 / 混杂文件" if review else f"大类 {parent_id}")
    return {
        "parent_cluster": parent_id,
        "parent_key": parent_key,
        "label": label,
        "label_zh": label_zh,
        "child_clusters": [child["cluster"] for child in children],
        "count": sum(child["count"] for child in children),
        "top_terms": top_terms,
        "extensions": dict(extensions.most_common()),
        "review": review,
    }


def allocate_child_cluster_counts(
    grouped_indexes: dict[str, list[int]],
    parent_order: list[str],
    total_requested: int | None,
    per_parent_requested: int | None,
) -> dict[str, int | None]:
    non_review_keys = [
        key for key in parent_order
        if key != REVIEW_PARENT_KEY and grouped_indexes.get(key)
    ]
    if per_parent_requested:
        return {key: min(max(1, per_parent_requested), len(grouped_indexes[key])) for key in non_review_keys}
    if not total_requested:
        return {key: None for key in non_review_keys}
    minimum = len(non_review_keys)
    target = max(minimum, total_requested)
    capacities = {key: max(0, len(grouped_indexes[key]) - 1) for key in non_review_keys}
    allocation = {key: 1 for key in non_review_keys}
    remaining = min(target - minimum, sum(capacities.values()))
    weights = {key: default_cluster_count(len(grouped_indexes[key])) for key in non_review_keys}
    while remaining > 0:
        candidates = [key for key in non_review_keys if allocation[key] - 1 < capacities[key]]
        if not candidates:
            break
        best_key = max(
            candidates,
            key=lambda key: (weights[key] / max(allocation[key], 1), len(grouped_indexes[key])),
        )
        allocation[best_key] += 1
        remaining -= 1
    return allocation


def cluster_dense_records_top_down(
    records: list[dict],
    vectors: list[list[float]],
    requested: int | None,
    child_requested: int | None,
    parent_topics: list[dict],
    weights: dict[str, float],
    refine_small_clusters: bool,
    small_cluster_size: int,
    refine_margin: float,
    args: argparse.Namespace,
) -> tuple[list[dict], list[dict], dict]:
    if not records:
        return [], [], {"selected_k": 0, "quality_score": 0.0, "hierarchy_strategy": "top-down"}
    grouped_indexes: dict[str, list[int]] = defaultdict(list)
    for i, record in enumerate(records):
        parent_key, score, margin = assign_parent_topic(record, parent_topics)
        record["parent_key"] = parent_key
        record["parent_topic_score"] = round(score, 4)
        record["parent_topic_margin"] = round(margin, 4)
        grouped_indexes[parent_key].append(i)

    child_args = argparse.Namespace(**vars(args))
    child_args.no_mixed_review = True
    all_clusters: list[dict] = []
    parent_children: dict[str, list[dict]] = defaultdict(list)
    cluster_selection = {
        "hierarchy_strategy": "top-down",
        "selected_k": 0,
        "parent_groups": {},
    }
    next_cluster_id = 1
    parent_order = [topic["key"] for topic in parent_topics] + [REVIEW_PARENT_KEY]
    parent_topic_by_key = {topic["key"]: topic for topic in parent_topics}
    child_cluster_requests = allocate_child_cluster_counts(grouped_indexes, parent_order, requested, child_requested)

    for parent_key in parent_order:
        indexes = grouped_indexes.get(parent_key, [])
        if not indexes:
            continue
        sub_records = [records[i] for i in indexes]
        sub_vectors = [vectors[i] for i in indexes]
        if parent_key == REVIEW_PARENT_KEY:
            assignments = [0] * len(sub_records)
            for record in sub_records:
                record["confidence"] = "low"
                record["confidence_zh"] = zh_confidence("low")
                record["confidence_score"] = 0.0
                record["confidence_margin"] = 0.0
                record["review_reason"] = "mixed/review: weak or ambiguous topic match"
                record["review_reason_zh"] = zh_reason(record["review_reason"])
            local_clusters = build_clusters_from_assignments(sub_records, assignments, 1, "review", 0)
            local_selection = {"selected_k": 1, "candidate_ks": [1], "quality_score": 0.0}
        else:
            local_clusters, local_selection = cluster_dense_records(
                sub_records,
                sub_vectors,
                child_cluster_requests.get(parent_key),
                weights,
                refine_small_clusters,
                small_cluster_size,
                refine_margin,
                child_args,
            )

        for cluster in local_clusters:
            old_cluster_id = cluster["cluster"]
            cluster["cluster"] = next_cluster_id
            cluster["parent_key"] = parent_key
            cluster["review"] = parent_key == REVIEW_PARENT_KEY or cluster.get("review", False)
            if parent_key == REVIEW_PARENT_KEY:
                cluster["method"] = "review"
                cluster["label"] = "Mixed / Review"
                cluster["label_zh"] = "待人工复查 / 混杂文件"
            cluster_record_ids = set(cluster.get("record_ids", []))
            for record in sub_records:
                if record["id"] in cluster_record_ids:
                    record["cluster"] = next_cluster_id
                    record["cluster_method"] = cluster["method"]
                    if parent_key != REVIEW_PARENT_KEY and cluster.get("count") == 1:
                        record["confidence"] = "medium"
                        record["confidence_zh"] = zh_confidence("medium")
                        record["confidence_score"] = round(min(0.85, 0.5 + record.get("parent_topic_score", 0.0) / 40), 4)
                        record["confidence_margin"] = record.get("parent_topic_margin", 0.0)
                        record["review_reason"] = "single item parent topic match"
                        record["review_reason_zh"] = "单文件类别，父类主题匹配较明确"
            parent_children[parent_key].append(cluster)
            all_clusters.append(cluster)
            next_cluster_id += 1
        cluster_selection["parent_groups"][parent_key] = {
            "file_count": len(sub_records),
            "selected_k": local_selection.get("selected_k", len(local_clusters)),
            "candidate_ks": local_selection.get("candidate_ks", []),
            "quality_score": local_selection.get("quality_score", 0.0),
        }

    parent_clusters = []
    parent_id_by_key = {}
    for parent_key in parent_order:
        children = parent_children.get(parent_key, [])
        if not children:
            continue
        parent_id = len(parent_clusters) + 1
        parent_id_by_key[parent_key] = parent_id
        parent = build_parent_summary(parent_id, parent_key, children, records, parent_topic_by_key, parent_key == REVIEW_PARENT_KEY)
        parent_clusters.append(parent)
        for child in children:
            child["parent_cluster"] = parent_id
            child["parent_label"] = parent["label"]
            child["parent_label_zh"] = parent["label_zh"]
            for record_id in child["record_ids"]:
                for record in records:
                    if record["id"] == record_id:
                        record["parent_cluster"] = parent_id
                        record["parent_label_zh"] = parent["label_zh"]
                        break

    cluster_selection["selected_k"] = len(all_clusters)
    cluster_selection["parent_selected_k"] = len([p for p in parent_clusters if not p.get("review")])
    return all_clusters, parent_clusters, cluster_selection


def cluster_sparse_records_top_down(
    records: list[dict],
    vectors: list[dict[str, float]],
    requested: int | None,
    child_requested: int | None,
    parent_topics: list[dict],
) -> tuple[list[dict], list[dict], dict]:
    if not records:
        return [], [], {"selected_k": 0, "quality_score": 0.0, "hierarchy_strategy": "top-down"}
    grouped_indexes: dict[str, list[int]] = defaultdict(list)
    for i, record in enumerate(records):
        parent_key, score, margin = assign_parent_topic(record, parent_topics)
        record["parent_key"] = parent_key
        record["parent_topic_score"] = round(score, 4)
        record["parent_topic_margin"] = round(margin, 4)
        grouped_indexes[parent_key].append(i)

    all_clusters: list[dict] = []
    parent_children: dict[str, list[dict]] = defaultdict(list)
    cluster_selection = {
        "hierarchy_strategy": "top-down",
        "selected_k": 0,
        "parent_groups": {},
    }
    next_cluster_id = 1
    parent_order = [topic["key"] for topic in parent_topics] + [REVIEW_PARENT_KEY]
    parent_topic_by_key = {topic["key"]: topic for topic in parent_topics}
    child_cluster_requests = allocate_child_cluster_counts(grouped_indexes, parent_order, requested, child_requested)

    for parent_key in parent_order:
        indexes = grouped_indexes.get(parent_key, [])
        if not indexes:
            continue
        sub_records = [records[i] for i in indexes]
        sub_vectors = [vectors[i] for i in indexes]
        if parent_key == REVIEW_PARENT_KEY:
            assignments = [0] * len(sub_records)
            for record in sub_records:
                record["confidence"] = "low"
                record["confidence_zh"] = zh_confidence("low")
                record["confidence_score"] = 0.0
                record["confidence_margin"] = 0.0
                record["review_reason"] = "mixed/review: weak or ambiguous topic match"
                record["review_reason_zh"] = zh_reason(record["review_reason"])
            local_clusters = build_clusters_from_assignments(sub_records, assignments, 1, "review", 0)
        else:
            local_clusters = cluster_sparse_records(sub_records, sub_vectors, child_cluster_requests.get(parent_key))

        for cluster in local_clusters:
            old_cluster_id = cluster["cluster"]
            cluster["cluster"] = next_cluster_id
            cluster["parent_key"] = parent_key
            cluster["review"] = parent_key == REVIEW_PARENT_KEY or cluster.get("review", False)
            if parent_key == REVIEW_PARENT_KEY:
                cluster["method"] = "review"
                cluster["label"] = "Mixed / Review"
                cluster["label_zh"] = "待人工复查 / 混杂文件"
            cluster_record_ids = set(cluster.get("record_ids", []))
            for record in sub_records:
                if record["id"] in cluster_record_ids:
                    record["cluster"] = next_cluster_id
                    record["cluster_method"] = cluster["method"]
                    if not record.get("confidence"):
                        record["confidence"] = "medium"
                        record["confidence_zh"] = zh_confidence("medium")
                        record["confidence_score"] = round(min(0.85, 0.5 + record.get("parent_topic_score", 0.0) / 40), 4)
                        record["confidence_margin"] = record.get("parent_topic_margin", 0.0)
                        record["review_reason"] = "keyword parent/child topic match"
                        record["review_reason_zh"] = "关键词父类与子类主题匹配"
            parent_children[parent_key].append(cluster)
            all_clusters.append(cluster)
            next_cluster_id += 1
        cluster_selection["parent_groups"][parent_key] = {
            "file_count": len(sub_records),
            "selected_k": len(local_clusters),
            "candidate_ks": [len(local_clusters)],
            "quality_score": 0.0,
        }

    parent_clusters = []
    for parent_key in parent_order:
        children = parent_children.get(parent_key, [])
        if not children:
            continue
        parent_id = len(parent_clusters) + 1
        parent = build_parent_summary(parent_id, parent_key, children, records, parent_topic_by_key, parent_key == REVIEW_PARENT_KEY)
        parent_clusters.append(parent)
        for child in children:
            child["parent_cluster"] = parent_id
            child["parent_label"] = parent["label"]
            child["parent_label_zh"] = parent["label_zh"]
            for record in records:
                if record["id"] in child.get("record_ids", []):
                    record["parent_cluster"] = parent_id
                    record["parent_label_zh"] = parent["label_zh"]

    cluster_selection["selected_k"] = len(all_clusters)
    cluster_selection["parent_selected_k"] = len([p for p in parent_clusters if not p.get("review")])
    return all_clusters, parent_clusters, cluster_selection


def cluster_dense_assignments(
    records: list[dict],
    vectors: list[list[float]],
    k: int,
    weights: dict[str, float],
    refine_small_clusters: bool,
    small_cluster_size: int,
    refine_margin: float,
) -> list[int]:
    seeds = choose_dense_seeds(records, vectors, k)
    centroids = [vectors[i] for i in seeds]
    profiles = single_record_profiles(records, seeds)
    assignments = [0] * len(records)
    for _ in range(20):
        changed = False
        for i, vec in enumerate(vectors):
            best = max(range(k), key=lambda c: hybrid_similarity(records[i], vec, centroids[c], profiles[c], weights))
            if assignments[i] != best:
                assignments[i] = best
                changed = True
        grouped = [[] for _ in range(k)]
        for assignment, vec in zip(assignments, vectors):
            grouped[assignment].append(vec)
        centroids = [mean_dense(grouped[i]) if grouped[i] else centroids[i] for i in range(k)]
        profiles = build_cluster_profiles(records, assignments, k)
        if not changed:
            break
    if refine_small_clusters:
        assignments = refine_small_cluster_assignments(records, assignments, k, small_cluster_size, refine_margin)
    return assignments


def choose_dense_point_seeds(points: list[list[float]], k: int) -> list[int]:
    seeds = [0]
    while len(seeds) < k:
        next_seed = max(
            (i for i in range(len(points)) if i not in seeds),
            key=lambda i: 1 - max(dense_cosine(points[i], points[s]) for s in seeds),
        )
        seeds.append(next_seed)
    return seeds


def cluster_dense_points(points: list[list[float]], k: int) -> list[int]:
    if not points:
        return []
    k = min(max(1, k), len(points))
    seeds = choose_dense_point_seeds(points, k)
    centroids = [points[i] for i in seeds]
    assignments = [0] * len(points)
    for _ in range(16):
        changed = False
        for i, point in enumerate(points):
            best = max(range(k), key=lambda c: dense_cosine(point, centroids[c]))
            if assignments[i] != best:
                assignments[i] = best
                changed = True
        grouped = [[] for _ in range(k)]
        for assignment, point in zip(assignments, points):
            grouped[assignment].append(point)
        centroids = [mean_dense(group) if group else centroids[i] for i, group in enumerate(grouped)]
        if not changed:
            break
    return assignments


def choose_parent_cluster_count(child_count: int, requested: int | None) -> int:
    if child_count <= 1:
        return child_count
    if requested:
        return min(max(1, requested), child_count)
    return min(max(2, round(math.sqrt(child_count))), child_count)


def build_parent_clusters(
    clusters: list[dict],
    records: list[dict],
    embedding_vectors: list[list[float]] | None,
    hierarchy_depth: int,
    requested_parent_clusters: int | None,
) -> list[dict]:
    if hierarchy_depth < 2 or not clusters:
        return []
    by_id = {rec["id"]: (index, rec) for index, rec in enumerate(records)}
    regular_clusters = [cluster for cluster in clusters if not cluster.get("review")]
    review_clusters = [cluster for cluster in clusters if cluster.get("review")]
    if len(regular_clusters) <= 1:
        parent_clusters = []
        for parent_id, cluster in enumerate(clusters, 1):
            cluster["parent_cluster"] = parent_id
            cluster["parent_label"] = cluster.get("label", "")
            cluster["parent_label_zh"] = cluster.get("label_zh", "")
            parent_clusters.append({
                "parent_cluster": parent_id,
                "label": cluster.get("label", ""),
                "label_zh": cluster.get("label_zh", ""),
                "child_clusters": [cluster["cluster"]],
                "count": cluster["count"],
                "top_terms": cluster.get("top_terms", []),
                "review": cluster.get("review", False),
            })
        return parent_clusters

    cluster_points = []
    for cluster in regular_clusters:
        indexes = [by_id[record_id][0] for record_id in cluster["record_ids"] if record_id in by_id]
        if embedding_vectors:
            cluster_points.append(mean_dense([embedding_vectors[i] for i in indexes]))
        else:
            terms = Counter()
            for record_id in cluster["record_ids"]:
                if record_id in by_id:
                    terms.update(by_id[record_id][1].get("tokens", []))
            vector = {term: float(count) for term, count in terms.items()}
            sparse_norm = math.sqrt(sum(value * value for value in vector.values())) or 1.0
            # Stable pseudo-dense projection for dependency-light TF-IDF mode.
            projected = [0.0] * 128
            for term, value in vector.items():
                bucket = int(hashlib.blake2b(term.encode("utf-8", "ignore"), digest_size=4).hexdigest(), 16) % len(projected)
                projected[bucket] += value / sparse_norm
            cluster_points.append(normalize_dense(projected))

    parent_k = choose_parent_cluster_count(len(regular_clusters), requested_parent_clusters)
    assignments = cluster_dense_points(cluster_points, parent_k)
    grouped: dict[int, list[dict]] = defaultdict(list)
    for cluster, parent_index in zip(regular_clusters, assignments):
        grouped[parent_index].append(cluster)

    parent_clusters = []
    for parent_index, children in sorted(grouped.items(), key=lambda item: (-sum(c["count"] for c in item[1]), item[0])):
        terms: Counter = Counter()
        extensions: Counter = Counter()
        for child in children:
            terms.update(child.get("top_terms", []))
            extensions.update(child.get("extensions", {}))
        top_terms = [term for term, _ in terms.most_common(8)]
        label = ", ".join(top_terms[:4]) or f"Parent {len(parent_clusters) + 1}"
        parent_id = len(parent_clusters) + 1
        parent = {
            "parent_cluster": parent_id,
            "label": label,
            "label_zh": label or f"大类 {parent_id}",
            "child_clusters": [child["cluster"] for child in children],
            "count": sum(child["count"] for child in children),
            "top_terms": top_terms,
            "extensions": dict(extensions.most_common()),
            "review": False,
        }
        for child in children:
            child["parent_cluster"] = parent_id
            child["parent_label"] = parent["label"]
            child["parent_label_zh"] = parent["label_zh"]
            for record_id in child["record_ids"]:
                if record_id in by_id:
                    by_id[record_id][1]["parent_cluster"] = parent_id
                    by_id[record_id][1]["parent_label_zh"] = parent["label_zh"]
        parent_clusters.append(parent)

    for review in review_clusters:
        parent_id = len(parent_clusters) + 1
        label_zh = review.get("label_zh", "待人工复查 / 混杂文件")
        review["parent_cluster"] = parent_id
        review["parent_label"] = review.get("label", "Mixed / Review")
        review["parent_label_zh"] = label_zh
        for record_id in review["record_ids"]:
            if record_id in by_id:
                by_id[record_id][1]["parent_cluster"] = parent_id
                by_id[record_id][1]["parent_label_zh"] = label_zh
        parent_clusters.append({
            "parent_cluster": parent_id,
            "label": review.get("label", "Mixed / Review"),
            "label_zh": label_zh,
            "child_clusters": [review["cluster"]],
            "count": review["count"],
            "top_terms": review.get("top_terms", []),
            "extensions": review.get("extensions", {}),
            "review": True,
        })

    return parent_clusters


class UnionFind:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, value: int) -> int:
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, left: int, right: int) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left != root_right:
            self.parent[root_right] = root_left


def name_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def detect_duplicate_groups(
    records: list[dict],
    embedding_vectors: list[list[float]] | None,
    args: argparse.Namespace,
) -> list[dict]:
    if args.no_duplicate_detect or len(records) < 2:
        return []
    uf = UnionFind(len(records))
    evidence: dict[tuple[int, int], list[dict]] = defaultdict(list)

    by_hash: dict[str, list[int]] = defaultdict(list)
    for i, rec in enumerate(records):
        if rec.get("content_hash"):
            by_hash[rec["content_hash"]].append(i)
    for indexes in by_hash.values():
        if len(indexes) < 2:
            continue
        for i in indexes:
            for j in indexes:
                if i >= j:
                    continue
                uf.union(i, j)
                evidence[(i, j)].append({"type": "exact_hash", "label_zh": "完全重复", "score": 1.0})

    for i in range(len(records)):
        for j in range(i + 1, len(records)):
            rec_i = records[i]
            rec_j = records[j]
            if rec_i.get("extension") != rec_j.get("extension"):
                continue
            sim_name = name_similarity(rec_i.get("normalized_name", ""), rec_j.get("normalized_name", ""))
            simhash_distance = hamming_distance(rec_i.get("simhash"), rec_j.get("simhash"))
            semantic_similarity = 0.0
            if embedding_vectors is not None:
                semantic_similarity = dense_cosine(embedding_vectors[i], embedding_vectors[j])

            hit = False
            if sim_name >= args.name_duplicate_threshold:
                evidence[(i, j)].append({"type": "filename", "label_zh": "文件名近似", "score": round(sim_name, 4)})
                hit = True
            if simhash_distance <= args.simhash_distance:
                evidence[(i, j)].append({"type": "simhash", "label_zh": "文本内容近似", "distance": simhash_distance})
                hit = True
            if semantic_similarity >= args.embedding_duplicate_threshold:
                evidence[(i, j)].append({"type": "embedding", "label_zh": "语义内容近似", "score": round(semantic_similarity, 4)})
                hit = True
            if hit:
                uf.union(i, j)

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(records)):
        groups[uf.find(i)].append(i)

    duplicate_groups = []
    group_id = 1
    for indexes in groups.values():
        if len(indexes) < 2:
            continue
        pair_evidence = []
        for i in indexes:
            for j in indexes:
                if i >= j:
                    continue
                if (i, j) in evidence:
                    pair_evidence.append({
                        "left": records[i]["name"],
                        "right": records[j]["name"],
                        "evidence": evidence[(i, j)],
                    })
        if not pair_evidence:
            continue
        strongest_types = Counter(
            item["type"]
            for pair in pair_evidence
            for item in pair["evidence"]
        )
        if strongest_types.get("exact_hash"):
            group_type = "完全重复"
        elif strongest_types.get("simhash"):
            group_type = "内容近似"
        elif strongest_types.get("embedding"):
            group_type = "语义近似"
        else:
            group_type = "文件名近似"
        duplicate_groups.append({
            "group": group_id,
            "type_zh": group_type,
            "count": len(indexes),
            "files": [
                {
                    "name": records[i]["name"],
                    "path": records[i]["path"],
                    "size_bytes": records[i]["size_bytes"],
                    "modified_time": records[i]["modified_time"],
                    "cluster": records[i].get("cluster"),
                }
                for i in indexes
            ],
            "pairs": pair_evidence,
        })
        group_id += 1
    return duplicate_groups


def write_csv(records: list[dict], path: Path) -> None:
    fields = [
        "parent_cluster", "parent_label_zh", "cluster", "cluster_method", "confidence", "confidence_zh", "confidence_score", "confidence_margin",
        "review_reason", "review_reason_zh", "name", "path", "extension", "size_bytes", "modified_time", "extraction",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for rec in records:
            writer.writerow({field: rec.get(field, "") for field in fields})


def apply_cluster_names(clusters: list[dict], names: dict, parent_clusters: list[dict] | None = None) -> None:
    by_cluster = {str(item.get("cluster")): item for item in names.get("clusters", [])}
    for cluster in clusters:
        name_info = by_cluster.get(str(cluster["cluster"]))
        if not name_info:
            continue
        cluster["label_zh"] = name_info.get("label_zh") or cluster.get("label_zh") or cluster["label"]
        cluster["short_label"] = name_info.get("short_label", "")
        cluster["description_zh"] = name_info.get("description", "")
        cluster["name_confidence"] = name_info.get("confidence", "")
        cluster["name_reason_zh"] = name_info.get("reason", "")
        cluster["name_source"] = names.get("source", "agent")
    if parent_clusters is not None:
        parent_items = names.get("parents", names.get("parent_clusters", []))
        by_parent = {str(item.get("parent_cluster")): item for item in parent_items}
        for parent in parent_clusters:
            name_info = by_parent.get(str(parent["parent_cluster"]))
            if not name_info:
                continue
            parent["label_zh"] = name_info.get("label_zh") or parent.get("label_zh") or parent["label"]
            parent["short_label"] = name_info.get("short_label", "")
            parent["description_zh"] = name_info.get("description", "")
            parent["name_confidence"] = name_info.get("confidence", "")
            parent["name_reason_zh"] = name_info.get("reason", "")
            parent["name_source"] = names.get("source", "agent")


def sync_parent_labels(parent_clusters: list[dict], clusters: list[dict], records: list[dict]) -> None:
    if not parent_clusters:
        return
    by_parent = {parent["parent_cluster"]: parent for parent in parent_clusters}
    by_id = {record["id"]: record for record in records}
    for cluster in clusters:
        parent = by_parent.get(cluster.get("parent_cluster"))
        if not parent:
            continue
        cluster["parent_label"] = parent.get("label", "")
        cluster["parent_label_zh"] = parent.get("label_zh", "")
        for record_id in cluster.get("record_ids", []):
            record = by_id.get(record_id)
            if record:
                record["parent_cluster"] = parent["parent_cluster"]
                record["parent_label_zh"] = parent.get("label_zh", "")


def load_cluster_names(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def build_naming_context(clusters: list[dict], records: list[dict], parent_clusters: list[dict] | None = None) -> dict:
    by_id = {rec["id"]: rec for rec in records}
    cluster_by_id = {cluster["cluster"]: cluster for cluster in clusters}
    context_parents = []
    for parent in parent_clusters or []:
        child_summaries = []
        examples = []
        for child_id in parent.get("child_clusters", []):
            child = cluster_by_id.get(child_id)
            if not child:
                continue
            child_summaries.append({
                "cluster": child["cluster"],
                "current_label_zh": child.get("label_zh", ""),
                "count": child.get("count", 0),
                "top_terms": child.get("top_terms", []),
            })
            for record_id in child.get("record_ids", [])[:3]:
                rec = by_id.get(record_id)
                if rec:
                    examples.append({
                        "name": rec["name"],
                        "relative_path": relative_display_path(rec["path"], rec.get("root", "")),
                        "extension": rec["extension"],
                    })
        context_parents.append({
            "parent_cluster": parent["parent_cluster"],
            "current_label": parent.get("label", ""),
            "current_label_zh": parent.get("label_zh", ""),
            "review": parent.get("review", False),
            "count": parent.get("count", 0),
            "top_terms": parent.get("top_terms", []),
            "child_clusters": child_summaries,
            "examples": examples[:8],
        })
    context_clusters = []
    for cluster in clusters:
        examples = []
        confidence_counts: Counter = Counter()
        for record_id in cluster["record_ids"][:10]:
            rec = by_id[record_id]
            confidence_counts.update([rec.get("confidence", "")])
            sample = re.sub(r"\s+", " ", rec.get("text_sample", "")).strip()[:180]
            examples.append({
                "name": rec["name"],
                "relative_path": relative_display_path(rec["path"], rec.get("root", "")),
                "extension": rec["extension"],
                "confidence": rec.get("confidence", ""),
                "reason_zh": rec.get("review_reason_zh", ""),
                "sample": sample,
            })
        context_clusters.append({
            "cluster": cluster["cluster"],
            "current_label": cluster.get("label", ""),
            "current_label_zh": cluster.get("label_zh", ""),
            "review": cluster.get("review", False),
            "count": cluster["count"],
            "top_terms": cluster.get("top_terms", []),
            "extensions": cluster.get("extensions", {}),
            "confidence_counts": dict(confidence_counts),
            "examples": examples,
        })
    return {
        "task": "为每个文件类别生成简短、准确、自然的中文类别名。不要改变文件归类，只命名类别。",
        "output_schema": {
            "source": "agent",
            "clusters": [{
                "cluster": 1,
                "label_zh": "中文类别名",
                "short_label": "短名称",
                "description": "一句话说明这个类别包含什么文件",
                "confidence": "high|medium|low",
                "reason": "简短说明命名依据",
            }],
        },
        "parents": context_parents,
        "clusters": context_clusters,
    }


def write_naming_context(clusters: list[dict], records: list[dict], path: Path, parent_clusters: list[dict] | None = None) -> None:
    path.write_text(json.dumps(build_naming_context(clusters, records, parent_clusters), ensure_ascii=False, indent=2), encoding="utf-8")


def write_duplicate_groups(groups: list[dict], path: Path) -> None:
    path.write_text(json.dumps({"groups": groups}, ensure_ascii=False, indent=2), encoding="utf-8")


def duplicate_groups_html(groups: list[dict]) -> str:
    if not groups:
        return "<section><h2>疑似重复文件</h2><p>未发现明显的重复或近似重复文件。</p></section>"
    blocks = ["<section><h2>疑似重复文件</h2><p>这里只提示可能重复或近似重复的文件，不会删除、移动或修改原文件。</p>"]
    for group in groups:
        rows = []
        for file in group["files"]:
            rows.append(
                "<tr>"
                f"<td>{html.escape(file['name'])}</td>"
                f"<td>{html.escape(str(file.get('cluster', '')))}</td>"
                f"<td>{file['size_bytes']}</td>"
                f"<td>{html.escape(file['modified_time'])}</td>"
                f"<td><code>{html.escape(file['path'])}</code></td>"
                "</tr>"
            )
        evidence_text = []
        for pair in group.get("pairs", [])[:5]:
            labels = ", ".join(item.get("label_zh", item.get("type", "")) for item in pair.get("evidence", []))
            evidence_text.append(f"{pair['left']} ↔ {pair['right']}：{labels}")
        blocks.append(
            f"<h3>重复组 {group['group']}：{html.escape(group['type_zh'])}（{group['count']} 个文件）</h3>"
            + ("<p>" + html.escape("；".join(evidence_text)) + "</p>" if evidence_text else "")
            + "<table><thead><tr><th>文件名</th><th>类别</th><th>大小(Byte)</th><th>修改时间</th><th>路径</th></tr></thead><tbody>"
            + "\n".join(rows)
            + "</tbody></table>"
        )
    blocks.append("</section>")
    return "\n".join(blocks)


def write_html(
    records: list[dict],
    clusters: list[dict],
    path: Path,
    cluster_method: str,
    embedding_model: str | None,
    cluster_selection: dict,
    duplicate_groups: list[dict] | None = None,
    parent_clusters: list[dict] | None = None,
) -> None:
    by_id = {rec["id"]: rec for rec in records}
    blocks: list[tuple[int, str]] = []
    for cluster in clusters:
        rows = []
        for record_id in cluster["record_ids"]:
            rec = by_id[record_id]
            sample = re.sub(r"\s+", " ", rec.get("text_sample", "")).strip()[:300]
            rows.append(
                "<tr>"
                f"<td>{html.escape(rec['name'])}</td>"
                f"<td><span class=\"conf conf-{html.escape(rec.get('confidence', ''))}\">{html.escape(rec.get('confidence_zh', zh_confidence(rec.get('confidence', ''))))}</span></td>"
                f"<td>{html.escape(str(rec.get('confidence_score', '')))}</td>"
                f"<td>{html.escape(rec.get('review_reason_zh', zh_reason(rec.get('review_reason', ''))))}</td>"
                f"<td>{html.escape(rec['extension'])}</td>"
                f"<td>{rec['size_bytes']}</td>"
                f"<td>{html.escape(rec['modified_time'])}</td>"
                f"<td>{html.escape(zh_extraction(rec['extraction']))}</td>"
                f"<td><code>{html.escape(rec['path'])}</code><br><small>{html.escape(sample)}</small></td>"
                "</tr>"
            )
        blocks.append((cluster["cluster"],
            f"<section><h2>类别 {cluster['cluster']}：{html.escape(cluster.get('label_zh', cluster['label']))}</h2>"
            + (
                f"<p><strong>说明：</strong>{html.escape(cluster.get('description_zh', ''))}</p>"
                if cluster.get("description_zh") else ""
            )
            + (
                f"<p><strong>命名依据：</strong>{html.escape(cluster.get('name_reason_zh', ''))}</p>"
                if cluster.get("name_reason_zh") else ""
            )
            + f"<p>{cluster['count']} 个文件。方法：{html.escape(zh_method(cluster['method']))}。"
            f"关键词：{html.escape(', '.join(cluster['top_terms']))}</p>"
            "<table><thead><tr><th>文件名</th><th>置信度</th><th>分数</th><th>判断原因</th><th>后缀</th><th>大小(Byte)</th><th>修改时间</th>"
            "<th>提取方式</th><th>路径 / 内容片段</th></tr></thead><tbody>"
            + "\n".join(rows)
            + "</tbody></table></section>"
        ))
    if parent_clusters:
        block_by_cluster = dict(blocks)
        rendered_blocks = []
        used_children = set()
        for parent in parent_clusters:
            child_ids = [child for child in parent.get("child_clusters", []) if child in block_by_cluster]
            used_children.update(child_ids)
            child_html = "\n".join(block_by_cluster[child] for child in child_ids)
            rendered_blocks.append(
                f"<section><h2>大类 {parent['parent_cluster']}：{html.escape(parent.get('label_zh', parent.get('label', '')))}</h2>"
                f"<p>{parent.get('count', 0)} 个文件，包含 {len(child_ids)} 个细分类。"
                f"关键词：{html.escape(', '.join(parent.get('top_terms', [])))}</p>"
                + child_html
                + "</section>"
            )
        rendered_blocks.extend(block for cluster_id, block in blocks if cluster_id not in used_children)
    else:
        rendered_blocks = [block for _, block in blocks]
    page = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>本地文件分类报告</title>
<style>
body{font-family:Arial,sans-serif;margin:32px;color:#1f2937;background:#fafafa}
h1{font-size:28px} h2{font-size:20px;margin-top:32px}
section{background:#fff;border:1px solid #ddd;border-radius:8px;padding:18px;margin:18px 0}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{border-top:1px solid #e5e7eb;padding:8px;text-align:left;vertical-align:top}
code{font-size:12px;color:#374151} small{color:#6b7280}
.conf{display:inline-block;min-width:28px;text-align:center;border-radius:999px;padding:2px 8px;font-weight:700}
.conf-high{background:#dcfce7;color:#166534}
.conf-medium{background:#fef9c3;color:#854d0e}
.conf-low{background:#fee2e2;color:#991b1b}
</style>
</head>
<body>
<h1>本地文件分类报告</h1>
<p>这个报告只做扫描和分类建议，不会移动、删除或修改原文件。请先复查分类结果，再决定是否整理文件。</p>
""" + f"<p>分类方法：{html.escape(zh_method(cluster_method))}"
    if embedding_model:
        page += f"（模型：{html.escape(embedding_model)}）"
    page += "。</p>\n"
    page += (
        f"<p>自动选择类别数：{html.escape(str(cluster_selection.get('selected_k', '')))}。"
        f"候选类别数：{html.escape(', '.join(str(k) for k in cluster_selection.get('candidate_ks', [])))}。"
        f"质量分：{html.escape(str(cluster_selection.get('quality_score', '')))}。</p>"
    )
    page += (
        "<p>置信度使用 leave-one-out 评分：高 = 主题匹配强且和其他类别区分明显；"
        "中 = 分类基本合理或与另一个类别较接近；低 = 匹配弱或容易混淆，启用时会进入“待人工复查 / 混杂文件”。"
        "单文件子类没有同类邻居时，会结合父类主题规则给出中置信度提示。</p>"
    )
    page += "\n" + duplicate_groups_html(duplicate_groups or []) + "\n" + "\n".join(rendered_blocks) + "\n</body></html>"
    path.write_text(page, encoding="utf-8")


def main() -> int:
    args = parse_args()
    requested_clusters = parse_cluster_request(args.clusters)
    child_clusters_per_parent = parse_count_request(args.child_clusters_per_parent, "--child-clusters-per-parent")
    parent_topics, parent_topics_source = load_parent_topics(args.parent_topics)
    roots = [Path(folder).expanduser().resolve() for folder in args.folders]
    include_exts = normalize_exts(args.include_ext)
    output = Path(args.output).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)

    records = []
    for path in iter_files(roots, include_exts, args.max_files):
        try:
            records.append(file_record(path, roots, args))
        except OSError as exc:
            print(f"[warn] Could not read {path}: {exc}", file=sys.stderr)

    if args.cluster_method == "embedding":
        vectors, actual_embedding_model = build_embedding_vectors(
            records,
            args.embedding_model,
            Path(args.model_dir).expanduser().resolve(),
            args.no_auto_download_model,
            args.embedding_device,
            args.embedding_batch_size,
        )
        hybrid_weights = normalize_weights({
            "semantic": args.semantic_weight,
            "filename": args.filename_weight,
            "folder": args.folder_weight,
            "extension": args.extension_weight,
            "content_keyword": args.content_keyword_weight,
        })
        refine_small_clusters = not args.no_small_cluster_refine
        if args.hierarchy_depth == 2:
            clusters, parent_clusters, cluster_selection = cluster_dense_records_top_down(
                records,
                vectors,
                requested_clusters,
                child_clusters_per_parent,
                parent_topics,
                hybrid_weights,
                refine_small_clusters,
                args.small_cluster_size,
                args.refine_margin,
                args,
            )
        else:
            clusters = cluster_dense_records(
                records,
                vectors,
                requested_clusters,
                hybrid_weights,
                refine_small_clusters,
                args.small_cluster_size,
                args.refine_margin,
                args,
            )
            clusters, cluster_selection = clusters
            parent_clusters = []
        cluster_method = "hybrid-embedding"
        embedding_vector_by_id = {rec["id"]: vec for rec, vec in zip(records, vectors)}
    else:
        vectors, _ = build_vectors(records)
        if args.hierarchy_depth == 2:
            clusters, parent_clusters, cluster_selection = cluster_sparse_records_top_down(
                records,
                vectors,
                requested_clusters,
                child_clusters_per_parent,
                parent_topics,
            )
        else:
            clusters = cluster_sparse_records(records, vectors, requested_clusters)
            parent_clusters = []
            cluster_selection = {"selected_k": choose_cluster_count(records, requested_clusters), "candidate_ks": [choose_cluster_count(records, requested_clusters)]}
        cluster_method = "tfidf"
        actual_embedding_model = None
        hybrid_weights = None
        refine_small_clusters = False
        embedding_vector_by_id = None
    records.sort(key=lambda r: (r.get("cluster", 9999), r["extension"], r["name"].lower()))
    aligned_embedding_vectors = [embedding_vector_by_id[rec["id"]] for rec in records] if embedding_vector_by_id else None
    cluster_names = load_cluster_names(output / "cluster_names.json")
    if cluster_names:
        apply_cluster_names(clusters, cluster_names, parent_clusters)
        sync_parent_labels(parent_clusters, clusters, records)
    duplicate_groups = detect_duplicate_groups(
        records,
        aligned_embedding_vectors,
        args,
    )
    write_naming_context(clusters, records, output / "cluster_naming_context.json", parent_clusters)
    write_duplicate_groups(duplicate_groups, output / "duplicate_groups.json")

    json_ready = [
        {k: v for k, v in rec.items() if k not in ("tokens", "semantic_text", "name_tokens", "folder_tokens", "content_tokens")}
        for rec in records
    ]
    (output / "files.json").write_text(
        json.dumps({
            "roots": [str(r) for r in roots],
            "cluster_method": cluster_method,
            "default_embedding_model": DEFAULT_EMBEDDING_MODEL,
            "embedding_model": actual_embedding_model,
            "hybrid_weights": hybrid_weights,
            "cluster_selection": cluster_selection,
            "small_cluster_refine": refine_small_clusters,
            "small_cluster_size": args.small_cluster_size,
            "refine_margin": args.refine_margin,
            "hierarchy_depth": args.hierarchy_depth,
            "parent_topic_selection": {
                "source": parent_topics_source,
                "selected_k": len([parent for parent in parent_clusters if not parent.get("review")]),
                "topics": [
                    {
                        "key": topic["key"],
                        "label": topic["label"],
                        "label_zh": topic["label_zh"],
                    }
                    for topic in parent_topics
                ],
            },
            "child_clusters_per_parent": args.child_clusters_per_parent,
            "duplicate_groups": duplicate_groups,
            "parent_clusters": parent_clusters,
            "clusters": clusters,
            "files": json_ready,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_csv(records, output / "files.csv")
    write_html(records, clusters, output / "report.html", cluster_method, actual_embedding_model, cluster_selection, duplicate_groups, parent_clusters)
    print(f"Indexed {len(records)} files into {len(clusters)} clusters.")
    print(f"Report: {output / 'report.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
