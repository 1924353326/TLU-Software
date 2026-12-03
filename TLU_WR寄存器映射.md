## TLU_WR寄存器映射

​	配置寄存器(cfg)一共有40个

​	状态寄存器(sts)一共有57个（sts(0)~sts(56)）；sts 区容量为 64，sts(57)~sts(63) 保留未用

| 参数 | 值 | 说明 |
| --- | --- | --- |
| CFG_REG_COUNT | 40 | cfg 区容量（实际使用到 cfg(36)，cfg(37~39) 保留未用） |
| STS_REG_COUNT | 64 | sts 区容量（实际使用到 sts(56)，sts(57~63) 保留未用） |
| C_S_AXI_ADDR_WIDTH | 10 | AXI 从机地址宽度，共 1 KB 空间（0x000 ~ 0x3FC） |
| BLOCK_SIZE | 8 | 每 8 个寄存器组成一个跨时钟域同步块 |
> **命名约定**：本文所有寄存器名与 `PSCode/tlu_reg_demo/tlu_regtool.c` 中 `g_regs[]` 表**完全一致**，可直接当作工具 `-c "r <reg>"` 的参数使用。

> ### ⚠ 状态寄存器（sts）的读取语义 —— 决定它能不能拿来算时间
>
> 状态寄存器**不是实时可见**的，它是固件时钟域到 AXI 时钟域的一份**影子快照**：
>
> | 环节 | 实现 | 影响 |
> | --- | --- | --- |
> | 刷新节拍 | `axi_lite_regmap.v` 里每个 block 一个 5 位计数器，`update_cnt == 5'd19` 时翻转 `sts_update_req`（**每 20 个 `fw_clk` 周期刷新一次**） | 读到的值最多滞后 20 个固件时钟周期 |
> | 分块独立 | `STS_BLOCK_COUNT = ceil(64/8) = 8` 个 block，**每个 block 各有自己的 `update_cnt`**，相位互不相关 | **不同 block 之间不保证同源** |
> | 跨域同步 | 翻转请求经 `synchronizer_2stage` 两拍同步后才更新 `axi_sts_shadow[]` | 再叠加 2 个 AXI 时钟周期的延迟 |
>
> **由此得到两条硬性结论：**
>
> 1. `sts(17)`（粗时间戳，属 block 2 / `sts(16..23)`）与 `sts(54)`（亚秒+状态，属 block 6 / `sts(48..55)`）**不在同一个 block**，各自的刷新相位无关。交替读这两个地址时，实测会出现粗计数向后退 17~430 tick（有时可达 4768 tick）、而秒不变的「陈旧读」现象。这是设计使然，不是 AXI 通路故障。
> 2. **状态寄存器只用于健康检查（看一眼 lock/aligned/范围），禁止用于拼装精确时间。** 需要精确时间一律用事件 FIFO 数据包（见下节「权威时间源」）。
>
> 万不得已必须用状态寄存器估计相位时，只能用**区间法**（读亚秒 → 读粗计数 → 再读亚秒，判断粗计数是否落在 `[ss1, ss2]` 内），不能用两值相减；并且要允许并丢弃单次小幅后退的样本。


### 配置寄存器(CPU写->硬件读)

---

#### DUTInterfaces模块

- **DUTMaskW    [7:0]	cfg(0)	0x0000**

  ​	向此寄存器写入可定义哪些待测设备（DUT）参与触发采集，**对 AIDA 与 EUDET 两种接口模式均生效**。低 8 位为逐通道使能掩码：bit i = 1 时，该 DUT 的 trigger 输出、reset 输出有效，且其 busy 参与全局 veto 汇总；bit i = 0 时屏蔽上述三条路径（**shutter 与时钟输出不受此掩码控制**）。bit[31:8] 未用。bit0 对应 HDMI1 连接器，bit1 对应 HDMI2，依次类推至 bit7 对应 HDMI8。

- **IgnoreDUTBusyW  [7:0]    cfg(1)     0x0004**

  ​	向此寄存器写入可指定哪些 DUT 的忙信号被忽略，**对 AIDA 与 EUDET 两种接口模式均生效**。低 8 位逐通道定义：bit i = 1 时，第 i 路 DUT 的 busy/veto 不参与 TLU 的全局 veto 汇总（该 DUT 仍照常接收 trigger 和 reset，仅当其 `DUTMaskW` 使能位为 1 时本寄存器才起作用）。

