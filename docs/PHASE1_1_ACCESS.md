# Phase 1.1 私有授权和回执接入

从仓库的 `phase1_4models` 执行 `source env.sh`。保留 `umask 077`。所有真实凭据留在既有凭据管理位置。授权、复核索引、回执和尝试只在私有环境维护。不要提交这些记录或复制原始请求头。模拟记录没有任何生产授权效力。

## 经审阅的证据

`configs/private/reviewed.json` 是独立复核人员维护的私有字典，键是证据 JSON 文件原始字节的 SHA-256 小写十六进制摘要，值含 kind、channel、reviewer、origin_ref。kind 为 grant 或 receipt。channel 为 ssy 或 chatgpt。origin_ref 是可追溯至平台原始记录的非敏感索引。对应的脱敏文件位于同目录的 `<摘要>.json`。索引与文件都不能是符号链接或允许组用户、其他用户写入。部署时建议由复核人员管理，启动器只读。哈希核验不能替代独立审阅或平台凭据。

## 授权

[授权模板](../phase1_4models/configs/authorization.example.json)中 record 按渠道指向已审批 grant 的摘要。实际配置为 `configs/authorization.json`。routes 按已批准路线指向完整调用 ID。channels 中的 probe、pilot、total、remaining 分别是探针、单槽、总额、余额，使用对应渠道的 unit 和 meter。启动前按单次上限预留额度，结束后按回执核账。未批准的阶段保持空值。仅经明确批准才可在对应渠道 limits 中设置 retry_infra。并发固定为 1。

- grant 的 limits 必须与对应渠道配置完全一致。另含 routes、expires_at（Unix 秒）、meter_ref、credential_review_ref、egress_ref、target 和 network。证据需覆盖模型范围、计量、凭据状态和出站规则。由授权人员从已核实的记录产生，不能由模板自行批准。
- 目标检查使用本地 Docker Unix socket 和 cgroup v2。target 取 platform_check.platform_id()。客户端使用独立 netns。当前实现通过 nsenter、nft 与 ip 核对已复核的默认拒绝出站规则和路由，network 取 platform_check.network_id(netns)。摘要变化需要重新审阅。必须另外核实实际放行范围只包含渠道所需访问。其他实施方式需另作适配和实测。
- CLAUDE_BIN 指向已审核版本的实际 Claude 二进制。SSY_AUTH_FILE 指向经授权且仅本人可读的密钥文件。Codex 使用原有 CODEX_HOME 登录。不得在命令行传密钥值或将认证材料挂到求解容器。正式平台还需有固定的 ORFS 镜像和可核验的存储限额。
- 最大预留以同一渠道所有已启动尝试的单次上限求和。补跑和异常都保留原记录。额度单位变化、余额不足、过期、未核账或部署变化均应停止。本地预留不能保证第三方平台按预留金额截断单次调用。

本阶段按用户授权免除外部费用硬停。无需配置 external_hard_stop 或提供 hard_stop_ref。不要伪造平台限额。费用上限、计量、账户可用量、未结尝试保护和出口隔离仍生效。BLOCKED_SCOPE 表示阶段未获授权，BLOCKED_EVIDENCE 表示缺少经复核的渠道或凭据证据，BLOCKED_BRIDGE 表示部署、出站或证据一致性检查失败。预算或用量不可核实时保留 BLOCKED_BUDGET。

## 单次执行与恢复

先做目标预检和 GCD 专项校准。仅在对应授权范围内执行，以下三条分别是首个探针、回执导入、首个正式槽位的命令示例。不要将它们连起来批量运行。

```bash
python manage.py probe CO55
python receipts.py ATTEMPT_ID /private/path/to/reviewed-receipt.json
python manage.py single p1v2-gcd-CO55-r1-A
```

回执输入以 [receipt.example.json](../phase1_4models/configs/receipt.example.json) 为准。attempt 为本地原尝试 ID。request_id 为渠道可核查请求或会话标识，与 requested 模型 ID 区分。跨多次请求的会话必须通过 origin_ref 追到所有请求及其完整用量。observed、provider、provider_model、permission、mixed、fallback、tool_return_verified 必须有实证。未观测到实际推理档位保留 unknown。calls 使用实际正整数，ssy 填 cost，chatgpt 填 subscription，另一字段为 NA。总用量应包含本次会话的重试开销，另列 retry_cost 和 acceptance_cost，未知保持 NA。

receipt 证据文件包含 record、start_sha256、limits_sha256、end_sha256、trace_sha256。record 是审阅过的全部回执字段，排除 proof_ref 避免自引用。四项摘要依次对应原尝试目录内 start.json、limits.json、end.json、public.jsonl。无轨迹时 trace_sha256 为 null，不能宣称工具已确认。proof_ref 则指向这一证据文件的摘要。导入器不从请求参数补全实际型号，也不直接接收带密钥的供应商账单。

每次完成后运行 `python report.py` 和 `python recount.py`。仅认可复算一致的记录。缺回执时补原 ID，不删除尝试，不重发探针。未结束或异常中断的尝试要先核查实际进程、平台请求及账单，保留现场。不能伪造结束记录解锁。仅确证基础设施故障、获准重试并且仍有预算时，正式槽位允许一次 `--retry-infra`。没有有效终稿的接入异常不能当成设计零分。

## 分阶段授权和核账

仅授权探针时在私有 authorization.json 中设置 `"stages": ["probe"]`，并将对应的 pilot 上限保留为 null。approved 表示用户授权范围，执行仍需核验每个渠道的独立记录、计量和出口。需要暂停旧凭据时，可在私有 configs/private/credential-hold.json 中设置 `"hold": true` 暂停本地胜算云启动。这不会改变平台凭据状态。

remaining 取该次审批记录的可用余额。再次引用同一授权摘要时，扣除该摘要下已核账的用量。更新余额快照时应记录新的审阅摘要。跨快照仍按同渠道累计预留及已结算金额检查总额。共享账户应将全项目历史用量和本次实验的可归因费用分开。新探针在 end.json 中关联 probe_check.json 的摘要，缺少关联、摘要变化或已确认基础设施故障均不能获得 PROBE_OK。
