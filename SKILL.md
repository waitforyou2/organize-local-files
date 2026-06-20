---
name: organize-local-files
description: 扫描本地文件夹并按主题整理散落文件。适用于用户想整理桌面、下载、文档、项目资料、PDF、Office、Markdown、文本、CSV、代码和图片资料时，抽取文件名、目录、正文、Office/PDF 文本和图片 OCR 内容，使用本地 embedding 或关键词方法生成非破坏式中文分类报告，包含大类、小类、置信度、待复查文件和疑似重复文件，并可按分类结果把原文件复制到“智能分类”目录。
---

# 本地文件资料分类

## 目标

用这个 skill 帮用户把散落在本地不同文件夹里的资料按主题分组，输出一份只读的中文分类建议报告。核心目标是分类准确、便于后续人工归档；默认不负责知识库导出、知识库检索或自动移动文件。

默认行为：

- 不移动、不删除、不重命名用户原文件。
- 优先使用本地 embedding 模型做语义聚类。
- 推荐默认使用“效果最好模式”：embedding 语义聚类 + Office/PDF 增强抽取 + 图片 OCR + 两层主题分类。
- 默认生成两层结构：先分大类，再在每个大类里细分小类。
- 报告中标出低置信度文件、待人工复查文件和疑似重复文件。
- 如果用户确认要落地整理，可把文件复制到新的 `智能分类` 目录；仍然不改动原文件。

## 推荐流程

1. 先确认用户要扫描的目录。第一次优先选桌面、下载、文档、项目目录或同步盘中的一两个目录，不要直接扫整块硬盘。
2. 如果用户要最好的分类效果，先安装 embedding、Office/PDF 和 OCR 的可选依赖，并准备本地 embedding 模型。
3. 优先使用“默认推荐：效果最好模式”命令生成报告。
4. 读取报告目录里的 `cluster_naming_context.json`，用 Agent/LLM 给大类和小类起简短中文名，写入 `cluster_names.json`。
5. 运行 `scripts/apply_cluster_names.py <report-dir>`，把中文名回写到 `files.json` 和 `report.html`。
6. 打开 `report.html`，向用户总结大类、小类、待复查文件、疑似重复文件和下一步整理建议。
7. 如果用户希望生成整理后的文件夹，运行 `scripts/copy_classified_files.py <report-dir>`，把原文件复制到 `智能分类/大类/小类/文件`。

## 安全规则

- 除非用户明确要求，否则不要移动、删除、重命名、上传或改写用户原文件。
- 抽取出的文件内容视为隐私数据，默认只在本地处理，并只生成本地报告。
- 大文件默认跳过正文抽取；图片、音视频、压缩包、可执行文件和未知二进制文件优先按元数据处理。
- 报告目录尽量放在被扫描目录之外，避免把报告再次纳入下一轮扫描。
- 分类复制功能只复制文件，不移动原文件；复制前可先用 `--dry-run` 预演。
- 身份证件、财务、合同、医疗、密钥和凭证类文件要提醒用户谨慎处理。

## 命令速查

这些命令都在 skill 目录下执行，脚本路径是相对 skill 目录的 `scripts/...`。

### 首次准备

安装语义聚类、Office/PDF 抽取和 OCR 的可选依赖：

```bash
python -m pip install -r scripts/requirements-embedding.txt
python -m pip install -r scripts/requirements-docs.txt
python -m pip install -r scripts/requirements-ocr.txt
```

下载默认本地 embedding 模型 `BAAI/bge-m3` 到 `models/bge-m3`：

```bash
python scripts/download_embedding_model.py
```

说明：embedding 依赖和模型用于提升主题分类准确度；Office/PDF 依赖用于更准确抽取 `.docx`、`.xlsx`、`.pptx` 和 `.pdf` 正文；OCR 依赖只在使用 `--ocr-images` 时需要。

### 默认推荐：效果最好模式

```bash
python scripts/scan_local_files.py "D:/Downloads" "D:/Documents" --output "./file-inventory-report" --cluster-method embedding --ocr-images --hierarchy-depth 2 --clusters auto --child-clusters-per-parent auto --sample-chars 12000
```

说明：这是优先推荐给用户的默认命令，目标是分类效果最好。它显式使用 embedding 语义聚类，开启图片 OCR，使用两层主题分类，并让脚本自动估计小类数量。只要已安装 `requirements-docs.txt`，Office/PDF 增强抽取会自动启用，包括 `.docx`、`.xlsx`、`.pptx` 和 `.pdf`；不要加 `--basic-extractors`。这个模式会比快速扫描更慢，尤其是图片多或文档很大时。

