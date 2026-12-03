# WR Core 寄存器手册 与 AXI-UARTLite 使用指南

> 适用工程：`TLU_WR_Project` / `WR_TLU_Project`（Vivado 2019.2，器件 7z030-ffg676）
> WR 固件：`wrpc-v4.2-dirty`（`bin/wrpc/wrc_phy16.bram`，Built Jul 14 2026）
> 本文所有寄存器定义均来自 `IP_Core/WR_IPCore/src/*.vhd` 源码逐行提取，所有基址与位值均已在实板（JTAG `mrd`）核对。
> 最后核对时间：2026-11-12

---

## 目录

1. [硬件通路总览](#1-硬件通路总览)
2. [地址换算律（最重要）](#2-地址换算律最重要)
3. [PS 侧地址速查表](#3-ps-侧地址速查表)
4. [AXI-UARTLite 使用指南](#4-axi-uartlite-使用指南)
5. [WRPC 诊断寄存器（diag）](#5-wrpc-诊断寄存器diag)
6. [WR 物理 UART 寄存器](#6-wr-物理-uart-寄存器)
7. [Syscon 寄存器](#7-syscon-寄存器)
8. [Mini-NIC 寄存器](#8-mini-nic-寄存器)
9. [Endpoint 寄存器](#9-endpoint-寄存器)
10. [SoftPLL 寄存器](#10-softpll-寄存器)
11. [PPS Generator 寄存器](#11-pps-generator-寄存器)
12. [1-Wire 寄存器](#12-1-wire-寄存器)
13. [典型操作流程](#13-典型操作流程)
14. [已知坑位清单](#14-已知坑位清单)

---

## 1. 硬件通路总览

```
┌─────────────────────────────────────────────────────────────────┐
│  PS (Cortex-A9)                                                 │
│    ├─ PS7 UART1  0xE0001000  115200  ← printf / xil_printf 输出  │
│    ├─ AXI GP0    0x42C00000  axi_uartlite_0  (9600 8N1)         │
│    └─ AXI GP1    0x80000000  wrc_board_fasec_0 (1 GB 窗口)       │
└─────────────────────────────────────────────────────────────────┘
                              │
        ┌─────────────────────┴─────────────────────┐
        │                                           │
  AXI4-Lite (32 位)                          AXI4-Lite (32 位)
        │                                           │
  axi_uartlite_0                             wrc_board_fasec_0
   ├─ S_AXI   @0x42C00000                     ├─ s00_axi @0x80000000
   ├─ rx  ←── WR 的 uart_txd_o                 │   └─ wb_axi4lite_bridge
   └─ tx  ──→ WR 的 uart_rxd_i                 │        └─ WR 内部 WB 总线
        │                                      │
   UART 物理线（交叉）                          └─ WR core (LM32 + 外设)
   WR UART TXD ──→ UARTLite RX                      ├─ DPRAM      (LM32 代码)
   UARTLite TX ──→ WR UART RXD                      ├─ Mini-NIC
                                                    ├─ Endpoint
                                                    ├─ SoftPLL
                                                    ├─ PPS Gen
                                                    ├─ Syscon
                                                    ├─ UART
                                                    ├─ 1-Wire
                                                    └─ WRPC diag
```

**关键事实：**

| 项目 | 值 | 来源 |
|---|---|---|
| UARTLite 基址 | `0x42C00000`（64 KB） | `design_1.bd` addressing |
| UARTLite 波特率 | **9600**，8 数据位，无校验，1 停止位 | `design_1_axi_uartlite_0_0.xci` `C_BAUDRATE=9600` |
| UARTLite 时钟 | 40 MHz（`PCW_FPGA0_PERIPHERAL_FREQMHZ=40`） | `.xci` `C_S_AXI_ACLK_FREQ_HZ=40000000` |
| UARTLite 中断号 | 62（→ `xlconcat_0/In1`） | `XPAR_FABRIC_AXI_UARTLITE_0_INTERRUPT_INTR` |
| WR board 基址 | `0x80000000`（1 GB） | `design_1.bd` addressing |
| WR `clk_sys` | 62.5 MHz | `xwrc_board_fasec.vhd:582` `s00_axi_aclk_o <= clk_pll_62m5` |
| WR 物理 UART 存在 | 是（`g_phys_uart => TRUE`） | `xwrc_board_fasec.vhd:460` |
| WR VUART 存在 | 是（`g_virtual_uart => TRUE`） | `xwrc_board_fasec.vhd:461` |
| printf 输出 | **PS7 UART1 `0xE0001000`，115200**，不是 UARTLite | `xparameters.h` `STDOUT_BASEADDRESS` |

> ⚠️ `xil_printf` / `printf` 走 PS7 UART1（115200），**不会**从 UARTLite 出去。想和 WR 壳交互必须自己读写 UARTLite。

---

## 2. 地址换算律（最重要）

这是本项目最容易踩的坑，务必先读懂。

### 2.1 WR 内部 WB 地址图

`wr_core.vhd:408-433` 定义了两级地址：

**一级 `c_layout`：**

| WB 字节偏移 | 内容 |
|---|---|
| `0x00000000` | DPRAM（LM32 指令/数据内存，131072 B） |
| `0x00020000` | 二级交叉开关（peripheral interconnect） |
| `0x00030000` | SDB 描述符 |

**二级 `c_secbar_layout`（相对 `0x00020000`）：**

| 索引 | 子块 | 二级偏移 | WB 绝对偏移 |
|---|---|---|---|
| 0 | Mini-NIC | `0x00000000` | `0x00020000` |
| 1 | Endpoint | `0x00000100` | `0x00020100` |
| 2 | SoftPLL | `0x00000200` | `0x00020200` |
| 3 | PPS Generator | `0x00000300` | `0x00020300` |
| 4 | Syscon | `0x00000400` | `0x00020400` |
| 5 | UART | `0x00000500` | `0x00020500` |
| 6 | 1-Wire | `0x00000600` | `0x00020600` |
| 7 | Aux WB | `0x00000700` | `0x00020700` |
| 8 | **WRPC diag** | `0x00000800` | `0x00020800` |

（`wr_core.vhd:420` 另有 `c_secbar_sdb_address = 0x00000C00`）

### 2.2 ×4 换算律

AXI→WB 桥（`xwb_axi4lite_bridge.vhd:88/91`）把 `AWADDR` / `ARADDR` **原样**送给 WB 的 `adr`，本身不做任何移位。但 WR 内部各子块前面还有一级 `wb_slave_adapter`（`g_master_granularity => WORD`），会把字节地址再除 4。

**实测得到的可用换算律：**

```
PS 地址 = 0x80000000 + (WR 内部 WB 字节地址 × 4)
```

或者从子块角度看：

```
PS 子块基址 = 0x80000000 + (二级偏移 × 4)
PS 寄存器地址 = 子块基址 + 字索引 × 16      （每 4 字节寄存器占 16 字节 AXI 空间）
```

**验证（实板 JTAG 实测）：**

| 目标 | WB 偏移 | ×4 后的 PS 地址 | 实测命中 |
|---|---|---|---|
| DPRAM 字 0 | `0x0000` | `0x80000000` | `0x98000000` ✓ |
| DPRAM 字 1 | `0x0004` | `0x80000010` | `0xD0000000` ✓ |
| DPRAM 字 2 | `0x0008` | `0x80000020` | `0xD0200000` ✓ |
| Mini-NIC | `0x20000` | `0x80080000` | `MCR=0x01001d0a` ✓ |
| Endpoint | `0x20100` | `0x80080400` | `ECR=0x000000c0` ✓ |
| SoftPLL | `0x20200` | `0x80080800` | ✓ |
| PPS Gen | `0x20300` | `0x80080C00` | `CR=0x01312d06` ✓ |
| Syscon | `0x20400` | `0x80081000` | ✓ |
| UART | `0x20500` | `0x80081400` | ✓ |
| 1-Wire | `0x20600` | `0x80081800` | ✓ |
| **diag** | `0x20800` | **`0x80082000`** | `VER=0x00000001` ✓ |

**反例（不要用）：** 早期误用「二级偏移 ×1」的地址（如 `0x80020800`、`0x80020100`），读回来的全是 LM32 固件指令字（`0x29620058`、`0x78010001` 之类），而且会成对重复——因为每个固件字被 4 个 AXI 字覆盖。看到「成对重复的怪值」基本就是这个原因。

> 💡 内存布局对照：`0x80020800` 落在 DPRAM 区（`0x80000000`–`0x8001FFFF` 是 131072 B，但 ×4 后占据 `0x80000000`–`0x8007FFFF`），所以它会别名到固件镜像里。**`0x80020800` → 实际读的是固件 word `(0x20800/4)/4 = 0x2080`。**

---

## 3. PS 侧地址速查表

| 子块 | PS 基址 | 寄存器步长 | 字数 | 说明 |
|---|---|---|---|---|
| DPRAM | `0x80000000` | 16 | 32768 | LM32 代码/数据，只读 |
| Mini-NIC | `0x80080000` | 16 | 20 | 以太网帧收发 |
| Endpoint | `0x80080400` | 16 | 18 | PTP 端点、MAC |
| SoftPLL | `0x80080800` | 16 | 64 | 时钟锁相环 |
| PPS Gen | `0x80080C00` | 16 | 8 | UTC 计数器、PPS 输出 |
| Syscon | `0x80081000` | 16 | 31 | 复位、LED、SFP、diag 镜像 |
| UART | `0x80081400` | 16 | 8 | 物理 UART + VUART |
| 1-Wire | `0x80081800` | 16 | 2 | 温度传感器 |
| **WRPC diag** | **`0x80082000`** | 16 | 20 | 只读诊断快照（推荐读这个） |
| AXI-UARTLite | `0x42C00000` | 4 | 4 | **不 ×4**，按字节偏移 |
| PS7 UART1 | `0xE0001000` | — | — | printf 输出，115200 |

---

## 4. AXI-UARTLite 使用指南

### 4.1 寄存器映射（PG142）

基址 `0x42C00000`，**按字节偏移，不需要 ×4**。

| 偏移 | 名称 | 访问 | 位域 |
|---|---|---|---|
| `0x00` | RX FIFO | R | `[7:0]` 收到的数据字节。FIFO 深度 16 |
| `0x04` | TX FIFO | W | `[7:0]` 要发送的数据字节。FIFO 深度 16 |
| `0x08` | STAT | R | 见下表 |
| `0x0C` | CONTROL | W | 见下表 |

**STAT（`0x08`）位定义：**

| 位 | 宏 | 含义 |
|---|---|---|
| 0 | `XUL_SR_RX_FIFO_VALID_DATA` | RX FIFO 有数据可读 |
| 1 | `XUL_SR_RX_FIFO_FULL` | RX FIFO 满 |
| 2 | `XUL_SR_TX_FIFO_EMPTY` | TX FIFO 空（可继续写） |
| 3 | `XUL_SR_TX_FIFO_FULL` | TX FIFO 满（应等待） |
| 4 | `XUL_SR_INTR_ENABLED` | 中断已使能 |
| 5 | `XUL_SR_OVERRUN_ERROR` | 溢出错误（RX FIFO 满了还来数据） |
| 6 | `XUL_SR_FRAMING_ERROR` | 帧错误（停止位不对，通常=波特率不匹配） |
| 7 | `XUL_SR_PARITY_ERROR` | 校验错误（本工程未用校验，恒 0） |

**CONTROL（`0x0C`）位定义（写 1 有效）：**

| 位 | 宏 | 含义 |
|---|---|---|
| 0 | `XUL_CR_FIFO_TX_RESET` | 复位 TX FIFO |
| 1 | `XUL_CR_FIFO_RX_RESET` | 复位 RX FIFO |
| 4 | `XUL_CR_ENABLE_INTR` | 使能中断 |

> ⚠️ **偏移值的分支陷阱**：`xuartlite_l.h` 里
> ```c
> #if (XPAR_XUARTLITE_USE_DCR_BRIDGE != 0)
> #define XUL_TX_FIFO_OFFSET     1
> #define XUL_STATUS_REG_OFFSET  2
> #define XUL_CONTROL_REG_OFFSET 3
> #else
> #define XUL_TX_FIFO_OFFSET     4
> #define XUL_STATUS_REG_OFFSET  8
> #define XUL_CONTROL_REG_OFFSET 12
> #endif
> ```
> 本工程走 **else 分支（4 / 8 / 12）**。如果自己写裸寄存器代码，直接用 0/4/8/12 即可。

### 4.2 裸寄存器驱动（推荐，不依赖 BSP）

以下是本项目**已上板验证通过**的实现，可整段复制：

```c
#include "xil_io.h"
#include "xil_types.h"
#include "sleep.h"
#include "xparameters.h"

#define ULITE_BASE              XPAR_AXI_UARTLITE_0_BASEADDR   /* 0x42C00000 */

#define XUL_RX_FIFO_OFFSET      0x00
#define XUL_TX_FIFO_OFFSET      0x04
#define XUL_STATUS_REG_OFFSET   0x08
#define XUL_CONTROL_REG_OFFSET  0x0C

#define XUL_CR_FIFO_TX_RESET    0x01
#define XUL_CR_FIFO_RX_RESET    0x02
#define XUL_CR_ENABLE_INTR      0x10

#define XUL_SR_RX_FIFO_VALID_DATA 0x01
#define XUL_SR_RX_FIFO_FULL       0x02
#define XUL_SR_TX_FIFO_EMPTY      0x04
#define XUL_SR_TX_FIFO_FULL       0x08

/* 初始化：先关中断，再复位两个 FIFO */
void ulite_init(void)
{
    Xil_Out32(ULITE_BASE + XUL_CONTROL_REG_OFFSET, 0x00);      /* 关中断 */
    Xil_Out32(ULITE_BASE + XUL_CONTROL_REG_OFFSET, XUL_CR_FIFO_RX_RESET);
    Xil_Out32(ULITE_BASE + XUL_CONTROL_REG_OFFSET, XUL_CR_FIFO_TX_RESET);
    usleep(10);
    Xil_Out32(ULITE_BASE + XUL_CONTROL_REG_OFFSET, 0x00);
}

/* 发一个字节：等 TX FIFO 不满再写 */
void ulite_putc(char c)
{
    while (Xil_In32(ULITE_BASE + XUL_STATUS_REG_OFFSET) & XUL_SR_TX_FIFO_FULL)
        ;
    Xil_Out32(ULITE_BASE + XUL_TX_FIFO_OFFSET, (u32)(u8)c);
}

/* 收一个字节：超时返回 -1 */
int ulite_getc(int timeout_ms)
{
    int waited = 0;
    while (waited < timeout_ms) {
        if (Xil_In32(ULITE_BASE + XUL_STATUS_REG_OFFSET) & XUL_SR_RX_FIFO_VALID_DATA)
            return (int)(Xil_In32(ULITE_BASE + XUL_RX_FIFO_OFFSET) & 0xFF);
        usleep(1000);
        waited++;
    }
    return -1;
}
```

### 4.3 Xilinx 官方驱动（BSP 生成后可用）

驱动版本 **uartlite_v3_3**，路径：
`D:\Xilinx\Vitis\2019.2\data\embeddedsw\XilinxProcessorIPLib\drivers\uartlite_v3_3\src`

```c
#include "xuartlite.h"
#include "xuartlite_l.h"

static XUartLite UartLite;

int uartlite_setup(void)
{
    XUartLite_Config *cfg;
    int status;

    cfg = XUartLite_LookupConfig(XPAR_AXI_UARTLITE_0_DEVICE_ID);
    if (cfg == NULL) return XST_FAILURE;

    status = XUartLite_CfgInitialize(&UartLite, cfg, cfg->RegBaseAddr);
    if (status != XST_SUCCESS) return status;

    XUartLite_ResetFifos(&UartLite);

    /* 轮询模式发送 */
    XUartLite_Send(&UartLite, (u8 *)"hello\r", 6);

    /* 轮询模式接收（阻塞直到收满 1 字节） */
    {
        u8 ch;
        while (XUartLite_Recv(&UartLite, &ch, 1) != 1)
            ;
    }
    return XST_SUCCESS;
}
```

**主要 API：**

| 函数 | 作用 |
|---|---|
| `XUartLite_Initialize(inst, devid)` | 一步完成 Lookup + CfgInit |
| `XUartLite_LookupConfig(devid)` | 按 Device ID 取配置（基址、波特率等） |
| `XUartLite_CfgInitialize(inst, cfg, base)` | 用配置初始化实例 |
| `XUartLite_ResetFifos(inst)` | 复位 TX/RX FIFO |
| `XUartLite_Send(inst, buf, len)` | 发送（非阻塞，写入 FIFO） |
| `XUartLite_Recv(inst, buf, len)` | 接收（阻塞） |
| `XUartLite_IsSending(inst)` | 查询是否还在发送 |
| `XUartLite_GetStats / ClearStats` | 收发统计 |
| `XUartLite_SetRecvHandler / SetSendHandler` | 中断模式回调注册 |
| `XUartLite_InterruptHandler` | 中断服务入口 |

**中断配置（如需）：**

```c
/* 中断号 62，挂在 xlconcat_0/In1 → PS GIC */
#define UARTLITE_INTR_ID    XPAR_FABRIC_AXI_UARTLITE_0_INTERRUPT_INTR  /* 62 */

XUartLite_SetRecvHandler(&UartLite, my_recv_handler, &UartLite);
XUartLite_EnableInterrupt(&UartLite);
/* 还需在 GIC 上 Connect + Enable，并在 CONTROL 写 XUL_CR_ENABLE_INTR */
```

> 💡 本项目的 UARTLite 只是用来和 WR 壳对话，**用轮询就够**，没必要开中断——开中断反而要和 WR 的异步刷屏抢数据。

### 4.4 与 WR 通信时的三个必知点

**① 波特率必须两边一致。** UARTLite 侧是硬件固定 9600（`.xci` 里 `C_BAUDRATE=9600`，改不了，只能重生成 bitstream）。WR 侧 BCR 寄存器必须写成 `80`：

```c
#define WR_CLK_SYS_HZ       62500000U
#define WR_UART_BCR         (WR_UART_SR + 0x10)   /* 0x80081410 */

/* bcr = 8 * baud * 2^17 / f_clk  →  9600 时 = 80 */
static u32 wr_baud_to_bcr(u32 baud)
{
    return (u32)(((unsigned long long)baud * 524288ULL) / (unsigned long long)WR_CLK_SYS_HZ);
}
```

实测对照：`bcr=80` → 9600 精确；`bcr=161` → 乱码；`bcr=76~84` 均能正确回显（容差较宽）。

**② 发命令必须逐字节加间隔。** WR 侧 `uart_async_rx.vhd` **没有 FIFO**——接收寄存器在上一个字节还没被取走时就被下一个字节覆盖。而 WR 壳在 `stat` / `gui` 刷屏时，一行约 200 字符、按 9600 baud 要 ~200 ms 才吐完，这期间它根本不读 UART。

所以：**字符之间至少留 10 ms**。

```c
#define ULITE_CHAR_GAP_US   10000

void ulite_puts_slow(const char *s)
{
    while (*s) {
        ulite_putc(*s++);
        usleep(ULITE_CHAR_GAP_US);
    }
}

/* 发一条命令：命令体 + CR（WR 壳以 CR 结束行，不是 CRLF） */
void wr_cmd(const char *cmd)
{
    ulite_drain();                 /* 先清掉 RX FIFO 里的残渣 */
    ulite_puts_slow(cmd);
    ulite_putc('\r');
    usleep(ULITE_CHAR_GAP_US);
}
```

不加间隔的后果（实测）：发 `ver` 只有 `v` 到达，壳回 `Unrecognized command "v"`；发 `mode slave` 只有 `m` 到达。

**③ 先关掉异步刷屏。** WR 上电后可能处于 `stat` 持续输出状态，会把你发的命令冲掉。开始对话前先：

```
stat off
```

（`stat` 是切换式命令，`stat off` 显式关闭；`gui` 是阻塞式刷新屏，用 Esc 退出，但**不要盲发 0x1B**——壳不在 gui 模式时 ESC 会开启 VT100 转义序列，反而吞字符。）

---

## 5. WRPC 诊断寄存器（diag）

**这是读 WR 状态最推荐的方式**——只读快照，不会干扰 LM32 运行。

- 实现：`wrc_diags_wb.vhd`
- 访问：PS 基址 **`0x80082000`**，寄存器步长 **16 字节**
- 地址位宽：`wb_adr_i(4 downto 0)` → 5 位字地址 → 字节偏移 `0x00`–`0x4C`

| 字节偏移 | 名称 | PS 地址 | 访问 | 位域与含义 |
|---|---|---|---|---|
| `0x00` | **VER** | `0x80082000` | R/W | `[31:0]` 版本 ID，**复位值 = 1** |
| `0x04` | **CTRL** | `0x80082010` | R/W | `[0]` DATA_VALID：0=数据有效，1=瞬时<br>`[8]` DATA_SNAPSHOT：写 1 冻结快照 |
| `0x08` | **WDIAG_SSTAT** | `0x80082020` | R | `[0]` WR_MODE：0=未配置，1=已配置<br>`[11:8]` SERVOSTATE |
| `0x0C` | **WDIAG_PSTAT** | `0x80082030` | R | `[0]` LINK：0=down，1=up<br>`[1]` LOCKED：0=未锁，1=PLL 已锁 |
| `0x10` | **WDIAG_PTPSTAT** | `0x80082040` | R | `[7:0]` PTPSTATE |
| `0x14` | **WDIAG_ASTAT** | `0x80082050` | R | `[7:0]` AUX 通道状态，每通道 1 位 |
| `0x18` | **TXFCNT** | `0x80082060` | R | `[31:0]` 发送帧计数 |
| `0x1C` | **RXFCNT** | `0x80082070` | R | `[31:0]` 接收帧计数 |
| `0x20` | **SEC_MSB** | `0x80082080` | R | `[31:0]` TAI 秒 高字（本工程恒 0） |
| `0x24` | **SEC_LSB** | `0x80082090` | R | `[31:0]` TAI 秒 低字 |
| `0x28` | **NS** | `0x800820A0` | R | `[31:0]` 纳秒（0 ~ 999999999） |
| `0x2C` | **MU_MSB** | `0x800820B0` | R | `[31:0]` master-to-slave 延迟 高字 |
| `0x30` | **MU_LSB** | `0x800820C0` | R | `[31:0]` master-to-slave 延迟 低字 |
| `0x34` | **DMS_MSB** | `0x800820D0` | R | `[31:0]` delay-ms 高字 |
| `0x38` | **DMS_LSB** | `0x800820E0` | R | `[31:0]` delay-ms 低字 |
| `0x3C` | **ASYM** | `0x800820F0` | R | `[31:0]` 非对称性（ps，**有符号**） |
| `0x40` | **CKO** | `0x80082100` | R | `[31:0]` clock offset（ps，有符号） |
| `0x44` | **SETP** | `0x80082110` | R | `[31:0]` servo 设定点（ps，有符号） |
| `0x48` | **UCNT** | `0x80082120` | R | `[31:0]` update counter |
| `0x4C` | **TEMP** | `0x80082130` | R | `[31:0]` 温度，**Q16.16 定点** |

### 5.1 SERVOSTATE 编码（`[11:8]`）

| 值 | 名称 | 含义 |
|---|---|---|
| 0 | Uninitialized | 未初始化 |
| 1 | SYNC_NSEC | 纳秒级同步中 |
| 2 | SYNC_TAI | TAI 秒同步中 |
| 3 | SYNC_PHASE | 相位同步中 |
| 4 | **TRACK_PHASE** | **已进入相位跟踪（正常锁定态）** |
| 5 | WAIT_OFFSET_STABLE | 等待 offset 稳定 |

### 5.2 PTPSTATE 编码（`[7:0]`）

| 值 | 名称 | 含义 |
|---|---|---|
| 0 | NONE | 无 |
| 1 | PPS_INITIALIZING | 正在初始化 |
| 2 | PPS_FAULTY | 故障 |
| 3 | PPS_DISABLED | 已禁用 |
| 4 | PPS_LISTENING | 侦听 |
| 5 | PPS_PRE_MASTER | 预备 master |
| 6 | PPS_MASTER | master |
| 7 | PPS_PASSIVE | passive |
| 8 | PPS_UNCALIBRATED | 未校准 |
| 9 | **PPS_SLAVE** | **slave 模式（本工程目标态）** |
| 100–116 | WR STATE | WR 专有状态（见 `ppsi/wr-constants.h`） |

### 5.3 TEMP 解码

TEMP 是 **Q16.16 定点**（高 16 位整数，低 16 位小数）：

```c
int t_int  = (int)(temp_raw) >> 16;
int t_frac = (int)(temp_raw & 0xFFFF) * 10000 / 65536;
/* 实测 0x80000000 → -32768.0000 ℃  = 传感器未接的哨兵值 */
```

本板实测 `TEMP = 0x80000000` → `-32768.0000 ℃`，与 WR 壳自己 `stat` 打印的 `temp: -32768.0000 C` 完全一致，说明 **1-Wire 温度传感器未接**，这是正常现象不是故障。

### 5.4 读取示例

```c
#define WR_BASE         0x80000000U
#define WR_ADDR_SCALE   4U
#define WR_DIAG_OFF     ((0x00020000U + 0x00000800U) * WR_ADDR_SCALE)  /* 0x82000 */

static inline u32 diag_rd(u32 off)   /* off = 0x00 .. 0x4C */
{
    return Xil_In32(WR_BASE + WR_DIAG_OFF + off * WR_ADDR_SCALE);
}

void dump_wr_status(void)
{
    u32 sstat = diag_rd(0x08);
    u32 pstat = diag_rd(0x0C);
    u32 ptp   = diag_rd(0x10);

    xil_printf("VER       = 0x%08x\r\n", diag_rd(0x00));
    xil_printf("WR_MODE   = %u\r\n", sstat & 1);
    xil_printf("SERVOSTATE= %u\r\n", (sstat >> 8) & 0xF);
    xil_printf("LINK      = %u\r\n", pstat & 1);
    xil_printf("PLL_LOCK  = %u\r\n", (pstat >> 1) & 1);
    xil_printf("PTPSTATE  = %u\r\n", ptp & 0xFF);
    xil_printf("TXFCNT    = %u\r\n", diag_rd(0x18));
    xil_printf("RXFCNT    = %u\r\n", diag_rd(0x1C));
    xil_printf("TAI sec   = %u\r\n", diag_rd(0x24));
    xil_printf("ns        = %u\r\n", diag_rd(0x28));
}
```

---

## 6. WR 物理 UART 寄存器

- 实现：`wb_simple_uart.vhd` + `simple_uart_wb.vhd`
- 访问：PS 基址 **`0x80081400`**，寄存器步长 **16 字节**
- 地址位宽：`wb_adr_i(2 downto 0)` → 3 位字地址 → 8 个寄存器

| 字 | 字节偏移 | PS 地址 | 名称 | 访问 | 位域与含义 |
|---|---|---|---|---|---|
| 0 | `0x00` | `0x80081400` | **SR** | R | `[0]` TX_BUSY（发送忙）<br>`[1]` RX_RDY（收到一字节待取）<br>其余位读回 X |
| 1 | `0x04` | `0x80081410` | **BCR** | **W only** | `[16:0]` 波特率累加器增量。**读回恒 0**（只写） |
| 2 | `0x08` | `0x80081420` | **TDR** | W | `[7:0]` 写一次 = 从物理引脚发出一个字节 |
| 3 | `0x0C` | `0x80081430` | **RDR** | R | `[7:0]` 收到的字节。**读操作同时清 RX_RDY** |
| 4 | `0x10` | `0x80081440` | HOST_TDR | W | `[7:0]` VUART 发送（同时进 VUART FIFO）<br>`[8]` R | HOST_TDR_RDY |
| 5 | `0x14` | `0x80081450` | HOST_RDR | R | `[7:0]` VUART 数据<br>`[8]` HOST_RDR_RDY<br>`[24:9]` HOST_RDR_COUNT（16 位） |
| 6 | — | `0x80081460` | 保留 | — | 实测 1 |
| 7 | — | `0x80081470` | 保留 | — | 实测 1 |

### 6.1 波特率

BCR 是 17 位累加器增量，累加器满 2^17 溢出一次产生一个 baud8 tick：

```
baud8 = f_clk × bcr / 2^17
bcr   = 8 × baud × 2^17 / f_clk = baud × 1048576 / f_clk
```

`f_clk = clk_sys = 62.5 MHz`，所以：

```
bcr = baud × 1048576 / 62500000 = baud × 0.0167772
```

| 目标波特率 | BCR 值 | 实测 |
|---|---|---|
| 9600 | **80** | ✅ 精确回显 |
| 19200 | 161 | — |
| 38400 | 322 | — |
| 57600 | 483 | — |
| 115200 | 1933 | — |

> ⚠️ **不要用 `bcr = f_clk × 4 / baud`**（会算成 26042），那是错的。实测 `bcr=80` 才能和 9600 的 UARTLite 对上。

### 6.2 重要的耦合关系

> ⚠️ **物理 UART 与 VUART 共用同一套 TDR / RDR**（`wb_simple_uart.vhd:263` `fifo_wr <= not fifo_full and regs_out.tdr_tx_data_wr_o`）
>
> 即：往 `0x80081420` 写字节 → **同时**从物理引脚发出 **并且** 塞进 VUART FIFO。
> 从 `0x80081430` 读字节 → 会消费掉 RDR 的 ack，**VUART 那边就读不到了**。
>
> 所以：**用物理线通信时，不要再碰 VUART 的 `0x80081440` / `0x80081450`。**

### 6.3 RX 无 FIFO 的后果

`uart_async_rx.vhd`（229 行）**没有接收 FIFO**：

```vhdl
-- :209-213
if (Baud8Tick = '1' and next_bit = '1' and state = "0001") then
    RxD_data_ready <= '1';          -- 只打一拍
end if;
```

`RxD_data_ready` 只有一个时钟周期的脉冲，如果这一个周期内没有被读走，下一个字节到达就覆盖。所以：

- WR 壳刷屏（`stat` / `gui`）期间，PS 发过去的字节能丢一半以上；
- 用 JTAG 逐次 `mrd` 轮询 UARTLite 也会丢字节（每次事务几十 ms）。

**对策：先 `stat off`，再发命令，并且字符间隔 ≥ 10 ms。**

---

## 7. Syscon 寄存器

- 实现：`wrc_syscon_wb.vhd`
- 访问：PS 基址 **`0x80081000`**，寄存器步长 **16 字节**
- 地址位宽：5 位字地址 → `0x00`–`0x78`

| 字 | 字节偏移 | PS 地址 | 名称 | 访问 | 位域 |
|---|---|---|---|---|---|
| 0 | `0x00` | `0x80081000` | **RSTR** | R/W | `[28]` RST（写 1 触发软复位，读回状态） |
| 1 | `0x04` | `0x80081010` | **GPSR** | R/W | 写：`[0]` LED_STAT、`[1]` LED_LINK、`[4]` NET_RST<br>读：`[2]` FMC_SCL、`[3]` FMC_SDA、`[5]` BTN1、`[6]` BTN2、`[7]` SFP_DET、`[8]` SFP_SCL、`[9]` SFP_SDA、`[10]` SPI_SCLK、`[11]` SPI_NCS、`[12]` SPI_MOSI、`[13]` SPI_MISO |
| 2 | `0x08` | `0x80081020` | **GPCR** | W | `[0]` LED_STAT、`[1]` LED_LINK、`[2]` FMC_SCL、`[3]` FMC_SDA、`[8]` SFP_SCL、`[9]` SFP_SDA、`[10]` SPI_SCLK、`[11]` SPI_CS、`[12]` SPI_MOSI |
| 3 | `0x0C` | `0x80081030` | **HWFR** | R | `[3:0]` MEMSIZE（mem 大小，单位 KB）、`[9:8]` STORAGE_TYPE、`[31:16]` STORAGE_SEC |
| 4 | `0x10` | `0x80081040` | **HWIFR** | R | `[31:0]` 板卡名（ASCII）。实测 `0x46534543` = `"CESF"` |
| 5 | `0x14` | `0x80081050` | **SDBFS_BADDR** | R | `[31:0]` SDB 文件系统基址。实测 `0x00600000` |
| 6 | `0x18` | `0x80081060` | **TCR** | R/W | `[11:0]` TDIV、`[31]` ENABLE。实测 `0x80000000` |
| 7 | `0x1C` | `0x80081070` | **TVR** | R | `[31:0]` 定时值。实测 `0x00059f64`（=368484，即 1/62.5MHz×368484 ≈ 5.9 ms） |
| 8 | `0x20` | `0x80081080` | DIAG_INFO | R | `[15:0]` VER、`[31:16]` ID |
| 9 | `0x24` | `0x80081090` | DIAG_NW | R | `[15:0]` NW_RW、`[31:16]` NW_RO |
| 10 | `0x28` | `0x800810A0` | DIAG_CR | R/W | `[15:0]` ADR、`[31]` RW |
| 11 | `0x2C` | `0x800810B0` | DIAG_DAT | R/W | `[31:0]` 数据 |
| 12 | `0x30` | `0x800810C0` | **WDIAG_CTRL** | R/W | `[0]` DATA_VALID、`[8]` DATA_SNAPSHOT |
| 13 | `0x34` | `0x800810D0` | WDIAG_SSTAT | R/W | `[0]` WR_MODE、`[11:8]` SERVOSTATE |
| 14 | `0x38` | `0x800810E0` | WDIAG_PSTAT | R/W | `[0]` LINK、`[1]` LOCKED |
| 15 | `0x3C` | `0x800810F0` | WDIAG_PTPSTAT | R/W | `[7:0]` PTPSTATE |
| 16 | `0x40` | `0x80081100` | WDIAG_ASTAT | R/W | `[7:0]` AUX |
| 17 | `0x44` | `0x80081110` | TXFCNT | R/W | `[31:0]` |
| 18 | `0x48` | `0x80081120` | RXFCNT | R/W | `[31:0]` |
| 19 | `0x4C` | `0x80081130` | SEC_MSB | R/W | `[31:0]` |
| 20 | `0x50` | `0x80081140` | SEC_LSB | R/W | `[31:0]` |
| 21 | `0x54` | `0x80081150` | NS | R/W | `[31:0]` |
| 22 | `0x58` | `0x80081160` | MU_MSB | R/W | `[31:0]` |
| 23 | `0x5C` | `0x80081170` | MU_LSB | R/W | `[31:0]` |
| 24 | `0x60` | `0x80081180` | DMS_MSB | R/W | `[31:0]` |
| 25 | `0x64` | `0x80081190` | DMS_LSB | R/W | `[31:0]` |
| 26 | `0x68` | `0x800811A0` | ASYM | R/W | `[31:0]` |
| 27 | `0x6C` | `0x800811B0` | CKO | R/W | `[31:0]` |
| 28 | `0x70` | `0x800811C0` | SETP | R/W | `[31:0]` |
| 29 | `0x74` | `0x800811D0` | UCNT | R/W | `[31:0]` |
| 30 | `0x78` | `0x800811E0` | TEMP | R/W | `[31:0]` Q16.16 |

> ⚠️ **`0x34`–`0x78` 这 18 个 WDIAG_* 是 LM32 用来的「写口」，PS 读到的就是 LM32 写进去的镜像。**
> `wrc_periph.vhd:497-518` 的注释明确写：这些寄存器是给外部工具读的副本，防止用户应用覆盖 LM32 写的值。
>
> **读状态请用 diag（`0x80082000`），不要读 Syscon 的 `0x34`+** —— 两者内容相同，但 diag 是官方对外接口。

**LED 控制示例：**

```c
#define WR_SYSCON_BASE  0x80081000U
#define WR_SYSCON_STEP  16U

/* 点亮 STAT LED（GPCR bit0） */
Xil_Out32(WR_SYSCON_BASE + 1*WR_SYSCON_STEP, 0x00000001);
/* 点亮 LINK LED（GPCR bit1） */
Xil_Out32(WR_SYSCON_BASE + 1*WR_SYSCON_STEP, 0x00000002);
/* 熄灭 */
Xil_Out32(WR_SYSCON_BASE + 1*WR_SYSCON_STEP, 0x00000000);
```

**软复位 WR（会重启 LM32）：**

```c
Xil_Out32(WR_SYSCON_BASE + 0*WR_SYSCON_STEP, 0x10000000);  /* bit28 = RST */
usleep(100000);
Xil_Out32(WR_SYSCON_BASE + 0*WR_SYSCON_STEP, 0x00000000);
```

> ⚠️ 软复位后 WR 需要重新走一遍初始化（约 10 秒回到 TRACK_PHASE），不要频繁调用。

---

## 8. Mini-NIC 寄存器

- 实现：`minic_wb_slave.vhd`
- 访问：PS 基址 **`0x80080000`**，寄存器步长 **16 字节**
- 用途：绕过 Endpoint 直接收发原始以太网帧（调试/注入用）

| 字 | 字节偏移 | PS 地址 | 名称 | 访问 | 位域 |
|---|---|---|---|---|---|
| 0 | `0x00` | `0x80080000` | **MCR** | R/W | 写：`[0]` TX_START、`[10]` RX_EN、`[23:16]` RX_CLASS<br>读：`[1]` TX_IDLE、`[2]` TX_ERROR、`[3]` TX_EMPTY、`[4]` TX_FULL、`[8]` RX_READY、`[9]` RX_ERROR、`[10]` RX_EN、`[11]` TX_TS_READY、`[12]` RX_EMPTY、`[13]` RX_FULL、`[23:16]` RX_CLASS、`[27:24]` VER |
| 1 | `0x04` | `0x80080010` | **TDR** | W | `[15:0]` 数据、`[17:16]` 类型。写即入 TX FIFO |
| 2 | `0x08` | `0x80080020` | **RDR** | R | `[15:0]` 数据、`[17:16]` 类型、`[30]` EMPTY、`[31]` FULL。读即出 RX FIFO |
| 3 | `0x0C` | `0x80080030` | 保留 | — | 读回 X |
| 4 | `0x10` | `0x80080040` | 保留 | — | 读回 X |
| 5 | `0x14` | `0x80080050` | **TSR0** | R | `[0]` VALID、`[5:1]` PID、`[21:6]` FID |
| 6 | `0x18` | `0x80080060` | **TSR1** | R | `[31:0]` TSVAL。读同时清 TX_TS_READY |
| 7 | `0x1C` | `0x80080070` | **DBGR** | R | `[23:0]` IRQ_CNT、`[24]` WB_IRQ_VAL |
| 8 | `0x20` | `0x80080080` | **MPROT** | R/W | `[15:0]` LO、`[31:16]` HI（MAC 保护表） |
| 16 | `0x40` | `0x80080100` | **EIC_IDR** | W | 写 1 清中断 |
| 17 | `0x44` | `0x80080110` | **EIC_IER** | W | 写 1 使能中断 |
| 18 | `0x48` | `0x80080120` | **EIC_ISR** | R | 中断状态 |
| 19 | `0x4C` | `0x80080130` | **EIC_IMR** | R | 中断掩码 |

**实测值：** `MCR = 0x01001d0a`（`RX_EN=1`、`RX_CLASS=0x01`、`VER=0`、`TX_IDLE=1`、`TX_EMPTY=1`）→ 说明 Mini-NIC 已在接收模式、TX 空闲。

---

## 9. Endpoint 寄存器

- 实现：`ep_wishbone_controller.vhd`
- 访问：PS 基址 **`0x80080400`**，寄存器步长 **16 字节**

| 字 | 字节偏移 | PS 地址 | 名称 | 访问 | 位域 |
|---|---|---|---|---|---|
| 0 | `0x00` | `0x80080400` | **ECR** | R/W | 写：`[4:0]` PORTID、`[5]` RST_CNT、`[6]` TX_EN、`[7]` RX_EN<br>读：`[24]` FEAT_VLAN、`[25]` FEAT_DMTD、`[26]` FEAT_PTP、`[27]` FEAT_DPI |
| 1 | `0x04` | `0x80080410` | **TSCR** | R/W | 写：`[0]` EN_TXTS、`[1]` EN_RXTS、`[2]` CS_START、`[4]` RX_CAL_START<br>读：`[5]` RX_CAL_RESULT |
| 2 | `0x08` | `0x80080420` | **RFCR** | W | `[0]` A_RUNT、`[1]` A_GIANT、`[2]` A_HP、`[3]` KEEP_CRC、`[11:4]` HPAP、`[25:12]` MRU |
| 3 | `0x0C` | `0x80080430` | **VCR0** | W | `[1:0]` QMODE、`[2]` FIX_PRIO、`[6:4]` PRIO_VAL、`[27:16]` PVID |
| 4 | `0x10` | `0x80080440` | **VCR1** | W | `[9:0]` OFFSET、`[27:10]` DATA |
| 5 | `0x14` | `0x80080450` | **PFCR0** | W | `[5:0]` MM_ADDR、`[6]` MM_WRITE、`[7]` ENABLE、`[31:8]` MM_DATA_MSB |
| 6 | `0x18` | `0x80080460` | **PFCR1** | W | `[11:0]` MM_DATA_LSB |
| 7 | `0x1C` | `0x80080470` | **TCAR** | R/W | `[23:0]` PCP_MAP |
| 8 | `0x20` | `0x80080480` | **FCR** | W | `[0]` RXPAUSE、`[1]` TXPAUSE、`[2]` RXPAUSE_802_1Q、`[3]` TXPAUSE_802_1Q、`[15:8]` TX_THR、`[31:16]` TX_QUANTA |
| 9 | `0x24` | `0x80080490` | **MACH** | R/W | `[15:0]` MAC 地址高 16 位 |
| 10 | `0x28` | `0x800804A0` | **MACL** | R/W | `[31:0]` MAC 地址低 32 位 |
| 11 | `0x2C` | `0x800804B0` | **MDIO_CR** | W | `[23:16]` ADDR、`[31]` RW、`[15:0]` DATA |
| 12 | `0x30` | `0x800804C0` | **MDIO_ASR** | R/W | 写：`[23:16]` PHYAD<br>读：`[15:0]` RDATA、`[31]` READY |
| 13 | `0x34` | `0x800804D0` | 保留 | — | 读回 X |
| 14 | `0x38` | `0x800804E0` | **DSR** | R/W | `[0]` LSTATUS、`[1]` LACT（写 LACT 可强制） |
| 15 | `0x3C` | `0x800804F0` | **DMCR** | R/W | `[0]` EN、`[27:16]` N_AVG |
| 16 | `0x40` | `0x80080500` | **DMSR** | R/W | 读：`[23:0]` PS_VAL、`[24]` PS_RDY；写 `[24]` PS_RDY |
| 17 | `0x44` | `0x80080510` | **INJ_CTRL** | R/W | `[15:0]` PIC_CONF_IFG、`[18:16]` PIC_CONF_SEL、`[19]` PIC_CONF_VALID、`[22:20]` PIC_MODE_ID、`[23]` PIC_MODE_VALID、`[24]` PIC_ENA |

**实测值：**

| 寄存器 | 实测 | 解析 |
|---|---|---|
| ECR | `0x000000c0` | TX_EN=1, RX_EN=1（正常工作） |
| TSCR | `0x0000002b` | EN_TXTS=1, EN_RXTS=1, CS_START=1, RX_CAL_RESULT=1 |
| RFCR | `0x005ee000` | MRU = `0x5EE` = **1518** 字节（标准以太网帧长） |
| VCR0 | `0x00000003` | QMODE=3 |
| TCAR | `0x00000080` | PCP_MAP=0x80 |
| MACH | `0x00002200` | — |
| MACL | `0x00000000` | — |
| MDIO_CR | `0x00010000` | — |

---

## 10. SoftPLL 寄存器

- 实现：`spll_wb_slave.vhd`
- 访问：PS 基址 **`0x80080800`**，寄存器步长 **16 字节**
- 地址位宽：6 位字地址 → `0x00`–`0xFC`

| 字 | 字节偏移 | PS 地址 | 名称 | 访问 | 位域 |
|---|---|---|---|---|---|
| 0 | `0x00` | `0x80080800` | **CSR** | R | `[21:16]` N_REF（参考时钟分频比）、`[26:24]` N_OUT、`[27]` DBG_SUPPORTED |
| 1 | `0x04` | `0x80080810` | **ECCR** | R/W | 写：`[0]` EXT_EN、`[1]` EXT_REF_PLLRST<br>读：`[1]` EXT_SUPPORTED、`[2]` EXT_REF_LOCKED、`[3]` EXT_REF_STOPPED |
| 2 | `0x08` | `0x80080820` | **AL_CR** | R/W | `[8:0]` VALID（当前已对齐的模式）、`[17:9]` REQUIRED（需要的模式）。写 `[8:0]` 带 load |
| 3 | `0x0C` | `0x80080830` | **AL_CREF** | R/W | `[31:0]` 参考通道计数 |
| 4 | `0x10` | `0x80080840` | **AL_CIN** | R/W | `[31:0]` 输入通道计数 |
| 5 | `0x14` | `0x80080850` | **F_DMTD** | R | `[27:0]` DMTD 频率、`[28]` VALID |
| 6 | `0x18` | `0x80080860` | **F_REF** | R | `[27:0]` 参考频率、`[28]` VALID |
| 7 | `0x1C` | `0x80080870` | **F_EXT** | R | `[27:0]` 外部频率、`[28]` VALID |
| 8 | `0x20` | `0x80080880` | **OCCR** | R/W | 读 `[15:8]` OUT_EN（输出使能位图）、写 `[7:0]` OUT_LOCK |
| 9 | `0x24` | `0x80080890` | **RCER** | R/W | `[31:0]` 参考通道使能 |
| 10 | `0x28` | `0x800808A0` | **OCER** | R/W | `[7:0]` 输出时钟使能 |
| 16 | `0x40` | `0x80080900` | DAC_HPLP | R/W | `[15:0]` 高通/低通滤波系数 |
| 17 | `0x44` | `0x80080910` | DAC_MAIN_VALUE | R/W | `[15:0]` 主 DAC 值 |
| 18 | `0x48` | `0x80080920` | DAC_MAIN_DAC_SEL | R/W | `[3:0]` DAC 选择 |
| 19 | `0x4C` | `0x80080930` | DEGLITCH_THR | R/W | `[15:0]` 去毛刺阈值 |
| 20 | `0x50` | `0x80080940` | DFR_SPLL_VALUE | R | `[30:0]` 频率测量值 |
| 21 | `0x54` | `0x80080950` | DFR_SPLL_EOS | R | 测量结束标志 |
| 22–31 | `0x58`–`0x7C` | — | DFR_HOST_* | R | 主机侧频率读 FIFO 及状态 |
| 32+ | `0x80`+ | — | TRR_* | R | 时间戳读 FIFO 及状态 |

**关键读法：**

```c
#define WR_SPLL_BASE   0x80080800U
#define WR_SPLL_STEP   16U

u32 csr  = Xil_In32(WR_SPLL_BASE + 0*WR_SPLL_STEP);
u32 alcr = Xil_In32(WR_SPLL_BASE + 2*WR_SPLL_STEP);
xil_printf("N_REF=%u N_OUT=%u\r\n", (csr >> 16) & 0x3F, (csr >> 24) & 0x7);
xil_printf("align VALID=0x%03x REQUIRED=0x%03x\r\n",
           alcr & 0x1FF, (alcr >> 9) & 0x1FF);
```

---

## 11. PPS Generator 寄存器

- 实现：`pps_gen_wb.vhd`
- 访问：PS 基址 **`0x80080C00`**，寄存器步长 **16 字节**
- 地址位宽：3 位字地址 → 8 个寄存器

| 字 | 字节偏移 | PS 地址 | 名称 | 访问 | 位域 |
|---|---|---|---|---|---|
| 0 | `0x00` | `0x80080C00` | **CR** | R/W | 写：`[0]` CNT_RST（脉冲）、`[1]` CNT_EN、`[2]` CNT_ADJ、`[3]` CNT_SET（脉冲）、`[31:4]` PWIDTH<br>读：`[1]`、`[2]`、`[31:4]` |
| 1 | `0x04` | `0x80080C10` | **CNTR_NSEC** | R | `[27:0]` 当前纳秒计数。**读取动作触发锁存**，数据在 ack 后一拍才有效 |
| 2 | `0x08` | `0x80080C20` | **CNTR_UTCLO** | R | `[31:0]` UTC 秒 低 32 位。同上锁存机制 |
| 3 | `0x0C` | `0x80080C30` | **CNTR_UTCHI** | R | `[7:0]` UTC 秒 高 8 位。同上锁存机制 |
| 4 | `0x10` | `0x80080C40` | **ADJ_NSEC** | W | `[27:0]` 预置纳秒。写即生效 |
| 5 | `0x14` | `0x80080C50` | **ADJ_UTCLO** | W | `[31:0]` 预置 UTC 低字 |
| 6 | `0x18` | `0x80080C60` | **ADJ_UTCHI** | W | `[7:0]` 预置 UTC 高字 |
| 7 | `0x1C` | `0x80080C70` | **ESCR** | R/W | 写：`[0]` SYNC、`[1]` PPS_UNMASK、`[2]` PPS_VALID、`[3]` TM_VALID、`[4]` SEC_SET（脉冲）、`[5]` NSEC_SET（脉冲）<br>读：`[1]`、`[2]`、`[3]` |

**实测值：**

| 寄存器 | 实测 | 解析 |
|---|---|---|
| CR | `0x01312d06` | PWIDTH=`0x1312D`=78125 → 78125/62.5 MHz = **1.25 ms** 脉宽；CNT_EN=1、CNT_ADJ=1 |
| CNTR_NSEC | `0x0387e56d` | 59237741 ns |
| CNTR_UTCLO | `0x000035a2` | — |
| CNTR_UTCHI | `0x00003500` | — |

**读取 TAI 时间（注意先读 nsec 再读 utclo/utchi，或用连续读保证一致）：**

```c
#define WR_PPSG_BASE   0x80080C00U
#define WR_PPSG_STEP   16U

void read_tai(u32 *utc_sec, u32 *ns)
{
    /* 顺序很重要：硬件在每次读时刷新锁存值，尽量背靠背读 */
    u32 n  = Xil_In32(WR_PPSG_BASE + 1*WR_PPSG_STEP) & 0x0FFFFFFF;
    u32 lo = Xil_In32(WR_PPSG_BASE + 2*WR_PPSG_STEP);
    u32 hi = Xil_In32(WR_PPSG_BASE + 3*WR_PPSG_STEP) & 0xFF;
    *utc_sec = lo;
    *ns      = n;
    (void)hi;
}
```

> 💡 跨 40 位秒计数的读写有撕裂风险。要绝对可靠，**读 diag 的 `SEC_MSB`/`SEC_LSB`/`NS`（`0x80082080`/`90`/`A0`）**——那是 LM32 做的原子快照。

---

## 12. 1-Wire 寄存器

- 实现：`wb_onewire_master.vhd` → 内部 `sockit_owm`
- 访问：PS 基址 **`0x80081800`**，寄存器步长 **16 字节**
- **只解码地址 bit0**（`wb_onewire_master.vhd:171` `bus_adr => adp_out.adr(0 downto 0)`）→ 只有 2 个有效寄存器，4 个一组镜像

| 字 | 字节偏移 | PS 地址 | 名称 | 访问 | 说明 |
|---|---|---|---|---|---|
| 0 | `0x00` | `0x80081800` | **命令/数据** | R/W | 写命令码；写数据；读数据 |
| 1 | `0x04` | `0x80081810` | **命令/数据** | R/W | 与 word0 功能相同（地址 bit0=1） |

`0x08` / `0x0C`（word2/word3）会镜像到 word0/word1——实测 `w0 == w2 == 0x00000000`、`w1 == w3 == 0x003d0137`。

> ⚠️ 本板实测 `TEMP = 0x80000000`（哨兵值 `-32768 ℃`），说明 **1-Wire 温度传感器未接**。这两个寄存器读出的 `0x003d0137` 是总线空闲态采样，不是有效温度。

---

## 13. 典型操作流程

### 13.1 完整启动流程（已上板验证）

```c
int main(void)
{
    u32 sstat, pstat, ptp;

    init_platform();

    /* 1) 初始化 UARTLite */
    ulite_init();

    /* 2) AXI→WB 总线自检：读 DPRAM 头 3 个字（stride 16） */
    {
        u32 w0 = Xil_In32(0x80000000);
        u32 w1 = Xil_In32(0x80000010);
        u32 w2 = Xil_In32(0x80000020);
        xil_printf("DPRAM: %08x %08x %08x\r\n", w0, w1, w2);
        /* 期望 98000000 / D0000000 / D0200000 */
        if (w0 == 0xFFFFFFFF || w0 == 0x00000000) {
            xil_printf("!! AXI->WB dead\r\n");
        }
    }

    /* 3) 让 WR 的 UART 波特率对齐 UARTLite 的 9600 */
    Xil_Out32(0x80081410, 80);          /* BCR = 80 */

    /* 3b) 先读一次 diag，判断是否已在 slave 模式 */
    sstat = diag_rd(0x08);
    ptp   = diag_rd(0x10);
    if (((sstat & 1) == 1) && ((ptp & 0xFF) == 9)) {
        xil_printf("already slave + PPS_SLAVE, skip shell\r\n");
        goto show_status;               /* 不要贸然重发 mode slave！ */
    }

    /* 4) 关掉异步刷屏，否则命令会被冲掉 */
    wr_cmd("stat off");

    /* 5) 探测壳是否活着 */
    wr_cmd("ver");

    /* 6) 设 slave 模式（会停 PTP） */
    wr_cmd("mode slave");

    /* 7) 重新启动 PTP */
    wr_cmd("ptp start");

    /* 8) 等 PLL 锁定 + servo 收敛，至少 10 秒 */
    usleep(12000000);

    /* 9) 读状态字符串 */
    wr_cmd("stat");

    /* 10) 列内部总线设备 */
    wr_cmd("sdb");

show_status:
    /* 11) 读 diag 快照（真正的地面真值） */
    dump_wr_status();

    cleanup_platform();
    return 0;
}
```

### 13.2 判据速查

| 想看什么 | 读哪儿 | 期望值 |
|---|---|---|
| WR 是否在 slave 模式 | diag `0x08` bit0 | `1` |
| servo 是否锁好 | diag `0x08` bit[11:8] | `4`（TRACK_PHASE） |
| 光模块链路是否 up | diag `0x0C` bit0 | `1` |
| PLL 是否锁定 | diag `0x0C` bit1 | `1` |
| PTP 是否 slave | diag `0x10` bit[7:0] | `9`（PPS_SLAVE） |
| 有没有真实流量 | diag `0x18`/`0x1C` | 两次采样应在增长 |
| 时间是否在走 | diag `0x24`/`0x28` | 两次采样应在增长 |
| WR 是否复位好 | diag `0x00` | `1` |
| 温度 | diag `0x4C` | `0x80000000` = 未接传感器 |

### 13.3 实测正常状态快照

```
VER          = 0x00000001
CTRL         = 0x00000001   (DATA_VALID=0 → 有效)
SSTAT        = 0x00000401   (WR_MODE=1, SERVOSTATE=4 TRACK_PHASE)
PSTAT        = 0x00000003   (LINK=1, LOCKED=1)
PTPSTAT      = 0x00000009   (PPS_SLAVE)
ASTAT        = 0x00000001
TXFCNT       = 递增
RXFCNT       = 递增
SEC_LSB      = 递增
NS           = 递增
MU_LSB       ≈ 0x000E1850
DMS_LSB      ≈ 0x0006B18B
ASYM         ≈ 0x0000B53A
TEMP         = 0x80000000   (传感器未接)
```

---

## 14. 已知坑位清单

| # | 坑 | 现象 | 正确做法 |
|---|---|---|---|
| 1 | **WR 侧地址必须 ×4** | diag 读数成对重复、VER 读到 `0x29620058` 而不是 1 | `PS = 0x80000000 + WB×4`；diag 用 `0x80082000` |
| 2 | **BCR 公式容易算错** | 用 26042 或 161 → 收到的全是乱码 | 用 `bcr = baud × 1048576 / f_clk`，9600 → **80** |
| 3 | **WR UART 无 RX FIFO** | 发 `ver` 只收到 `v`，壳回 `Unrecognized command "v"` | 字符间隔 ≥ 10 ms |
| 4 | **WR 壳刷屏抢 UART** | 命令发出去被 `lnk:...` 行冲掉 | 先发 `stat off` |
| 5 | **不要盲发 ESC** | 壳不在 gui 模式时 ESC 开启 VT100 转义，吞字符 | 只在确认在 gui 模式时发 ESC |
| 6 | **BCR 读回恒 0** | 以为写失败 | BCR 只写，无法读回验证；靠实际收字符验证 |
| 7 | **`diags` 不是命令** | 回 `Unrecognized command "diags"` | 用 `sdb`（列设备）或直接读 diag 寄存器 |
| 8 | **`mode slave` 会停 PTP** | 发完 `mode slave` 后 PTP 不再工作 | 必须紧跟 `ptp start` |
| 9 | **重发 `mode slave` 会打断已锁 servo** | 原本 TRACK_PHASE 掉回 Uninitialized，约 10 秒才恢复 | 先读 diag 判断，已是 slave 就跳过 |
| 10 | **TEMP 按 `/256` 解码错** | 得到 3408383.99 ℃ | 按 **Q16.16** 解码，`0x80000000` → -32768 ℃ |
| 11 | **printf 不走 UARTLite** | 以为能从 UARTLite 看到 printf | `STDOUT_BASEADDRESS=0xE0001000`，printf 走 PS7 UART1 @115200 |
| 12 | **VUART 与物理 UART 抢寄存器** | 用物理线通信时 VUART 数据丢失 | 只走物理线，别碰 `0x80081440`/`0x80081450` |
| 13 | **1-Wire 组基址用二级偏移×1 会错位** | 读到固件字 | 1-Wire 用 `0x80081800` |
| 14 | **Vivado XDC 不支持 `if`/`foreach`** | 约束静默失效，只有 `Designutils 20-1307` 警告 | XDC 里只能写直线命令 |
| 15 | **`get_cells -hier <pattern>` 不跨层级** | 带 `/` 的模式匹配 0 个 | 用 `-filter {NAME =~ *xxx}` |
| 16 | **XDC 注释行尾反斜杠** | 下一行被并进注释，约束被吞 | 注释里不要留行尾 `\` |
| 17 | **UARTLite 的 FIFO 只有 16 字节** | 一次发长命令会溢出 | 发之前查 `XUL_SR_TX_FIFO_FULL` |
| 18 | **JTAG 轮询本身就丢字节** | 抓到的应答不完整，别当证据 | 关键证据靠 diag 寄存器，不靠 UART 抓包 |

---

## 附录 A：源码索引

| 文件 | 内容 |
|---|---|
| `IP_Core/WR_IPCore/src/wr_core.vhd` | 一级/二级地址布局（L408-433） |
| `IP_Core/WR_IPCore/src/wrc_periph.vhd` | 各子块例化与连接（L399-518） |
| `IP_Core/WR_IPCore/src/wrc_diags_wb.vhd` | diag 寄存器（5 位字地址，L73-372） |
| `IP_Core/WR_IPCore/src/wb_simple_uart.vhd` | WR UART 顶层、BCR 锁存（L216-321） |
| `IP_Core/WR_IPCore/src/simple_uart_wb.vhd` | UART 8 个寄存器（3 位字地址，L84-282） |
| `IP_Core/WR_IPCore/src/uart_baud_gen.vhd` | 波特率累加器（L60-87） |
| `IP_Core/WR_IPCore/src/uart_async_rx.vhd` | RX 状态机（**无 FIFO**，L133-213） |
| `IP_Core/WR_IPCore/src/uart_async_tx.vhd` | TX 状态机（L73-129） |
| `IP_Core/WR_IPCore/src/wrc_syscon_wb.vhd` | Syscon 31 个寄存器（L195-714） |
| `IP_Core/WR_IPCore/src/minic_wb_slave.vhd` | Mini-NIC 20 个寄存器（L114-437） |
| `IP_Core/WR_IPCore/src/ep_wishbone_controller.vhd` | Endpoint 18 个寄存器（L203-653） |
| `IP_Core/WR_IPCore/src/spll_wb_slave.vhd` | SoftPLL 寄存器（6 位字地址） |
| `IP_Core/WR_IPCore/src/pps_gen_wb.vhd` | PPS Gen 8 个寄存器（L266-467） |
| `IP_Core/WR_IPCore/src/wb_onewire_master.vhd` | 1-Wire（只解码 bit0，L110-177） |
| `IP_Core/WR_IPCore/src/xwb_axi4lite_bridge.vhd` | AXI→WB 桥（地址原样透传，L88/91） |
| `IP_Core/WR_IPCore/src/wb_slave_adapter.vhd` | 粒度适配（移位发生地，L176-183） |

## 附录 B：相关文档

| 文档 | 内容 |
|---|---|
| `TLU_WR寄存器映射.md` | TLU IP 自己的 40 个 cfg + 57 个 sts 寄存器（基址 `0x40000000`），与本文无关 |
| `wrpc-user-manual-v4.2.pdf` | WR 官方手册（壳命令、diag 编码表、boot 流程） |
| `TLU管脚分配.md` | 管脚约束 |
| `README.md` | 工程总览、构建说明 |
