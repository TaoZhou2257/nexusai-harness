---
name: audit-toolchain
description: 审卫明审计工具链：递归扫描文件夹与嵌套压缩包、OCR、文本索引与检索、工具自检与安装引导。当任务涉及大批文件/文件夹、扫描件 OCR、压缩包、证据清单、检索、批量取证时先加载本 skill。
whenToUse: 用户要求扫描/穿透成百上千个文件夹、文档、压缩包；要做 OCR；要为大批材料建索引/检索；要检查审计工具是否齐备时。
version: 1.0.0
---

# 审卫明审计工具链

## 〇 一句话

**大目录不靠模型逐件读，靠确定性工具做全量枚举、哈希、OCR、索引与检索；模型做判断与追问。**

本 skill 的 `scripts/` 随包提供：
`audit_doctor.py`（环境检查）、`audit_scan.py`（递归扫描/清单）、`audit_ocr.py`（OCR 入口）、`ocr_pdf.ps1`（Windows 原生 PDF OCR）、`audit_index.py`（SQLite FTS5 索引/检索）。

> 以下命令中的 `scripts/...` 都相对本 skill 的 base directory。开始前先确定本 skill 的 base directory；在 Windows 上 Python 命令可用 `python` 或 `py`，以本机可用者为准。

## 一、先检查工具，再干活

运行：

```text
python scripts/audit_doctor.py
```

- 检查 Python、7-Zip、Tesseract、Poppler、PowerShell、Windows OCR。
- 缺工具时，按输出中的提示向用户说明**缺什么、为什么需要、怎么安装**；不要自动安装，不要静默跳过。
- 核心底线：**Python 3.9+ 与 `ocr_pdf.ps1` 是必需项**；Windows 上 PDF OCR 用系统自带 Windows OCR；图片 OCR 或非 Windows 的 PDF OCR 需 Tesseract（PDF 另需 Poppler）。

## 二、递归扫描与清单

```text
python scripts/audit_scan.py --root "<材料目录>" --out "<manifest.jsonl>" --summary "<summary.json>" --extract-cache "<缓存目录>"
```

- 递归枚举文件夹、文件、压缩包条目；逐件 sha256、大小、相对路径、扩展名、压缩包链。
- `.zip` / `.tar` 原生枚举；`.7z` / `.rar` 需系统有 7z（没有则登记 `tool_missing`，不静默跳过）。
- 支持嵌套 zip（受 `--max-archive-depth` 限制）；加密条目登记 `encrypted`；超大条目登记 `too_large`。
- `--extract-cache` 只把 zip/tar 内条目解到受控缓存，供 OCR/解析使用；**原件不动、不删除**。
- 失败逐件登记在 `summary.json` 的 `errors`；`error_count > 0` 时，不得宣称“已全量覆盖”。
- 建议把 `manifest/summary/cache` 放在被扫描目录之外；若放在目录内，工具会排除自身输出与缓存，避免自指。

清单关键字段：`record_type`、`doc_id`、`path`、`size`、`sha256`、`ext`、`kind`、`archive_chain`、`depth`、`status`、`error`、`cache_path`、`compress_size`、`crc32`。

## 三、OCR

```text
python scripts/audit_ocr.py --input "<文件.pdf 或图片>" --out "<文本.txt>"
```

- Windows + PDF：自动走 Windows 原生 OCR（`ocr_pdf.ps1`，zh-Hans-CN，逐页标记，断点续跑）。
- 图片：走 Tesseract（如已安装）。
- 非 Windows + PDF：走 Tesseract + Poppler `pdftoppm`（如已安装）。
- 缺引擎时会给出明确错误与安装提示；不要假装 OCR 已完成。
- **OCR 结果一律视为“未校对”**：不得当原文引用；对外结论回看原页/原件；OCR 文本与原件不一致时，以原件为准。

## 四、索引与检索

先把 OCR/解析后的文本落地为 `.txt` 或 `.md`（建议每页或每件一个文本文件，文件名保留可回源信息），再：

```text
python scripts/audit_index.py build --text-root "<文本目录>" --db "<index.db>"
python scripts/audit_index.py query --db "<index.db>" --q "<关键词或短语>" --limit 10
```

- 索引是本地 SQLite FTS5；只读本地文件，不联网。
- 检索命中给出文本文件路径与片段；**最终证据仍要回到 `manifest.jsonl` 的源文件/包链/页/行**。
- 不要用“搜到一个词”代替“这件事成立”；关键词命中只是线索。

## 五、批量作业纪律

1. **先小样本试跑**：先选 1 个文件夹/1 个压缩包/1 份扫描件，确认清单、OCR、索引的输出与回源路径，再跑全量。
2. **长任务放后台**：扫描/OCR 可能耗时；用后台作业，保留日志；不要阻塞对话。
3. **不静默跳过**：任何 `except` 都必须在 `summary.json` 或结果里留下登记；不报错地少件是最危险的。
4. **不把大目录读进上下文**：读 `summary.json`、抽样清单、索引命中；不要在对话里逐件复述。
5. **区分“有文件”与“能读”**：枚举成功不等于可打开；扫描件不等于有文字层；OCR 成功不等于准确。
6. **数据边界**：工具本身不联网、不上传原始审计资料；模型调用按 Harness 配置与本单位规定；只在用户授权范围内处理；输出最小必要内容。

## 六、最小工作流

1. `audit_doctor.py` → 缺什么先说明；
2. `audit_scan.py` → 全量清单 + 计数 + 异常；
3. 对需要识别的扫描件/图片 `audit_ocr.py` → 成文本；
4. `audit_index.py build` → 建索引；
5. `audit_index.py query` → 找候选，回 `manifest` 取源文件/包链/页/行；
6. 把材料交给 `shenweiming-audit` 技能做 J/V1–V12 判断；**工具输出不是审计结论**。

## 七、边界

- 本 skill 是工具使用与验收的方法层，不产生审计结论，不替代审计人员判断。
- 工具结果要带来源、计数、失败项；不能把“跑完了”说成“全查清了”。
- 不承诺未实现的能力：7z/rar 只列条目（除非另装 7z 并解到受控缓存）；加密包不解密；扫描件 OCR 有误差。