### 快速模式：不跑 OCR，但保留 embedding 和 Office/PDF 抽取

```bash
python scripts/scan_local_files.py "D:/Downloads" "D:/Documents" --output "./file-inventory-report" --cluster-method embedding --hierarchy-depth 2 --clusters auto
```

说明：适合图片很多、OCR 太慢，或用户想先快速看主题结构时使用。这个模式仍然使用 embedding 语义聚类；只要已安装 `requirements-docs.txt`，Office/PDF 增强抽取仍会自动启用。

### 先小规模试跑

```bash
python scripts/scan_local_files.py "D:/Downloads" --max-files 500 --sample-chars 4000 --clusters auto --output "./trial-report"
```

说明：适合第一次验证效果。`--max-files` 限制文件数，`--sample-chars` 限制每个文件最多抽取多少正文，`--clusters auto` 让脚本自动估计小类数量。

### 只扫描指定文件类型

```bash
python scripts/scan_local_files.py "D:/Downloads" --include-ext .pdf .docx .md .txt .xlsx .pptx .csv
```

说明：适合目录里混有大量安装包、视频、压缩包时，只整理常见资料文件。

### 开启本地图片 OCR

```bash
python scripts/scan_local_files.py "D:/Downloads" --ocr-images
```

说明：对图片运行本地 RapidOCR，把识别出的文字也纳入分类。图片多时会明显变慢。

### 控制层级深度

```bash
python scripts/scan_local_files.py "D:/Downloads" --hierarchy-depth 2 --child-clusters-per-parent 3
python scripts/scan_local_files.py "D:/Downloads" --hierarchy-depth 1
```

说明：`--hierarchy-depth 2` 是默认两层分类；`--child-clusters-per-parent 3` 表示每个大类最多细分 3 个小类；`--hierarchy-depth 1` 表示只生成一层扁平分类。

### 自定义大类主题

```bash
python scripts/scan_local_files.py "D:/Downloads" --parent-topics "./parent-topics.json"
```

说明：当用户有自己的大类体系时使用，例如医疗、房产、家庭、客户项目等。JSON 格式见“分类逻辑”。

### 对比轻量 baseline

```bash
python scripts/scan_local_files.py "D:/Downloads" --cluster-method tfidf --output "./tfidf-baseline-report"
```

说明：不用 embedding，只用 TF-IDF 关键词聚类。适合排查 embedding 依赖问题，或和默认语义聚类做效果对比。

### 替换 embedding 模型

```bash
python scripts/scan_local_files.py "D:/Downloads" --embedding-model "BAAI/bge-small-zh-v1.5"
python scripts/scan_local_files.py "D:/Downloads" --embedding-model "D:/models/my-embedding-model"
```

说明：可以使用 Hugging Face 模型名，也可以使用本地模型目录。默认模型仍是 skill 自带的 `models/bge-m3`。

### 中文命名回写

```bash
python scripts/apply_cluster_names.py "./file-inventory-report"
```

说明：在 Agent/LLM 根据 `cluster_naming_context.json` 写好 `cluster_names.json` 后运行，把中文类名写回报告。

### 按分类复制文件到“智能分类”

```bash
python scripts/copy_classified_files.py "./file-inventory-report"
```

说明：读取 `files.json`，在报告目录下创建 `智能分类` 文件夹，并按 `大类/小类/文件` 复制原文件。这个操作不移动、不删除、不重命名原文件；重名文件会自动加后缀避免覆盖。

先预演复制计划：

```bash
python scripts/copy_classified_files.py "./file-inventory-report" --dry-run
```

指定输出位置：

```bash
python scripts/copy_classified_files.py "./file-inventory-report" --output "D:/智能分类"
```

## 关键参数怎么选

