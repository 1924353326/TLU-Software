# TLU 控制台

一块 Xilinx Zynq-7030 板子（TLU）的 Web 控制台：浏览器里读寄存器、配阈值、看触发统计、抓 DMA 数据、调白兔（White Rabbit）时钟。
板子上跑一个 Python 3.5 的标准库 HTTP 服务，电脑上只用一个 `tlu.ps1` 和几个 Python 脚本，**没有任何第三方依赖**。

- 板端页面：`http://192.168.1.50:8080/`
- 仓库里分两块：`board/` 是**要放到板子上跑**的，`pc/` 是**在电脑上跑**的。

---

## 1. 三分钟跑起来

```powershell
cd E:\TLU-Console\pc

.\tlu.ps1 doctor          # 检查：配置文件、python、板子连通性、ssh
.\tlu.ps1 serve           # 没有板子也能看界面（--sim 假数据）→ http://127.0.0.1:8080/
.\tlu.ps1 deploy          # 把 board\ 的 7 个文件推到板子并重启服务（默认 config.json 里的 192.168.1.50）
.\tlu.ps1 deploy -BoardIp 192.168.1.51   # 第二块板（串口兜底时配 -ComPort COM9）
.\tlu.ps1 capture -Seconds 30 -Decode   # 采集 30 秒并存 CSV
```

改 IP / 密码 / 串口都只改 **`config.json`** 一个文件。

> 环境要求：电脑上 `python` 在 PATH 里（Python 3.8+ 即可，脚本全是标准库）。
> 本机装的是 `%LOCALAPPDATA%\Programs\Python\Python313`，如果 `python` 报「找不到命令」，
> 把它加进 PATH，或者用完整路径调用。

---

## 2. 目录结构

```
E:\TLU-Console\
├─ board\                     ← 要复制到板子 /opt/tlu-web 的东西
│  ├─ index.html              全部前端（单文件：CSS + HTML + JS，无构建步骤）
│  ├─ tlu_web.py              HTTP 服务：路由 + 寄存器读写 + 状态轮询 + SSE
│  ├─ tlu_hw.py               硬件访问：/dev/mem、I2C(DAC)、DMA 环、抓包、推流
│  ├─ tlu_wr.py               白兔：8 个子块的寄存器窗口 + AXI-UARTLite + 流式终端
│  ├─ tlu_regmap.py           寄存器表加载器（读 regmap-tlu.json，不再写死文案）
│  ├─ regmap-tlu.json         ★ TLU 侧寄存器表：0x40000000 的 cfg 40 + sts 64，含逐位说明
│  ├─ regmap-wr.json          ★ WR 侧寄存器表：8 个子块的基址/字数/名字/说明 + 可写白名单 + 波特率
│  ├─ net-send.py / rate-probe.py / tlu-dma-probe   板端小工具（推到 /home/root/ps-tlu）
│  ├─ system\etc-initd\       开机自启脚本（tlu-web、tlu-dma）
│  ├─ system\etc-default\     启动参数（端口、DMA 环深、cacheable 开关）
│  └─ driver\                 DMA 驱动源码 + Makefile（板上现编，见 docs）
│
├─ pc\                        ← 在电脑上跑
│  ├─ tlu.ps1                 主入口：doctor / info / serve / init / deploy / capture / decode
│  ├─ _tlu-common.ps1         ssh/scp/串口的公共函数
│  ├─ net-recv.py             收板子推流的数据（TCP 服务端，可 --arm 让板子自己连过来）
│  ├─ bin2csv.py              把 .bin 解成 CSV（流式，内存恒定，可跑几千万条）
│  ├─ decode-bin.py           老版解码脚本（现场抓包后离线解，等价于 bin2csv 的精简版）
│  ├─ board-init.py           一次性初始化板子（把 web/driver 装到 /opt/tlu-web 等）
│  ├─ bench-recv.py / bench-orch.py   吞吐基线与压测（板→PC）
│  └─ serial-*.ps1            串口兜底（ssh 不通时用串口部署/登录）
│
├─ dev\                       ← 可选，开发自检用，不影响运行
│  ├─ test_ts_model.py        时间戳解算的三段自测（栅格 / 丢整秒 / 换时基复位）
│  ├─ mk_bin_test.py          造一份带已知异常的 .bin 样本
│  ├─ tcp_bench.py / prate.py 推流与 PL 填充速率探针
│  ├─ regmap_export.py / regmap_check.py / split_map.py / regmap_fmt.py
│  │                        寄存器表导出 / 回归比对 / 拆分 / 排版
│  └─ check_doc.py / dump_doc.py / grep_src.py / check_md5_doc.py   文档与源码体检
│
├─ docs\                      文档与截图（先看「使用手册」，再看「技术路线」）
├─ tools\                     内核补丁：DMA 环深 255 → 4096
├─ captures\                  采集输出（.bin 不提交 git）
└─ config.json                IP / 密码 / 串口 / 采集参数
```

