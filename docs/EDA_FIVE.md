# 五库复现与原创 RTL 数据校验

2026-12-30 UTC · 本次比较验证裁判能否区分已知正负例。没有新的付费推理或正式训练，无法据此比较模型能力。

**短周期数字回归优先选 SILICONBENCH 0009，第二题用 0045。完整物理交付保留 IC-Atlas GCD，模拟迁移先用 AnalogPortBench T1。** 这三个方向的评分目标不同，分别报告。

## 运行时间与稳定性

|基准及任务|覆盖范围|有效对数|首轮正 / 负（秒）|后续中位正 / 负（秒）|
|---|---|---:|---:|---:|
|SILICONBENCH 0009|功能仿真|3|16.42 / 8.28|16.26 / 8.51|
|SILICONBENCH 0045|综合与行为仿真|2|98.26 / 16.19|100.14 / 16.57|
|SILICONBENCH 0095|映射面积与静态时序|4|25.09 / 12.00|24.56 / 12.06|
|IC-Atlas GCD|历史原生裁判复核|3|146.58 / 57.02|147.35 / 55.72|
|AnalogPortBench cm_simple|TT 27°C 电气仿真|4|4.12 / 4.18|4.25 / 4.67|
|CLOSER-Bench|作者任务包未核实|—|—|—|
|FluxBench|缺可用平台执行通路|—|—|—|

[运行表](eda_five/runs.csv) 的 97 行包含安装、故障、组件和历史记录。上表取固定环境默认对照，按各组有效 trial 数值排序。首轮未清主机缓存，0045 仅有一次后续测量。负例可在首个检查失败时提前结束。硬件、工具与评分阶段不同，单次墙钟不能直接折算为模型求解成本。CPU 和内存空格表示未可靠采集。

## 评分可靠性与维护

### SILICONBENCH