- `--output`：指定报告输出目录。建议放在扫描目录外。
- `--max-files`：控制本次最多扫描多少文件。第一次试跑建议 300 到 1000。
- `--max-size-mb`：超过该大小的文件跳过正文抽取，但仍保留元数据。
- `--sample-chars`：每个文件最多保留多少正文样本参与分类。值越大越慢，但内容信息更多。
- `--include-ext`：只扫描指定后缀，适合先聚焦文档类资料。
- `--clusters auto`：自动估计小类数量。也可以传数字，例如 `--clusters 12`。
- `--hierarchy-depth 1`：只做一层分类。
- `--hierarchy-depth 2`：默认两层分类，先大类后小类。
- `--child-clusters-per-parent`：控制每个大类内部的小类数量，可传数字或 `auto`。
- `--parent-topics`：用用户自定义大类替换内置大类。
- `--ocr-images`：开启图片 OCR。
- `--basic-extractors`：强制使用轻量 Office/PDF 抽取，不依赖可选库。
- `--no-content`：只用文件名、目录、后缀等元数据分类。
- `--cluster-method tfidf`：不用 embedding，作为轻量备用方案。
- `copy_classified_files.py --dry-run`：只生成复制计划，不实际复制文件。
- `copy_classified_files.py --output <dir>`：指定 `智能分类` 输出位置。
- `copy_classified_files.py --flat`：只创建一层分类目录，不创建大类/小类两层。
- `copy_classified_files.py --preserve-source-folders`：在分类目录里保留原始相对路径，适合避免同名文件太多时混淆。

## 输出文件

脚本会写出：

- `report.html`：本地中文分类报告，优先给用户查看这个文件。
- `files.json`：完整文件记录、大类、小类、置信度和抽取状态。
- `files.csv`：适合表格查看的文件索引。
- `cluster_naming_context.json`：给 Agent/LLM 起中文类别名的压缩上下文。
- `duplicate_groups.json`：疑似重复或近重复文件组。
- `智能分类/`：可选的分类复制结果目录。
- `copy_manifest.json`：分类复制清单，记录每个原文件复制到哪里。

## 中文类别命名

Agent/LLM 只用于给已经聚好的大类和小类命名，不要让模型改动文件归类。

扫描后读取 `cluster_naming_context.json`，在报告目录写入 `cluster_names.json`：

```json
{
  "source": "agent",
  "parents": [
    {
      "parent_cluster": 1,
      "label_zh": "工作项目资料",
      "short_label": "工作项目",
      "description": "包含客户项目、合同、报价、会议纪要和实施计划等工作交付资料。",
      "confidence": "high",
      "reason": "子类集中围绕客户、合同、报价和实施计划。"
    }
  ],
  "clusters": [
    {
      "cluster": 1,
      "label_zh": "客户项目资料",
      "short_label": "客户项目",
      "description": "包含客户需求、会议纪要、报价和实施计划等项目文件。",
      "confidence": "high",
      "reason": "代表文件和关键词集中出现 client、meeting、quotation、requirements。"
    }
  ]
}
```

命名建议：

- 中文名尽量短，通常 4 到 12 个汉字。
- 大类命名成人能直接建文件夹的宽主题，例如 `工作项目资料`、`财务票据资料`、`学习研究资料`、`身份凭证资料`、`旅行生活资料`、`代码工具资料`。
- 小类命名具体主题，不要只命名文件类型，除非该类确实主要是某种文件。
- `Mixed / Review` 保持为 `待人工复查 / 混杂文件`。
- 依据示例文件名、相对路径、关键词、后缀和置信度计数命名。
- 不要把长篇私密内容复制进类别名或描述。

## 分类逻辑

脚本会抽取普通文本、Markdown、CSV、JSON、XML、HTML、源码类文件。Office/PDF 优先使用本地可选库：`python-docx`、`openpyxl`、`python-pptx`、`pypdf`；库不可用时回退到轻量 XML/PDF 抽取。用 `--basic-extractors` 可强制走轻量路径。

默认两层分类是自顶向下：

1. 先根据文件名、相对目录、正文/OCR 内容、后缀和强关键词，把文件分到内置大类。
2. 再在每个大类内部做细粒度聚类。
3. 低匹配或混杂文件进入 `待人工复查 / 混杂文件`。

内置大类包括工作项目、财务票据、学习研究、身份凭证、旅行生活、代码工具和待复查。用 `--parent-topics <json>` 可覆盖内置大类。

自定义大类主题 JSON 可以是列表，也可以是带 `topics` 字段的对象：

```json
{
  "topics": [
    {
      "key": "medical",
      "label": "Medical Records",
      "label_zh": "医疗健康资料",
      "keywords": ["medical", "hospital", "doctor", "insurance", "体检", "医院", "病历"]
    }
  ]
}
```

embedding 聚类使用本地 `sentence-transformers`。文件画像由文件标题、后缀、相对目录和抽取正文组成，不使用绝对路径，避免用户名、盘符和工作区路径造成噪声。

