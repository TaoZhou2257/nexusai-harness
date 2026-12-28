#!/usr/bin/env python3
"""Audit Harness · 工具自检与安装引导（v1.0）

检查：Python、7-Zip、Tesseract、Poppler、PowerShell、Windows OCR。
只检查与提示，不自动安装任何软件；安装由用户决定。
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

VERSION = "1.0.0"
HERE = Path(__file__).resolve().parent


def which_any(names: tuple[str, ...]) -> str:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return ""


def run(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or p.stderr or "").strip()
    except Exception as e:  # noqa: BLE001
        return 1, f"{type(e).__name__}: {e}"


def check() -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, hint: str = "") -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "hint": hint})

    py_ok = sys.version_info >= (3, 9)
    add("Python 3.9+", py_ok, sys.version.split()[0], "安装 Python 3.9 或更高版本，并把 python 加入 PATH。" if not py_ok else "")

    seven = which_any(("7z", "7za", "7zz"))
    add("7-Zip（7z/rar 列表与解压）", bool(seven), seven or "未找到",
        "安装 7-Zip 并把 7z 加入 PATH；本轮 .zip/.tar 仍可原生处理，.7z/.rar 会登记 tool_missing。")

    tesseract = which_any(("tesseract",))
    add("Tesseract（图片/跨平台 OCR 可选）", bool(tesseract), tesseract or "未找到",
        "可选：安装 Tesseract 与中文语言包；Windows 原生 OCR 也可用于 PDF。")

    pdftoppm = which_any(("pdftoppm",))
    add("Poppler pdftoppm（非 Windows 的 PDF 转图）", bool(pdftoppm), pdftoppm or "未找到",
        "非 Windows 如需用 Tesseract 做 PDF OCR：安装 Poppler（提供 pdftoppm）。")

    ps = which_any(("powershell", "pwsh"))
    add("PowerShell（Windows 原生 OCR 调用）", bool(ps), ps or "未找到",
        "Windows 10/11 一般自带 Windows PowerShell；无需额外安装。")

    ocr_script = HERE / "ocr_pdf.ps1"
    add("ocr_pdf.ps1 存在", ocr_script.is_file(), str(ocr_script) if ocr_script.is_file() else "缺失",
        "本工具应与 audit-toolchain skill 一起随包分发；缺失时重新安装 Harness。")

    win_ocr = ""
    if os.name == "nt" and ps:
        ps_cmd = (
            "$ErrorActionPreference='Stop';"
            "$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime];"
            "$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime];"
            "try{$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language 'zh-Hans-CN'));"
            "if($e){'OK'}else{'MISSING'}}catch{'ERR: '+$_.Exception.Message}"
        )
        rc, out = run([ps, "-NoProfile", "-Command", ps_cmd])
        win_ocr = out if rc == 0 else f"检查失败：{out[:160]}"
    add("Windows OCR（zh-Hans-CN）", win_ocr == "OK", win_ocr or "非 Windows 或未检查",
        "Windows 10/11 设置 → 时间和语言 → 语言 → 添加中文（简体）语言包；重试 ocr_pdf.ps1。")

    add("操作系统", True, f"{platform.system()} {platform.release()} ({os.name})")
    return {
        "tool": f"audit_doctor.py {VERSION}",
        "python": sys.executable,
        "checks": checks,
        "ok": all(c["ok"] for c in checks if c["name"] in ("Python 3.9+", "ocr_pdf.ps1 存在")),
    }


def main() -> int:
    res = check()
    if "--json" in sys.argv:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    print("审卫明审计工具检查")
    print(f"Python: {res['python']}")
    for c in res["checks"]:
        mark = "OK  " if c["ok"] else "缺  "
        print(f"[{mark}] {c['name']}: {c['detail']}")
        if not c["ok"] and c["hint"]:
            print(f"        → {c['hint']}")
    print("\n说明：本检查只读本机环境，不联网、不安装软件。缺什么由用户/安装器决定是否安装。")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
