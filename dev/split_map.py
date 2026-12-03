# -*- coding: utf-8 -*-
"""把旧的单文件 regmap.json 拆成两份（一次性迁移工具）。

    board/regmap-tlu.json   TLU 侧：0x40000000 窗口的 cfg / sts
    board/regmap-wr.json    WR  侧：0x80080000 窗口 + 0x42C00000 AXI-UARTLite

拆完 `board/regmap.json` 就可以删掉：两个模块各自只认自己那份。
已经拆过（两份都在、旧文件不在）时什么都不做，直接退出。

用法：
    python dev/split_map.py            # 拆分（旧文件存在才动）
    python dev/split_map.py --force    # 即使两份都在也按旧文件重新生成
"""

from __future__ import print_function

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import regmap_fmt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOARD = os.path.join(ROOT, "board")
SRC = os.path.join(BOARD, "regmap.json")
DST_TLU = os.path.join(BOARD, "regmap-tlu.json")
DST_WR = os.path.join(BOARD, "regmap-wr.json")

TLU_NOTE = (u"TLU 控制台 · TLU 侧寄存器表（0x40000000 窗口：cfg 可写、sts 只读）。"
            u"界面的寄存器名、地址、所属模块、逐位说明以及 /api/meta 都从这里读；"
            u"改完只需重新部署这一个文件。")
WR_NOTE = (u"TLU 控制台 · White Rabbit 侧寄存器表（寄存器窗口 0x80080000，"
           u"AXI-UARTLite 0x42C00000）。WR 页的子块、寄存器名、逐位说明、"
           u"可写白名单、波特率表都从这里读；改完只需重新部署这一个文件。")

TLU_KEYS = ("base", "cfg", "sts")
WR_KEYS = ("window_base", "ulite_base", "blocks", "names", "notes",
           "servostate", "ptpstate", "writable", "bcr")

WR_DEFAULTS = {"window_base": "0x80080000", "ulite_base": "0x42C00000"}


def build(src):
    tlu, wr = src["tlu"], src["wr"]
    ver, upd = src.get("version", 1), src.get("updated", "2026-11-26")

    tlu_doc = {"_note": TLU_NOTE, "version": ver, "updated": upd}
    for k in TLU_KEYS:
        if k == "base":
            tlu_doc[k] = tlu.get(k, "0x40000000")
        else:
            tlu_doc[k] = tlu[k]

    wr_doc = {"_note": WR_NOTE, "version": ver, "updated": upd}
    for k in WR_KEYS:
        wr_doc[k] = wr[k] if k in wr else WR_DEFAULTS[k]
    return tlu_doc, wr_doc


def dump(path, doc):
    s = regmap_fmt.format_text(doc)
    assert json.loads(s) == doc, "round-trip changed %s" % path
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)
    return len(s.splitlines()), len(s.encode("utf-8"))


def main(argv):
    force = "--force" in argv[1:]
    have_split = os.path.exists(DST_TLU) and os.path.exists(DST_WR)

    if not os.path.exists(SRC):
        if have_split:
            print("already split: %s / %s" % (os.path.basename(DST_TLU),
                                              os.path.basename(DST_WR)))
            return 0
        print("ERROR: 既没有 regmap.json，也没有两份拆好的文件")
        return 2

    if have_split and not force:
        print("skip: 两份已存在（要按旧文件重建请加 --force）")
        return 0

    with io.open(SRC, encoding="utf-8") as f:
        src = json.load(f)
    if "tlu" not in src or "wr" not in src:
        print("ERROR: %s 不是旧的合并格式（缺 tlu/wr 段）" % SRC)
        return 2

    tlu_doc, wr_doc = build(src)
    for path, doc in ((DST_TLU, tlu_doc), (DST_WR, wr_doc)):
        lines, nbytes = dump(path, doc)
        print("%-24s %5d lines  %6d bytes" % (os.path.basename(path), lines, nbytes))

    print("cfg=%d sts=%d blocks=%d names=%d notes=%d"
          % (len(tlu_doc["cfg"]), len(tlu_doc["sts"]), len(wr_doc["blocks"]),
             sum(len(v) for v in wr_doc["names"].values()),
             sum(len(v) for v in wr_doc["notes"].values())))

    if "--keep-old" not in argv[1:]:
        os.remove(SRC)
        print("removed %s（迁移完成；模块已改成读两份新文件）" % SRC)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
