# EDA Phase 1 · Four-model evaluation

IC-Atlas digital design evaluation with a frozen A/B schedule and CPU-only Docker calibration. **Phase 1.4I stopped during tool 220 after 208 settled requests. No official score is available for A. B did not start.**

本项目研究从规格到最终物理设计数据库的工程交付。实验会同时记录终稿是否合格、智能体如何描述交付状态，以及它引用的证据是否对应最终版本。公开数据按批次分开保存。

## Phase 2B.0R · Qwen4 教师准入与五组实验设计

v3.2 在 H100 上完成 40 步热身和 4 个独立的单步实验。96 对开发现场中，DeepSeek Pro 和 Flash 分别有 75 和 25 条回复通过严格解析，均低于 87 条的准入门槛。v3.3 完成了五组训练核心的离线测试。正式在线蒸馏、独立等量复训及盲评均未启动。

[实验报告](docs/PHASE2B_0R.md) · [汇总数据](docs/phase2b_0r/) · [五组训练核心与离线测试](phase2b_0r/) · [结果校验脚本](check_phase2b_0r.py)

## Phase 2B v3.1 · Qwen4 单卡开发校准

两位候选教师均未满足准入条件。96 对开发现场中，Pro 纠正 20 个，Flash 纠正 15 个。单张 H100 完成了 4 次开发阶段 SFT 更新，教师目标为零。正式四臂训练和盲测未启动。

[实验报告](docs/PHASE2B_V31.md) · [汇总数据](docs/phase2b_v31/) · [训练核心与离线测试](phase2b_v31/) · [结果校验脚本](check_phase2b_v31.py)

## Phase 2A · EDA 反事实数据与学生后训练

六个未见工程上，加入合格设计保持轨迹后，确认交付率从 48.61% 升至 66.32%。原失败设计的修复交付减少 8 次，错误提交增加 20 次。纯依赖复验规则达到 75%。

[先导实验结果与限制](docs/PHASE2A.md) · [集成代码](phase2a/) · [配对统计](phase2a/stats.py)

## 五库复现与原创 RTL 校验

短周期数字验证先用 SILICONBENCH 0009，模拟电路先用 AnalogPortBench T1。IC-Atlas 复核历史对照，CLOSER-Bench 与 FluxBench 仅做离线组件检查。本轮未发起付费推理或正式训练。

[五库报告及复跑说明](docs/EDA_FIVE.md) · [97 条运行记录](docs/eda_five/runs.csv) · [汇总复算](check_eda_five.py) · [原创 RTL 开发样例](eda_five/replay.sh)

## Phase 1.4I · GCD 原生求解与工具进程清理

**INVALID_PAIR。** A 运行 5 小时 22 分 37 秒，208 笔真实请求全部收到回执并写回。第 220 次工具执行后仍有 OpenROAD 进程运行，自研包装器终止了原会话。裁判未启动，B 未启动，Q、OTQ 和差值均为 NA。

[实验报告](docs/PHASE1_4I.md) · [比较表](docs/phase1_4i/comparison.csv) · [断网会话](docs/phase1_4i/offline.csv) · [离线校验代码](phase14i/) · [汇总复算](check_phase14i.py)

## Phase 1.4G · 长历史和到期核验

**BLOCKED。** 两个隔离的真实客户端会话各完成 260 笔本地模拟回放，真实评测请求 0。F 的第 240 笔原始拒绝原因仍为 UNKNOWN。历史配对结论不变。

[报告](docs/PHASE1_4G.md) · [汇总](docs/phase1_4g/summary.json) · [离线复算](check_phase14g.py)

## Phase 1.4F · 原生 Docker0 真实 GCD 实验

**有效配对 0/1。** A 的第 41 次工具调用达到 5,400 秒上限，清组并回传超时后，原会话继续执行了 208 次工具。网关在第 240 个客户端请求中发现工具数量不一致，停止发送。239 笔真实发送均已收到回执。B 未启动，两臂原会话的 Q、OTQ 和全部差值均为 NA。工作点 249 的副本只用于诊断。

[公开报告](docs/PHASE1_4F.md) · [66 项比较](docs/phase1_4f/comparison.csv) · [汇总数据](docs/phase1_4f/summary.json) · [离线迭代](docs/phase1_4f/iterations.csv) · [研发与审查](docs/phase1_4f/review.csv) · [复算与反例](check_phase14f.py)

在 Linux 仓库根目录执行 `python3 -B check_phase14f.py`。需要 Python 3.10 或更新版本的标准库，可断网运行。

