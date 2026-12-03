# WR / 本地双时间基准与 TDC 对齐设计说明

> 适用工程：`TLU_WR_Project`（7z030-ffg676）
> 涉及模块：`wrTimeSync_rtl.vhd`、`eventFormatter_rtl.vhd`、`counterWithReset_rtl.vhd`、`logic_clocks.vhd`
> 最后更新：2026-11-17

---

## 1. 这套时间是怎么拼出来的

时间由三个部件拼成，任何一处错位都会让「绝对秒 + 亚秒 + TDC 细测」拼不起来：

```
        ┌────────────────────────── wrTimeSync_rtl ──────────────────────────┐
WR PPS ─┤ p_capture_ref (62.5M)   取 tm_tai_i+1 → s_cap_tai / s_cap_toggle    │
(16ns)  │        │ toggle 握手（跨到 160MHz 域）                             │
        │        ▼                                                          │
        │  s_pps_evt_d1 ──┬──→ p_rtc：装载 sec、清零 subsec                 │
        │                 └──┐                                              │
        │  s_wrap_now ───────┴──→ pps_pulse_4x_o ───────────────────────┐   │
        │        本地 40MHz 每秒回卷                                     │   │
        │  sec_o (22 位) ────────────────────────────────────────────┐  │   │
        └────────────────────────────────────────────────────────────┼──┼───┘
                                                                     │  │
        ┌──────────────────────────── eventFormatter ────────────────┼──┼───┐
        │  sec_i ──→ 记录 w0[47:26]                                  │  │   │
        │  pps_pulse_4x_i ──→ counterWithReset 复位 ──→ 粗计数 48 位 ─┘  │   │
        │  coarse_timestamp(2:0) ──→ triggerInputs 的 TDC 粗位          │   │
        └───────────────────────────────────────────────────────────────┴───┘
```

三条必须同时成立的前提（原文件头注释 (a)(b)(c)，现在已全部满足）：

| # | 前提 | 满足方式 |
|---|---|---|
| a | 两侧流水深度一致 | `wrTimeSync` 的 `g_OUTPUT_REGISTERS=4` 与 `counterWithReset` 默认值 4 相同 |
| b | 亚秒在 8 的整数倍处回卷 | `c_LOCAL_PERIOD = 40 000 000`，`40000000 / 8 = 5000000` 整除 |
| c | 两侧由同一个跨零脉冲复位 | `pps_pulse_4x_o` 同时驱动 p_rtc 的清零与粗计数器的 reset |

---

### 1.1 谁才是权威时间源

| 来源 | 是否可用于精确时间 | 原因 |
|---|---|---|
| **事件 FIFO 数据包 word0** | ✅ **唯一权威** | `sec_i` 与 `s_coarse_timestamp` 同为 `clk_4x_logic_i` 上的 4 级流水，同一拍打进 `s_word0_p1`（`eventFormatter_rtl.vhd` L220/L198/L245） |
| 状态寄存器 `sts(17)` + `sts(54)` | ❌ 不可 | 分属不同 sts block，每 20 个 `fw_clk` 各自刷新，相位无约束（详见 6.2.1） |
| 状态寄存器 `sts(53)` + `sts(17)` | ❌ 不可 | 同上，块不同源 |

由此，本说明中所有「精确时间」的结论都只对 **FIFO 数据包**成立。状态寄存器的价值在于**健康检查**：看 `lock / aligned / pps_lost`、看粗计数是否越界、看 `sts(18)` 是否长期非 0（该前提被破坏的告警）。

## 2. 本次修改解决的问题

### 2.1 症状

在**本地时钟（XO）模式**下，事件的绝对秒能走、亚秒也在走，但 `sts(17)`（粗时间戳）与事件记录里的亚秒字段**与秒不同步**——两者各自自由计数，永远对不上。

### 2.2 根因

改前 `wrTimeSync_rtl.vhd` 的这两行：

```vhdl
s_pps_evt       <= s_clk_sel_wr and (s_tgl_sync1 xor s_tgl_sync2);  -- 改前
pps_pulse_4x_o  <= s_pps_evt_d1;                                   -- 改前
```

`s_pps_evt` 被 `s_clk_sel_wr` 门控，而 `s_clk_sel_wr = fw_cfg_regs(31)(2) and s_wl_sync1`。
→ **XO 模式下 `s_clk_sel_wr = 0`，`s_pps_evt_d1` 恒为 0，`pps_pulse_4x_o` 恒为 0。**

