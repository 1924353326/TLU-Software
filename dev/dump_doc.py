#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按行打印任意文本文件（自动 utf-8 / gbk 回退），供阅读 F: 上的工程文档与 RTL。

用法:
    python dump_doc.py <path> [start] [count]
默认打印全部行，带 6 位行号。
"""
import io
import sys


def read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc), enc
        except Exception:
            continue
    return raw.decode("latin-1", "replace"), "latin-1"


def main():
    if len(sys.argv) < 2:
        sys.stderr.write("usage: dump_doc.py <path> [start] [count]\n")
        return 2
    path = sys.argv[1]
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    text, enc = read_text(path)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    sys.stdout.write("# %s  enc=%s  lines=%d  bytes=%d\n"
                     % (path, enc, len(lines), len(text.encode("utf-8"))))
    end = len(lines) if count <= 0 else min(len(lines), start - 1 + count)
    out = []
    for i in range(start - 1, end):
        out.append("%6d %s" % (i + 1, lines[i]))
    sys.stdout.write("\n".join(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
