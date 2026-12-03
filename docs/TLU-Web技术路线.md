# TLU 控制台 · 技术路线

> 版本：与 `board/` 目录下 5 个 Web 文件同步（2026-11-16）
> 适用硬件：XC7Z030（Zynq-7030）+ TLU 触发/读出插件 + White Rabbit 核（wrpc v4.2-dirty）
> 适用系统：Linux 4.19.0-xilinx-v2019.2（PetaLinux 2019.2），Python 3.5.6，板卡 `wr-tlu-sd1`
> 板卡地址：`http://192.168.1.50:8080/`

---

## 1. 这个系统是什么

一块 TLU（Trigger Logic Unit）板子的**全部人机接口**：一台电脑插上网线，用浏览器打开板子的 8080 端口，就能

- 看实时状态（FIFO 水位、8 路输入触发计数、Veto、PLL/WR 锁定、TAI 时间）
- 配全部参数（DUT 掩码、接口模式、阈值电压、触发 LUT、快门序列、信号方向、时钟源）
- 采数据（DMA 环形缓冲 → 板端 `.bin`/`.csv`，或直接走以太网推到电脑）
- 配 White Rabbit（诊断寄存器 + 串口命令终端）
- 离线核对数据（把 `.bin` 拖进页面，检查触发号是否连续）

整条链路**没有任何云服务、没有任何前端框架、没有构建步骤**：一个静态 HTML（全部 CSS/JS 内联）+ 一个 Python 标准库写的 HTTP 服务，直接读写 `/dev/mem` 和 `/dev/tlu_dma`。

所以它的核心技术问题不是"怎么做网页"，而是**怎么让浏览器隔着网络、安全地读写一块 FPGA 的寄存器，并且在采样率 1~2.5 M 事件/秒时不被数据压死**。

---

## 2. 分层架构

```
┌──────────────────────────────────────────────────────────────┐
│ PC 端（Windows）                                              │
│   浏览器 ──HTTP/SSE──┐          pc/tlu.ps1（7 个动作）         │
│   net-recv.py ───────┼──TCP收── bench-recv.py（测速）          │
└──────────────────────┼───────────────────────────────────────┘
                        │ 千兆以太网 192.168.1.0/24
┌───────────────────────┼──────────────────────────────────────┐
│ 板端（Zynq PS，Linux 4.19）                                   │
│  ┌────────────────────┴─────────────────────┐                │
│  │ tlu_web.py  ThreadingHTTPServer :8080     │  ← 控制面      │
│  │   ├─ SSE /api/stream  每秒推状态           │                │
│  │   ├─ /api/cfg 读写寄存器（回读校验）        │                │
│  │   └─ /api/wr/*  WR 页专用 12 条            │                │
│  └───────┬──────────────────┬────────────────┘                │
│          │                  │                                 │
│  ┌───────┴────────┐  ┌──────┴───────┐  ┌──────────────────┐  │
│  │ tlu_regmap.py  │  │ tlu_hw.py    │  │ tlu_wr.py        │  │
│  │ 寄存器名/位说明 │  │ DAC 采集 网络 │  │ WR 寄存器+终端    │  │
│  └────────────────┘  └──────┬───────┘  └────────┬─────────┘  │
│                             │                    │            │
│  /dev/mem  /dev/tlu_dma（字符设备，驱动 tlu_dma_cyclic.ko）    │
└─────────────────────────────┼────────────────────┼────────────┘
                              │ AXI            │ AXI-Lite
┌─────────────────────────────┴────────────────────┴────────────┐
│ PL（FPGA）                                                     │
│  TLU 寄存器 0x40000000  AXI-DMA 0x40400000  IIC 0x41600000     │
│  UARTLite 0x42C00000    WR 窗 0x80000000（WB 桥 → 8 个子块）    │
│  触发 LUT / 8 路 SERDES / 快门 / 计数 / FIFO / WR PTP 核        │
└───────────────────────────────────────────────────────────────┘
```

**四条独立通路**，互不干扰：

| 通路 | 用途 | 机制 |
|---|---|---|
| 控制面 | 读状态、写参数 | HTTP/JSON + SSE，寄存器 mmap |
| 数据面 | 事件流 | AXI DMA cyclic 环 → 用户态 mmap → TCP |
| WR 面 | 白兔同步 | WB 桥 0x8008_0000 窗 + AXI-UARTLite 壳 |
| 维护面 | 部署/救砖 | SSH/scp，串口兜底 |

---

## 3. 硬件与寄存器基座

### 3.1 物理地址划分（关键，全部踩过坑）

| 基址 | 大小 | 是什么 | 访问方式 |
|---|---|---|---|
| `0x40000000` | 4 KB | TLU 自有寄存器：cfg 40 字 + sts 64 字（sts 从 `+0xA0` 开始） | `/dev/mem` + `mmap`，word 索引 |
| `0x40400000` | — | AXI DMA（`xlnx,axi-dma-7.1`） | dmaengine 驱动封装 |
| `0x41600000` | 4 KB | AXI IIC（阈值 DAC） | `/dev/mem` + `mmap` |
| `0x42C00000` | 4 KB | AXI-UARTLite（WR 壳串口，9600 8N1） | `/dev/mem` + `mmap`，**字节偏移，不乘 4** |
| `0x80000000` | 1 GB | AXI GP1 窗口 → WB 桥 → WR 全部子块 | `/dev/mem` + `mmap`，**步长 16** |