- **IgnoreShutterVetoW [0]   cfg(2)       0x0008**

  ​	最低位可写，用于让 **TLU** 在计算全局否决时忽略快门产生的否决（shutter veto）。序列未启动时快门为低、shutter veto 为高，TLU 否决触发；快门打开（T1）后 veto 于 T2 解除。该位置 1 时 shutter veto 被旁路，TLU 仅由各 DUT 的 busy 与 FIFO 满状态决定是否否决。注意本位只旁路 shutter veto，**FIFO 满否决由 cfg(17) bit1 单独控制**（见 TriggerVetoW）。

- **DUTInterfaceModeW [15:0]    cfg(3)      0x000C**

   ​	写入寄存器以定义被测设备（DUT）的工作模式。每个设备可使用两位来定义模式；目前支持两种模式（AIDA、EUDET）。位对从最低有效位（LSB）开始按以下顺序填充：hdmi1（位0、1）、hdmi2（位2、3）、hdmi3（位4、5）、hdmi4（位6、7）等等。

   ​	bit(2i)：选 EUDET 还是 AIDA 取值  0 / 1

   ​	bit(2i+1)：AIDA 模式下的触发号输出  取值  0 / 1  **输出触发号 / 输出T0**，这一位**只在 AIDA 模式下有意义**。

- **DUTInterfaceModeModifierW     cfg(4)   0x0010**

​		写入寄存器。该寄存器仅影响 EUDET 工作模式。每个 DUT 可配置两位，但只有低位 bit(2i) 有硬件意义：置 1 允许该 DUT 用 DUT_CLK 进行异步否决（主动 veto），置 0 则只由该 DUT 的 busy 参与否决。bit(2i+1) 可读可写，但无下游连接。

#### Shutter模块
- **ControlW [1:0]                                     cfg(5)                             0x0014**

​		bit0	使能 shutter 序列。**实际生效还需 RunActiveW=1**（`enable_sequence <= s_enable_sequence and s_run_active`）

​		bit1	使能内部循环触发（不依赖外部 Emin，计数器超过周期后⾃动重启序列）

- **ShutterSelectW[2:0]                          cfg(6)                             0x0018**

  ​        触发源选择：选择 8 路 accelerator 信号（ accelerator_signals_i[0..7] ）中的⼀路作为序列启动源 Emin。

- **InternalShutterPeriodW[31:0]         cfg(7)                             0x001C**

​		内部循环周期⻓度（40MHz tick 数）。enable_internal_cycle=1 时，计数器值 > 该值 → ⾃动重启序列

- **ShutterOnTimeW[31:0]                    cfg(8)                             0x0020**

​		快门开启时间写: 接收到输入触发信号到快门被触发的时间间隔（T1）（单位：选通脉冲数）

- **ShutterVetoOffTimeW[31:0]           cfg(9)                             0x0024**

​		快门禁止关闭时间: 输入触发与禁止解除之间的时间（T2）（单位 = 选通脉冲数）

- **ShutterOffTimeW[31:0]	           cfg(10)                           0x0028**

​		快门关闭时间：输入触发与快门解除断言且否决信号重新断言之间的时间（T3）（单位：选通脉冲数）

- **RunActiveW[0:0]		              cfg(11)                            0x002c**

​		运⾏使能。bit0 = 1 时 shutter 序列⽣效；其上升沿经 **stretchPulse4x** ⽣成 **T0** 脉冲。T0 的实际去向有两条：① 复位 TriggerLogic（`s_triggerLogic_reset = logic_reset_o OR s_T0`），因此 `PreVetoTriggersR` / `PostVetoTriggersR` 是“自上次 T0 以来”的计数；② 作为 `reset_or_clk_to_dut` 送往各 DUT。**注意：T0 现在不再复位时间戳**——该支路在顶层悬空，详见 cfg(13)。

### Event_Buffer 模块	     

- **EventFifoCSRW[0:0]                         cfg(12)			      0x0030**

  **FIFO + AXIS** 复位命令：写任意值即可（内部做值变化上升沿检测）→ 产⽣ 16 个 clk_4x（160MHz）周期的复位脉冲，同时复位 FIFO 与 AXI-Stream 侧。**写相同值不会触发复位**

### Event_Formatter 模块

- **ResetTimestampW[0:0]                   cfg(13)			     0x0034**

​		⚠ **本寄存器已废弃：写任何值都不影响粗时间戳。** 它历史上用于复位 48bit 粗时间戳；现固件中 `fw_cfg_regs(13)(0)` 只与 T0 相或后送到 `reset_timestamp_o`，而该输出在顶层悬空（`reset_timestamp_o => OPEN`）。48bit 粗时间戳现由**每个 PPS 脉冲**（或逻辑复位）清零，见 `eventFormatter_rtl.vhd` 的 `s_reset <= pps_pulse_4x_i or logic_reset_i`。保留此地址仅为兼容旧驱动。

