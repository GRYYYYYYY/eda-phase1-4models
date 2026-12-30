# Phase 1.4I 补充实验｜工具生命周期和原生客户端

**READY_AWAITING_AUTH，仅限 MINIMAL_RELAY 离线候选。** 本轮真实评测请求 0，费用 0 元。未启动新的 A 或 B。[原 I](PHASE1_4I.md) 已关闭，仍为 INVALID_PAIR，A 的成绩为 NA。自动压缩触发的额外上送被阻止，客户端会话随之停止。尚未验证跨压缩续跑或完整 16 小时真实求解。

## 改动依据

基线为 [9485dbc](https://github.com/GRYYYYYYY/eda-phase1-4models/commit/9485dbc19a9f4875b10875e41b257aab1ff5b083)。旧 I 第 220 次工具调用的命令包含括号子 shell 内的显式后台任务，两路输出都重定向到文件，入口没有等待后台任务结束。末三次采样中同一 OpenROAD 进程仍在运行，CPU tick 增加 126。原包装器在入口返回后只等约 1 秒，工具开始后约 32.91 秒即终止会话。未能确定后台计算的自然退出码或最终文件描述符归属。

[新工具桥](../phase14i_supplement/code/life.py) 对每次调用只使用一次当前 trial 的官方 exec，限定用户 ic_atlas 和目录 /app。Harbor 合并输出，因此在容器内分开收集两路输出，记录 Bash 入口退出码。等待未分离的后代，明确异步的 Bash 作业通过作业 PID 和子进程表核对后返回 unknown。缺少作业标记时仍会保守等待。Docker0 内核没有提供直接子进程列表，补充父 PID 检查，超时清理后用 waitpid 确认无子进程。保留官方到期封存。

## Docker0 断网验证

使用 [IC-Atlas Digital Runner](https://github.com/UniPat-AI/IC-ATLAS/blob/f3bbecdc3f7805ac51711cc6afc59c52d3067754/adapters/ic_atlas_harbor/digital/runner.py) 和 Harbor 0.21.0，沿用 GCD 规格目录 0555 修复。官方管理计时、前 12 次登记、封存和独立裁判。求解容器无网络，16 CPU、24 GiB、30 GiB 写层、4096 PID。正式限制每臂 57600 秒、单工具 5400 秒，无整批倒计时。只有合成夹具缩时。

| 夹具 | 模拟 POST | 工具回传 | 会话和验收 |
|---|---:|---:|---|
| normal | 9 | 9 | 双工具、普通非零、晚写、工具超时后继续、终答成功 |
| expire | 1 | 0 | 25 秒截止，保留 AgentTimeoutError，封存 complete / failed，裁判完成 |
| preview | 2 | 1 | 核对长输出末尾换行，回传摘要与 normal 的第 4 项相同 |

三次的官方裁判均完成，score_available=true、total_score=0、task_passed=false。夹具没有交付设计，所得零分仅验证流程。观察端断开后重连，原执行器继续。非关键诊断故障没有中断正常会话。独立复核对照了源码摘要、时钟、收发、9 个工具回复和裁判摘录。

[逐工具记录](phase1_4i_supplement/tools.csv) 中，首项官方合流与桥接分流均返回 7。同步后代约 4.22 秒后完成。显式后台入口约 1.08 秒后返回 unknown，另一工具在 5.6 秒测试上限后完成清理，下一工具确认无关后台晚写成功。旧 60000 字符预览在 CLI 回传后无法解析，改为每路最多 8000 个 JSON 编码字节的尾部预览，附截断标记。normal 原断言漏计换行，保留原始 false，单独重验通过。expire 在预览修改前完成，没有经过该分支。

## 直连与转发对照

固定 Claude Code 2.1.355、anthropic/claude-opus-5.5、high、最大输出 32768。所有服务端均为断网回环模拟端。H 的空增量附加空值由原生客户端处理。关闭重试和非流式回退的环境变量未能阻止重发。400 收到 4 次流式 POST，404 收到流式、非流式各一次，第二次请求体已变化。原配置下的 MCP 测试子进程也会继承虚拟令牌。

[最小转发](../phase14i_supplement/code/minimal.py) 在上送前记录意图，按当轮工具结果放行下一次请求，及时转发原流，旁路计量，不重建 SSE。宿主 CLI 只持有本地随机认证值。清空 MCP 环境，仅保留 mcp__eda__run。10 个转发场景每项均只向模拟上游发出一次。流测试中，模拟端发送 41 字节后等客户端确认才发剩余内容，最终字节一致。上游截断或下游中断后不再上送。

[通信矩阵](phase1_4i_supplement/transport.csv) 中，S 和 N 表示流式和非流式，短横线表示未收到响应头。DIRECT 的 16 项共 38 次模拟推理 POST、124 个 CLI 事件。SESSION 是隔离客户端与最小转发的补充验证。普通三工具对话上送 4 次，触发压缩后直连上送 5 或 6 次，转发路径仅上送 3 次，拒绝后续 4 次，两个会话均提前结束。早期通信矩阵与最终试验共享 CLI、direct 和 minimal，工具与预览修复随后在官方夹具验证。

## 离线复核

在仓库根目录用 Python 3.10 或以上版本的标准库执行以下命令。脚本核对[公开汇总](phase1_4i_supplement/summary.json)、源码摘要和 CSV 记录，不启动求解器。

```bash
python3 -B check_phase14i_supplement.py
```

[实现与合成夹具](../phase14i_supplement/)保留本轮 7 个候选模块的原始字节。BaseAgent 依赖实际打包时同目录的 core、gcd_guard、固定 Runner 和宿主 runtime，默认拒绝真实上游。公开夹具调整了导入位置与本地二进制定位。私有启动器、服务器配置、凭据、原始轨迹、裁判原件和客户端二进制不随附。

可选流测试需要 Linux 用户和网络命名空间、Python 3.12 及 aiohttp，只访问本地回环。下面的 Python 路径应指向装有 aiohttp 的环境。

```bash
unshare -Urn -- python3 -IB phase14i_supplement/stream_check.py
```

如本地已有摘要匹配的 Claude Code 2.1.355，可在同样的隔离环境中使用 CLAUDE_BIN 指定其绝对路径。

```bash
unshare -Urn -- python3 -IB phase14i_supplement/fixtures/test_direct.py
unshare -Urn -- python3 -IB phase14i_supplement/fixtures/faults.py
```