---

## 3. 两张寄存器表：`regmap-tlu.json` 与 `regmap-wr.json`

页面上「寄存器表」里的名字、字节偏移、所属模块、一句话作用和逐位说明，来自
[`board/regmap-tlu.json`](board/regmap-tlu.json)；WR 页 8 个子块的基址/字数/寄存器名/说明、
可写白名单、伺服与 PTP 状态码表、波特率表，来自 [`board/regmap-wr.json`](board/regmap-wr.json)。
Python 里不再写死任何寄存器文案，改 JSON 即可；两份互不相干，改一边不会碰到另一边。

| 文件 | 管哪一块 | 顶层字段 |
|---|---|---|
| `regmap-tlu.json` | TLU 侧 `0x40000000` | `base` / `cfg`（40 条）/ `sts`（64 条） |
| `regmap-wr.json` | WR 侧 `0x80080000` + `0x42C00000` | `window_base` / `ulite_base` / `blocks` / `names` / `notes` / `servostate` / `ptpstate` / `writable` / `bcr` |

- 每条寄存器：`name` / `addr` / `module` / `desc` / `bits: [[hi, lo, "文字"], ...]`
- `bits` 只写文档定义过的位段；没覆盖到的位由加载器自动补成「未用」，界面仍然 32 位铺满
- 改完执行 `pc\tlu.ps1 deploy`（会把 7 个文件一起推上去并重启），或者只推改动的那份 JSON 后 `/etc/init.d/tlu-web restart`

想直接看板子正在用的那一份：

- 合并视图（旧格式，兼容老调用）：<http://192.168.1.50:8080/api/regmap>
- 单份原文：<http://192.168.1.50:8080/api/regmap?part=tlu> 、<http://192.168.1.50:8080/api/regmap?part=wr>

改完自检：

```powershell
python dev\regmap_check.py     # 加载器输出 vs dev\regmap_baseline.json，11 项逐字段比对
python dev\regmap_fmt.py       # 两份 JSON 重新排版（bits 压成一行，幂等）
```

> 从旧的单文件 `regmap.json` 迁移：`python dev\split_map.py`（已拆过就什么都不做）。

---

## 4. 从哪儿开始读（按这个顺序，约 2 小时）

> 全部代码约 7000 行，其中 2900 行是 `index.html`。按下面顺序读，每一站都只解决一个问题。

| # | 文件 | 先看这几处 | 这一站在回答什么 |
|---|---|---|---|
| 1 | `board/tlu_web.py` | `:982 main()` → `:119 class Tlu` → `:201 _status_locked()` | 服务怎么起？一次 `GET /api/status` 到底读了哪些寄存器？ |
| 2 | `board/tlu_web.py` | `:321 do_GET()`、`:744 do_POST()`、`:246 write_batch()` | 路由表长什么样？写寄存器为什么先校验再回读？ |
| 3 | `board/tlu_regmap.py` | 文件开头两个 dict | 每个寄存器叫什么、干什么（和 `TLU_WR寄存器映射.md` 对照看） |
| 4 | `board/tlu_hw.py` | `:96 Dac`、`:644 Capture`、`:835 NetStream` | 阈值怎么下发？抓包怎么写文件？推流为什么攒到 1 MiB 才 `sendmsg`？ |
| 5 | `board/tlu_hw.py` | `:497 new_ts_state()`、`:513 parse_record()`、`:584 decode_bin()` | 24 字节记录怎么变成一行 CSV（含丢秒、换时基） |
| 6 | `board/tlu_wr.py` | `:332 _Win`、`:430 UartLite`、`:593 WrCore`、`:799 WrTerm` | 白兔窗口怎么映射？9600 波特率怎么逐字节发？终端线程怎么滚数据？ |
| 7 | `board/index.html` | `:7 <style>` → `:306 <nav>` → 各 `<section id="v-*">` | 页面骨架：侧边栏 + 12 个视图 |
| 8 | `board/index.html` | `:823 const S` → `:967 applyStatus` → `:1585 showView` → `:2443 boot()` | 前端主循环：轮询 → 刷 KPI → 懒加载视图 |
| 9 | `board/index.html` | `:2585 const WR` → `:2651 wrEnter` → `:2785 wrCmd` | 白兔页那套（终端/寄存器浏览器/诊断） |
| 10 | `pc/tlu.ps1` | `:129 Invoke-Deploy`、`:269 Invoke-Capture`、`:379 switch` | 电脑侧怎么把文件推上去、怎么一键采集 |
| 11 | `pc/net-recv.py` | `:79 main()`、`:39 recv_exact` | 20 字节帧头怎么拆、为什么先 `--arm` 再等连接 |
| 12 | `pc/bin2csv.py` | `:36 main()` | 整份 `.bin` 怎么流式转 CSV（内存恒定） |