### TriggerInput 模块

- **SerdesRstW [2:0]			     cfg(14)			     0x0038**

​	bit0:  置位该位以复位 ISERDES，需要脉冲式用：写 1、再写 0

​	bit1:  置位该位以复位输入触发计数器，需要脉冲式用：写 1、再写 0

​	bit2:   `s_calibrate_idelay` 在固件中未连接到任何校准逻辑，仅回显到 sts(19) bit2

- **InvertEdgeW[7:0]                             cfg(15)                            0x003C**			

​	8 路触发输入边沿选择：**bit i = 0 → 上升沿触发**（trigger_o 取 rising edge）；**bit i = 1 → 下降沿触发**（取 falling edge）

### TriggerLogic模块

- **InternalTriggerIntervalW       	cfg(16)			   0x0040**

​        写⼊值 **< 5** **→** 内部触发关闭（间隔取 0，发⽣器停振）否则实际间隔 = 写⼊值 **− 2**（单位：160MHz 周期 = 6.25ns）

- **TriggerVetoW				cfg(17)		  0x0044**

  ​	触发否决控制字，低两位有效；读出见 `TriggerVetoR` sts(31)。

| 位 | 名称 | 含义 |
| --- | --- | --- |
| bit0 | 内部 veto | **1 = 强制否决**：`s_internal_veto = 1` → `s_post_veto_trigger` 恒为 0，`PostVetoTriggersR` 停止计数、`event_number_o` 不再递增 |
| bit1 | buffer 满忽略 | **1 = 忽略 buffer 满**（满时不再否决触发）；**0 = buffer 满时否决触发**（复位默认，fail-safe）。与本工程 `IgnoreShutterVetoW`（cfg(2)）的「1 = 忽略」约定一致 |
| bit[31:2] | 未用 | 无下游逻辑，但会随 sts(31) 原样回读 |

  ​	行为详述（2026-11-11 对照源码核对）

  ​	顶层 `top_enclustra_tlu_v1e.vhd:707`：

  ​	`overall_veto <= ((not ignore_buffer_full_o) and buffer_full_o) OR s_veto  when rising_edge(clk_4x_logic);`

  ​	配合 `triggerLogic_rtl.vhd:136  ignore_buffer_full_o <= s_veto_word(1)`，且 `s_veto_word` 复位值全 0（`triggerLogic_rtl.vhd:74`），实际行为：

| bit1 | buffer_full_o | 对 overall_veto 的贡献 | 说明 |
| --- | --- | --- | --- |
| 0 | 0 | 0 | 未满，正常放行 |
| 0 | 1 | 1 | **满时否决触发** —— 复位默认，满保护开启 |
| 1 | 0 | 0 | 已配置忽略，正常放行 |
| 1 | 1 | 0 | 已配置忽略，**满时也照常触发**，FIFO 满期间的数据被丢弃（这是该模式的既定取舍） |

  ​	即 bit1 = 1 才是「忽略」；复位值 0 是「不忽略、满就挡住」，属 fail-safe。切勿把 1 理解为使能满否决。

  ​	**本位只影响 veto，不影响事件写入（这是有意设计，不是缺陷）**：`eventFormatter_rtl.vhd:183` 的写选通仍是 `s_event_strobe_d1 <= s_trigger and s_enable_trigger and not buffer_full_i and ...`，用的是裸 `buffer_full_i`。因此 bit1 = 1 且 FIFO 已满时，触发照常通过 veto（这正是本位的用途），触发器侧继续计数、事件号继续递增（`sts(28)` / `event_number_o`），而 full 期间的数据被事件缓存丢弃 —— 即「宁可丢数据，也不挡住触发」。上位机需注意：此模式下事件号与 FIFO 中实际记录数会不一致，不能用事件号连续性判断丢数，应以 `sts(28)`（PostVetoTriggersR）与 FIFO 实际读出的条数之差来统计丢失量。

  ​	⚠ `overall_veto` 现在**不再包含 shutter veto**：原 `buffer_full_o OR s_veto OR s_shutter_veto` 已注释掉，shutter veto 已在 `DUTInterfaces_rtl.vhd:208` 合入 `s_veto`（受 cfg(2) `IgnoreShutterVetoW` 控制）。

- **TriggerPattern_0_W		    cfg(18)			0x0048**

   写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerPattern_1_W		    cfg(19)			0x004c**

​	 写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerPattern_2_W	             cfg(20)		  0x0050**	

