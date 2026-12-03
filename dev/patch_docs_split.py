# -*- coding: utf-8 -*-
"""文档同步：把「单文件 regmap.json」的说明改成两份（regmap-tlu.json / regmap-wr.json）。

改三个文件：README.md、docs/使用手册.md、docs/TLU-Web技术路线.md。
每处替换都断言命中次数，避免静默改错。重复执行时若已无旧串则跳过（幂等）。
"""

from __future__ import print_function

import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(p):
    return io.open(os.path.join(ROOT, p), encoding="utf-8", newline="").read()


def write(p, s):
    io.open(os.path.join(ROOT, p), "w", encoding="utf-8", newline="").write(s)


def sub(s, old, new, n=1, label=""):
    c = s.count(old)
    if c == 0:
        print("  skip  %s" % label)
        return s
    assert c == n, "%s: 命中 %d 次（期望 %d）" % (label, c, n)
    print("  ok    %s" % label)
    return s.replace(old, new)


# ---------------------------------------------------------------- README
def patch_readme():
    p = "README.md"
    s = read(p)
    print(p)

    s = sub(s,
            u"│  ├─ tlu_regmap.py           寄存器表加载器（读 regmap.json，不再写死文案）\n"
            u"│  ├─ regmap.json             ★ 唯一的寄存器数据源：cfg/sts 40+64 条 + WR 8 个子块的名字与逐位说明",
            u"│  ├─ tlu_regmap.py           寄存器表加载器（读 regmap-tlu.json，不再写死文案）\n"
            u"│  ├─ regmap-tlu.json         ★ TLU 侧寄存器表：0x40000000 的 cfg 40 + sts 64，含逐位说明\n"
            u"│  ├─ regmap-wr.json          ★ WR 侧寄存器表：8 个子块的基址/字数/名字/说明 + 可写白名单 + 波特率",
            label="目录树里的两份 JSON")

    s = sub(s,
            u"│  ├─ regmap_export.py / regmap_check.py  寄存器表导出 / 加载器回归比对",
            u"│  ├─ regmap_export.py / regmap_check.py / split_map.py / regmap_fmt.py\n"
            u"│  │                        寄存器表导出 / 回归比对 / 拆分 / 排版",
            label="dev 工具行")

    old3 = (u"## 3. 寄存器表在 `regmap.json` 里\n"
            u"\n"
            u"页面上「寄存器表」里的名字、字节偏移、所属模块、一句话作用和逐位说明，以及 WR 页 8 个子块\n"
            u"的寄存器名与说明，**全部来自 [`board/regmap.json`](board/regmap.json) 这一个文件**。\n"
            u"Python 里不再写死任何寄存器文案，改 JSON 即可。\n"
            u"\n"
            u"- 两个窗口：`tlu`（`0x40000000`：`cfg` 40 条 + `sts` 64 条）、`wr`（`0x80080000`：8 个子块的 `blocks` / `names` / `notes`，外加 `servostate` / `ptpstate` / `writable` / `bcr`）\n"
            u"- 每条寄存器：`name` / `addr` / `module` / `desc` / `bits: [[hi, lo, \"文字\"], ...]`\n"
            u"- `bits` 只写文档定义过的位段；没覆盖到的位由加载器自动补成「未用」，界面仍然 32 位铺满\n"
            u"- 改完执行 `pc\\tlu.ps1 deploy`（会把 6 个文件一起推上去并重启），或者只推 `regmap.json` 后 `/etc/init.d/tlu-web restart`\n"
            u"\n"
            u"想直接看板子正在用的那一份：<http://192.168.1.50:8080/api/regmap>（就是同一个 JSON，原样返回）。\n"
            u"\n"
            u"改完自检：\n"
            u"\n"
            u"```powershell\n"
            u"python dev\\regmap_check.py     # 加载器输出 vs dev\\regmap_baseline.json，逐字段比对\n"
            u"```\n")
    new3 = (u"## 3. 两张寄存器表：`regmap-tlu.json` 与 `regmap-wr.json`\n"
            u"\n"
            u"页面上「寄存器表」里的名字、字节偏移、所属模块、一句话作用和逐位说明，来自\n"
            u"[`board/regmap-tlu.json`](board/regmap-tlu.json)；WR 页 8 个子块的基址/字数/寄存器名/说明、\n"
            u"可写白名单、伺服与 PTP 状态码表、波特率表，来自 [`board/regmap-wr.json`](board/regmap-wr.json)。\n"
            u"Python 里不再写死任何寄存器文案，改 JSON 即可；两份互不相干，改一边不会碰到另一边。\n"
            u"\n"
            u"| 文件 | 管哪一块 | 顶层字段 |\n"
            u"|---|---|---|\n"
            u"| `regmap-tlu.json` | TLU 侧 `0x40000000` | `base` / `cfg`（40 条）/ `sts`（64 条） |\n"
            u"| `regmap-wr.json` | WR 侧 `0x80080000` + `0x42C00000` | `window_base` / `ulite_base` / `blocks` / `names` / `notes` / `servostate` / `ptpstate` / `writable` / `bcr` |\n"
            u"\n"
            u"- 每条寄存器：`name` / `addr` / `module` / `desc` / `bits: [[hi, lo, \"文字\"], ...]`\n"
            u"- `bits` 只写文档定义过的位段；没覆盖到的位由加载器自动补成「未用」，界面仍然 32 位铺满\n"
            u"- 改完执行 `pc\\tlu.ps1 deploy`（会把 7 个文件一起推上去并重启），或者只推改动的那份 JSON 后 `/etc/init.d/tlu-web restart`\n"
            u"\n"
            u"想直接看板子正在用的那一份：\n"
            u"\n"
            u"- 合并视图（旧格式，兼容老调用）：<http://192.168.1.50:8080/api/regmap>\n"
            u"- 单份原文：<http://192.168.1.50:8080/api/regmap?part=tlu> 、<http://192.168.1.50:8080/api/regmap?part=wr>\n"
            u"\n"
            u"改完自检：\n"
            u"\n"
            u"```powershell\n"
            u"python dev\\regmap_check.py     # 加载器输出 vs dev\\regmap_baseline.json，11 项逐字段比对\n"
            u"python dev\\regmap_fmt.py       # 两份 JSON 重新排版（bits 压成一行，幂等）\n"
            u"```\n"
            u"\n"
            u"> 从旧的单文件 `regmap.json` 迁移：`python dev\\split_map.py`（已拆过就什么都不做）。\n")
    s = sub(s, old3, new3, label="§3 正文")

    old4 = (u"| `tlu_web.py` | `cf5bc96c9289077382d2dbac811604c3` |\n"
            u"| `tlu_hw.py` | `3795ae8b28961602f9bd327bf4c9e552` |\n"
            u"| `tlu_regmap.py` | `d0473fbcb3d7d32f36a7aff64546e923` |\n"
            u"| `tlu_wr.py` | `c4cbd9eab02b89d7c4b4b5afe619971e` |\n"
            u"| `regmap.json` | `990415e7787ee2077782ff0e3315e154` |")
    new4 = (u"| `tlu_web.py` | `37fca2b36632d0898ddd18ea250cb3e5` |\n"
            u"| `tlu_hw.py` | `3795ae8b28961602f9bd327bf4c9e552` |\n"
            u"| `tlu_regmap.py` | `083ae2ce687c1df43d4b5f963b763cd6` |\n"
            u"| `tlu_wr.py` | `d2ef540384e749dfc6ae6ed8bc4c6965` |\n"
            u"| `regmap-tlu.json` | `8222befe11066fe1485ce5f878eba739` |\n"
            u"| `regmap-wr.json` | `0e4d2b1353b423edf0284cf63cb16dc9` |")
    s = sub(s, old4, new4, label="§8 md5 表")

    s = sub(s,
            u"Get-FileHash board\\index.html, board\\tlu_web.py, board\\tlu_hw.py, board\\tlu_regmap.py, board\\tlu_wr.py, board\\regmap.json -Algorithm MD5",
            u"Get-FileHash board\\index.html, board\\tlu_web.py, board\\tlu_hw.py, board\\tlu_regmap.py, board\\tlu_wr.py,\n"
            u"             board\\regmap-tlu.json, board\\regmap-wr.json -Algorithm MD5",
            label="§8 核对命令")

    write(p, s)


