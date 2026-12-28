# 审计工具矩阵（v1.0）

| 工具 | 用途 | 输入 → 输出 | 依赖 | 缺工具时 |
|---|---|---|---|---|
| `audit_doctor.py` | 环境自检与安装引导 | 无 → 检查清单 | Python 3.9+ | 由 Harness 安装器确保 Python 可用 |
| `audit_scan.py` | 递归扫描文件夹/文件/压缩包，生成清单 | 目录 → `manifest.jsonl` + `summary.json` | Python 标准库；7z（仅 7z/rar） | `.zip/.tar` 仍可跑；`.7z/.rar` 登记 `tool_missing` |
| `audit_ocr.py` | OCR 统一入口 | PDF/图片 → 文本 | Windows OCR（Windows+PDF）或 Tesseract（图片/非 Windows） | 明确报错并给出安装提示，不假装完成 |
| `ocr_pdf.ps1` | Windows 原生 PDF OCR | 无文字层 PDF → 逐页文本 | Windows 10/11 + PowerShell + zh-Hans-CN 语言包 | 改用 Tesseract+Poppler 或安装语言包 |
| `audit_index.py` | 文本索引与检索 | 文本目录 → SQLite FTS5；查询 → 命中 | Python 标准库 + sqlite3 FTS5 | 报 FTS5 不可用；换 Python 运行时或由 Harness 提供 |

## 输出回源字段

- 扫描：`path`、`archive_chain`、`sha256`、`size`、`status`、`error`、`cache_path`。
- OCR：输出文本的页标记（`===== 第 N 页 =====`）与源文件路径；引用时回到原件页/行。
- 索引：命中文本文件路径与片段；最终回到 `manifest.jsonl` 的源文件/包链/页/行。

## 环境说明

- Windows：PDF OCR 默认使用 Windows 原生 OCR，无需额外安装；图片 OCR 需要 Tesseract；7z/rar 需要 7-Zip。
- macOS/Linux：图片/PDF OCR 需要 Tesseract；PDF 另需 Poppler（`pdftoppm`）；7z/rar 需要 7-Zip/p7zip。
- 所有工具只读本地输入、写本地输出，不联网；原始资料不被修改或删除。