​	 写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerPattern_3_W		    cfg(21)			0x0054**

​	 写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerPattern_4_W		    cfg(22)			0x0058**

​	 写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerPattern_5_W		    cfg(23)			0x005C**

​	 写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerPattern_6_W	             cfg(24)		 0x0060**

​	 写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerPattern_7_W		   cfg(25)			0x0064**

​	 写入触发模式的寄存器。该模式用于选择能在TLU中产生有效触发的触发信号组合。

- **TriggerMatch_W 			 cfg(26)		 0x0068**

​	 触发模式装载（值变化触发）：向本寄存器写⼊任意与当前值不同的值，即触发8 个 LUT 同时把 cfg(18~25) 的 INIT 串⾏装载进去；写相同的值不触发。

- **PulseDelay0_W 			cfg(27)			0x006c**

    脉冲延迟控制字的低32位与cfg(28)拼接成64位的s_PulseDelayWord,八路各取5bit：路i取bit[5i+4 : 5i],单位 160MHz 周期，实

    际延迟 **=** 值 **+ 1**

- **PulseDelay1_W				cfg(28)			0x0070**

    同上

- **PulseStretch0_W			cfg(29)			0x0074**

​	脉冲展宽（宽度）低 **32** 位（与cfg(30)  拼接成s_PulseWidthWord ）。8 路各 5bit：路 i取 bit[5i+4 : 5i] 。单位 160MHz 周期，最小脉宽 `(值 + 1) × 6.25 ns`

- **PulseStretch1_W			cfg(30)			0x0078**

​	同上

### Logic_clock模块

- **LogicRstW[2:0]                           cfg(31)			0x007c**

​	bit0:	FPGA 逻辑复位，上升沿检测（1 个 160MHz 周期脉冲）。注意：该复位在 **PLL 失锁时也会自动置位**（`logic_reset_o <= s_logic_reset or (not s_locked_pll)`），锁定丢失期间逻辑一直被复位。

​	bit1:	软复位（40MHz 晶振域）：3 级同步 + 上升沿检测 + 63 计数展宽（≈1.575µs），复位 PLL0 / PLL1（级联复位 MMCM2）。⽤于 PLL 失锁后恢复。上升沿触发，保持写 **1** 不会重复触发

​	bit2:	时钟源选择：**0 =** 板载晶振路径（40MHz → PLL0 → 62.5MHz，上电默认），**1 =** ⽩兔 **WR** 路径（外部 62.5MHz）。写入值需与 `wr_locked` 相与后才生效（`s_clk_sel_sync1 <= fw_cfg_regs(31)(2) and s_wr_locked_sync2`），WR 未锁定时写 1 也切不过去；实际生效值见 sts(47) bit2。该位（生效值）变化会⾃动触发⼀次软复位（保护 BUFGMUX 切换）

​	bit3:        未用：写 1 或写 0 都**没有任何效果**（RTL 里 `fw_cfg_regs(31)` 只用到 bit0~bit2）。白兔链路是否稳定请看 **sts(47) bit3 = `wr_locked_sync2`**，不是本寄存器。

### HDMI使能寄存器

- **HDMI_BusyEnW[7:0]		cfg(32)             0x0080**

​	控制八个HDMI中的BUSY信号流向，bit0代表HDMI1的BUSY，bit1代表第一个HDMI2的BUSY，以此类推。

- **HDMI_ContEnW[7:0]              cfg(33)             0x0084**

​	控制八个HDMI中的CONT信号流向，bit0代表HDMI1的CONT，bit1代表第一个HDMI2的CONT，以此类推。

- **HDMI_TrigEnW[7:0]               cfg(34)              0x0088**

​	控制八个HDMI中的TRIG信号流向，bit0代表HDMI1的TRIG，bit1代表第一个HDMI2的TRIG，以此类推。

- **HDMI_SpareEnW[7:0]             cfg(35)             0x008c**

​	控制八个HDMI中的SPARE信号流向，bit0代表HDMI1的SPARE，bit1代表第一个HDMI2的SPARE，以此类推。

- **HDMI_ClkEnW[7:0]                 cfg(36)             0x0090**

​	控制八个HDMI中的CLK信号流向，bit0代表HDMI1的CLK，bit1代表第一个HDMI2的CLK，以此类推。

## 状态寄存器

---

​	地址规律：**sts(N) 地址 = 0x00A0 + N × 4**（与 cfg 区的 N × 4 同构）。CPU 只读。