默认混合评分：

- 语义 embedding 相似度：`0.72`
- 文件名 token 相似度：`0.14`
- 相对目录 token 相似度：`0.06`
- 后缀相似度：`0.04`
- 正文关键词相似度：`0.04`

`--clusters <N>` 表示全局细类目标。由于每个命中的大类至少保留 1 个小类，最终小类数可能高于用户给出的较小 N。用 `--child-clusters-per-parent <N>` 可控制每个大类内部的细类数。

`--cluster-method tfidf` 可作为不依赖 embedding 的轻量 baseline，也支持两层自顶向下报告，但语义效果通常弱于 embedding。

## 置信度和复查

多文件小类主要使用 leave-one-out 评分：把文件从本类临时拿掉后，看它是否仍然匹配同类主题。

- `high`：主题匹配强，和其他类别区分明显。
- `medium`：分类基本合理，或和另一个类别较接近。
- `low`：匹配弱或容易混淆。

单文件小类没有同类邻居时，会结合父类主题规则给出中置信度提示。

默认会把低置信度文件移入 `待人工复查 / 混杂文件`。如果要保留所有文件在编号类中，可用 `--no-mixed-review`。阈值可用 `--low-confidence-score`、`--low-confidence-margin`、`--high-confidence-score`、`--high-confidence-margin` 调整。

## 疑似重复文件

报告包含 `疑似重复文件` 区块，并写出 `duplicate_groups.json`。

使用信号：

- 文件字节 hash，受 `--hash-max-size-mb` 限制。
- 正文 simhash。
- 标准化文件名相似度。
- embedding 语义相似度。

重复检测只做提示。不要根据报告自动删除或移动重复文件，除非用户在复查后明确要求。

常用参数：

```bash
python scripts/scan_local_files.py "D:/Downloads" --no-duplicate-detect
python scripts/scan_local_files.py "D:/Downloads" --hash-max-size-mb 200
python scripts/scan_local_files.py "D:/Downloads" --name-duplicate-threshold 0.90
python scripts/scan_local_files.py "D:/Downloads" --embedding-duplicate-threshold 0.94
python scripts/scan_local_files.py "D:/Downloads" --simhash-distance 5
```

## 分类复制

当用户对分类结果基本满意，可以使用 `scripts/copy_classified_files.py` 把原文件复制成新的分类目录。

默认结构：

```text
智能分类/
  01_工作项目资料/
    01_客户A项目文件/
      client-a-meeting.txt
  02_财务票据资料/
    04_报销票据记录/
      reimbursement-invoices.md
```

行为：

- 默认读取报告目录里的 `files.json`。
- 默认输出到报告目录下的 `智能分类`。
- 有大类时使用 `大类/小类/文件`；没有大类时使用 `小类/文件`。
- 默认保留原文件名，遇到同名冲突会追加后缀。
- 默认不覆盖已有文件；如果目标文件内容相同，会标记为已存在。
- 每次运行会写出 `copy_manifest.json`，方便核对原路径和复制后路径。
- 如需覆盖目标文件，可显式使用 `--overwrite`。

先用 `--dry-run` 看计划，再实际复制。复制完成后仍建议用户抽查 `待人工复查 / 混杂文件` 和低置信度文件。

## 本地 OCR

图片 OCR 使用 RapidOCR，可选开启，因为会增加扫描耗时。

```bash
python -m pip install -r scripts/requirements-ocr.txt
python scripts/scan_local_files.py "D:/Downloads" --ocr-images
```

行为：

- 只对 `.png`、`.jpg`、`.jpeg`、`.webp`、`.bmp`、`.tif`、`.tiff` 等图片扩展名运行 OCR。
- OCR 文本写入 `text_sample`，参与 embedding、关键词评分、置信度、重复检测和命名上下文。
- 大于 `--ocr-max-size-mb` 的图片会跳过 OCR。
- OCR 失败的损坏图片或占位图片仍会保留在报告中，并标记抽取状态。

## 解读报告

- 优先信任有重复项目名、客户名、日期、领域术语的紧密小类。
- `待人工复查 / 混杂文件` 是需要人工判断的清理桶，不适合作为最终知识库主题。
- 比起强行追求算法完美，人工合并少量相关小类通常更稳。
- 给用户总结时先讲大类结构，再讲每个大类下面的小类，最后列出低置信度和疑似重复文件。