于是：

- `eventFormatter` 里的 `counterWithReset` 从不复位（`s_reset <= pps_pulse_4x_o or logic_reset_i`）；
- 该计数器是 **48 位**、每 25 ns 加 1，写入记录时只截低 26 位（`coarse_timestamp(25 downto 0)`）；
- 26 位在 40 MHz 下约 **1.68 秒**就回卷一次，而亚秒（`subsec`）在 40 000 000 ≈ 1 秒处回卷；
- 两者周期不同、相位也没有绑定 → **亚秒字段与秒字段彻底脱钩**，时间不可用。

### 2.3 修法（三处）

**① 让本地回卷也成为「跨零脉冲」**

```vhdl
s_wrap_now <= '1' when (strobe_4x_i = '1') and
                       (s_subsec_pipe(0) = c_SUBSEC_MAX) and
                       (s_allow_wrap = '1') else '0';

pps_pulse_4x_o <= s_pps_evt_d1 or s_wrap_now;
```

`s_wrap_now` 必须与 `p_rtc` 中「亚秒清零」**同一拍**有效，所以它是组合比较（对一个常量做比较，只有一级 LUT），不能再打一拍。叠加时无害：粗计数器只被清一次。

**② WR 模式下不允许本地提前回卷（守住绝对时间）**

```vhdl
s_allow_wrap <= '1' when (s_clk_sel_wr = '0') or
                         (s_since_pps >= c_PPS_LOST_TICKS) else '0';
```

改前 `p_rtc` 里亚秒到 `c_SUBSEC_MAX` 就无条件回卷并 `sec+1`，只是靠 `elsif` 的优先级让真正的 PPS 抢占。**若本地 40 MHz 略快于 WR 的原子钟，回卷会比 PPS 早几个周期发生 → 秒数被凭空 +1，等于伪造整整一秒。**

改后：WR 正常时 `s_allow_wrap = 0`，亚秒**停在** `c_SUBSEC_MAX` 等 PPS——停住几十个周期是精确的（时间就应该是 0.99999…9），而提前回卷是错的。只有 `s_since_pps >= 45 000 000`（PPS 已判定丢失，约 1.125 s）才放开本地回卷，实现无感降级。

**③ `status_o[4]` 标记「当前时间不是绝对时间」**

```vhdl
s_stat_in <= '0' &                -- bit5 reserved
             (not s_clk_sel_wr) & -- bit4: 1 = local (XO) time base in use
             s_pps_lost &         -- bit3
             s_aligned_bit &      -- bit2
             s_wl_sync1 &         -- bit1
             s_tv_sync1;          -- bit0
```

改前声明 bit4/5 是 reserved 0。`eventFormatter` 只把它塞进记录 `word2(5 downto 0)`（`s_word2(31 downto 6) <= c_W2_MAGIC`），**格式不受影响**。现在 bit4 明确告诉上位机：「秒在走、亚秒与 TDC 对齐，但这**不是 UTC**，是从上一次复位/最后一次 WR 锚定延续下来的相对时间」。

---

## 3. 两种模式下的行为对照

| 项目 | WR 模式（`cfg(31)(2)=1` 且 WR 已锁） | 本地 XO 模式（`cfg(31)(2)=0` 或 WR 失锁） |
|---|---|---|
| 秒的来源 | `tm_tai_i + 1`（每 PPS 装载） | 本地回卷累加，从复位/最后 WR 值起算 |
| 亚秒 | 每 PPS 清零 | 每 `c_LOCAL_PERIOD` 清零 |
| `pps_pulse_4x_o` | `s_pps_evt_d1`（WR PPS） | `s_wrap_now`（本地回卷） |
| 粗计数器（TDC） | 每 WR PPS 复位 | **每本地秒复位（本次新增）** |
| 亚秒/粗计数是否对齐 | 是 | **是（本次修复）** |
| `status_o[4]` | 0 | **1** |
| `status_o[3] pps_lost` | 超过 45 000 000 tick 无 PPS → 1 | 恒 0（本地模式本就不期待 PPS） |
| `status_o[2] aligned` | 连续 3 个 PPS 后置 1 | 恒 0 |
| `sts(55)` 间隔 | 实测 PPS 间距（期望 40 000 000） | 回卷时锁存 `c_LOCAL_PERIOD` |

> 说明：`status_o[1] wr_locked` 是 WR 时钟的锁定状态，**与「当前用的是哪个时间基准」不是同一件事**。判断时间是否绝对，看 bit4。