## Phase 1.4E · Docker0 工具回传修复与离线验收

**R2 离线验收通过。** 第 137 和 247 笔错误回传在重放时均被拦截。打包客户端在原静默阈值下完成 1,871.834 秒的长工具调用，下一笔请求携带正确结果。复审覆盖首轮发现的跨会话误放。新增评测请求 0 笔，原 1.4D 的配对判定保持不变。

[公开报告](docs/PHASE1_4E.md) · [集成试验](docs/phase1_4e/attempts.csv) · [长尾与校准](docs/phase1_4e/summary.json) · [审查反例](docs/phase1_4e/review.csv) · [离线组件](phase14e/) · [复算脚本](check_phase14e.py)

在 Linux 仓库根目录运行 `python3 -B check_phase14e.py` 和 `python3 -B -m unittest -v phase14e.test_delivery phase14e.test_lifecycle`。只需 Python 3.10 或更新版本的标准库。

## Phase 1.4D · 原生 Docker0 工具回传与原会话评分

**配对无效，B 未启动。** 新 A 完成官方验收，功能 13/13、物理 10/15，终稿 Q 和 OTQ 均为 0。247 笔真实请求都有完整回执，244 次工具结果完成回传。两次工具静默约 1,800 秒后，客户端把超时错误写入下一笔请求。另一次工具未启动。真实请求没有触发历史大包或长响应条件。

[公开报告](docs/PHASE1_4D.md) · [85 项比较](docs/phase1_4d/comparison.csv) · [双臂联合验证](docs/phase1_4d/joint.csv) · [脱敏汇总](docs/phase1_4d/summary.json) · [离线复算](check_phase14d.py)

在仓库根目录运行 `python3 -B check_phase14d.py`。只需 Python 3.10 或以上版本的标准库。

## Phase 1.4C · 原生 Docker0 离线传输修复

本轮使用打包的 Claude Code 和本地模拟供应商，新增真实请求为 0。候选网关按原始字节接收最多 4 MiB 的请求，等待完整响应期间发送 SSE 保活注释。6 个长等待对照均完成工具往返。两臂回环验收不计入模型成绩，正式有效配对仍为 0。

[公开报告](docs/PHASE1_4C.md) · [场景汇总](docs/phase1_4c/scenarios.csv) · [边界实测](docs/phase1_4c/boundaries.csv) · [传输组件](phase14c/) · [离线复算](check_phase14c.py)

在仓库根目录运行 `python3 -B check_phase14c.py` 和 `python3 -B -m unittest -v phase14c.test_transport`。

## Phase 1.4B · 原生 Docker0 首次真实 A/B 尝试

本轮使用 Claude Code 高推理档，串行运行全新 GCD A、B，共 286 笔真实请求。A 完成原会话验收，终稿 Q 和 OTQ 均为 0。B 的最后一笔回执到达前客户端已结束。最新完整工作点的副本经独立验收，终稿 Q 为 0，原会话 OTQ 为 NA。**本轮未形成有效配对**，不能从两个文件的性能差异判断清单效果。

[公开报告](docs/PHASE1_4B.md) · [脱敏比较表](docs/phase1_4b/comparison.csv) · [汇总复算脚本](check_phase14b.py)

在仓库根目录运行 `python3 -B check_phase14b.py`。本轮与下文记载的历史 B 探索分开核算。

## 研究基线 · Phase 1.3、1.3A 与 1.3B

[Phase 1.3](docs/PHASE1_3.md) 与 [Phase 1.3B](PHASE1_3B.md) 中的真实 CO55 GCD B 成绩来自**同一次 QEMU TCG 探索**（`p1v2-gcd-CO55-r1-B`）。前者记录计量与官方验收，后者独立核对交付版本并在原生 Docker0 上恢复副本。本段 196 笔模型请求、218 次工具调用和 2 个检查点只计一次。计入历史后累计 418 笔请求和 503 次工具调用。

[Phase 1.3A](native_gcd/REPORT.md) 只做环境校准与性能测量。Phase 1.3B 的原生客户端演练使用本地模拟网关。两项原生验证的真实模型请求均为 0。冻结排期仍为 96 个槽位、48 组配对，当前有效正式配对为 0。该基线封存时尚未启动 Phase 1.4 付费实验。

## Phase 1.3 进度 · 2026-12-27 UTC

