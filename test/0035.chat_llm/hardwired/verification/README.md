# 固定权重神经电路的独立验证

这些脚本只在 SSH Linux 测试环境运行。它们生成测试期望值和回放报告，实际 SAV 中的推理由可综合 Verilog 完成。

`verify_hardwired.py` 直接读取整数张量，用独立的 Python 整数点积、Q4 舍入和 Q6 饱和规范计算期望值。它不导入训练器或电路生成器的计算函数。

- 每个固定 CSD 乘积覆盖隐藏状态全部 128 个值（−64 到 63），并证明有符号产品位宽。
- 零、极值、交替极值、单位向量和随机向量检查固定点积，或共享 lane 的每个固定边产品、求和及偏置。
- 全部 30 个前字符 token 和 64 个回复位置，配合任意 Q6 上下文，检查 decoder。共享 lane 架构运行真实 `INIT → POSITION → MAC → ACT → argmax` 状态流程。
- 单独覆盖负数半整数舍入、上下饱和，证明累加器对全部合法 Q6 输入的边界。
- 真实输入序列和生成序列检查上下文冻结、输出 token、背压稳定、clear、无时钟边沿的异步复位、工作中断和重复请求。

内部寄存器注入和暂停测试时钟仅用于独立验证，不增加综合端口。常规握手、输入编码、生成和中断测试仍使用真实时钟。

```sh
python3 test/0035.chat_llm/hardwired/verification/verify_hardwired.py \
  --weights <candidate>/weights.json --core <candidate>/chat_lm.v \
  --lanes 4 --iverilog-root task-tools/iverilog/extracted/usr \
  --output build-embedded/chat-hardwired-independent
```

全行并行版本省略 `--lanes`。报告包含输入文件、测试器和日志的 SHA-256，验证期间源文件变化会使测试失败。

固定 CSD microterm 版本使用 `--micro`。它支持普通 recurrent 和 conditional decoder、不同 hidden 数量与权重精度；普通 recurrent 可包含固定的单位对角项。所有路由操作分别检查移位操作数、加减符号、末项标记和显式 carrychain 的前缀结果，并独立证明每一个 CSD 前缀对全部 Q6 输入不会溢出。carrychain 的完整有符号范围测试使用测试期 force/release，兼容 reg 或 wire 操作数。

普通 recurrent 的首字符直接从已编码 hidden 计算 logits，其后字符先更新 recurrence，因此首字符延迟和后续字符间隔分别报告。

折叠固定 residual 的版本追加 `--residual-init-folded`。独立规范仍读取实际 Wh（含对角项）；测试专门检查 INIT 的 embedding 选择、对角 source/shift/valid、carrychain 结果，以及移除对角项后的 MAC 重编号和 last 标记。前缀界证明按实际重排后的顺序计算。

`verify_fast_micro.py` 验证融合输出的 fixed-CSD carrychain。它复用冻结的整数规范与测试张量，另在真实时钟边沿检查每个有符号微项、首微项 bias、末微项参与 strict argmax、每次恰好 28 个有效 logit、背压与强制 EOS，并增加 encoder 工作期间的同步 clear 和异步 reset 边界检查。可选 `--residual-init-folded`、`--factor-embedding` 必须与电路生成配置一致；diag3 不能使用 identity INIT shift。脚本严格要求运行在 Linux 16 GiB、禁用交换空间的环境；容器兼容 Icarus 可使用 `--iverilog-root /usr`。

两 lane 共享 operator 版本仍用 `--lanes 2`。有命名 operator 控制时，独立 force/release 测试穷举全部 128 个 Q6 值、identity/double/triple/quadruple/zero 五种运算和两种符号；常规 row/chunk 路由则使用真实编译控制。

共享运算器的产品位宽按实际可达系数计算。强制测试不可达控制组合时按该有符号字宽的 modular 表示比较；例如没有实际 −4 系数时不要求 9 位产品表示 +256。实际可达系数及真实路由始终与完整整数结果精确比较。

融合输出版本追加 `--fast-output`；可选 `--row-chunks` 和 `--factor-embedding` 必须与最终候选的生成配置一致。独立监视器在真实时钟边沿逐行、逐块检查 INIT/MAC recurrence 和 OUT_MAC：输出首块从 bias 开始、末块包含当前乘积、严格 argmax tie 顺序、跳过 SEP/BOS、寄存器更新和输出背压。首字、后续间隔和按行块数都由实际整数张量独立计算并与测量核对。factored embedding 检查全部 32 个 token 地址及 neuron padding 地址的 Wx、Bh、有符号相加和扩展，非法地址必须保持 0。

`prepare_cap_fixture.py` 生成仅用于测试的张量，令字符 `a` 永远是唯一最高分，模型无法自然选择 EOS。用实际电路生成器编译这个张量后运行同一个验证器，必须接受 63 个字符、在第 64 个槽位输出可背压 EOS，然后恢复 idle。这份张量不参与质量评估，也不用于交付 SAV。

默认 fixture 清零 Wh 并把 fixed residual 元数据设为实际 0。`--keep-fixed-diagonal` 保留真实 identity 对角项，用于 folded INIT 和空 off-diagonal 行的一次 zero-MAC fallback 验证。

`prove_student_forward.py` 在 SSH Linux 新建的 16 GiB、禁用交换空间框架容器中验证新 distilled Network：H16/24/32 的 int3 Q2、固定 diagonal 3（0.75）和 4（1.0），逐隐藏值和 logit 用 `torch.equal` 对比独立整数规范，另检查实际精度 3/4 位、不可学习的 diagonal、自然 greedy 序列、mask/fan-in、export 不含辅助头，以及饱和 softsign backward。它使用测试期随机模型，报告不能当成质量结果或训练时长。

`measure_clock_budget.py` 从已经通过 RTL 和 SAV 回放的全局 oracle 读取 Enter 提交、回复字符接受和恢复下一轮的时钟数，并关联独立核心证明的周期测量。其秒数按配置时钟频率换算，是模拟时间；物理实验室实际运行时间取决于仿真速度。

```sh
python3 test/0035.chat_llm/hardwired/verification/measure_clock_budget.py \
  --oracle <rtl-proof>/chat-oracle.jsonl \
  --rtl-summary <rtl-proof>/summary.json \
  --core-proof <core-proof>/summary.json \
  --output <receipts>/clock-budget.json
```

全局 oracle 内部的 EOS 接受未公开为单独端口。EOS 列由回复换行接受周期减一得到，对应固定的顶层 `REPLY → NEWLINE` 控制路径；其余列直接测量公开事件。
