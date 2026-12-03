# -*- coding: utf-8 -*-
r"""校验 docs/*.md 与 README.md：编码、行数、表格断列、图片/文档链接。

用法：python dev\check_doc.py [file ...]
不带参数时检查 README.md 与 docs/ 下所有 .md。
"""
import io
import os
import re
import sys

try:                                    # 控制台是 GBK，遇到 →/⁻ 之类直接替换掉
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

def _find_root(start):
    """向上找到带 README.md 的目录；找不到就用脚本目录。"""
    d = os.path.dirname(os.path.abspath(start))
    for _ in range(4):
        if os.path.isfile(os.path.join(d, "README.md")):
            return d
        d = os.path.dirname(d)
    return os.path.dirname(os.path.abspath(start))


ROOT = _find_root(__file__)
TICK = re.compile(r"`[^`]*`")


def check(path):
    b = open(path, "rb").read()
    t = b.decode("utf-8", "replace")
    lines = t.split("\n")
    print("== %s" % os.path.relpath(path, ROOT))
    print("   bytes=%d lines=%d fffd=%d crlf=%d bom=%s h=%d" % (
        len(b), len(lines), t.count(u"\ufffd"), t.count("\r\n"),
        b[:3] == b"\xef\xbb\xbf", len([x for x in lines if x.startswith("#")])))

    # 表格行：代码块里的 | 会让列数错乱（已被 \| 转义的不算）
    bad = []
    for i, ln in enumerate(lines, 1):
        if not ln.startswith("|"):
            continue
        stripped = TICK.sub("CODE", ln)
        n_raw = ln.count("|") - ln.count(u"\\|")
        if n_raw != stripped.count("|"):
            bad.append((i, ln[:80]))
    if bad:
        print("   table rows with bare | inside code: %d" % len(bad))
        for i, ln in bad:
            print("     L%d %s" % (i, ln))

    # 图片与 md 链接
    base = os.path.dirname(path)
    miss = []
    for ref in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", t):
        if ref.startswith("http"):
            continue
        if not os.path.exists(os.path.join(base, ref)):
            miss.append(ref)
    for ref in re.findall(r"\]\((?!https?:|#)([^)#]+)\)", t):
        if ref.startswith("img/") or ref.endswith(".png"):
            continue
        if not os.path.exists(os.path.join(base, ref)):
            miss.append(ref)
    print("   broken refs: %s" % (miss if miss else "none"))


def main():
    args = sys.argv[1:]
    if args:
        files = [os.path.abspath(a) for a in args]
    else:
        files = [os.path.join(ROOT, "README.md")]
        d = os.path.join(ROOT, "docs")
        if os.path.isdir(d):
            files += [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.endswith(".md")]
    for f in files:
        check(f)


if __name__ == "__main__":
    main()
