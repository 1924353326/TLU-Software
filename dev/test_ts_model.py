# -*- coding: utf-8 -*-
"""验证 tlu_hw.parse_record / pc decode-bin.parse_record 的时间解算模型。

覆盖三件事：
  A) 正常 400 ns 栅格
  B) 真丢整秒（sec 跳 +6）→ t_abs 正好跳 6 s
  C) 换时基把 sec 清零（新固件软复位）→ t_abs 必须保持单调，不能跳 2^22 s
"""
import importlib.util
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load(path, name):
    # tlu_hw.py 是板端模块，import fcntl（Linux 专有）；这里只是为了取纯函数，
    # 用桩模块顶上，模块级代码不会真的去碰 /dev/mem 或 ioctl。
    if "fcntl" not in sys.modules:
        try:
            import fcntl  # noqa: F401
        except ImportError:
            import types
            stub = types.ModuleType("fcntl")
            stub.ioctl = lambda *a, **k: 0
            stub.fcntl = lambda *a, **k: 0
            sys.modules["fcntl"] = stub
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def rec(evt, sec, sub, status=0x07, var=0x001, evttype=0x1, t=(0, 0, 0, 0, 0, 0, 0, 0)):
    w0 = (evttype << 60) | (var << 48) | ((sec & 0x3FFFFF) << 26) | (sub & 0x3FFFFFF)
    w1 = (evt & 0xFFFFFFFF) | (t[0] << 32) | (t[1] << 40) | (t[2] << 48) | (t[3] << 56)
    w2 = (0x3FFFFFF << 6) | (status & 0x3F) | (t[4] << 32) | (t[5] << 40) | (t[6] << 48) | (t[7] << 56)
    return struct.pack("<QQQ", w0, w1, w2)


def run(mod, tag):
    ts = mod.new_ts_state()
    out = []

    # A) 400 ns 栅格，sec=100
    for i in range(5):
        out.append(mod.parse_record(rec(1000 + i, 100, 16 * i), ts))
    # B) 真丢 5 整秒：sec 100 -> 106，sub 接着走
    for i in range(2):
        out.append(mod.parse_record(rec(1005 + i, 106, 80 + 16 * i), ts))
    # C) 换时基：sec 清零（软复位后从 0 起算），sub 继续
    for i in range(3):
        out.append(mod.parse_record(rec(1007 + i, 0, 160 + 16 * i), ts))
    # D) 复位后继续 1 s 内递增
    out.append(mod.parse_record(rec(1010, 1, 0), ts))

    print("== %s" % tag)
    ok = True
    for r in out:
        print("   evt=%4u sec=%6u sub=%8u t_abs=%.9f" % (r[0], r[1], r[2], r[3]))

    # A: 前 5 条严格 400 ns
    for i in range(1, 5):
        d = out[i][3] - out[i - 1][3]
        if abs(d - 400e-9) > 1e-12:
            ok = False
            print("   FAIL A dt[%d]=%.12f" % (i, d))
    # B: 从第 5 条到第 6 条应正好 +6 s（sub 从 64 到 80，加上 5 个整秒 = 6s？）
    d = out[5][3] - out[4][3]
    if not (5.0 < d < 6.001):
        ok = False
        print("   FAIL B gap dt=%.6f (expect ~5.000016 s)" % d)
    # C: 复位那一条不能跳 48.5 天，必须是几百 ns 量级
    d = out[7][3] - out[6][3]
    if d > 1.0:
        ok = False
        print("   FAIL C reset dt=%.6f (must stay tiny)" % d)
    # 全程单调
    for i in range(1, len(out)):
        if out[i][3] < out[i - 1][3]:
            ok = False
            print("   FAIL monotonic at %d" % i)
    print("   -> %s" % ("PASS" if ok else "FAIL"))
    return ok


board = load(os.path.join(ROOT, "board", "tlu_hw.py"), "tlu_hw_t")
pc = load(os.path.join(ROOT, "pc", "decode-bin.py"), "decode_bin_t")
a = run(board, "board/tlu_hw.py")
b = run(pc, "pc/decode-bin.py")
print("ALL %s" % ("PASS" if a and b else "FAIL"))
sys.exit(0 if a and b else 1)