---

## 4. 切换时会发生什么（已知且被接受的代价）

用户约定：**切换频率极低，前期定好后长期不动**，所以不追求无缝。

| 触发 | 现象 |
|---|---|
| XO → WR | `logic_clocks` 检测到 `s_clk_sel_edge` 会触发一次软复位（保护 BUFGMUX），`logic_reset_i` 拉高 → 秒/亚秒/粗计数全部清零，随后每个 PPS 重新锚定。**时间会跳变，属预期。** |
| WR → XO（拔纤 / 失锁） | `s_clk_sel_wr` 掉 0 → 亚秒继续跑，下一个本地回卷起由 `s_wrap_now` 接管粗计数器；秒从最后一次 WR 锚定值继续累加。**单调，但不再是 UTC。** |
| WR 模式下 PPS 短暂迟到（< 45 000 000 tick） | 亚秒停在 `c_SUBSEC_MAX` 等待，不提前进位；PPS 到达后正常装载。**不产生伪造秒。** |
| WR 模式下 PPS 长期丢失（≥ 45 000 000 tick） | `s_allow_wrap` 放开，转为本地回卷，`pps_lost` 置 1，`status_o[4]` 仍为 0（仍在 WR 时钟上，只是没有绝对时间源）。 |

---

## 5. 上位机该怎么判断一条事件的时间可信

按优先级：

1. `word2.status bit4 == 0`？ 否 → 该事件是**相对时间**，不能当 UTC 用。
2. `bit0 time_valid == 1`？ 否 → 从未成功锚定过 PPS。
3. `bit3 pps_lost == 0`？ 是 → 正常。
4. `bit2 aligned == 1`？ 是 → 至少连续 3 个 PPS 稳定锚定。
5. 交叉校验：`sts(53) & 0x3FFFFF == CNTR_UTCLO & 0x3FFFFF`（`sts(53)` 是 40 位秒的全宽低 32 位，事件记录只带低 22 位）。
6. 频差测量：`sts(55)` 应等于 40 000 000，偏离量即 62.5 MHz 参考的频差。

---

## 6. 验证方式

### 6.1 语法 / 编译

本机 Vivado 2019.2 的 `xvhdl` 已对整个 `TLU_IPCore/src`（28 个 VHDL 文件）做多轮依赖排序编译，**全部通过，零错误**：

```
D:\Xilinx\Vivado\2019.2\bin\xvhdl.bat --2008 --work worklib <每个源文件>
```

（`xvhdl` 需要多轮迭代才能解开 component 依赖，单轮会报 `'xxx' is not compiled in library`，属正常。）

### 6.2 上板观察点

| 信号 | 期望 |
|---|---|
| `pps_pulse_4x_o`（已带 `MARK_DEBUG`） | 两种模式下都应有 **1 Hz** 脉冲，脉宽 1 个 `clk_4x_logic` 周期 |
| `sts(17)` 粗时间戳 | 始终在 0 ~ 39 999 999 循环，**不会超过 40 000 000** |
| `sts(54)` | `[25:0]` 亚秒在 0 ~ 39 999 999；`[31:26]` 状态位随模式变化 |
| `sts(56)` | WR 模式下应稳定增长到 ≥ 3 |

**判据（一条就够）**：`sts(17)` 必须始终落在 0 ~ 39 999 999 且**不回退**（除刷新造成的陈旧读），`sts(18)` 必须恒为 0。改前 XO 模式下 `sts(17)` 会自由计到 2^48 截断，`sts(18)` 会周期性非 0。

### 6.2.1 状态寄存器不能用来拼时间（重要）

`sts(17)`（粗时间戳）与 `sts(54)`（亚秒）**不属于同一个跨时钟域同步块**，两者刷新相位无关：

- `axi_lite_regmap.v` 里 `STS_BLOCK_COUNT = ceil(64/8) = 8`，每个 block 各有一个 5 位计数器，`update_cnt == 5'd19` 时翻转一次同步请求 → **每 20 个 `fw_clk` 周期刷新一次**
- `sts(17)` 属 block 2（`sts(16..23)`），`sts(54)` 属 block 6（`sts(48..55)`）
- 翻转请求还要经 `synchronizer_2stage` 两拍才更新 `axi_sts_shadow[]`