### 3.2 TLU 寄存器模型

单一 4 KB 窗口，两个数组：`cfg[i]`（可写，0~36 允许，37~39 保留）与 `sts[i]`（只读）。

- 访问方式：`cfg(i)` = `struct.unpack_from("<I", mm, 4*i)`；`sts(i)` = 偏移 `0xA0 + 4*i`
- 为什么 cfg/sts 挤在一个窗口：PL 侧是同一个 AXI-Lite 从设备，省一次地址译码；软件层用两套名字隔离读/写语义

关键字段（完整表在 `TLU_WR寄存器映射.md`、页面里的「寄存器表」视图）：

| 索引 | 名称 | 作用 |
|---|---|---|
| cfg(0)(1) | DUTMask / IgnoreDUTBusy | DUT 输出掩码、忙忽略 |
| cfg(3)(4) | 接口模式 | HDMI / FMC / SFP 路由 |
| cfg(5)(6)(7~10)(11) | 快门 | 控制字、源选择、4 段时长、RunActive |
| **cfg(14)** | `SerdesRstW` | bit0 复位 ISERDES、bit1 复位输入触发计数器、bit2 未接（只回显） |
| cfg(15)(16)(17) | 边沿/间隔/关流 | 内部触发节奏 |
| cfg(18~25) | 8 个 LUT | 每通道 4 输入查找表 |
| cfg(26)(27~30) | LUT 装载 / 脉宽 | |
| **cfg(31)** | `LogicRstW` | bit0 逻辑复位脉冲、bit1 软复位脉冲、**bit2 时钟源（0=板载晶振，1=WR）** |
| cfg(32~36) | 信号方向 | 每 bit=1 表示 FPGA 驱动输出 |
| sts(13) | FIFO 水位 | |
| **sts(19)** | `SerdesStatus` | bit0/1 回显 cfg(14) 两位，bit[19:4] 各通道 IDELAY busy |
| **sts(20~27)** | `ThrCount0..7` | 8 路上升沿计数（32 位回绕） |
| **sts(28)(29)** | post / pre | 否决后/否决前触发数，T0 清零 |
| sts(30)(31) | 内部触发间隔 / veto 回读 | |
| **sts(47)** | 时钟状态 | bit0 PLL 锁、bit1 PLL0 锁、bit2 实际时钟源、bit3 WR 锁定 |
| sts(53~56) | `WrSecR` / `WrTimeStatR` / `PpsIntervalR` / `AlignedPpsCountR` | TAI 秒、亚秒+状态位、PPS 间隔、连续锚定次数 |

> **两个只在 WR 模式有意义**：`sts(55)` PPS 间隔、`sts(56)` 锚定计数，切回晶振后归零是正常的，不是故障。

### 3.3 WR 地址律（最容易翻车的一条）

PS 侧 `0x80000000` 是 **1 GB 的 AXI GP1 窗口**，里面再经 `wb_axi4lite_bridge` 转成 Wishbone：

```
PS 地址 = 0x80080000 + 子块二级偏移 + 字号 × 16
```

即 **WR 的"字"在 PS 侧是 16 字节一格**（不是 4 字节），而 WB 字节偏移要 **×4**。

子块表（全部实测确认）：

| 子块 | PS 基址 | 字数 | 说明 |
|---|---|---|---|
| Mini-NIC | `0x80080000` | 20 | 网络收发、时间戳 FIFO |
| Endpoint | `0x80080400` | 18 | PTP/以太网端点、MAC、MDIO |
| SoftPLL | `0x80080800` | 64 | 主从时钟伺服、DAC、频率测量 |
| PPS Generator | `0x80080C00` | 8 | PPS 输出、UTC 计数器 |
| Syscon | `0x80081000` | 31 | 板名、LED、软复位、SFP/SPI 引脚、WDIAG 镜像 |
| Physical UART | `0x80081400` | 8 | WR 壳串口寄存器 |
| 1-Wire | `0x80081800` | 4 | 温度传感器（本板未贴） |
| **WRPC Diagnostics** | `0x80082000` | 20 | 伺服状态、PTP 状态、TAI、延迟、温度 |

两个必须知道的"假象"：

1. **地址位未完全解码**：Mini-NIC 的 word1/3/5…、1-Wire 的 word2/3 会读回相邻字的镜像（WB 从设备只接了几根地址线）。页面里对奇数位置做了说明，不要当成独立寄存器。
2. **Syscon 的 word12~30 是 LM32 写的镜像**，随时可能半更新；要读伺服状态一律走 `0x80082000` 的 diag 块（硬件保证同一快照）。

### 3.4 WR 诊断块（页面 KPI 的数据源）