> ### ✅ 权威时间源：事件 FIFO 数据包，不是状态寄存器
>
> 需要「秒 + 亚秒 + TDC 粗计数」组成一个准确时间时，**唯一合法来源是事件 FIFO 数据包**，不是 `sts(17)/sts(53)/sts(54)`。
>
> **为什么 FIFO 包是原子的**（`eventFormatter_rtl.vhd`）：
>
> ```
> L220:  s_word0_p1 <= s_evttype & s_var & sec_i & s_coarse_timestamp(25 downto 0);
> L198:  s_word0    <= s_word0_p1;        -- 1 级寄存
> L245:  event_data_o <= s_word0_d1;      -- s_event_strobe_d1 打出
> ```
>
> - `sec_i` 来自 wrTimeSync 的 `s_sec_out`，是 `clk_4x_logic_i` 上的 4 级输出流水
> - `s_coarse_timestamp` 来自 `counterWithReset`，同样是 `clk_4x_logic_i` 上的 4 级输出流水
> - **两者流水深度相同**，所以在触发那一刻被打进 `s_word0_p1` 时取自同一拍 → 秒与亚秒严格同源
>
> 仿真与上板实测均验证 `|粗计数 − 亚秒| = 0 tick`（XO 与 WR 两种模式）。
>
> **为什么 `w0[25:0]` 一定装得下一个亚秒**：26 位上限 67 108 863 > 一个 PPS 周期 40 000 000，前提是**粗计数器每秒归零**。这正是 `wrTimeSync_rtl.vhd` 必须保证的事（WR 模式由 PPS 复位、本地 XO 模式由本地每秒回卷复位）。若该前提被破坏，`w0[25:0]` 会按 2^26 自由回绕，与秒脱钩——`sts(18)` 长期非 0 就是该前提被破坏的告警信号。
>
> **推荐读取顺序**：先把 FIFO 数据读出（每事件 3 个 32 位字），用 word0 的 `[47:26]`（秒低 22 位）与 `[25:0]`（亚秒）还原时间；`sts(53)` 的秒、`sts(54)` 的状态位只作为「这条记录可信吗」的旁证，且允许有刷新滞后。

#### DUTInterfaces模块

- **DUTMasterR  [7:0]		sts(0)		0x00A0**

​	`DUTMaskW` 回读，bit i = 第 i 路 DUT 的使能有效值（HDMI1 起）。bit[31:8] 恒 0。

- **IgnoreDUTBusyR  [7:0]		sts(1)		0x00A4**

​	`IgnoreDUTBusyW` 回读，bit i = 第 i 路 DUT 的 busy 被旁路。bit[31:8] 恒 0。

- **IgnoreShutterVetoR  [0]		sts(2)		0x00A8**

​	`IgnoreShutterVetoW` 回读。bit0 = 1 表示快门否决被旁路。bit[31:1] 恒 0。

- **DUTInterfaceModeR  [15:0]		sts(3)		0x00AC**

​	`DUTInterfaceModeW` 回读。bit(2i) = 第 i 路模式（0 EUDET / 1 AIDA），bit(2i+1) = 触发号输出选择。bit[31:16] 恒 0。

- **DUTInterfaceModeModifierR  [15:0]		sts(4)		0x00B0**

​	`DUTInterfaceModeModifierW` 回读。仅 bit(2i) 有硬件意义（EUDET 下允许 DUT_CLK 主动否决），bit(2i+1) 回读但无下游连接。

#### Shutter模块

- **ControlR  [1:0]		sts(5)		0x00B4**

​	`ControlW` 回读。bit0 = enable_sequence，bit1 = enable_internal_cycle。**注意：sts(5)~sts(11) 是整字回显**（`fw_sts_regs(n) <= fw_cfg_regs(n)`），写入的高位也会原样读回，不限于标注的位数。

- **ShutterSelectR  [2:0]		sts(6)		0x00B8**

​	`ShutterSelectW` 回读，当前选中的 Emin 源通道号（低 3 位有效，对应 8 路触发输入；整字回显 cfg(6)）。

- **InternalShutterPeriodR  [31:0]		sts(7)		0x00BC**

​	`InternalShutterPeriodW` 回读，内部循环周期长度（40 MHz tick 数）。

- **ShutterOnTimeR  [31:0]		sts(8)		0x00C0**

​	`ShutterOnTimeW` 回读，T1 阈值。

- **ShutterVetoOffTimeR  [31:0]		sts(9)		0x00C4**

​	`ShutterVetoOffTimeW` 回读，T2 阈值。

- **ShutterOffTimeR  [31:0]		sts(10)		0x00C8**

​	`ShutterOffTimeW` 回读，T3 阈值。