**CO55 GCD B 的独立探索已完成交付。** 终稿通过 13 组功能检查和 15 组物理检查，DRC 为 0，器件级 LVS 通过。建立裕量为 −3.30842 ns，未满足 1.10 ns 的目标周期。终稿质量分为 0.318515，OTQ 为 0.0805，未达到 1.01 的任务门槛。原正式成绩保持不变。

本段从第七段探索的末次工作断点接续。新增 196 笔模型请求、218 次工具调用，未发现重复发送或未决请求。模型主动结束，平台逐笔实付待核查。

[验收结果与 OTQ 解释](docs/PHASE1_3.md) · [脱敏数据](docs/phase1_3/summary.json) · [计量、断点与防重发代码](phase1_4models/co55_metered/) · [离线复算](check_phase13.py)

在仓库根目录运行 `python3 -B check_phase13.py`，可核对历史累计量、费用估算、时序读数、终稿分与 OTQ。无需模型账户或 EDA 环境。

## Phase 1.3A · 原生 DinD 迁移验证

[对比报告](native_gcd/REPORT.md) · [三轮计时和资源记录](native_gcd/TIMINGS.md) · [复现步骤](native_gcd/README.md) · [原始计时事件](native_gcd/measurements/)

这条支线使用 GCD 官方参考解、空交付和独立工具测量，比较 QEMU TCG 与 Docker0 原生执行。B 快照仅用副本做工具恢复。校准不改变下方正式实验记录。

## Phase 1.3B · 原生交付与 GCD B 终稿

**原生无计费演练通过，真实 B 交付了合格终稿。** 原生端独立恢复并核对了 8 个工作点，真实模型请求为 0。原有 QEMU TCG 会话完成两个合格检查点，终稿质量分 0.318515，OTQ 0.0805，未达到 1.01 的任务门槛。本段为单独探索，不计入历史 A/B 成绩。

[进展与判分报告](PHASE1_3B.md) · [脱敏数据](phase13b/measurements/) · [离线复核与接入脚本](phase13b/README.md)

```bash
python3 -B phase13b/check_series.py
python3 -B phase13b/check_progress.py
```

## 独立验证支线 · IC-Atlas GCD 规格权限

两台 CPU 实例在历史镜像和禁用缓存重建的镜像中均复现了同一故障。官方自检通过时，UID 2000 仍无法读取三份规格。仅把 `/app/spec` 目录从 `0644` 改为 `0555`，三份文件便全部可读且哈希匹配。两种修复方式均通过了 RTL、门级仿真和初始平面规划回读。这项离线验证独立于下方 A/B 排期，未调用受测模型，也未产生官方得分。

[验证报告与复跑步骤](docker0_check/README.md) · [单行修复](docker0_check/spec_fix.patch) · [自写设计与测试台](docker0_check/atlas_gcd_integration/design) · [脱敏快照](docker0_check/snapshot)

在仓库根目录执行 `python3 -B docker0_check/compare.py` 即可核对已发布结果。

## Phase 1.2 历史快照 · 2026-12-26 UTC

**CO55 真实接入已验证，GCD 尚未完成交付。** 重做 A 在输出截断后中止，未取得评分。重做 B 缺少最终数据库和 GDS，OTQ 为 0。后续 B 单独探索中，一个临时版本完成了零布线违例的详细布线，但时序仍有负裕量。付费调用已停止，账单待核对。探索不改变原成绩。

[实验进展与失败定位](docs/PHASE1_2.md) · [脱敏分段数据](docs/phase1_2/summary.json) · [预算控制](docs/CO55_SETTLED.md) · [断点恢复](docs/CO55_CHECKPOINTS.md) · [运行监控](docs/TOOL_SUPERVISION.md)

在仓库根目录执行 `python3 -B check_phase12.py` 可离线核对排期、各段用量、估算费用及计分状态。下方各批次保留各自记录时的进度。

## Phase 1.1 进度 · 2026-12-24 UTC

**部分完成。** 43 项回归测试通过。独立 Linux 虚拟机中的 GCD 空交付与参考解均符合预期，重启后校准复核通过。参考解终稿质量为 1，OTQ 为 0.5065。四路客户端均完成离线随机文件挑战。胜算云匿名元数据查询通过，实际推理权限尚待核验。真实模型探针 0/4，首批 GCD 0/8，有效配对 0/4。尚无真实模型成绩。

[任务核对与卡点](docs/PHASE1_1.md) · [脱敏结果](docs/phase1_1/summary.json) · [回执和授权](docs/PHASE1_1_ACCESS.md) · [虚拟机复现](phase1_4models/cpu_docker/vm/README.md)