| 偏移 | 名称 | 解码 |
|---|---|---|
| 0x00 | VER | 版本，复位值 1 |
| 0x04 | CTRL | bit0 DATA_VALID、**bit8 SNAPSHOT（写 1 冻结）** |
| 0x08 | SSTAT | bit0 WR_MODE、bit[11:8] SERVOSTATE |
| 0x0C | PSTAT | bit0 LINK、bit1 LOCKED |
| 0x10 | PTPSTAT | [7:0]：9 = PPS_SLAVE（目标态） |
| 0x18/0x1C | TXFCNT / RXFCNT | 收发帧计数，应持续增长 |
| 0x20/0x24 | SEC_MSB / SEC_LSB | TAI 秒（本工程 MSB 恒 0） |
| 0x28 | NS | 纳秒 |
| 0x2C~0x38 | MU / DMS | 主从往返延迟 / 主从延迟（ps） |
| 0x3C/0x40/0x44 | ASYM / CKO / SETP | 不对称补偿 / 时钟偏移 / 设定点（ps，有符号） |
| 0x48 | UCNT | 更新计数，**冻结不动 = 伺服停了** |
| 0x4C | TEMP | Q16.16；`0x80000000` = 传感器未贴（正常） |

判定口诀：**ss=TRACK_PHASE(4) + ptp=9 + link/lock=1 + UCNT 在涨**才算健康；`UCNT` 6 秒不涨就是伺服被停（多因误发 `mode slave`/`ptp start`）。

---

## 4. 板端服务 `tlu_web.py`

### 4.1 形态

单文件、纯标准库：`ThreadingHTTPServer`（Python 3.5 时用自写兼容类，3.7+ 用 `http.server.ThreadingHTTPServer`），`daemon_threads=True`，`handle_error` 吞掉浏览器刷新造成的 `ConnectionResetError / BrokenPipeError`。

启动参数：`-b/--bind`、`-p/--port`、`-t/--token`、`-i/--interval`、`--sim`。开机由 `/etc/init.d/tlu-web` 拉起，端口/绑定/token 从 `/etc/default/tlu-web` 读。

### 4.2 路由表（控制面全部 API）

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/` | 返回 `index.html`（单文件全部资源） |
| GET | `/api/status` | 一次性快照（只读，加锁） |
| GET | `/api/stream` | **SSE**，默认 1 s 推一帧 status |
| GET | `/api/history` | 环形历史（FIFO/post/pre/thr/速率） |
| GET | `/api/meta` | 寄存器名表、位说明、可写范围、版本 |
| GET | `/api/hw` | DMA 环参数、驱动状态 |
| GET | `/api/thr/scan` | 阈值电压扫描 |
| GET | `/api/capture` | 板上采集文件列表 |
| GET | `/api/capture/decode` | 解码 `.bin` 为 csv/点 |
| GET | `/api/net` | 推流状态机 |
| GET | `/api/wr/status` | WR 伺服 + 板卡信息 |
| GET | `/api/wr/blocks` | 8 个子块表 + 可写白名单 |
| GET | `/api/wr/block/<key>` | 某子块全部字（含位图/说明/rw） |
| GET | `/api/wr/uart` | UARTLite 状态 + BCR 情况 |
| GET | `/api/wr/term?since=` | **终端增量拉取**（字节偏移） |
| POST | `/api/cfg` | 批量写 + 翻转，回读校验；缺省入口 |
| POST | `/api/thr`、`/api/trig/logic` | 阈值、LUT 装载 |
| POST | `/api/capture/start\|stop\|decode` | 板上采集 |
| POST | `/api/net/start\|stop` | 推流起停 |
| POST | `/api/wr/write` | 白名单内写一个字 |
| POST | `/api/wr/uart/cmd` | 一次性命令（兼容旧路径） |
| POST | `/api/wr/term` | **终端发命令** |
| POST | `/api/wr/term/stop\|clear` | 停流（ESC + stat off）、清屏 |
| POST | `/api/wr/bcr` | 重写波特率（自愈） |
| POST | `/api/wr/snapshot` | 冻结/解冻诊断快照 |
| POST/DELETE | `/api/presets/<name>` | 预设保存/删除 |

### 4.3 写寄存器的安全模型

`write_batch(writes, toggles)` 做四件事，缺一不可：

1. **范围校验**：`0 <= i <= CFG_WRITABLE_MAX(36)`，越界整批拒绝
2. **写后回读**：每项返回 `{i,name,v,rb,ok}`，`ok = (rb & mask) == (v & mask)`
3. **settle 延时**：默认 2 ms 再读状态，保证 PL 侧时序跟上
4. **失败暴露给前端**：页面日志逐条显示 `写 0x… → 回读 0x… ✅/❌`

> 为什么必须回读：PL 里有些位是"写进去立刻被硬件改写"的（脉冲位、状态镜像），只看 HTTP 200 会以为成功。

### 4.4 读路径：一次加锁读全量

`read_all()` 在 `threading.Lock` 内把 cfg/sts 全量读一遍，组装成一个 dict（uptime、clk、fifo、veto、thr[8]、sec、tstat、pps、aligned、cfg[40]、sts[64]…），再由 `_status_locked()` 派生便捷字段。

这样做的原因：**多线程 + 逐字段读会得到自相矛盾的快照**（比如 sec 已经翻秒、subsec 还是旧的）。SSE 每秒一帧，前端直接整体替换。

---

## 5. 硬件访问层

### 5.1 `/dev/mem` + `mmap` + `ctypes`

```python
fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
mm = mmap.mmap(fd, 4096, mmap.MAP_SHARED,
               mmap.PROT_READ | mmap.PROT_WRITE, offset=base)
