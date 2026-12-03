# -*- coding: utf-8 -*-
"""回归比对：改造后模块 API 的输出 == 改造前导出的基线。

用法（仓库根）：python dev/regmap_check.py
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "board"))

import tlu_regmap  # noqa: E402
import tlu_wr      # noqa: E402

BASE = json.load(io.open(os.path.join(ROOT, "dev", "regmap_baseline.json"), encoding="utf-8"))


def norm(d):
    return json.loads(json.dumps(d, ensure_ascii=False, sort_keys=True, default=str))


def compare(name, got, want):
    g, w = norm(got), norm(want)
    if g == w:
        print("  OK   %-12s" % name)
        return 0
    print("  DIFF %-12s" % name)
    if isinstance(g, dict) and isinstance(w, dict):
        only_g = [k for k in g if k not in w]
        only_w = [k for k in w if k not in g]
        bad = [k for k in g if k in w and g[k] != w[k]]
        print("       只有新表: %s" % (only_g[:5]))
        print("       只有旧表: %s" % (only_w[:5]))
        print("       值不同  : %s" % (bad[:5]))
        for k in bad[:2]:
            print("         %s: new=%r" % (k, str(g[k])[:120]))
            print("         %s: old=%r" % (k, str(w[k])[:120]))
    return 1


def main():
    bad = 0
    print("tlu_regmap: %s" % tlu_regmap._path())
    print("tlu_wr    : %s" % tlu_wr._REGMAP_PATH)
    bad += compare("cfg_doc", tlu_regmap.cfg_doc(), BASE["cfg_doc"])
    bad += compare("sts_doc", tlu_regmap.sts_doc(), BASE["sts_doc"])
    bad += compare("cfg_names", dict((str(k), v) for k, v in tlu_regmap.cfg_names().items()),
                   BASE["cfg_names"])
    bad += compare("sts_names", dict((str(k), v) for k, v in tlu_regmap.sts_names().items()),
                   BASE["sts_names"])
    bad += compare("wr_blocks", [{"key": b["key"], "name": b["name"], "base": b["base"],
                                  "count": b["count"]} for b in tlu_wr.BLOCKS],
                   BASE["wr_blocks"])
    bad += compare("wr_names", tlu_wr.NAMES, BASE["wr_names"])
    bad += compare("wr_notes", dict(("%s|%d" % k, v) for k, v in tlu_wr.NOTES.items()),
                   BASE["wr_notes"])
    bad += compare("servostate", dict((str(k), list(v)) for k, v in tlu_wr.SERVOSTATE.items()),
                   BASE["servostate"])
    bad += compare("ptpstate", dict((str(k), list(v)) for k, v in tlu_wr.PTPSTATE.items()),
                   BASE["ptpstate"])
    bad += compare("bcr", dict((str(k), v) for k, v in tlu_wr.BCR_TABLE.items()), BASE["bcr"])
    bad += compare("writable", dict(("%s|%d" % k, v) for k, v in tlu_wr.WRITABLE.items()),
                   {"diag|1": "CTRL：只允许写 bit8 冻结/解冻快照",
                    "uart|1": "BCR：波特率累加器增量，9600 → 80"})
    print("\n%s" % ("ALL PASS" if not bad else "%d 项不一致" % bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