- **RunActiveR  [0]		sts(11)		0x00CC**

​	`RunActiveW` 回读。bit0 = run 使能状态；该位同时是 T0 脉冲的来源。

#### Event_Buffer模块

- **EventFifoDataR  [31:0]		sts(12)		0x00D0**

  FIFO 的 `dout` 镜像，供调试观察；**读本寄存器不会弹出数据**，真正取数走 AXI-Stream 协议。

- **EventFifoFillLevelR  [12:0]		sts(13)		0x00D4**

​	FIFO 内可读数据字数（低 13 位有效，单位 = 64bit 字）。FIFO 深度为 8192 个字，但 `C_DATA_COUNT_WIDTH = 13`，**写满时计数回绕为 0**，因此可读最大值为 8191。

- **EventFifoCSRR  [4:0]		sts(14)		0x00D8**

​	FIFO 状态位汇总，各位含义：

| 位 | 信号 | 含义 |
| --- | --- | --- |
| bit0 | empty | FIFO 空 |
| bit1 | almost_empty | 将空 |
| bit2 | almost_full | 将满 |
| bit3 | full | FIFO 满 |
| bit4 | prog_full | 可编程满阈值到达。**注意：顶层 `buffer_full_o` 取自 bit3 `full`，不是本位**（`eventBuffer_rtl.vhd:295  buffer_full_o <= s_fifo_full;`） |

- **EventFifoFillLevelFlagsR  [0]		sts(15)		0x00DC**

​	`prog_full` 的单独回读，有效位 bit0（`fw_sts_regs(15) <= X"0000000" & "000" & s_fifo_prog_full`），bit[31:1] 恒 0。

#### Event_Formatter模块

- **Enable_Record_DataR  [10:0]		sts(16)		0x00E0**

​	记录使能字。bit0 = trigger 记录使能，bit1 = shutter 记录使能，bit2 = spill 记录使能，bit[10:3] = 8 路边沿事件（edge）记录使能。复位默认值 = `0x0000_0007`（bit2..bit0 为 1，边沿位为 0）。无对应 cfg 寄存器，只能读。

- **CurrentTimestampLR  [31:0]		sts(17)		0x00E4**

​	40 MHz 域的本秒计时值：**每个 PPS 清零**（本地 XO 模式下由本地每秒回卷清零），范围 0 ~ 39 999 999，分辨率 25 ns。事件记录中 w0[25:0] 的亚秒字段即取自本计数器低 26 位。

​	⚠ **仅诊断用途。** 本寄存器属 sts block 2，与 sts(54)（block 6）刷新相位无关，交替读两者会出现粗计数小幅后退的陈旧读。要精确时间请读事件 FIFO 数据包 word0。

​	上板实测（2026-11-17）：XO 与 WR 两种模式下各 300 次采样，最大值分别为 39 881 632 / 恒小于 40 000 000，**越界 0 次**；两种模式下「秒增量 == 粗计数回卷次数」均精确匹配（各 5 次）。


- **CurrentTimestampHR  [15:0]		sts(18)		0x00E8**

​	粗时间戳的高 16 位，**两种模式下都每秒回绕，正常运行时恒为 0**（WR 模式由 PPS 复位，本地 XO 模式由本地每秒回卷复位，永远不会接近 2³²）。它**不是**“与 sts(17) 拼成 48 位绝对时间戳”的高位——绝对秒数在 sts(53)（WrSecR）。

​	⚠ **仅诊断用途**，理由同 sts(17)：与 sts(17) 同属 block 2，但与本表其余 block 不同源。


#### TriggerInput模块

- **SerdesRstR  [31:0]		sts(19)		0x00EC**

| 位 | 含义 |
| --- | --- |
| bit0 | ISERDES 复位状态（`s_rst_iserdes`），**正常应为 0** |
| bit1 | 输入计数器复位状态（`s_counter_reset`） |
| bit2 | cfg(14) bit2 的回显，无实际作用 |
| bit3 | 恒 0 |
| bit[5:4] | 通道 0 的 IDELAY busy：bit4 = delayed，bit5 = prompt |
| bit[7:6] / … / bit[19:18] | 通道 1 ~ 通道 7 的 IDELAY busy |
| bit[27:20] | 8 路 `previous_late_bit` 回显 |
| bit[31:28] | 恒 0 |

​	busy 的判读：`busy = (期望 tap 值) XOR (实际 CNTVALUEOUT)` 逐位或。**busy = 0 表示 tap 已加载到期望值（正常）；= 1 表示该路 IDELAY 未就绪**。上电或复位后 bit[19:4] 应全为 0。