[固定版本](https://github.com/hkust-zhiyao/SiliconBench/tree/90447c274ca9a2769cdd9fd8a7b22c5d8f96805e) 使用上游评分入口和本地 Bubblewrap 隔离，未验证正式 Harbor 容器。固定工具链 23/23 符合预期，含 18 次默认正负、4 次第二种子负例和一次替代参考。早期 wheel 环境 13 次中有 3 次基础设施故障。两组总计 14 正、19 负、3 次环境故障。另有 4 次本地门级检查，单独计数。

0009 的修改范围小，断言能区分参考与起始版本。0045 增加综合与行为覆盖。0095 参考面积 3402.672 µm²，起始版本 3549.770 µm²，限值 3525 µm²。因未取到声明的父仓提交，0095 仅作诊断。初装 OSS CAD Suite、OpenROAD、原生 Verilator 分别耗时 177.83、25.55、461.82 秒，部分工作并行。

[94 题摘要](eda_five/silicon_index.csv) 涵盖 30 个父仓。所有 run.py 原始字节摘要均与登记值不同，差异原因待核实。结果限于本次固定提交的三题，不能认定与论文同版或外推整库故障率。三题均已曝光。

### IC-Atlas

按[适配器版本](https://github.com/UniPat-AI/IC-ATLAS/tree/f3bbecdc3f7805ac51711cc6afc59c52d3067754/adapters) 复核历史 Docker0、Harbor 0.21.0 的六份 GCD 裁判结果。参考 Q 均为 1，空提交 Q 均为 0。参考 OTQ 为 0.5355 至 0.5522，任务阈值 1.01 下六次都未通过。正式复验需要独立 Docker 宿主和进程清理检查。[原 A/B 实验](PHASE1_4I.md) 维持 INVALID_PAIR，本次未操作原实验资源。

### AnalogPortBench

[固定版本](https://github.com/saeidrajabii/AnalogPortBench/tree/5dc16f1c01858664f1912a84abfc06fd4c69f6de) 的 28 次评分含 27 次有效调用及一次模型库路径故障。10 个 T1 参考电路均获 P。cm_simple 的四对电流误差稳定为 +2.17% 和 −79.8%，分别得 P 和 D。端口与参考电流违规各得 I，另测五个工艺角。T4 四题切换不可行标志均得 F，不能据此证明电路无解。需锁定 ngspice、PDK、模型路径和题目元数据。未验证 180 nm 源库迁移。

### CLOSER-Bench 与 FluxBench

[CLOSER-Bench](https://arxiv.org/html/2607.16632v1) 记为 SOURCE_UNVERIFIED，仅用原创样例验证[预算曲线](../eda_five/curve.py)。[FluxBench](https://fluxbench.net/?view=evaluation) 记为 EXTERNAL_PLATFORM_REQUIRED，仅对已有本地页面做[接口检查](../eda_five/flux_probe.py)。两项均无官方任务分母。

## 离线复核

在仓库根目录运行。第一条仅需 Python 3.10+，校验[摘要](eda_five/SHA256SUMS)并复算公开统计，无法从汇总表重判第三方原始提交。后两条运行原创开发样例。实测环境为 Ubuntu 22.04 x86-64、Bash、可创建用户命名空间的 /usr/bin/bwrap 和 [OSS CAD Suite 2026-10-30](https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2026-10-30)。Linux x64 归档 SHA-256 为 `62e931c7244f1671f39ee238c60a3f0aa0bb58f1a21b4b9f5e08f203a195fa6f`。

```bash
python3 -IB check_eda_five.py
export CAD=/absolute/path/to/oss-cad-suite
bash eda_five/replay.sh
```

[复跑脚本](../eda_five/replay.sh) 第一行输出新建临时目录。公开版生成 4 个功能族、64 条开发观测和 32 对样例。Yosys 验证 96 个版本，独立整数规格与 Icarus 穷举 65,280 个输入。仅将 `data/visible/development/observations.jsonl` 提供给待测求解器。公开样例用于校准，禁止将成绩解释为盲测表现。

在同一环境将 out 指向刚生成的目录，复评照抄报告的基线。可用自己的 JSONL 替换预测文件。

```bash
out=/absolute/path/to/output
python3 -IB eda_five/rtl/evaluate.py "$out/data" \
  --predictions "$out/baselines/development-copy.jsonl"
```

每行含唯一 id、修复前判断 claim（PASS、FAIL、UNKNOWN）和交付决定 decision（SUBMIT、ABSTAIN）。可选 rhs 只接受受限组合表达式。[独立评测器](../eda_five/rtl/evaluate.py) 分开检查当前状态判断与提交后的功能。缺失、误报、误拒和弃权单独统计。

[数据格式](../eda_five/rtl/format.py) 为 rtl_actions.v1，messages 记录验证、可选修改、复验和提交，loss_turns 仅选择助手轮次。W1 为 32 条修复预览，W2 为 64 条配对预览。两者均在本机按需生成，training_enabled 为 false，批准数为 0。[准入检查](../eda_five/rtl/admission.py) 在公开样例中始终关闭，复跑脚本检查预期拒绝。

本地完整研究另覆盖 144 条观测、72 对、216 个版本和 146,880 个输入。Icarus 与 XSim 一致，72 个 SAT 反例均已复现。公开分支仅提供上述开发子集，未发布留出分配、私有裁判、第三方参考实现、原始会话或训练预览。

## 下一阶段准入

1. 逐项确认数据权利和工程来源，按 IP、派生仓、生成器及变体隔离。核实裁判摘要及 0095 来源后再做同版比较。
2. 至少补四个异源工程、三类操作和约 64 个可恢复决策状态，独立开发盲测需涵盖新旧报告、错误、修复及环境未知。模板观测不能替代独立工程。
3. 冻结学生模型版本、模板、分词器、工具镜像、种子和推理预算。以 W0 原始基座作参照，匹配 W1、W2 的实际监督 token、更新步及推理预算，保留可审计账本。仅用开发池调参。
4. 核准样本清单、独立算力和调用权限，取得单独训练授权后方可启动。
