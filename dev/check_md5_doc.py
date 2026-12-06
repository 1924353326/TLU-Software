# -*- coding: utf-8 -*-
"""README 末尾「部署后指纹」表 vs 实际文件（python 算，避免 PowerShell 编码问题）。

用法：python dev/check_md5_doc.py   （从任何目录跑都行，ROOT 由脚本位置推出来）
"""
import hashlib
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ("index.html", "tlu_web.py", "tlu_hw.py", "tlu_regmap.py", "tlu_wr.py",
         "regmap-tlu.json", "regmap-wr.json")

s = io.open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
print("README: %d lines %d bytes U+FFFD=%d" % (
    s.count("\n") + 1, len(s.encode("utf-8")), s.count(chr(0xFFFD))))

rows = dict(re.findall(r"\| `([\w.\-]+)` \| `([0-9a-f]{32})` \|", s))
bad = 0
for name in FILES:
    p = os.path.join(ROOT, "board", name)
    if not os.path.exists(p):
        print("  %-16s MISSING FILE %s" % (name, p))
        bad += 1
        continue
    h = hashlib.md5(open(p, "rb").read()).hexdigest()
    got = rows.get(name)
    ok = got == h
    if not ok:
        bad += 1
    print("  %-16s doc=%s  file=%s  %s" % (name, got, h, "OK" if ok else "MISMATCH"))

print("rows in README: %d, checked: %d, bad: %d" % (len(rows), len(FILES), bad))
sys.exit(1 if bad else 0)