arr = ctypes.cast(ctypes.c_char * 4096 .from_buffer(mm),
                  ctypes.POINTER(ctypes.c_uint32))
```

三个必须记住的点：

1. **不要对 WR 窗口用 `struct.pack_into`**。`tlu_hw.py`/`tlu_wr.py` 的窗口用 ctypes 指针；在 ARM 上对某些映射混用 `struct` 会触发 `SIGBUS`（进程 exit 135）。TLU 那 4 KB 窗口用 `struct` 是安全的（历史原因），但新代码统一用 ctypes。
2. **关闭前先释放指针**：`mmap.close()` 若还有导出的 ctypes 指针会抛 `BufferError: cannot close exported pointers exist`。`_Win.close()` 里先 `del self._arr` 再 close。
3. **32 位对齐**：所有访问按 4 字节；UARTLite 是唯一例外（字节偏移 `0x00/0x04/0x08/0x0C`）。

### 5.2 阈值 DAC（AXI IIC）

`class Dac`：IIC 基址 `0x41600000`，DA1 `0x3E` 管 ch0~3、DA2 `0x26` 管 ch4~7，量程 −1300…+1300 mV，`mv_to_code/code_to_mv` 线性换算。写一次 ≈ 几十微秒，扫描 8×N 点时用批量写 + 延时。

### 5.3 DMA 环（数据面核心）

驱动 `tlu_dma_cyclic.ko`（`dmaengine_prep_dma_cyclic`，`DMA_DEV_TO_MEM`）：

- 环 = `num_periods × period_size`，默认 **2048 × 24576 B = 48 MiB**
- 每个周期完成时在 tasklet 里 `done_periods++` + `wake_up`
- 用户态三种用法：`read()` 拿计数值、`poll()` 等新周期、`mmap()` 直接看数据
- ioctl：`TLUDMA_GET_INFO (0x80105403)` 拿 `(period_size, num_periods, ring, …)`、`START/STOP`

**cacheable 改造（2026-11-16）**——这是吞吐提升的关键：

| | 改造前 | 改造后 |
|---|---|---|
| 分配 | `dma_alloc_coherent` | 同（物理连续仍要 CMA） |
| CPU 映射 | `dma_mmap_coherent` → `pgprot_dmacoherent`（**非 cache**） | `remap_pfn_range` + `vm_get_page_prot`（**cacheable**） |
| 一致性 | 硬件保证 | 回调里 `dma_sync_single_for_cpu(…, DMA_FROM_DEVICE)` 逐周期 invalidate，**先失效再自增 done** |
| 参数 | — | `user_cached=1`（模块参数，可回退） |

细节：

- `p->period_idx` 自己维护（`u32` 自增回绕），**不能用 `done_periods % num_periods`** —— `u64 % u32` 会引入 `__aeabi_uldivmod`，modpost 报 undefined，模块根本插不进去
- 回调顺序必须是「invalidate → done++ → wake_up」，否则用户态看到 `done=N` 时第 N 个周期可能是脏数据
- mmap 属性只在用户态这一份 cache 映射，内核那份仍非 cache，Zynq 无 IOMMU、`dma_addr` 即物理地址，因此没有 VIPT 别名问题

### 5.4 记录格式（24 B，一切分析的基础）

```
w0: [63:60] evttype  [59:48] var  [47:26] sec(22b)  [25:0] subsec
w1: [63:32] t0..t3      [31:0] evt_no
w2: [63:32] t4..t7      [31:6] 锚点 0x3FFFFFF   [5:0] status
```

- `subsec` 是**每秒 0…39 999 999 归零的 40 MHz 计数**，不是 2^26 自由计数器（`tlu_hw.py` 原来的 `SUB_WRAP = 1<<26` 是 bug，已改 `40000000` 并补整秒缺口；旧模型每秒多走 0.678 s）
- 锚点判定：`(w2_low >> 6) == 0x3FFFFFF`（`parse_record` docstring 里写"低 26 位必须等于 magic"是错的）
- 对齐失败时逐字节向后找（最多 4 条记录），并统计 `badBytes`/`resync`

---

## 6. 前端 `index.html`

### 6.1 约束与取舍

| 约束 | 取舍 |
|---|---|
| 只有一个文件（方便 scp，不怕丢资源） | CSS/JS 全部内联，无外部 CDN |
| 板端没有构建工具 | 手写 ES5/ES6（不用框架、不用 JSX），`node --check` 做语法门禁 |
| 弱网 / 老浏览器 | 只依赖 `fetch`、`EventSource`、`canvas` |
| 夜间使用 | `[data-theme]` 双主题，CSS 变量一套 |

### 6.2 骨架

```
.app
├── <header>  状态点 / 芯片（HM、PLL、CLK、TAI、运行时长、触发流） / 暂停·读取·主题
├── <nav.side>  监控 / 配置 / 信号 / 工具 / White Rabbit，每项带快捷键
├── <main>  12 个 <section class="view">，只有 .on 的那个显示
└── <footer> 设备名、基址、版本、延迟、快捷键提示
```

12 个视图：仪表盘、阈值电压、事件采集、以太网直传、DUT 输出、信号方向、触发逻辑、快门序列、寄存器表、预设方案、操作日志、WR 同步。

`showView(v)` 是唯一的页面切换点：切 `.on`、懒加载该视图数据、按需启动 `capTimer/netTimer/wrTimer` 轮询、离开时清定时器。

### 6.3 状态与渲染

- 全局 `S` 保存最后一次 status、历史序列、各视图状态
- `applyStatus(s)` 一次把整帧数据扇出到所有视图（KPI、曲线、表格）
- 曲线自绘：`fitCanvas` 处理 DPR，`drawChart(cv, series, opt)` 画网格/折线/阈值线，`sparkline` 画迷你趋势
- 小构件复用：`pill()`、`chip()`、`segSet/segGet`、`setSw/swOn`、`toast()`、`log()`

### 6.4 与后端的两条通道

1. **SSE**（`new EventSource('api/stream')`）：每秒一帧完整 status，断线自动重连
2. **命令式 fetch**：写寄存器、启停采集、发串口命令，全部走 `api(path, opt)` 封装（统一抛错 + 记录 RTT）

---

## 7. 功能线：每个功能怎么落地的

### 7.1 WR 白兔同步页（2026-11-13）

**问题**：WR 核的状态分散在 8 个子块、100 多个寄存器里，串口命令又是交互式的。

**做法**：
- 后端 `tlu_wr.py` 建三样东西：`_Win`（mmap 窗口）、`UartLite`（字节级收发）、`WrCore`（块表 + diag 解码 + 白名单写）
- 前端「WRPC 诊断寄存器」表：每个字显示 `名称 / 地址 / 值 / 32 位位图 / 中文说明 / 读写标签`，位图可点（只读位点不动）
- 「寄存器浏览器」可在 8 个子块间切换，说明列直接来自 `NOTES`（173 条，全部对齐手册 §5~§12）
- **写白名单只有两个**：`diag.CTRL`（只允许 bit8 冻结）和 `uart.BCR`（波特率）。理由：WR 核的其它寄存器由 LM32 固件独占，PS 乱写会打断伺服

**验证**：8 个子块读数与手册逐字对照；`ptp start` 误操作导致伺服冻结的事故也由此暴露（见 §9）。

### 7.2 WR 串口终端（2026-11-13 / 11-16）

**问题**：WR 壳是交互式的——`stat on`/`gui` 会每秒刷屏，`gui` 是全屏监视器；普通 HTTP 一问一答拿不到流。

**做法**：
- 板端 `WrTerm` 一个后台线程：TX 队列（每字符间隔 ≥10 ms）+ RX 环形缓冲（64 KB）+ ESC 状态机清洗（去掉 WR 壳为每个回显字符打的 `ESC[1@`）
- 前端用**字节偏移增量拉取**（`GET /api/wr/term?since=N`，400 ms 一次），只追加新内容
- 输出框自动跟随到底部，用户上滑即暂停跟随

**四个必须知道的坑**（见「使用手册」与 README 的两条最容易踩的坑）：

| 现象 | 原因 | 处理 |
|---|---|---|
| 命令没反应 | 前端 `termPos` 比板端缓冲 `end` 大（服务重启后缓冲归零），`read(since>end)` 永远返回空 | 检测 `j.end < WR.termPos` → 置 `termPosLost`、清零重放 |
| 命令丢首字符 | LM32 正在 `printf`，串口 RX 无 FIFO 会吞第一个字节（`stat off` 变成 `at off`） | 停流时重发最多 3 次 |
| `gui` 退不出 | 全屏监视器只认**裸 ESC（0x1B，不带 CR）** | `WrTerm.stop_stream()` 见到 `Sync Monitor` 才发裸 ESC |
| 波特率"丢了" | BCR 只写、读回恒 0；PL 复位后可能被清零 | 启动时 `uart.reset()` + `set_bcr(9600)`；命令 1.8 s 无回显自动重设并重发 |

### 7.3 仪表盘改版 + 时钟源切换（2026-11-16）

**问题**：8 路计数原来挤在一个 KPI 的脚注里，post/pre 和 veto 分散，看不出节奏；时钟源只能改寄存器。

**做法**：
- 6 个 KPI 保留高频信息；新增一张整宽卡「输入计数与触发统计」：上半 8 路通道（`.g8`，宽屏 8 列、≤1500px 4 列、≤780px 2 列），下半 4 格触发统计（post / pre / 被否决百分比 / 内部间隔）
- 每路显示计数 + 相对上一帧的增量速率（`+3,684,989/s`），一眼看出通道在不在跳
- 时钟源做成 `seg` 切换（板载晶振 / WR 白兔），写 `cfg(31)` bit2
- **安全闸**：`src=1` 但 `sts(47)` bit3（WR 未锁）时直接拒绝，避免切到无时钟源导致 PL 停摆
- 切换会触发 PL 软复位（计数/FIFO/时基清零），UI 明确提示

**实测**：→WR 后 `sts(47)=0x000F`，TAI 与 WR 诊断 `sec` 完全一致（12252）；→晶振 `0x000B`，`sec` 从头累加、`pps/aligned=0`（手册说明这两项只在 WR 模式更新，不是故障）。

### 7.4 两个复位按钮（2026-11-16）

RTL 依据（`triggerInputs_newTLU_rtl.vhd:73-85`）：

```vhdl
s_rst_iserdes   <= reset_i or fw_cfg_regs(14)(0);   -- 8 路 SERDES 复位
s_counter_reset <= fw_cfg_regs(14)(1);              -- 8 路计数器复位
```

两者都是**电平位**，必须脉冲：写 1 → 25 ms → 写 0。计数器复位只清 `ch0…ch7`，不动 post/pre（那是 T0 清零），也不影响 FIFO。状态行读 `sts(19)`：bit0/1 回显、bit[19:4] 为 IDELAY busy。

**实测**：写 `cfg(14)=1` → `sts(19)=0x00000001`；写 `2` → `0x0FF00002`；写 `0` → `0x0FF00000`。点一次按钮，8 路合计 1,750,672,652 → 0。

### 7.5 `.bin` 解包与断号检查（2026-11-16）

**问题**：抓下来的二进制里，怎么判断"有没有丢数"？

**做法**（纯前端，文件不出本机）：
- 按 24 B 切分，锚点 `(w2>>6)==0x3FFFFFF` 校验，失配逐字节重同步
- **判据只有一条：`evt_no` 是否逐条 +1**
  - `+1` 正常；`+n`（n ≤ 100 万）→ 断号，缺 n−1 条
  - `0` → 重号；倒退 → 回退；跳 >100 万 → 跳变（环里翻到旧数据/采集重来，不计缺失）
- 时间两列只做定位：相对时间（距首条，6 位小数）+ 绝对时间（记录自身 `sec + subsec×25ns`，如 `11,930.838093225`）
- 记录率用亚秒增量的**众数**（不是均值，避免纪元跳变污染）
- 进度条 + 分块解析（每 200 万条让出主线程），143.3 MiB 文件约 0.5 s

**实测**：91.8 MiB / 4,009,983 条 → `断 0 · 重 0 · 退 2 · 跳 1`，绝对时间一眼看出第三条跳回 12,915 s（环里上一次采集的残留）。

### 7.6 以太网直传的吞吐改造（2026-11-16）

> 逐层的库/驱动/API 清单与功能对照见 **[`docs/数据传输技术路线.md`](数据传输技术路线.md)**。

**目标**：5 MHz 事件率 × 24 B = **120 MB/s** 不丢数。

**三段实测**（Zynq-7030 + 1 GbE）：

| 环节 | 结果 | 说明 |
|---|---|---|
| PL → DMA 环 | **120.0 MB/s**（4883 周期/s × 24 KB） | PL 侧刚好跟得上 5 MHz |
| 环 → TCP（合成 bench，PL 同时全速跑） | **101.3 MB/s** | DDR/AXI 争用不是瓶颈，链路天花板 |
| 生产推流（改造前） | 50.7 MB/s（非 cache 环） | CPU 读非 cache 内存慢 |
| 生产推流（cacheable + 1 MiB 聚合 + SNDBUFFORCE） | **52~58 MB/s** | 瓶颈已转移到 PL 填充率（53~67） |

**做了什么**：

1. 驱动 cacheable 环（见 §5.3）：memcpy 从 99.8 → **289 MB/s**，读环 50.7 → 73.7 MB/s
2. `SO_SNDBUFFORCE` 4 MiB（`wmem_max` 只有 160 KB，普通 `SO_SNDBUF` 被压回 320 KB）→ bench 冲到 **96.0 MB/s**
3. 用户态 1 MiB 聚合（≈43 个 24 KB 周期一次 `sendmsg`，`memoryview` 零拷贝拼 iovec）
4. 无数据时 `wait(0.001)` 而不是 20 ms，减少突发

**结论**：120 MB/s 在单口千兆上物理不可能（线速 125 MB/s，扣头 ~118，实测 101）。等效输入上限 4.2 MHz。要继续提速只有四条路：双千兆 / PL 上 10G MAC / 减字节（时间戳 delta 编码）/ 先把生产端榨到 ~100。

---

## 8. 部署与运维

### 8.1 文件清单（5 个 Web 文件）

| 文件 | 上板路径 | 作用 |
|---|---|---|
| `index.html` | `/opt/tlu-web/` | 整个前端 |
| `tlu_web.py` | `/opt/tlu-web/` | HTTP 服务 + 路由 |
| `tlu_hw.py` | `/opt/tlu-web/` | DAC/采集/推流/记录解析 |
| `tlu_regmap.py` | `/opt/tlu-web/` | TLU 寄存器表加载器（读 `regmap-tlu.json`，含位缺口自动补「未用」） |
| `regmap-tlu.json` | `/opt/tlu-web/` | ★ TLU 侧寄存器数据源：`cfg`/`sts` 文案 |
| `regmap-wr.json` | `/opt/tlu-web/` | ★ WR 侧寄存器数据源：子块/名字/说明/白名单/波特率（`tlu_wr.py` 读） |
| `tlu_wr.py` | `/opt/tlu-web/` | WR 寄存器 + 串口终端 |

改 `tlu_*.py` 需要重启服务；只改 `index.html` 不用（静态文件，浏览器刷新即可）。

### 8.2 一键部署

```powershell
cd E:\TLU-Web\pc
.\tlu.ps1 doctor      # 环境自检：ssh 通不通、板端文件在不在、服务活不活
.\tlu.ps1 info        # 板端版本、md5、DMA 状态
.\tlu.ps1 deploy      # scp 5 文件 → 备份 .bak-deploy → md5sum → 重启
.\tlu.ps1 serve       # 本机当接收端（等价 net-recv）
.\tlu.ps1 capture     # 板端采集 → 拉回 → 解码
.\tlu.ps1 decode      # 解码已有 .bin → csv
.\tlu.ps1 init        # 一键初始化（清参数 + LUT 装载 + FIFO 清空）
```

`deploy` 的内部动作：`scp -O` → 板上 `cp -a f f.bak-deploy` → 覆盖 → `rm -rf __pycache__` → `py_compile` → `/etc/init.d/tlu-web restart` → `md5sum` 比对。

### 8.3 无交互 SSH（Windows）

板子是老内核/crypto 套件，必须显式放开算法：

```powershell
$env:SSH_ASKPASS="C:\Windows\Temp\ap\ap.cmd"   # 内容 @echo root，纯 ASCII 路径
$env:SSH_ASKPASS_REQUIRE="force"; $env:DISPLAY=":0"
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null `
    -o PreferredAuthentications=password -o PubkeyAuthentication=no `
    -o HostKeyAlgorithms=+ssh-rsa `
    -o KexAlgorithms=+diffie-hellman-group14-sha1,diffie-hellman-group1-sha1 `
    root@192.168.1.50 "<cmd>"
```

`scp` 还要加 `-O`（老服务器不支持 SFTP 协议）。`ssh` 即使成功也会因 known_hosts 警告返回 1，**看 stdout 不看 exit code**。

### 8.4 救砖：串口兜底

网口起不来时走 `COM7 @115200`：`pc/serial-*.ps1` 可发命令、`wget` 拉文件、`ifconfig` 改地址。`tlu.ps1 deploy` 里内置了串口回退分支。

---

## 9. 坑清单（全部真实踩过）

| # | 现象 | 根因 | 对策 |
|---|---|---|---|
| 1 | 模块插不进去，modpost 报 `__aeabi_uldivmod undefined` | ARM32 上 `u64 % u32` 引 libgcc 64 位除法，内核没导出 | 自己维护 `u32 period_idx`，不做除法 |
| 2 | 读映射内存进程 `exit 135` | 对同一 mmap 混用 `struct.pack_into` | 统一 ctypes 指针 |
| 3 | mmap 关闭抛 `BufferError: cannot close exported pointers` | ctypes 指针仍活着 | close 前先 `del` |
| 4 | 环读到的数据是旧的 | 非 cache 映射 + 无 invalidate | `dma_sync_single_for_cpu` 且**先失效再自增 done** |
| 5 | WR 壳命令没反应 | 前端字节偏移失效（服务重启缓冲归零） | 检测 `end < termPos` → 重放 |
| 6 | 命令丢首字符 | LM32 printf 时 RX 无 FIFO | 重发最多 3 次 |
| 7 | `gui` 退不出 | 全屏监视器只认裸 ESC | 发 0x1B 不带 CR |
| 8 | 链路锁着却越调越差 | 已锁定时误发 `mode slave`/`ptp start` 会把壳打成 `e2e master`，伺服冻结（`UCNT` 不涨） | 恢复序 `ptp stop → mode slave → ptp start`；页面加 UCNT 6 秒告警 |
| 9 | 晶振模式下 `pps/aligned = 0` | `sts(55)/(56)` 只在 WR 模式更新 | 文档写明，UI 按时钟源分支显示 |
| 10 | 推流"超时失败" | 用 `Test-NetConnection` 探 5001，把 `accept()` 那一次占掉了 | 别探端口；直接看 `/api/net` |
| 11 | README 变乱码 | PowerShell 5.1 按 cp936 解码 UTF-8 再写回 | **改文档一律 python（`io.open(..., encoding='utf-8')`）** |
| 12 | 48 MiB CMA 申请失败 | `CONFIG_FORCE_MAX_ZONEORDER=11`（最大 4 MiB 连续块） | 环深按 2048×24 KB 分配，失败回退 255/128 |
| 13 | 数据"跳回过去" | DMA 环被覆盖后读到上一次采集的残留 | 用绝对时间识别；`起始跳过` 参数避开 |
| 14 | 时间轴每秒多走 0.678 s | `SUB_WRAP` 误用 2^26，实际每秒 4×10^7 归零 | 改 `40000000` + 补整秒缺口 |

---

## 10. 性能基线

| 项目 | 数值 | 条件 |
|---|---|---|
| 状态刷新 | 1 Hz（SSE） | 单帧约 3 KB JSON（`/api/meta` 才是 24 KB） |
| 寄存器往返 | 3~10 ms | 局域网 |
| 板上采集 | 24 KB/周期，环 48 MiB | 满环 4 s @ 12 MB/s、2 s @ 24 MB/s |
| 事件解析（板端） | 24 B/条，百万条/秒量级（估算） | Python 纯解释，`parse_record` 逐条 |
| 事件解析（浏览器） | 143 MiB / 0.5 s | 分块 + 让出主线程 |
| 网络吞吐（bench 上限） | 101.3 MB/s | 1 GbE，1 MiB 块，SNDBUFFORCE |
| 网络吞吐（生产） | 52~58 MB/s | 受 PL 填充率限制 |
| memcpy cached→cached | 289 MB/s | 1 MiB 块 |
| memcpy uncached→cached | 99.8 MB/s | 1 MiB 块 |

---

## 11. 演进时间线

| 日期 | 变化 |
|---|---|
| 2026-11-13 | 加 WR 同步页：`tlu_wr.py` + 8 个子块浏览器 + 诊断 KPI + 写白名单 |
| 2026-11-13 | WR 壳改成流式终端（`WrTerm` 后台线程 + 增量拉取），加 Esc/停流、刷新配置 |
| 2026-11-16 | 仪表盘改版：8 路通道卡 + 4 格触发统计；加时钟源切换（含 WR 未锁拒绝） |
| 2026-11-16 | 加两个复位按钮（ISERDES / 输入触发计数器），脉冲式 `cfg(14)` |
| 2026-11-16 | 终端自愈：位置失效重放、BCR 自动重设、FIFO 复位 |
| 2026-11-16 | 驱动 cacheable DMA 环 + 用户态 1 MiB 聚合 + SNDBUFFORCE（50.7 → 96 MB/s bench） |
| 2026-11-16 | `.bin` 解包卡：锚点对齐、evt_no 连续性、相对/绝对 TAI；修 `SUB_WRAP` |
| 2026-11-16 | 解包判据收敛到「只看触发号」，去掉时间跳变分类 |

---

## 12. 怎么加一个新视图（开发指南）

1. **后端**：在 `tlu_web.py` 的 GET/POST 链里加一条 `elif u.path == "/api/xxx"`（放在 `/favicon.ico` 之前），写一个 `_xxx()` 方法，返回 `self._json({...})`
2. **硬件**：能只读就别写；要写必须进白名单 + 回读校验 + settle
3. **前端**：`<section class="view" id="v-xxx">` 插在 `</main>` 之前；`<nav>` 里加 `<a data-v="xxx">`；`showView()` 加懒加载入口和定时器
4. **门禁**（每次都必须跑）：

```powershell
python board\dep\patch_*.py          # 幂等补丁脚本
python board\dep\extract_js.py       # 抽出内联 JS
node --check board\dep\_app.js       # 语法
python board\dep\check_ids.py        # 所有 $('#id') 都能在 DOM 里找到
```
5. **部署 + 真机验证**：`scp` → 板上 `py_compile` → 重启 → 浏览器实测 → 截图归档 `docs/img/`
6. **文档**：README 对应章节 + §10 md5 表（用 python 脚本改，**不要用 PowerShell 管道**）

---

## 13. 目录结构

```
E:\TLU-Web\
├── board\                 板端源码（5 个 Web 文件 + 辅助脚本）
│   ├── index.html         前端全部
│   ├── tlu_web.py         HTTP 服务
│   ├── tlu_hw.py          DAC / 采集 / 推流 / 记录解析
│   ├── tlu_regmap.py      寄存器表加载器（读 regmap-tlu.json）
│   ├── regmap-tlu.json    ★ TLU 侧寄存器数据源（cfg/sts）
│   ├── regmap-wr.json     ★ WR 侧寄存器数据源（子块/名字/说明）
│   ├── tlu_wr.py          WR 寄存器 + 串口终端
│   ├── net-send.py        PC 端推流示例
│   ├── rate-probe.py      速率探针
│   ├── tlu-dma-probe      环深探测
│   ├── tlu_dma_cyclic.ko  DMA 驱动（cacheable 版）
│   ├── dep\               开发期补丁脚本 / 探针 / 驱动源码
│   ├── etc-initd\         init.d 脚本
│   └── etc-default\       服务默认参数
├── pc\                    PC 端工具
│   ├── tlu.ps1            7 个动作的入口
│   ├── net-recv.py        TCP 接收端（--arm 自动启动推流）
│   ├── bench-recv.py      纯计数测速接收端
│   ├── bench-orch.py      bench 编排（ssh 驱动板端发送器）
│   ├── decode-bin.py      .bin → csv
│   └── serial-*.ps1       串口兜底
├── docs\                  文档与截图
├── config.json            板卡 IP / 端口 / 串口等全部可变项
├── README.md              使用手册（部署、FAQ、md5）
└── TLU_WR寄存器映射.md      寄存器权威表
```

---

## 14. 一句话总结技术路线

**用最小依赖换最大可控性**：板端只用一个 Python 标准库 HTTP 服务，把 FPGA 寄存器当内存读写，用 SSE 推状态、用 TCP 推数据、用 AXI-UARTLite 借一台 LM32 的壳；前端只用一个内联 HTML，把 canvas 当图表库、把 DOM 当表格；所有"高级功能"（WR 配置、流式终端、断号分析、时钟切换）都建立在「先读准寄存器、再让状态可见」这一条主线上，每加一个动作都配回读校验、白名单和真机实测。