读完 1–3 就能改寄存器页面；读完 4–5 就能动数据通路；6 是白兔专章；7–9 是前端；10–12 是电脑侧工具。
**一次只改一处、改完立刻 `deploy` 看效果**，比通读一遍有效得多。

---

## 5. 两条最容易踩的坑

1. **上电后要初始化**：`cfg` 上电全 0，触发链是关的，推流会得到 0 周期，但输入沿计数还在涨。
   在「仪表盘 → 快速操作 → 一键初始化」，或 `pc\tlu.ps1 init`。
2. **时间是「时基」不是「UTC」**：白兔锁上才是 TAI；切回板载晶振是本地时基（从 0 或从上次复位开始数），
   页面会标黄写「本地时基（非 UTC）」。别把本地秒当 UTC 用。

---

## 6. 文档

| 文档 | 什么时候看 |
|---|---|
| [`docs/使用手册.md`](docs/使用手册.md) | 第一次上手、换电脑、换板子、故障速查 |
| [`docs/TLU-Web技术路线.md`](docs/TLU-Web技术路线.md) | 想搞清整体架构与每条功能线的来龙去脉 |
| [`docs/数据传输技术路线.md`](docs/数据传输技术路线.md) | 只关心「板子→电脑」这段：每层用了什么库、瓶颈在哪 |
| [`docs/固件时间戳对齐-核对记录.md`](docs/固件时间戳对齐-核对记录.md) | 怀疑时间戳算错时（手册 3 处修正 + RTL 对照） |
| [`WR_寄存器与AXI_UARTLite手册.md`](WR_寄存器与AXI_UARTLite手册.md) | 白兔寄存器逐位定义 |
| [`TLU_WR寄存器映射.md`](TLU_WR寄存器映射.md) | TLU 自己的 cfg/sts 逐位定义 |

---

## 7. 上传 git 之前

`.gitignore` 已排除：`captures/*.bin`、`*.csv`、`__pycache__/`、`*.pyc`、`*.bak-*`、`.tmp/`。
仓库里不应该出现：采集数据（几百 MB）、板上备份文件、本机路径日志。

```powershell
cd E:\TLU-Console
git init
git add .
git commit -m "TLU console: board web app + pc tooling"
git remote add origin <你的仓库地址>
git push -u origin main
```

---

## 8. 部署后指纹核对

`pc\tlu.ps1 deploy` 结束会打印这一组 md5，本地与板上应当逐行一致（2026-11-26 实测）：

| 文件 | md5 |
|---|---|
| `index.html` | `d0b9a0d93187692106f2e6527de47e01` |
| `tlu_web.py` | `837d11635ca0e9e5bfa33b020ea41c9f` |
| `tlu_hw.py` | `3795ae8b28961602f9bd327bf4c9e552` |
| `tlu_regmap.py` | `083ae2ce687c1df43d4b5f963b763cd6` |
| `tlu_wr.py` | `d2ef540384e749dfc6ae6ed8bc4c6965` |
| `regmap-tlu.json` | `8222befe11066fe1485ce5f878eba739` |
| `regmap-wr.json` | `0e4d2b1353b423edf0284cf63cb16dc9` |

本地核对：

```powershell
Get-FileHash board\index.html, board\tlu_web.py, board\tlu_hw.py, board\tlu_regmap.py, board\tlu_wr.py,
             board\regmap-tlu.json, board\regmap-wr.json -Algorithm MD5
```
