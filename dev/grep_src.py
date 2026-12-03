#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在 GBK/ASCII 混合的 RTL / C 源里做正则检索（ops_grep 会跳过 invalid-encoding）。

用法:
    python grep_src.py <file> <regex> [context]
    python grep_src.py <dir> <regex> [context] --recursive
打印 "行号: 内容"，并附带上下文行。
"""
import io
import os
import re
import sys


def read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("latin-1", "replace")


def search(path, pat, ctx, out):
    text = read_text(path).replace("\r\n", "\n").split("\n")
    hits = [(i, ln) for i, ln in enumerate(text) if pat.search(ln)]
    if not hits:
        return 0
    out.append("=== %s  (%d hits)" % (path, len(hits)))
    for i, ln in hits:
        lo = max(0, i - ctx)
        hi = min(len(text), i + ctx + 1)
        for j in range(lo, hi):
            mark = ">" if j == i else " "
            out.append("%s%6d %s" % (mark, j + 1, text[j][:200]))
        if ctx:
            out.append("-" * 60)
    return len(hits)


def main():
    if len(sys.argv) < 3:
        sys.stderr.write("usage: grep_src.py <path> <regex> [ctx] [--recursive]\n")
        return 2
    path = sys.argv[1]
    pat = re.compile(sys.argv[2], re.I)
    ctx = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 0
    rec = "--recursive" in sys.argv
    out = []
    total = 0
    if os.path.isdir(path):
        exts = (".vhd", ".v", ".sv", ".c", ".h", ".md", ".tcl")
        for root, _dirs, files in os.walk(path):
            for f in sorted(files):
                if f.lower().endswith(exts):
                    total += search(os.path.join(root, f), pat, ctx, out)
    else:
        total = search(path, pat, ctx, out)
    sys.stdout.write("\n".join(out) + "\n")
    sys.stderr.write("total hits: %d\n" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