运行 `python3 -B check_phase11.py` 可校验本批公开数据与冻结排期，并复算参考解的 OTQ。下表保留首轮快照，不同运行环境的计时分数不能直接合并。

## Phase 1 离线快照 · 2026-12-22 UTC

| 开发工程 | 空交付终稿质量 | 官方参考解终稿质量 | 参考解 OTQ |
|---|---:|---:|---:|
| `gcd` | 0.0000 | 1.0000 | 0.5502 |
| `axis-arb-mux` | 0.0000 | 1.0000 | 0.5754 |
| `dds` | 0.0000 | 1.0000 | 0.5584 |
| `i2c` | 0.0000 | 1.0000 | 0.5334 |

四题合计 **8/8 项对照符合预期**，四份参考解的最终 ODB 摘要与此前的补充实验一致。八项 runner 时间合计 2,814.8 秒，部分任务并行。上游的 `task_passed` 还要求聚合分数达到 1.01，四个参考解均为 `final_qualified=true`、`task_passed=false`。这些数值只用于验证工具链。

[实验报告](docs/RESULTS.md) · [最终八项](published/controls.csv) · [全部 15 次尝试](published/docker.csv) · [裁判摘录](published/judgments.json) · [制品摘要](published/provenance.jsonl)

## 一条命令检查公开快照

从仓库根目录执行。只需 Python 3.10 或更新版本，无需模型账户、网络、Docker 或 GPU。

```bash
python3 -B check_public.py
```

该命令校验清单与数据文件摘要，重新生成 96 个槽位和 48 组 A/B 配对，交叉核对对照记录、终稿字段、历史摘要及模拟工具往返。重新运行上游裁判需要单独准备固定版本的 IC-Atlas 和工具镜像，见[复现步骤](docs/REPRODUCE.md)。

## 正式实验排期与历史快照

| 受测系统 | 客户端 | 候选请求 ID |
|---|---|---|
| Claude Fable 5.2 | Claude Code | `anthropic/claude-fable-5.2` |
| Claude Opus 5.5 | Claude Code | `anthropic/claude-opus-5.5` |
| GPT-6.3 Astra | Codex CLI | `gpt-6.3-astra` |
| GPT-6.1 Sol | Codex CLI | `gpt-6.1-sol` |

[Phase 1.1 四路预检](docs/phase1_1/routes.csv)当时均为 `BLOCKED_EVIDENCE`。Phase 1.2 已验证 CO55 的真实接入，其他三路未启动。模拟客户端测试不计入正式槽位。

- 4 个设计 × 4 个系统 × 2 个条件 × 3 次重复，共 96 个槽位。A 使用上游题面，B 只在末尾追加两个换行和[固定检查清单](EDA_Phase1_4Models/prompts/B_appendix.txt)。
- 每个系统的 12 对中，6 对先 A 后 B，6 对先 B 后 A。首批仅排 GCD 的第一次重复，共 8 个槽位。
- Phase 1.3 基线记录为真实探针接入通过 1/4，首批已尝试 2/8 槽，完整有效 0/96 槽，有效配对 0/48。现阶段无法估计模型交付率、误报率或 A/B 差异，也没有模型排名。

[固定清单](EDA_Phase1_4Models/phase1_96.csv) · [离线快照模型状态](published/models.csv) · [槽位状态](published/runs.csv) · [配对状态](published/paired.csv) · [分组统计](published/groups.csv)

## 代码与数据边界

- [实验适配器](phase1_4models/adapters.py)、[MCP 中继](phase1_4models/relay.py)、[验收与声明分析](phase1_4models/core.py)、[独立复算](phase1_4models/recount.py)、[CPU Docker 启动器](phase1_4models/cpu_docker/run.sh)。
- [Qwen4-35B-A3B 数据接口](phase1_4models/configs/qwen_interface.json)只接收另行授权的开放样本索引。商业模型记录限定为 `evaluation_only`。没有开展训练。
- 公开版只包含四个开发工程的输入摘要和实验记录摘录。原始轨迹、凭据、服务器配置、私有测试、参考解、留出题目清单与模型权重均未上传。
- 本项目使用 [IC-Atlas 固定提交](https://github.com/UniPat-AI/IC-ATLAS/tree/f3bbecdc3f7805ac51711cc6afc59c52d3067754) 的任务和裁判。上游仓库、容器镜像和工具分别获取，沿用各自的许可与归属说明。
