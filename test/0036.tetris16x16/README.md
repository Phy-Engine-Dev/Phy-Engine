# 16×16 俄罗斯方块

完整的可综合 Verilog 测试：10×16 棋盘、七种四格方块、旋转和碰撞、软降与硬降、落地锁定、连续消行、游戏结束、暂停及重开。整个显示面为 16×16，共 256 个独立 Logic Output 灯。

## 按键和画面

第一行四个方向键，第二行三个控制键；没有重复的旋转键或手动落下一步键。

| 端口 | 常用键 | 功能 |
| --- | --- | --- |
| `in[0]` | ↑ | 顺时针旋转 |
| `in[1]` | ↓ | 软降；保持时加速 |
| `in[2]` | ← | 左移一格 |
| `in[3]` | → | 右移一格 |
| `in[4]` | 空格 | 硬降并锁定 |
| `in[5]` | P | 暂停 / 继续 |
| `in[6]` | Enter | 开始 / 清屏重开 |

Logic Input 为开关。除保持软降外，每次操作使用一次 `0 → 1 → 0` 脉冲；忙碌阶段的移动命令不排队。旋转通过边界和堆叠碰撞检查后生效。

像素编号为 `pix[y*16+x]`，原点在左上，坐标从 0 开始。左侧 `x=0..9` 是棋盘；`x=10` 是分隔线；右侧 `x=12..15,y=1..4` 是下一块预览。右侧 `y=6` 显示暂停和游戏结束，`y=8`、`y=9` 显示消行计数的低、高四位。

## 存档

推荐在物理实验室打开 **`tetris16-O4-automatic.sav`**：原生 Square Source、Ground Component 和 Yes Gate 提供 64 Hz 自动时钟，自动初始化后开始游戏。正面只放灯阵与七个游戏开关，复位、时钟和测试探针在灯阵后方。

| 存档 | 用途 | 实际元件 | 导线 |
| --- | --- | ---: | ---: |
| `tetris16-O4-automatic.sav` | 自动时钟的物理实验室游戏 | 4874 | 9370 |
| `tetris16-O4.sav` | 原生随机发生器、数字时钟对照测试 | 4872 | 9368 |
| `tetris16-O4-random-inputs.sav` | 可控随机输入的独立 RTL 对照 | 4871 | 9362 |

计数包含全部显示灯、按键、原生 Random Generator 和隐藏探针。初版数字时钟游戏有 8637 个元件；经过位宽缩窄、共享棋盘行写入、串行碰撞检查和矩形显示分解，降为 4872 个，减少 43.6%。

手动时钟版的 `clk` 每个完整 `0 → 1 → 0` 周期推进一步。`rst_n` 默认高电平，两种顶层均自动完成初次复位：第一次上升沿保持核心复位，第一次真实下降沿释放，后续上升沿开始运行。两个初始化触发器防止倒相时钟的初始电平被误当成有效下降沿；外部 `rst_n` 仍直接控制核心异步复位。按开始键可重新开始。随机发生器每次抽取七种方块之一，下一块在移动期间保持稳定。

游戏使用串行处理节省元件：成功移动或旋转包括一次命令接收及四次方格碰撞检查；硬降重复该检查直到落地。普通重力间隔为 32 个 PLAY 周期，保持软降时为 4 个；落地写入四个方格，再从底部扫描和清除满行。暂停冻结处理进度。

## 源码和验证

RTL 由五个 `.v` 文件及 `tetris16_shapes.vh` 方块表组成。`tetris16_top.v` 直接包含游戏核心、碰撞、显示和 LFSR 随机源，并定义两个顶层。`tetris16_top` 可独立综合；`tetris16_external_rng_top` 用于原生随机数发生器存档，`export.py` 将四个随机输入替换为真实元件并保留全部连接。

在指定 SSH Linux 64 GiB cgroup 内构建和运行：

```sh
cmake -S src -B build-embedded -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPHY_ENGINE_USE_LEVELDB=OFF \
  -DPHY_ENGINE_BUILD_EMBEDDED_YOSYS_TESTS=ON \
  -DPHY_ENGINE_BUILD_RTL_ORACLE_TESTS=ON \
  -DPHY_ENGINE_IVERILOG_TOOLS_ROOT=/path/to/iverilog/usr
cmake --build build-embedded --target verilog2plsav saved_tetris16_sim tetris16_clock_bridge --parallel 2
ctest --test-dir build-embedded -R '^tetris16_' --output-on-failure
```

`validate.py` 使用独立 Icarus 仿真器检查游戏规则，并逐阶段对比重载 SAV 的全部 256 个像素及状态。对照直接读取 `logic_state`，拒绝 X/Z 被数字显示当成 0。公开按键轨迹覆盖七种方块与旋转、实际一/二/四行消除、堆叠顶出、暂停、重开，以及随机发生器的完整循环。

2026-10-13 的最终验证通过 2660 项 RTL 规则检查。两个数字时钟存档共重放 13863 个阶段，完成 3548416 次精确像素检查及 155490 次状态位检查；仅各自第一次时钟前的输入准备阶段不约束输出。可控随机输入轨迹通过真实按键完成一、二、四行消除；原生随机发生器轨迹覆盖完整 15 个输出值和全部七种预览。

下降沿释放复位同时解决了旧初始化电路在事件处理预算内残留待处理节点的问题。只读诊断在两种最终存档的前 20 个阶段均观察到零残留事件；完整 SAV 对照分别耗时 0.717 秒和 0.366 秒。该诊断使用冻结版本的对象布局读取内部事件表，仅用于定位问题；正式验收仍使用公开电路 API。

自动时钟版的接线与目录元件经过结构检查；Square Source → Yes Gate 的电压、周期及触发器负载单独通过原生模拟测试。当前 PE 的 SAV 导入器尚未映射 Square Source，完整游戏的 SAV 对照使用数字时钟版。这里没有宣称整个自动版已通过 PE 的模拟时序重载。

生成的 `export-summary.json`、`validation-summary.json`、测试日志、像素轨迹和 `tetris16-review.svg` 保留精确计数、来源哈希及验证范围。

交付目录 `/tmp/phy-engine-tetris16x16-20261013` 包含三个存档、说明、源码和上述报告。`tetris16-review.svg` 来自已通过存档对照的暂停画面，并逐格核对全部 256 个像素。`cgroup-final.json` 记录既有 SSH Linux 容器本次启动期间的 64 GiB 内存限制、禁用交换及 OOM 计数。
