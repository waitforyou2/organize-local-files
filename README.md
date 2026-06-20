# organize-local-files

一个用于 Codex 的本地文件资料分类 skill。它会扫描用户指定的本地目录，抽取文件名、相对目录、正文、Office/PDF 文本和图片 OCR 内容，使用本地 embedding 或 TF-IDF 方法把文件按主题分成大类和小类，并生成非破坏式中文分类报告。

默认目标是分类准确，方便用户后续人工归档。工具不会自动移动、删除、重命名或上传用户原文件。

## 能力

- 本地扫描多个目录，生成 `report.html`、`files.json`、`files.csv`。
- 默认两层分类：先分大类，再在大类内细分小类。
- 支持本地 embedding 语义聚类，默认模型为 `BAAI/bge-m3`。
- 支持 Office/PDF 增强抽取：`.docx`、`.xlsx`、`.pptx`、`.pdf`。
- 支持 RapidOCR 本地图片文字识别。
- 支持疑似重复和近重复文件识别。
- 支持 Agent/LLM 给已聚类的大类和小类生成中文名称。
- 支持按分类结果复制原文件到新的 `智能分类` 目录。

## 安装

把仓库克隆到 Codex skills 目录：

```bash
git clone https://github.com/waitforyou2/organize-local-files.git ~/.codex/skills/organize-local-files
```

Windows 用户也可以克隆到：

```bash
git clone https://github.com/waitforyou2/organize-local-files.git C:/Users/<你的用户名>/.codex/skills/organize-local-files
```

进入 skill 目录后安装可选依赖：

```bash
python -m pip install -r scripts/requirements-embedding.txt
python -m pip install -r scripts/requirements-docs.txt
python -m pip install -r scripts/requirements-ocr.txt
```

下载默认 embedding 模型到本地：

```bash
python scripts/download_embedding_model.py
```

说明：`BAAI/bge-m3` 模型文件较大，不直接提交到 Git 仓库。下载后会放在本地 `models/bge-m3`，后续扫描会复用这个本地模型。

## 默认推荐命令

效果最好模式会启用 embedding、Office/PDF 增强抽取、图片 OCR、两层分类和自动小类数量：

```bash
python scripts/scan_local_files.py "D:/Downloads" "D:/Documents" --output "./file-inventory-report" --cluster-method embedding --ocr-images --hierarchy-depth 2 --clusters auto --child-clusters-per-parent auto --sample-chars 12000
```

生成报告后，优先打开：

```bash
./file-inventory-report/report.html
```

## 中文类别命名

扫描后会生成 `cluster_naming_context.json`。让 Agent/LLM 根据这个文件写出 `cluster_names.json`，然后运行：

```bash
python scripts/apply_cluster_names.py "./file-inventory-report"
```

这一步只负责给已经聚好的类别起中文名，不改变文件归类。

## 按分类复制文件

当分类结果基本满意后，可以把原文件复制到新的分类目录：

```bash
python scripts/copy_classified_files.py "./file-inventory-report"
```

默认会生成：

```text
file-inventory-report/
  智能分类/
    01_工作项目资料/
      01_客户A项目文件/
        client-a-meeting.txt
```

这个操作只复制文件，不移动、不删除、不修改原文件。重名文件会自动加后缀，复制清单会写入：

```text
file-inventory-report/智能分类/copy_manifest.json
```

先预演复制计划：

```bash
python scripts/copy_classified_files.py "./file-inventory-report" --dry-run
```

指定输出目录：

```bash
python scripts/copy_classified_files.py "./file-inventory-report" --output "D:/智能分类"
```

## 常用变体

快速扫描，不跑 OCR：

```bash
python scripts/scan_local_files.py "D:/Downloads" "D:/Documents" --output "./file-inventory-report" --cluster-method embedding --hierarchy-depth 2 --clusters auto
```

小规模试跑：

```bash
python scripts/scan_local_files.py "D:/Downloads" --max-files 500 --sample-chars 4000 --clusters auto --output "./trial-report"
```

只扫描常见资料文件：

```bash
python scripts/scan_local_files.py "D:/Downloads" --include-ext .pdf .docx .md .txt .xlsx .pptx .csv
```

不用 embedding，改用 TF-IDF baseline：

```bash
python scripts/scan_local_files.py "D:/Downloads" --cluster-method tfidf --output "./tfidf-baseline-report"
```

## 输出文件

- `report.html`：本地中文分类报告。
- `files.json`：完整文件记录、大类、小类、置信度和抽取状态。
- `files.csv`：适合表格查看的文件索引。
- `cluster_naming_context.json`：用于生成中文类别名的压缩上下文。
- `duplicate_groups.json`：疑似重复或近重复文件组。
- `智能分类/`：可选的分类复制结果目录。
- `copy_manifest.json`：分类复制清单。

## 安全原则

- 默认不修改用户原文件。
- 默认本地处理，不上传文件内容。
- 大文件会跳过正文抽取，但仍保留元数据。
- 低置信度文件会进入待人工复查，避免强行归错类。
- 身份证件、财务、合同、医疗、密钥和凭证类文件应由用户复查后再处理。