- **ThrCount0R  [31:0]		sts(20)		0x00F0**

​	第 0 路输入的上升沿计数。

- **ThrCount1R  [31:0]		sts(21)		0x00F4**

​	第 1 路输入的上升沿计数。

- **ThrCount2R  [31:0]		sts(22)		0x00F8**

​	第 2 路输入的上升沿计数。

- **ThrCount3R  [31:0]		sts(23)		0x00FC**

​	第 3 路输入的上升沿计数。

- **ThrCount4R  [31:0]		sts(24)		0x0100**

​	第 4 路输入的上升沿计数。

- **ThrCount5R  [31:0]		sts(25)		0x0104**

​	第 5 路输入的上升沿计数。

- **ThrCount6R  [31:0]		sts(26)		0x0108**

​	第 6 路输入的上升沿计数。

- **ThrCount7R  [31:0]		sts(27)		0x010C**

​	第 7 路输入的上升沿计数。

#### TriggerLogic模块

- **PostVetoTriggersR  [31:0]		sts(28)		0x0110**

​	否决**之后**的触发计数，即真正送出去、并记录进事件流的触发数。**该计数器由 T0 清零**（`s_triggerLogic_reset = logic_reset_o OR s_T0`），因此它是“自上次 T0 以来”的计数，不是上电以来的累计值。

- **PreVetoTriggersR  [31:0]		sts(29)		0x0114**

​	否决**之前**的触发计数（同样由 T0 清零）。与 sts(28) 配套使用：`PreVeto − PostVeto` = 被否决掉的触发数。

- **InternalTriggerIntervalR  [31:0]		sts(30)		0x0118**

​	内部触发发生器**实际生效**的间隔值。注意这是换算后的值：cfg(16) 写入 < 5 时本寄存器为 0（关闭），否则 = 写入值 − 2（单位 6.25 ns）。

- **TriggerVetoR  [31:0]		sts(31)		0x011C**

​	`TriggerVetoW` 的整字回读（`fw_sts_regs(31) <= s_veto_word`）。bit0 = 内部 veto 使能；bit1 = buffer 满忽略位（1 = 忽略满、满时照旧触发；0 = 满时否决，见 cfg(17)）；bit[31:2] 为写入值的原样回显，无硬件功能。软件可用本寄存器自检 cfg(17) 的写入结果。

- **ExternalTriggerVetoR  [0]		sts(32)		0x0120**

​	外部 veto（即顶层 `overall_veto`）的实时电平，bit0 有效，反映「当前是否正在否决触发」，不是寄存器配置值。组成见 cfg(17)：`overall_veto = (buffer 满项) OR s_veto`，**不含 shutter veto**（shutter 已在 DUTInterfaces 内并入 `s_veto`）。

- **AuxTriggerCountR  [31:0]		sts(33)		0x0124**

​	没有使用

- **TriggerPattern_0_R  [31:0] **			**sts(34)		0x0128**

​	LUT的真值表回读，对于TriggerPattern_0_W

- **TriggerPattern_1_R   [31:0]**		**sts(35)		0x012C**

​	LUT的真值表回读，对于TriggerPattern_1_W

- **TriggerPattern_2_R   [31:0]**                       **sts(36)         0x0130**

​	LUT的真值表回读，对于TriggerPattern_2_W

- **TriggerPattern_3_R   [31:0]**                       **sts(37)          0x0134**

​	LUT的真值表回读，对于TriggerPattern_3_W

- **TriggerPattern_4_R   [31:0]**                       **sts(38)           0x0138**

​	LUT的真值表回读，对于TriggerPattern_4_W

- **TriggerPattern_5_R   [31:0]**                       **sts(39)            0x013C**

​	LUT的真值表回读，对于TriggerPattern_5_W

- **TriggerPattern_6_R   [31:0]**                        **sts(40)           0x0140**

​	LUT的真值表回读，对于TriggerPattern_6_W

- **TriggerPattern_7_R  [31:0]**            **sts(41)             0x0144**

​	LUT的真值表回读，对于TriggerPattern_7_W

- **TriggerMatch_R  [31:0]		sts(42)		0x0148**

​	`TriggerMatch_W` 回读。写入不同值会触发 8 个 LUT 的串行装载，本寄存器保存的是"上一次写入的值"，可用来确认装载触发是否发生。

- **PulseDelay0_R / PulseDelay1_R  [31:0]		sts(43) / sts(44)		0x014C / 0x0150**

​	`PulseDelay0_W` / `PulseDelay1_W` 回读，即 `s_PulseDelayWord` 的低 32 位与高 32 位。

