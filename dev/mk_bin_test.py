# -*- coding: utf-8 -*-
"""造一个小 .bin 测试文件（合成 24 B 记录），并打印预期结果，用来核对页面的相对/绝对时间。

用法：python board\\dep\\mk_bin_test.py [out.bin]
"""
import os
import struct
import sys

N = 5000
SUB_PER = 16                 # 每条记录 16 tick = 400 ns
SEC = 11927                  # 起始 TAI 秒
MAGIC_LO = 0xFFFFFFC0 | 0x07  # (lo >> 6) == 0x3FFFFFF

# 在哪些序号上造什么异常
GAP_AT = 1000                # 触发号 +7（断号，缺 6 条）
DUP_AT = 2000                # 触发号重复（重号）
BACK_AT = 3000               # 触发号回退 5（回退）
TJ_AT = 4000                 # 亚秒跳 +2000 tick（时间跳变 50 us）


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "bin-test.bin")

    sec = SEC
    sub = 123456
    evt = 0x10000000
    rows = []
    expect = []
    with open(out, "wb") as f:
        for i in range(N):
            if i > 0:
                evt += 1                   # 正常逐条 +1
            if i == GAP_AT:
                evt += 6                   # 合计 +7 → 断号，缺 6 条
            elif i == DUP_AT:
                evt -= 1                   # 与上一条相同 → 重号
            elif i == BACK_AT:
                evt -= 6                   # 净回退 5 → 回退
            if i > 0:
                sub += SUB_PER
                if i == TJ_AT:
                    sub += 2000
                if sub >= 40000000:
                    sub -= 40000000
                    sec += 1
            evt &= 0xFFFFFFFF
            w0 = (1 << 60) | (0x2 << 48) | ((sec & 0x3FFFFF) << 26) | (sub & 0x3FFFFFF)
            w1 = (0x11111111 << 32) | evt
            w2 = (0x22222222 << 32) | MAGIC_LO
            f.write(struct.pack("<QQQ", w0, w1, w2))
            rows.append((i, evt, sec, sub))
            if i in (GAP_AT, DUP_AT, BACK_AT, TJ_AT):
                tai = sec + sub * 25e-9
                expect.append((i, evt, sec, sub, tai))

    print("wrote %s  %d records  %d bytes" % (out, N, os.path.getsize(out)))
    print("first record TAI = %.9f   last record TAI = %.9f" % (
        rows[0][2] + rows[0][3] * 25e-9, rows[-1][2] + rows[-1][3] * 25e-9))
    print("expected anomaly rows:")
    for i, ev, s, sb, tai in expect:
        print("  #%-5d evt=0x%08X  sec=%d sub=%d  TAI=%.9f  (%.9f s from first)" % (
            i, ev, s, sb, tai, tai - (rows[0][2] + rows[0][3] * 25e-9)))


if __name__ == "__main__":
    main()
