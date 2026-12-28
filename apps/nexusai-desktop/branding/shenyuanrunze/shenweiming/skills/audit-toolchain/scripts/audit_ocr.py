#!/usr/bin/env python3
"""Audit Harness · OCR 统一入口（v1.0）

支持：
  - Windows + PDF：Windows 原生 OCR（Windows.Data.Pdf + Windows.Media.Ocr，zh-Hans-CN）；
  - 图片：Tesseract（如已安装）；
  - 非 Windows + PDF：Tesseract + Poppler pdftoppm（如已安装）。

边界：
  - OCR 结果一律视为“未校对”，不得当原文；引用前按原页图像/原件复核；
  - 只读输入、写输出；不联网；
  - 缺工具时给出明确提示，不静默失败。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "1.0.0"
HERE = Path(__file__).resolve().parent


def run(cmd: list[str], timeout: int = 0) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=None if timeout <= 0 else timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return 1, f"{type(e).__name__}: {e}"


def add_header(out: Path, engine: str, lang: str, input_name: str) -> None:
    """在 OCR 文本首行标注“未校对”与引擎；已有则不重复。"""
    try:
        text = out.read_text(encoding="utf-8", errors="replace")
        if text.startswith("# OCR 未校对"):
            return
        header = f"# OCR 未校对；engine={engine}；lang={lang}；input={input_name}\n"
        out.write_text(header + text, encoding="utf-8")
    except Exception:
        pass


def windows_pdf_ocr(inp: Path, out: Path) -> int:
    ps = shutil.which("powershell") or shutil.which("pwsh")
    script = HERE / "ocr_pdf.ps1"
    if not ps:
        print("缺 PowerShell；Windows 原生 PDF OCR 需要 Windows PowerShell。", file=sys.stderr)
        return 2
    if not script.is_file():
        print(f"缺 OCR 脚本：{script}", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    rc, log = run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Pdf", str(inp), "-Out", str(out)])
    if rc != 0:
        print("Windows 原生 OCR 失败：", file=sys.stderr)
        print(log[-1200:], file=sys.stderr)
        print("请运行 audit_doctor.py 检查 Windows OCR/中文语言包；或安装 Tesseract 后用 --engine tesseract。", file=sys.stderr)
        return 2
    add_header(out, "windows-ocr", "zh-Hans-CN", inp.name)
    return 0


def tesseract_image(inp: Path, out: Path, lang: str) -> int:
    tess = shutil.which("tesseract")
    if not tess:
        print("缺 Tesseract；请安装 Tesseract 与中文语言包（chi_sim），或使用 Windows 原生 OCR（PDF）。", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    base = out.with_suffix("")
    rc, log = run([tess, str(inp), str(base), "-l", lang])
    if rc != 0:
        print("Tesseract 失败：", file=sys.stderr)
        print(log[-1200:], file=sys.stderr)
        return 2
    produced = base.with_suffix(".txt")
    if not produced.is_file():
        # 某些版本会在目标路径后追加 .txt
        produced = Path(str(base) + ".txt")
    if produced.resolve() != out.resolve():
        shutil.copyfile(produced, out)
        try:
            produced.unlink()
        except OSError:
            pass
    add_header(out, "tesseract", lang, inp.name)
    return 0


def tesseract_pdf(inp: Path, out: Path, lang: str, dpi: int) -> int:
    tess = shutil.which("tesseract")
    pdftoppm = shutil.which("pdftoppm")
    if not tess or not pdftoppm:
        print("缺 Tesseract 或 pdftoppm；非 Windows 的 PDF OCR 需要两者（Poppler + Tesseract）。", file=sys.stderr)
        print("也可在 Windows 上使用 Windows 原生 OCR。", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="audit_ocr_") as td:
        tmp = Path(td)
        prefix = tmp / "page"
        rc, log = run([pdftoppm, "-r", str(dpi), "-png", str(inp), str(prefix)])
        if rc != 0:
            print("pdftoppm 失败：", file=sys.stderr)
            print(log[-1200:], file=sys.stderr)
            return 2
        pages = sorted(tmp.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]) if p.stem.split("-")[-1].isdigit() else 0)
        if not pages:
            print("pdftoppm 未产生页面图像；请检查输入 PDF。", file=sys.stderr)
            return 2
        chunks: list[str] = []
        for i, png in enumerate(pages, 1):
            base = tmp / f"ocr-{i}"
            rc, log = run([tess, str(png), str(base), "-l", lang])
            if rc != 0:
                print(f"第 {i} 页 OCR 失败：", file=sys.stderr)
                print(log[-800:], file=sys.stderr)
                return 2
            txt = base.with_suffix(".txt")
            chunks.append(f"===== 第 {i} 页 =====\n" + (txt.read_text(encoding="utf-8", errors="replace") if txt.is_file() else ""))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(chunks), encoding="utf-8")
        add_header(out, "tesseract", lang, inp.name)
        return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Audit Harness OCR 统一入口")
    p.add_argument("--input", required=True, help="输入 PDF 或图片")
    p.add_argument("--out", required=True, help="输出文本路径")
    p.add_argument("--lang", default="chi_sim+eng", help="Tesseract 语言（默认 chi_sim+eng）")
    p.add_argument("--engine", choices=["auto", "windows", "tesseract"], default="auto")
    p.add_argument("--dpi", type=int, default=300, help="PDF 转图 DPI（Tesseract 路径，默认 300）")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    inp = Path(args.input)
    out = Path(args.out)
    if not inp.is_file():
        print(f"ERROR: 输入不存在：{inp}", file=sys.stderr)
        return 2
    suffix = inp.suffix.lower()
    if args.engine == "windows":
        if os.name != "nt" or suffix != ".pdf":
            print("Windows 引擎只支持 Windows 上的 PDF；图片或非 Windows 请用 --engine tesseract。", file=sys.stderr)
            return 2
        return windows_pdf_ocr(inp, out)
    if args.engine == "tesseract":
        if suffix == ".pdf":
            return tesseract_pdf(inp, out, args.lang, args.dpi)
        return tesseract_image(inp, out, args.lang)
    # auto
    if os.name == "nt" and suffix == ".pdf":
        return windows_pdf_ocr(inp, out)
    if suffix == ".pdf":
        return tesseract_pdf(inp, out, args.lang, args.dpi)
    return tesseract_image(inp, out, args.lang)


if __name__ == "__main__":
    raise SystemExit(main())
