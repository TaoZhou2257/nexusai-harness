#!/usr/bin/env python3
"""Audit Harness · 递归扫描与清单（v1.0）

用途：
  1. 递归枚举文件夹、文件与压缩包内条目；
  2. 逐件计算 sha256、大小、相对路径、扩展名与压缩包链；
  3. 生成 manifest.jsonl 与 summary.json；
  4. 可选把 zip/tar 内条目解到受控缓存，供 OCR/解析使用。

边界：
  - 不修改、不删除原件；
  - 不跟随符号链接；
  - zip/tar 原生枚举；7z/rar 需要系统有 7z（否则登记 tool_missing，不静默跳过）；
  - 加密包登记为 encrypted，不解密；
  - 嵌套压缩包按 --max-archive-depth 控制；
  - 失败逐件登记，不静默跳过。

用法：
  python audit_scan.py --root <目录> --out <manifest.jsonl> --summary <summary.json>
  python audit_scan.py --root <目录> --out <manifest.jsonl> --summary <summary.json> --extract-cache <缓存目录>
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.0.0"
ARCHIVE_EXT = {".zip", ".7z", ".rar", ".tar", ".tgz", ".tbz", ".tbz2", ".txz", ".tar.gz", ".tar.bz2", ".tar.xz"}
SEVEN_CANDIDATES = ("7z", "7za", "7zz")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def long_path(p: str) -> str:
    """Windows 长路径前缀；每个文件系统调用都走这里。"""
    if os.name == "nt":
        p = os.path.abspath(p)
        if p.startswith("\\\\?\\"):
            return p
        if p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + p.lstrip("\\")
        return "\\\\?\\" + p
    return p


def posix(p: str) -> str:
    return p.replace(os.sep, "/")


def norm_compare(p: str) -> str:
    """用于排除自身输出的路径比较：去掉 Windows 长路径前缀后规范大小写。"""
    p = os.path.abspath(p)
    if p.startswith("\\\\?\\UNC\\"):
        p = "\\\\" + p[8:]
    elif p.startswith("\\\\?\\"):
        p = p[4:]
    return os.path.normcase(p)


def doc_id(logical: str) -> str:
    return "doc-" + hashlib.sha256(logical.encode("utf-8", "replace")).hexdigest()[:16]


def sha256_file(path: str, max_bytes: int = 0) -> tuple[str | None, str]:
    h = hashlib.sha256()
    total = 0
    try:
        with open(long_path(path), "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if max_bytes and total > max_bytes:
                    return None, "too_large"
                h.update(chunk)
            return h.hexdigest(), "ok"
    except Exception as e:  # noqa: BLE001 - 逐件登记，不中断全批
        return None, f"error: {type(e).__name__}: {e}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_member_path(name: str) -> str | None:
    """返回解缓存用的安全相对路径；拒绝绝对路径、.. 与盘符。"""
    n = name.replace("\\", "/")
    while n.startswith("./"):
        n = n[2:]
    if not n or n.startswith("/") or (len(n) >= 2 and n[1] == ":"):
        return None
    parts = []
    for part in n.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


class Scanner:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.out_path = Path(args.out)
        self.summary_path = Path(args.summary)
        self.cache_dir = Path(args.extract_cache) if args.extract_cache else None
        self._exclude_files = {norm_compare(str(self.out_path)), norm_compare(str(self.summary_path))}
        self._exclude_dirs = {norm_compare(str(self.cache_dir))} if self.cache_dir else set()
        self.max_depth = args.max_depth
        self.max_archive_depth = args.max_archive_depth
        self.max_hash_bytes = args.max_hash_bytes
        self.max_entry_bytes = args.max_entry_bytes
        self.include_archives = not args.no_archives
        self.seven = next((shutil.which(x) for x in SEVEN_CANDIDATES if shutil.which(x)), None)
        self.counts: dict[str, int] = {
            "dirs_seen": 0,
            "files_seen": 0,
            "files_ok": 0,
            "files_error": 0,
            "symlinks_skipped": 0,
            "archives_seen": 0,
            "archive_entries_seen": 0,
            "archive_entries_ok": 0,
            "archive_entries_error": 0,
            "archive_entries_encrypted": 0,
            "archive_entries_too_large": 0,
            "archives_tool_missing": 0,
            "total_file_bytes": 0,
            "archive_entry_bytes": 0,
            "records_written": 0,
        }
        self.errors: list[dict[str, Any]] = []
        self.started = now()
        self.t0 = time.time()
        self._out = None

    def __enter__(self) -> "Scanner":
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        self._out = open(self.out_path, "w", encoding="utf-8", newline="\n")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._out:
            self._out.close()

    def emit(self, rec: dict[str, Any]) -> None:
        base = {"schema": "audit-manifest/v1", "scanned_at": now()}
        base.update(rec)
        self._out.write(json.dumps(base, ensure_ascii=False) + "\n")
        self.counts["records_written"] += 1

    def record_error(self, rel: str, message: str, kind: str = "error") -> None:
        self.errors.append({"path": rel, "error": message})
        self.emit({
            "record_type": "error",
            "doc_id": doc_id(rel),
            "path": rel,
            "kind": kind,
            "status": "error",
            "error": message,
        })

    def _cache_target(self, base: Path, name: str) -> Path | None:
        safe = safe_member_path(name)
        if safe is None:
            return None
        target = base / Path(safe)
        try:
            target.resolve().relative_to(base.resolve())
        except Exception:
            return None
        return target

    def _scan_dir(self, full_dir: str, rel_dir: str, depth: int) -> None:
        try:
            entries = list(os.scandir(long_path(full_dir)))
        except Exception as e:  # noqa: BLE001
            self.record_error(rel_dir or ".", f"无法枚举目录: {type(e).__name__}: {e}", "dir_error")
            return
        for entry in entries:
            name = entry.name
            rel = f"{rel_dir}/{name}" if rel_dir else name
            rel = posix(rel)
            try:
                if self._is_excluded(entry.path):
                    # 输出清单、汇总与解缓存目录不进入被扫描集合，避免自指。
                    continue
                if entry.is_symlink():
                    self.counts["symlinks_skipped"] += 1
                    self.emit({
                        "record_type": "file", "doc_id": doc_id(rel), "path": rel,
                        "kind": "symlink", "status": "skipped", "error": "符号链接不跟随",
                    })
                    continue
                if entry.is_dir(follow_symlinks=False):
                    self.counts["dirs_seen"] += 1
                    if depth >= self.max_depth:
                        self.record_error(rel, f"超过最大目录深度 {self.max_depth}", "dir_error")
                    else:
                        self._scan_dir(entry.path, rel, depth + 1)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    self.emit({
                        "record_type": "file", "doc_id": doc_id(rel), "path": rel,
                        "kind": "other", "status": "skipped", "error": "非普通文件",
                    })
                    continue
                self._scan_file(entry.path, rel, depth)
            except Exception as e:  # noqa: BLE001
                self.record_error(rel, f"{type(e).__name__}: {e}")
                self.counts["files_error"] += 1

    def _is_excluded(self, path: str) -> bool:
        n = norm_compare(path)
        if n in self._exclude_files:
            return True
        for d in self._exclude_dirs:
            if n == d or n.startswith(d + os.sep):
                return True
        return False

    def _scan_file(self, full_path: str, rel: str, depth: int) -> None:
        self.counts["files_seen"] += 1
        try:
            st = os.stat(long_path(full_path), follow_symlinks=False)
            size = int(st.st_size)
            mtime = datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
        except Exception as e:  # noqa: BLE001
            size = None
            mtime = None
        ext = Path(rel).suffix.lower()
        lower = rel.lower()
        is_archive = any(lower.endswith(x) for x in (".zip", ".7z", ".rar", ".tar", ".tgz", ".tbz", ".tbz2", ".txz", ".tar.gz", ".tar.bz2", ".tar.xz"))
        sha, hs = sha256_file(full_path, self.max_hash_bytes) if size is None or not self.max_hash_bytes or (size <= self.max_hash_bytes) else (None, "too_large")
        if hs == "ok":
            self.counts["files_ok"] += 1
        else:
            self.counts["files_error"] += 1
            self.errors.append({"path": rel, "error": hs})
        if size:
            self.counts["total_file_bytes"] += size
        rec = {
            "record_type": "file",
            "doc_id": doc_id(rel),
            "path": rel,
            "name": os.path.basename(rel),
            "size": size,
            "mtime": mtime,
            "sha256": sha,
            "hash_status": hs,
            "ext": ext,
            "kind": "archive" if is_archive else "file",
            "archive_chain": [],
            "depth": 0,
            "status": "ok" if hs == "ok" else "error",
            "error": "" if hs == "ok" else hs,
        }
        if self.cache_dir and not is_archive:
            # 普通文件不复制；OCR/解析直接读原件。
            pass
        self.emit(rec)
        if is_archive and self.include_archives:
            self.counts["archives_seen"] += 1
            self._scan_archive(full_path, rel, [rel], depth + 1, self.cache_dir / "archives" / doc_id(rel) if self.cache_dir else None)

    # ---------- 压缩包 ----------
    def _scan_archive(self, full_path: str, archive_rel: str, chain: list[str], depth: int, cache_base: Path | None) -> None:
        lower = archive_rel.lower()
        if lower.endswith(".zip"):
            self._scan_zip_path(full_path, archive_rel, chain, depth, cache_base)
        elif lower.endswith((".tar", ".tgz", ".tbz", ".tbz2", ".txz", ".tar.gz", ".tar.bz2", ".tar.xz")):
            self._scan_tar_path(full_path, archive_rel, chain, depth, cache_base)
        elif lower.endswith((".7z", ".rar")):
            self._scan_7z(full_path, archive_rel, chain, depth)
        else:
            self.record_error(archive_rel, "未识别的压缩包格式", "archive_error")

    def _emit_entry(self, entry_rel: str, name: str, size: int | None, sha: str | None,
                    status: str, chain: list[str], depth: int, error: str = "",
                    extra: dict[str, Any] | None = None) -> None:
        self.counts["archive_entries_seen"] += 1
        if status == "ok":
            self.counts["archive_entries_ok"] += 1
        elif status == "encrypted":
            self.counts["archive_entries_encrypted"] += 1
        elif status == "too_large":
            self.counts["archive_entries_too_large"] += 1
        else:
            self.counts["archive_entries_error"] += 1
            self.errors.append({"path": entry_rel, "error": error or status})
        if size:
            self.counts["archive_entry_bytes"] += size
        rec = {
            "record_type": "archive_entry",
            "doc_id": doc_id(entry_rel),
            "path": entry_rel,
            "name": name,
            "size": size,
            "sha256": sha,
            "hash_status": "ok" if status == "ok" else status,
            "ext": Path(name).suffix.lower(),
            "kind": "archive" if name.lower().endswith(tuple(ARCHIVE_EXT)) else "file",
            "archive_chain": chain,
            "depth": depth,
            "status": status,
            "error": error,
        }
        if extra:
            rec.update(extra)
        self.emit(rec)

    def _scan_zip_path(self, full_path: str, archive_rel: str, chain: list[str], depth: int, cache_base: Path | None) -> None:
        try:
            with zipfile.ZipFile(long_path(full_path)) as zf:
                self._scan_zip_obj(zf, archive_rel, chain, depth, cache_base)
        except Exception as e:  # noqa: BLE001
            self.record_error(archive_rel, f"zip 读取失败: {type(e).__name__}: {e}", "archive_error")

    def _scan_zip_obj(self, zf: zipfile.ZipFile, archive_rel: str, chain: list[str], depth: int, cache_base: Path | None) -> None:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            entry_rel = f"{archive_rel}!{name}"
            extra: dict[str, Any] = {"compress_size": info.compress_size, "crc32": format(info.CRC & 0xFFFFFFFF, "08x")}
            data = None
            sha = None
            status = "ok"
            err = ""
            try:
                if info.flag_bits & 0x1:
                    status = "encrypted"
                    err = "压缩包条目已加密，未解密"
                elif info.file_size > self.max_entry_bytes:
                    status = "too_large"
                    err = f"条目大于 {self.max_entry_bytes} 字节，未取内容"
                else:
                    with zf.open(info) as f:
                        data = f.read()
                    sha = sha256_bytes(data)
            except NotImplementedError as e:
                status = "error"
                err = f"不支持的压缩算法: {e}"
            except Exception as e:  # noqa: BLE001
                status = "error"
                err = f"{type(e).__name__}: {e}"
            cache_path = ""
            if data is not None and cache_base is not None and status == "ok":
                target = self._cache_target(cache_base, name)
                if target is not None:
                    try:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(data)
                        cache_path = posix(str(target))
                    except Exception as e:  # noqa: BLE001
                        err = f"解缓存失败: {type(e).__name__}: {e}"
                        status = "error"
                else:
                    err = "条目不安全（绝对路径/..）"
                    status = "error"
            extra["cache_path"] = cache_path
            self._emit_entry(entry_rel, name, info.file_size, sha, status, chain, depth, err, extra)
            if data is not None and name.lower().endswith(".zip") and depth < self.max_archive_depth:
                try:
                    with zipfile.ZipFile(io.BytesIO(data)) as inner:
                        self._scan_zip_obj(inner, entry_rel, chain + [entry_rel], depth + 1,
                                           (cache_base / doc_id(entry_rel)) if cache_base else None)
                except Exception as e:  # noqa: BLE001
                    self.record_error(entry_rel, f"嵌套 zip 读取失败: {type(e).__name__}: {e}", "archive_error")

    def _scan_tar_path(self, full_path: str, archive_rel: str, chain: list[str], depth: int, cache_base: Path | None) -> None:
        try:
            with tarfile.open(long_path(full_path), mode="r:*") as tf:
                for member in tf.getmembers():
                    if not member.isfile():
                        continue
                    name = member.name.replace("\\", "/")
                    entry_rel = f"{archive_rel}!{name}"
                    status = "ok"
                    err = ""
                    data = None
                    sha = None
                    if member.size > self.max_entry_bytes:
                        status = "too_large"
                        err = f"条目大于 {self.max_entry_bytes} 字节，未取内容"
                    else:
                        try:
                            f = tf.extractfile(member)
                            if f is None:
                                status = "error"
                                err = "tar 条目无法读取"
                            else:
                                data = f.read()
                                sha = sha256_bytes(data)
                        except Exception as e:  # noqa: BLE001
                            status = "error"
                            err = f"{type(e).__name__}: {e}"
                    cache_path = ""
                    if data is not None and cache_base is not None and status == "ok":
                        target = self._cache_target(cache_base, name)
                        if target is not None:
                            try:
                                target.parent.mkdir(parents=True, exist_ok=True)
                                target.write_bytes(data)
                                cache_path = posix(str(target))
                            except Exception as e:  # noqa: BLE001
                                status = "error"
                                err = f"解缓存失败: {type(e).__name__}: {e}"
                        else:
                            status = "error"
                            err = "条目不安全（绝对路径/..）"
                    self._emit_entry(entry_rel, name, member.size, sha, status, chain, depth, err,
                                     {"cache_path": cache_path})
                    if data is not None and name.lower().endswith(".zip") and depth < self.max_archive_depth:
                        try:
                            with zipfile.ZipFile(io.BytesIO(data)) as inner:
                                self._scan_zip_obj(inner, entry_rel, chain + [entry_rel], depth + 1,
                                                   (cache_base / doc_id(entry_rel)) if cache_base else None)
                        except Exception as e:  # noqa: BLE001
                            self.record_error(entry_rel, f"嵌套 zip 读取失败: {type(e).__name__}: {e}", "archive_error")
        except Exception as e:  # noqa: BLE001
            self.record_error(archive_rel, f"tar 读取失败: {type(e).__name__}: {e}", "archive_error")

    def _scan_7z(self, full_path: str, archive_rel: str, chain: list[str], depth: int) -> None:
        if not self.seven:
            self.counts["archives_tool_missing"] += 1
            self.record_error(archive_rel, "未找到 7z/7za/7zz；请安装 7-Zip 后重扫（7z/rar 仅列条目，不静默跳过）", "archive_tool_missing")
            return
        try:
            proc = subprocess.run([self.seven, "l", "-slt", long_path(full_path)], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=600)
        except Exception as e:  # noqa: BLE001
            self.record_error(archive_rel, f"7z 调用失败: {type(e).__name__}: {e}", "archive_error")
            return
        if proc.returncode != 0:
            self.record_error(archive_rel, f"7z 返回 {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:300]}", "archive_error")
            return
        cur: dict[str, str] = {}
        def flush() -> None:
            if not cur:
                return
            p = cur.get("Path", "")
            folder = cur.get("Folder", "")
            if p and folder != "+":
                name = p.replace("\\", "/")
                entry_rel = f"{archive_rel}!{name}"
                size = None
                try:
                    size = int(cur.get("Size", "") or 0)
                except ValueError:
                    size = None
                encrypted = cur.get("Encrypted", "") == "+"
                status = "encrypted" if encrypted else "listed_only"
                err = "已加密，未解密" if encrypted else "7z/rar 仅列条目；如需 OCR，请用 7z 解到受控缓存"
                self._emit_entry(entry_rel, name, size, None, status, chain, depth, err,
                                 {"archive_tool": "7z", "extract_hint": "use 7z x to a controlled cache"})
            cur.clear()
        for line in proc.stdout.splitlines():
            if not line.strip():
                flush()
                continue
            if " = " in line:
                k, v = line.split(" = ", 1)
                cur[k.strip()] = v.strip()
        flush()

    def finish(self) -> dict[str, Any]:
        summary = {
            "schema": "audit-scan-summary/v1",
            "tool": f"audit_scan.py {VERSION}",
            "python": sys.version.split()[0],
            "platform": os.name,
            "root_label": Path(self.args.root).name or "root",
            "include_archives": self.include_archives,
            "max_depth": self.max_depth,
            "max_archive_depth": self.max_archive_depth,
            "started_at": self.started,
            "finished_at": now(),
            "duration_s": round(time.time() - self.t0, 3),
            "seven_zip": self.seven or "",
            "counts": self.counts,
            "errors": self.errors[:500],
            "error_count": len(self.errors),
            "manifest": str(self.out_path),
            "extract_cache": str(self.cache_dir) if self.cache_dir else "",
        }
        self.summary_path.parent.mkdir(parents=True, exist_ok=True)
        self.summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Audit Harness：递归扫描文件夹、文件与压缩包，生成清单。")
    p.add_argument("--root", required=True, help="要扫描的根目录")
    p.add_argument("--out", required=True, help="manifest.jsonl 输出路径")
    p.add_argument("--summary", required=True, help="summary.json 输出路径")
    p.add_argument("--extract-cache", default="", help="可选：zip/tar 内条目解到该缓存目录（供 OCR/解析）")
    p.add_argument("--no-archives", action="store_true", help="不枚举压缩包内条目")
    p.add_argument("--max-depth", type=int, default=64, help="最大目录深度（默认 64）")
    p.add_argument("--max-archive-depth", type=int, default=3, help="嵌套压缩包最大深度（默认 3）")
    p.add_argument("--max-hash-bytes", type=int, default=0, help="单件哈希上限；0 表示不限")
    p.add_argument("--max-entry-bytes", type=int, default=256 * 1024 * 1024, help="压缩包条目取内容上限（默认 256 MiB）")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = os.path.abspath(args.root)
    if not os.path.isdir(long_path(root)):
        print(f"ERROR: 根目录不存在或不是目录：{args.root}", file=sys.stderr)
        return 2
    with Scanner(args) as sc:
        sc._scan_dir(root, "", 0)
        summary = sc.finish()
    c = summary["counts"]
    print(f"扫描完成：目录 {c['dirs_seen']}，文件 {c['files_seen']}，压缩包 {c['archives_seen']}，"
          f"包内条目 {c['archive_entries_seen']}，异常 {summary['error_count']}")
    print(f"manifest: {args.out}")
    print(f"summary : {args.summary}")
    if summary["error_count"]:
        print("有异常，请查看 summary.json 的 errors；不要对外宣称“已全量覆盖”。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
