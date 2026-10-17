# 超小字符神经模型

这是独立于 `0035.chat_llm` 的面积优先实验。最终完整自动时钟 PLSAV 为
**4,390 个元件**，手动版为 4,388，包含字节输入、显示、历史、控制和时钟。
推理使用电路内的学习权重和两个复用乘法器，输出间隔实测 **102 个时钟**，
相较上一版的 426 时钟约快 4.2 倍。输入字符需要 22 个时钟。

模型使用 4 个隐藏单元、330 个有符号三位 Q2 系数和七位 Q6 隐藏状态。
提示编码器与条件字符解码器保留独立上下文投影；没有预存回复字符串或主机
推理服务。词表为英文小写字母、空格、分隔符和结束符。这种规模用于展示
神经计算，不能承担通用聊天任务。

显示使用 8 列×2 行的原生八位显示器，保留最近 4 行历史并支持向上/向下滚动。
输入用一个原生八位输入器。等待 `ready=1`，设置 ASCII，脉冲 `char_commit`
后释放；大写字母自动转换为小写，空格为 32，Enter 为 10 或 13。忙时提交
不会排队，`input_overflow` 会锁存，需等待 ready 再提交。无效字符锁存
`input_invalid`。保持提交开关为高只产生一次提交。

自动版在启动时将 `rst_n` 置 0 等待几次时钟，再置 1。手动版保留 `clk`
作为测试输入。输出显示的是 ASCII 数值，无字形转换。文本带 `u ` 与 `a `
前缀，换行或写满后滚动；`scroll_up`/`scroll_down` 每个上升沿移动一行。

训练、综合和功能验证均在 SSH Linux 共享 16 GiB、禁用 swap 的 cgroup 完成。
在仓库根目录，以现有的嵌入式 Yosys 单可执行导出：

```sh
systemd-run --user --scope --quiet \
  --slice=phyengine-chat-training16-20261014.slice \
  --property=MemoryMax=16G --property=MemorySwapMax=0 \
  python3 test/0037.chat_ultratiny/export.py \
    --binary build-embedded/verilog2plsav --repo . \
    --output test/0037.chat_ultratiny/run-artifacts-20261014/export-new --levels 4
```

`tiny_top.v` 整合单字输入缓冲、神经核心和字节终端；`model/weights.json`
是唯一学习参数，`model/weights.v` 是其可综合 ROM。`reference.py` 给出整数
数制和生成参考，`verification/` 保留独立 RTL、协议与实际 SAV 回放验证。
模型训练与验证集选型完成后再打开留出测试；降低面积允许质量下降，但不会
把训练例子或教师强制的字符准确率当作未见问题的完整回答准确率。

## 本轮结果

一张 V100 从头训练了 300.005 秒实际优化时间、28,827 步。按训练样例与固定
199 条验证问题选中的最佳权重来自约第 280 秒；实际面积和独立整数数学验证
通过后才打开测试集，没有依据测试结果重新选择权重。训练、评价、综合、
RTL 与 SAV 回放均使用共享 16 GiB、swap=0 的 cgroup，OOM 计数为 0。

| 留出指标 | 本模型 H4 | 上一版 H16 |
| --- | ---: | ---: |
| 完整正确回复 / 234 条测试 | 12 | 18 |
| 教师强制的下一 token 准确率，含 EOS | 29.82% | 55.69% |
| 旧留出集完整正确回复 / 5 条 | 0 | 3 |

训练样例 `hi` 的实际回复是 `hello`；`bye` 也回复 `hello`，
`how are you` 回复 `ano`。这些失败反映了极小模型的质量限制。
电路在最多 63 个可见字符后强制 EOS；质量评价单独记录自然终止，强制终止
不会被算作正确回答。

独立 RTL 覆盖全部输入字节、整数乘积、65,536 种四态 ROM 地址、1920 个
解码数学向量、清除/异步复位、输出背压、滚动与长度上限。完整手动 SAV
逐一回放 7,743 个阶段，比较 108,388 个已知控制位和 11 屏、1,408 个显示位。
自动版逐元素/导线与手动版核对，仅替换时钟，并另行实测原生时钟桥。
这些证明没有包含整个自动版电路的完整模拟瞬态回放。

`model/training-summary.json` 保留训练、冻结选型和测试指标。完整产品的
`receipts/` 和 `SHA256SUMS` 保留最终权重、综合、RTL 与 SAV 的绑定。
模型权重 SHA256 为 `87133a11b6e5292996ac94d78eaf04d68c349965acaf28c10771fffa4809a96b`。

新检查已注册到 `src/CMakeLists.txt` 的 `PHY_ENGINE_BUILD_ULTRATINY_CHAT_TESTS`：
`ultratiny_rtl`、`ultratiny_export`、`ultratiny_saved`。需同时启用嵌入式
Yosys 集成测试，构建 `verilog2plsav`、`ultratiny_saved_sim` 和
`ultratiny_clock_bridge`（若启用旧 chat 测试则复用对应旧目标）。
验证输出需使用新的目录，避免覆盖已封存的实验。