实测现象（上板，`D:\vitis_workspace\wr_axi_demo2-11-17\src\tlu_ts_mon.c`）：交替读这两个地址时，粗计数会向后退 17~430 tick（最大见过 4768 tick）而秒不变。**这是设计使然，不是 AXI 故障。**

因此：

- ❌ **不要**用 `sts(17) − sts(54)[25:0]` 算相位差 —— 差值没有物理意义
- ❌ **不要**用 `sts(53)` 的秒 + `sts(17)` 的亚秒拼绝对时间 —— 两者不同源
- ✅ 需要精确时间时，一律读**事件 FIFO 数据包**（word0 的秒与 26 位亚秒同拍锁存，见第 1 章）
- ✅ 必须用状态寄存器估计相位时，只能用**区间法**（读亚秒 → 读粗计数 → 再读亚秒，判断粗计数是否落在 `[ss1, ss2]` 内），并丢弃单次小幅后退的样本

### 6.3 仿真（已完成，通过）

仿真已实际执行，不是可选项。文件：`WR_TLU_Project\_sim\tb_wrTimeSync.vhd`。

**为仿真做的 RTL 改动**（不影响综合）：`wrTimeSync_rtl.vhd` 的 generic 里新增

```vhdl
g_LOCAL_PERIOD   : natural := 40000000;   -- 一帧亚秒的 strobe 数
g_PPS_LOST_TICKS : natural := 45000000;   -- PPS 丢失看门狗阈值
```

默认值与改前硬编码常量完全一致，所以**综合结果不变**；仿真里传 `g_LOCAL_PERIOD => 400`、`g_PPS_LOST_TICKS => 480` 就能把时间轴压缩 10 万倍。

**工具链**（本机已验证）：

```
D:\Xilinx\Vivado\2019.2\bin\xvhdl.bat --2008 <file>     :: 必须用 .bat，xvhdl.exe 不存在
xelab.bat work.tb_wrTimeSync --debug typical -s tb_sim
xsim.bat tb_sim -runall
```

编译顺序：`fmcTLU_pkg.vhd` → `fmcTLU_pkg_body.vhd` → `counterWithReset_rtl.vhd` → `wrTimeSync_rtl.vhd` → `tb_wrTimeSync.vhd`。

**testbench 的关键设计**：同时例化 `counterWithReset`（`g_COUNTER_WIDTH => 48`、`g_OUTPUT_REGISTERS => 4`、`reset_i => pps_pulse or rst`），复刻 `eventFormatter` 内部真实拓扑。所以「仿真通过」等价于「{秒, 亚秒, TDC 粗计数} 在同一时间基准上」。

**四个场景与结果（23 passed / 0 failed）**：

| 场景 | 关键观测 | 结果 |
|---|---|---|
| ① XO 模式 | 每 400 strobe 一个 `pps_pulse_4x_o`；coarse violations=0；`max\|coarse−subsec\|`=0；`status_o(4)=1` | PASS |
| ② WR 模式 PPS 准时 | 6 次 PPS，`sec` 在 PPS 前保持不变、之后 = 1006；`aligned=1`、`pps_lost=0` | PASS |
| ③ **WR 模式本地偏快**（PPS 晚 40 strobe） | `sec` 全程不动（1007~1010 保持不变）——修复②的验收点 | PASS |
| ④ PPS 丢失 | WDT 480 触发接管，其后本地基准恢复 1 Hz；`pps_lost=1`、`status_o(4)=0` | PASS |

**对照实验（证明测试有区分力）**：把三处修复回退成改前逻辑，跑同一个 testbench → **12 passed / 11 failed**：

- `FAIL: XO mode: pps_pulse_4x_o fires about once per local second, got 0 in 4s`
- `FAIL: coarse counter never exceeds one second (violations=3120)`
- `FAIL: coarse timestamp tracks subsec, max diff=3600 ticks`
- `FAIL: late-PPS#1..#4 (held 1007, got 1008)`

三类失败正好一一对应三处修复，说明 testbench 不是恒真。

### 6.4 上板自检程序（已完成，通过）

程序：`D:\vitis_workspace\wr_axi_demo2-11-17\src\tlu_ts_mon.c`（纯只读）。

**上板实测结果（两种时间基准各跑一遍）**：