# ------------------------------------------------------------ 使用手册
def patch_manual():
    p = "docs/使用手册.md"
    s = read(p)
    print(p)

    old1 = (u"| `tlu_regmap.py` | `/opt/tlu-web/` | 寄存器表加载器：启动时读 `regmap.json`，把名字/位说明通过 `/api/meta` 给前端 | 同上 |\n"
            u"| `regmap.json` | `/opt/tlu-web/` | ★ 寄存器数据源：`cfg` 40 + `sts` 64 + WR 8 个子块的名字与逐位说明 | 只改文案时推这一个文件 + 重启；浏览器里看 `/api/regmap` |")
    new1 = (u"| `tlu_regmap.py` | `/opt/tlu-web/` | 寄存器表加载器：启动时读 `regmap-tlu.json`，把名字/位说明通过 `/api/meta` 给前端 | 同上 |\n"
            u"| `regmap-tlu.json` | `/opt/tlu-web/` | ★ TLU 侧寄存器数据源：`cfg` 40 + `sts` 64 + 逐位说明 | 只改文案时推这一个文件 + 重启；浏览器里看 `/api/regmap?part=tlu` |\n"
            u"| `regmap-wr.json` | `/opt/tlu-web/` | ★ WR 侧寄存器数据源：8 个子块基址/字数/名字/说明、可写白名单、状态码表、波特率 | 同上；`/api/regmap?part=wr` |")
    s = sub(s, old1, new1, label="§2.2 文件表")

    s = sub(s,
            u"# 6 个文件：index.html tlu_web.py tlu_hw.py tlu_regmap.py tlu_wr.py regmap.json",
            u"# 7 个文件：index.html tlu_web.py tlu_hw.py tlu_regmap.py tlu_wr.py regmap-tlu.json regmap-wr.json",
            label="§7.4 复制清单")

    s = sub(s,
            u"| GET | `/api/regmap` | `regmap.json` 原样返回（浏览器里直接看寄存器总表） |",
            u"| GET | `/api/regmap` | 两份 JSON 的合并视图 `{\"tlu\":…,\"wr\":…}` |\n"
            u"| GET | `/api/regmap?part=tlu` / `?part=wr` | 单份原文（浏览器里直接看寄存器总表） |",
            label="§11 接口表")

    write(p, s)


