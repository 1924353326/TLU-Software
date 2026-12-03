# -*- coding: utf-8 -*-
"""把模块里的寄存器表导出成两份 JSON：board/regmap-tlu.json 与 board/regmap-wr.json。

用法（仓库根）：python dev/regmap_export.py

模块现在反过来从这两份 JSON 读数据，所以正常情况下跑本脚本只是「原样重写一遍」
（幂等）。它的用处：
  * 第一次从硬编码迁移；
  * 改完文案、想让 _note / version / updated 等表头回到标准写法；
  * 刷新 dev/regmap_baseline.json 回归基线（改了文案后 regmap_check 本来就该报 DIFF，
    确认无误再跑一次本脚本把基线更新掉）。
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOARD = os.path.join(ROOT, "board")
sys.path.insert(0, BOARD)

import tlu_regmap          # noqa: E402
import tlu_wr              # noqa: E402


def hexs(v):
    return "0x%08X" % v if v > 0xFFFF else "0x%04X" % v


def tlu_entry(d):
    """内部 {n,a,d,m,b} -> json {name,addr,desc,module,bits}（bits 保持原始，不补缺口）。"""
    return {
        "name": d["n"],
        "addr": d["a"],
        "module": d.get("m", ""),
        "desc": d.get("d", ""),
        "bits": [[hi, lo, txt] for (hi, lo, txt) in d.get("b", [])],
    }


def build_tlu():
    out = {"base": "0x40000000", "cfg": {}, "sts": {}}
    for k in sorted(tlu_regmap.CFG):
        out["cfg"][str(k)] = tlu_entry(tlu_regmap.CFG[k])
    for k in sorted(tlu_regmap.STS):
        out["sts"][str(k)] = tlu_entry(tlu_regmap.STS[k])
    return out


def build_wr():
    blocks = []
    for b in tlu_wr.BLOCKS:
        blocks.append({
            "key": b["key"],
            "name": b["name"],
            "base": hexs(b["base"]),
            "count": b["count"],
        })

    names = {}
    for key in [b["key"] for b in tlu_wr.BLOCKS]:
        names[key] = list(tlu_wr.NAMES.get(key, []))

    notes = {}
    for (block, i), txt in tlu_wr.NOTES.items():
        notes.setdefault(block, {})[str(i)] = txt

    writable = []
    for (block, i), why in tlu_wr.WRITABLE.items():
        writable.append({"block": block, "i": i, "why": why})
    writable.sort(key=lambda x: (x["block"], x["i"]))

    return {
        "window_base": hexs(tlu_wr.WR_BASE),
        "ulite_base": hexs(tlu_wr.ULITE_BASE),
        "blocks": blocks,
        "names": names,
        "notes": {k: dict(sorted(v.items(), key=lambda kv: int(kv[0])))
                  for k, v in sorted(notes.items())},
        "writable": writable,
        "bcr": dict((str(k), v) for k, v in sorted(tlu_wr.BCR_TABLE.items())),
        "servostate": dict((str(k), list(v)) for k, v in sorted(tlu_wr.SERVOSTATE.items())),
        "ptpstate": dict((str(k), list(v)) for k, v in sorted(tlu_wr.PTPSTATE.items())),
    }


def current_header():
    """沿用现有文件的 version / updated，避免每次导出都改表头（保证幂等）。"""
    p = os.path.join(BOARD, "regmap-tlu.json")
    try:
        with io.open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d.get("version", 1), d.get("updated", "2026-11-26")
    except Exception:
        return 1, "2026-11-26"


def main():
    ver, upd = current_header()
    merged = {
        "version": ver,
        "updated": upd,
        "tlu": build_tlu(),
        "wr": build_wr(),
    }

    import regmap_fmt                      # 同目录：统一排版（bits 压成一行）
    import split_map                       # 同目录：共用同一套表头与拆分规则

    tlu_doc, wr_doc = split_map.build(merged)
    written = []
    for name, doc in (("regmap-tlu.json", tlu_doc), ("regmap-wr.json", wr_doc)):
        p = os.path.join(BOARD, name)
        with io.open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(regmap_fmt.format_text(doc))
        written.append((name, p))

    # 改造前的 API 输出，作为回归基线
    base = {
        "cfg_doc": tlu_regmap.cfg_doc(),
        "sts_doc": tlu_regmap.sts_doc(),
        "cfg_names": dict((str(k), v) for k, v in tlu_regmap.cfg_names().items()),
        "sts_names": dict((str(k), v) for k, v in tlu_regmap.sts_names().items()),
        "wr_blocks": blocks_for_api(),
        "wr_names": tlu_wr.NAMES,
        "wr_notes": dict(("%s|%d" % k, v) for k, v in tlu_wr.NOTES.items()),
        "servostate": dict((str(k), list(v)) for k, v in tlu_wr.SERVOSTATE.items()),
        "ptpstate": dict((str(k), list(v)) for k, v in tlu_wr.PTPSTATE.items()),
        "bcr": dict((str(k), v) for k, v in tlu_wr.BCR_TABLE.items()),
    }
    bp = os.path.join(ROOT, "dev", "regmap_baseline.json")
    with io.open(bp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(base, ensure_ascii=False, indent=1, sort_keys=True))
        f.write(u"\n")

    print("baseline     : %s (%d bytes)" % (bp, os.path.getsize(bp)))
    for name, p in written:
        print("%-14s: %d bytes" % (name, os.path.getsize(p)))
    print("cfg=%d sts=%d blocks=%d names=%d notes=%d" % (
        len(tlu_doc["cfg"]), len(tlu_doc["sts"]), len(wr_doc["blocks"]),
        sum(len(v) for v in wr_doc["names"].values()),
        sum(len(v) for v in wr_doc["notes"].values())))


def blocks_for_api():
    out = []
    for b in tlu_wr.BLOCKS:
        out.append({"key": b["key"], "name": b["name"], "base": b["base"], "count": b["count"]})
    return out


if __name__ == "__main__":
    main()
