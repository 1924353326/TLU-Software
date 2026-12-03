# -*- coding: utf-8 -*-
"""README 里 §10 的 md5 表 vs 实际文件（python 算，避免 PowerShell 编码问题）。"""
import hashlib
import io
import os
import re

ROOT = r"E:\TLU-Web"
s = io.open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
print("README: %d lines %d bytes U+FFFD=%d" % (
    s.count("\n") + 1, len(s.encode("utf-8")), s.count(chr(0xFFFD))))

rows = dict(re.findall(r"\| `([\w.]+)` \| `([0-9a-f]{32})` \|", s))
for name in ("index.html", "tlu_web.py", "tlu_hw.py", "tlu_regmap.py", "tlu_wr.py"):
    p = os.path.join(ROOT, "board", name)
    h = hashlib.md5(open(p, "rb").read()).hexdigest()
    got = rows.get(name)
    print("  %-14s doc=%s  file=%s  %s" % (name, got, h, "OK" if got == h else "MISMATCH"))

i = s.find("- **相对时间 / 绝对时间（TAI）**")
print("abs-time bullet at %d" % i)
if i > 0:
    print(s[i:i + 260])