- **PulseStretch0_R / PulseStretch1_R  [31:0]		sts(45) / sts(46)		0x0154 / 0x0158**

​	`PulseStretch0_W` / `PulseStretch1_W` 回读，即 `s_PulseWidthWord` 的低 32 位与高 32 位。通道 6 同样跨界（cfg29 bit[31:30] + cfg30 bit[2:0]）。

#### Logic_clock模块

- **LogicClocksCSR  [3:0]		sts(47)		0x015C**

​	时钟与锁定状态，是判断整个逻辑时钟链是否健康的关键寄存器：

| 位 | 信号 | 含义 |
| --- | --- | --- |
| bit0 | locked_pll | 联合锁定（PLL1 + MMCM2） |
| bit1 | locked_pll0 | PLL0 锁定（40 MHz 晶振域） |
| bit2 | clk_sel | 实际生效的时钟源（与 WR 锁定相与后的结果）：0 = 板载晶振，1 = 白兔 WR |
| bit3 | wr_locked_sync2 | 白兔 62.5 MHz 锁定（晶振域两级同步后） |

​	bit[31:4] 恒 0。**正常读回应为 0xF 或 0x7**；若 bit0/1 为 0 说明 PLL 未锁，此时任何触发行为都不可信。

#### HDMI使能寄存器

- **HDMI_BusyEnR  [7:0]		sts(48)		0x0160**

​	cfg(32) 回读，8 路 HDMI 的 BUSY 方向使能。

- **HDMI_ContEnR  [7:0]		sts(49)		0x0164**

​	cfg(33) 回读，8 路 HDMI 的 CONT 方向使能（**CONT 引脚承载 shutter 输出**）。

- **HDMI_TrigEnR  [7:0]		sts(50)		0x0168**

​	cfg(34) 回读，8 路 HDMI 的 TRIG 方向使能。

- **HDMI_SpareEnR  [7:0]		sts(51)		0x016C**

​	cfg(35) 回读，8 路 HDMI 的 SPARE 方向使能（**SPARE 引脚承载 T0 或触发号**）。

- **HDMI_ClkEnR  [7:0]		sts(52)		0x0170**

​	cfg(36) 回读，8 路 HDMI 的 CLK 方向使能。

#### 时钟同步状态寄存器

- **WrSecR  [31:0]                                sts(53)                0x0174**

​       绝对时间（TAI）秒数。内部为 40 位，本寄存器只给出低 32 位；事件记录 w0[47:26] 只携带低 22 位（mod 2²² ≈ 48.5 天）。

- **WrTimeStatR  [31:0]	                     sts(54)                0x0178**

​	[25:0] = 亚秒（40 MHz tick，0 ~ 39 999 999）；[31:26] = 状态位：bit26 `time_valid`、bit27 `wr_locked`、bit28 `aligned`、bit29 `pps_lost`、**bit30 `local_time_base`（1 = 当前用本地 XO 时间基准：秒/亚秒与 TDC 对齐且单调，但不是绝对 UTC 时间）**，bit31 未用。

​	⚠ **仅诊断用途。** 本寄存器属 sts block 6，与 sts(17)（block 2）刷新相位无关。**不要用 `sts(17)` 与 `sts(54)[25:0]` 相减来计算相位差**——两者不同源，差值没有物理意义。精确时间见事件 FIFO 数据包 word0。


- **PpsIntervalR  [31:0]                sts(55)                0x017C**

  最近两次 PPS 之间的 40 MHz tick 数，**期望正好为 40 000 000**（40 MHz × 1 s）。偏离该值即表示 62.5MHz 参考频率有偏差，可用于测量频差。WR 模式下为实测 PPS 间距（理论上锚定那一拍会吞掉一个 tick，可能读到 39 999 999）；本地 XO 模式下在回卷时锁存固定值 c_LOCAL_PERIOD = 40 000 000。

  > 上板实测（2026-11-17）：两种模式下各采样 40 次，**全部读到 40 000 000**，未复现 39 999 999。上位机判阈值时建议留容差（如 `< 40 000 100`），不要硬等精确值。

- **AlignedPpsCountR  [31:0]                        sts(56)                0x0180**

​       连续成功锚定 PPS 的次数；≥ 3 表示时间已对齐稳定。切出 WR 模式（clk_sel=0）时清零。

- **sts(57)~(63)（0x0184 ~ 0x019C）保留**

​	源码中这些下标从未被驱动（`t_fw_sts_regs` 数组只写到 sts(56)），仿真会读到 `'U'`、综合后一般落 0。**软件不应依赖其读回值。**