# ---------------------------------------------------------- 技术路线
def patch_route():
    p = "docs/TLU-Web技术路线.md"
    s = read(p)
    print(p)

    old1 = (u"| `tlu_regmap.py` | `/opt/tlu-web/` | 寄存器表加载器（读 `regmap.json`，含位缺口自动补「未用」） |\n"
            u"| `regmap.json` | `/opt/tlu-web/` | ★ 寄存器数据源：`tlu.cfg/sts` + `wr.*`，改文案只改它 |")
    new1 = (u"| `tlu_regmap.py` | `/opt/tlu-web/` | TLU 寄存器表加载器（读 `regmap-tlu.json`，含位缺口自动补「未用」） |\n"
            u"| `regmap-tlu.json` | `/opt/tlu-web/` | ★ TLU 侧寄存器数据源：`cfg`/`sts` 文案 |\n"
            u"| `regmap-wr.json` | `/opt/tlu-web/` | ★ WR 侧寄存器数据源：子块/名字/说明/白名单/波特率（`tlu_wr.py` 读） |")
    s = sub(s, old1, new1, label="板端文件表")

    old2 = (u"│   ├── tlu_regmap.py      寄存器表加载器（读 regmap.json）\n"
            u"│   ├── regmap.json        ★ 寄存器数据源（cfg/sts + WR 子块）")
    new2 = (u"│   ├── tlu_regmap.py      寄存器表加载器（读 regmap-tlu.json）\n"
            u"│   ├── regmap-tlu.json    ★ TLU 侧寄存器数据源（cfg/sts）\n"
            u"│   ├── regmap-wr.json     ★ WR 侧寄存器数据源（子块/名字/说明）")
    s = sub(s, old2, new2, label="目录树")

    write(p, s)


if __name__ == "__main__":
    patch_readme()
    patch_manual()
    patch_route()
    print("done")
    sys.exit(0)