| 检查项 | XO 本地基准 | WR 基准 | 判据 |
|---|---|---|---|
| `sts(54)` 状态字 | `0x13` | `0x07` | `local_time_base` 位随时钟源正确翻转 |
| `sts(55)` PPS 间隔 | 40 000 000 | 40 000 000 | 两种模式都精确 |
| `sts(18)` 高 16 位 | 0 | 0 | 从不越界 |
| 粗计数越界 | 0 | 0 | WR 模式钉住等 PPS 属正常 |
| 粗计数 vs 亚秒错位 | **0 / 199970** | **0 / 199963** | 同一时基 |
| 粗计数回卷次数 | 5 | 5 | — |
| **秒计数器增量** | **+5** | **+5** | 与回卷严格一一对应 |
| `sts(56)` 对齐计数 | 0 | 5 | WR 模式已锚定 |
| 失败项 | **0** | **0** | — |

最关键的一条是**秒增量必须等于回卷次数**：两模式都精确匹配（各 5 次）。这条通过了，就说明「WR 模式下亚秒停在最大值等 PPS、不提前回卷」确实生效——改之前本地时钟快几拍就会伪造整整一秒。

**自检程序的判定为什么用全局不变量而不是逐点判定**：由于 6.2.1 的陈旧读特性，单次采样对比会偶尔给出假的失败（实测 XO 4/1、WR 2/3 次误判）。所以程序改用「秒增量 == 回卷次数」这个全局不变量作为判据，单点异常计入 `stale_skip` 而不断言失败。


---

## 7. 改了哪些文件

| 文件 | 说明 |
|---|---|
| `IP_Core\TLU_IPCore\src\wrTimeSync_rtl.vhd` | **主副本**，本次修改的对象 |
| `WR_TLU_Project.srcs\sources_1\bd\design_1\ipshared\7282\src\wrTimeSync_rtl.vhd` | BD 打包副本，必须同步 |
| `WR_TLU_Project.srcs\sources_1\bd\design_1\hdl\wrTimeSync_rtl.vhd` | BD 生成副本，必须同步 |
| `IP_Core\TLU_IPCore\src\wrTimeSync_rtl.vhd.bak_20261117` | 改前备份（18719 B） |
| `IP_Core\TLU_IPCore\src\wrTimeSync_rtl.vhd.bak_beforegeneric` | 加 generic 之前的备份 |
| `WR_TLU_Project\_sim\tb_wrTimeSync.vhd` | 仿真 testbench（新增） |
| `D:\vitis_workspace\wr_axi_demo2-11-17\src\tlu_ts_mon.c` | 上板只读自检程序（新增） |

三份副本必须**逐字节一致**（本次改后均为 24206 B），否则 Vivado 会从 `ipshared` 里取旧版，导致「改了没效果」。

文件为**纯 ASCII + CRLF**，用 PowerShell 写回时必须：

```powershell
[System.IO.File]::WriteAllLines($path, $lines, [System.Text.Encoding]::ASCII)
```

（`Set-Content` 默认会写入 UTF-8 或按系统代码页，可能悄悄改变编码。）

**顶层不需要改**：`top_enclustra_tlu_v1e.vhd:967` 的 `s_pps_pulse_4x` 是 `pps_pulse_4x_o` 的唯一负载，再送到 `eventFormatter` 的 `pps_pulse_4x_i`（L946）。

---

## 8. 遗留事项

1. **`eventFormatter` 未传 `g_OUTPUT_REGISTERS`** —— 目前靠两边默认值都是 4 碰巧成立。`eventFormatter_rtl.vhd` 的 entity 里根本没有这个 generic（只有 `g_EVENT_DATA_WIDTH / g_COARSE_TIMESTAMP_WIDTH / g_REGISTER_WIDTH / g_COUNTER_TRIG_WIDTH / g_COUNTER_WIDTH / g_EVTTYPE_WIDTH / g_NUM_EDGE_INPUTS / g_NUM_TRIG_INPUTS / g_SEC_WIDTH`）。若将来有人改 `wrTimeSync` 的流水深度，两侧会静默错位。**建议后续给 `eventFormatter` 补上该 generic 并在顶层显式传值。**
2. **`sts(55)` 理论上在 WR 模式下可能读到 39 999 999**（锚定那一拍吞掉一个 strobe）。上板实测 40 次采样在两种模式下**都读到 40 000 000**，未复现；仍建议上位机按 `< 40 000 100` 之类的容差判阈值，而不是硬等 40 000 000。
3. **`status_o[4]` 是新增语义**。如果已有上位机软件把 bit4 当 reserved 忽略，则无影响；若有代码硬判 `[31:26] & 0x3F == 0` 之类，需要同步更新。
