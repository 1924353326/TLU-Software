# -*- coding: utf-8 -*-
"""把寄存器表 JSON 排版成「人看的」格式：对象按 2 空格缩进，但 bits 三元组与
两元素状态对压成一行，避免整页都是数字。

两份都处理：board/regmap-tlu.json（TLU 侧）与 board/regmap-wr.json（WR 侧）。

用法：python dev/regmap_fmt.py
"""
import io
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATHS = [os.path.join(ROOT, "board", n)
         for n in ("regmap-tlu.json", "regmap-wr.json")]

STR = r'"(?:[^"\\]|\\.)*"'
TRIPLE = re.compile(r'\[\n\s+(\d+),\n\s+(\d+),\n\s+(' + STR + r')\n\s+\]')
PAIR = re.compile(r'\[\n\s+(' + STR + r'),\n\s+(' + STR + r')\n\s+\]')


def format_text(d):
    """对象 -> 好看的 JSON 文本（bits 三元组与两元素状态对压成一行）。"""
    s = json.dumps(d, ensure_ascii=False, indent=2)
    s = TRIPLE.sub(lambda m: "[%s, %s, %s]" % m.groups(), s)
    s = PAIR.sub(lambda m: "[%s, %s]" % m.groups(), s)
    assert json.loads(s) == d, "formatting changed the document"
    return s + u"\n"


def main():
    for p in PATHS:
        d = json.load(io.open(p, encoding="utf-8"))
        s = format_text(d)
        io.open(p, "w", encoding="utf-8", newline="\n").write(s)
        print("%-18s %5d lines, %6d bytes" % (os.path.basename(p),
                                              len(s.splitlines()),
                                              len(s.encode("utf-8"))))


if __name__ == "__main__":
    main()
