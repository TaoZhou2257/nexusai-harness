#!/usr/bin/env python3
"""Audit Harness · 文本索引与检索（v1.0，SQLite FTS5）

用途：
  - build：把一批文本文件（.txt/.md）建成 SQLite FTS5 索引；
  - query：按关键词/短语检索，输出命中文件路径与片段。

边界：
  - 只做本地索引；不联网；
  - FTS5 需 Python 自带 sqlite3 支持 FTS5；不支持时给出明确提示；
  - 索引的是“文本文件”，不是原始扫描 PDF；OCR/解析后的文本请先落地为 .txt/.md。

用法：
  python audit_index.py build --text-root <目录> --db <index.db>
  python audit_index.py query --db <index.db> --q "关键词" --limit 10
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"
TEXT_EXT = {".txt", ".md", ".text"}


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_text(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iter_text_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() in TEXT_EXT:
                out.append(p)
    return out


def connect(db: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db))
    con.execute("PRAGMA journal_mode=WAL")
    return con


def build(text_root: Path, db: Path) -> int:
    if not text_root.is_dir():
        print(f"ERROR: 文本目录不存在：{text_root}", file=sys.stderr)
        return 2
    db.parent.mkdir(parents=True, exist_ok=True)
    con = connect(db)
    try:
        try:
            con.execute("DROP TABLE IF EXISTS docs")
            con.execute("DROP TABLE IF EXISTS docs_fts")
            con.execute("CREATE TABLE docs (id INTEGER PRIMARY KEY, path TEXT UNIQUE, sha256 TEXT, size INTEGER, mtime TEXT, text TEXT)")
            con.execute("CREATE VIRTUAL TABLE docs_fts USING fts5(path, text)")
        except sqlite3.OperationalError as e:
            print(f"ERROR: 当前 Python 的 sqlite3 不支持 FTS5，或建表失败：{e}", file=sys.stderr)
            print("请改用支持 FTS5 的 Python，或由 Harness 安装器提供运行时。", file=sys.stderr)
            return 2
        files = iter_text_files(text_root)
        n = 0
        for p in files:
            try:
                raw = p.read_bytes()
                text = raw.decode("utf-8", errors="replace")
                rel = p.relative_to(text_root).as_posix()
                cur = con.execute("INSERT INTO docs(path, sha256, size, mtime, text) VALUES (?,?,?,?,?)",
                                  (rel, sha256_text(raw), len(raw), now(), text))
                rowid = cur.lastrowid
                con.execute("INSERT INTO docs_fts(rowid, path, text) VALUES (?,?,?)", (rowid, rel, text))
                n += 1
            except Exception as e:  # noqa: BLE001
                print(f"WARN: 跳过 {p}: {type(e).__name__}: {e}", file=sys.stderr)
        con.commit()
        print(f"索引完成：{n} 个文本文件 -> {db}")
        return 0
    finally:
        con.close()


def query(db: Path, q: str, limit: int) -> int:
    if not db.is_file():
        print(f"ERROR: 索引不存在：{db}", file=sys.stderr)
        return 2
    con = sqlite3.connect(str(db))
    try:
        try:
            rows = con.execute(
                "SELECT path, snippet(docs_fts, 1, '[', ']', '...', 12) AS snip "
                "FROM docs_fts WHERE docs_fts MATCH ? ORDER BY rank LIMIT ?",
                (q, limit),
            ).fetchall()
        except sqlite3.OperationalError as e:
            print(f"ERROR: 查询失败（可能是 FTS5 不可用或查询语法不合法）：{e}", file=sys.stderr)
            return 2
        if not rows:
            print("没有命中。可以换关键词、缩短短语、或先确认文本是否已 OCR/解析落地。")
            return 0
        for path, snip in rows:
            print(f"{path}\n    {snip}")
        return 0
    finally:
        con.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Audit Harness 文本索引与检索")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="建立 FTS5 索引")
    b.add_argument("--text-root", required=True)
    b.add_argument("--db", required=True)
    q = sub.add_parser("query", help="检索")
    q.add_argument("--db", required=True)
    q.add_argument("--q", required=True)
    q.add_argument("--limit", type=int, default=10)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.cmd == "build":
        return build(Path(args.text_root), Path(args.db))
    if args.cmd == "query":
        return query(Path(args.db), args.q, args.limit)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
