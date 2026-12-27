# Phase 1.3B 公开复核

在仓库根目录用 Python 3.10 或更新版本执行。以下命令仅依赖标准库，无需 Docker、网络、客户端或模型账户。

```bash
python3 -B phase13b/check_series.py
python3 -B phase13b/check_progress.py
```

- `check_series.py` 将 [Phase 1.3A 计时事件](../native_gcd/measurements/)与[从原始归档提取的版本信息](measurements/calibration-versions.json)关联，核对 12 份回执、60 组观测，复测 12 个负例。持有相同历史原始记录时可另传归档目录核验摘要与工具日志。
- `check_progress.py` 核对三份模拟或空交付验收回执、八次恢复、规格、隔离和工作计时，检查终稿 ODB、GDS、DEF 和 SPEF 摘要，按两份官方检查点的时间与测量值复算质量分和 OTQ。另有六个负例。
- [报告](../PHASE1_3B.md)区分原生模拟与 QEMU TCG 上的真实 B。上述命令核对已发布的汇总记录。重新执行裁判、独立读库和版图异或需要持有原始制品。

## 接入代码

| 文件 | 用途 |
|---|---|
| `run_engine.sh`、`on_engine.sh`、`stop_engine.py` | 专用实例锁、串行任务及引擎清理 |
| `prepare.py`、`runtime.py`、`native_guard.py`、`verify_images.py` | 冷热构建、版本核实及隔离检查 |
| `stage_client.py`、`check_cli.py`、`fixture_gateway.py`、`work_seed.py` | 固定客户端、独立网络命名空间、回环模拟和空白输入 |
| `run_fixture.py`、`run_noop.py`、`audit_fixture.py` | 工具桥演练、空交付和回执核对 |
| `read_copy.py`、`post_sta.py`、`post_sta.tcl` | 在数据副本上读库及提取后 STA |
| `evidence.py` | 通用回执与观测校验 |

接入脚本对应本次受控部署。引擎脚本需空闲的专用 Docker0、可委派 cgroup v2、锁定的本地镜像缓存及 [Phase 1.3A 环境](../native_gcd/README.md)。客户端演练还依赖本地审核过的打包模块、固定版本的客户端、bwrap 和校验清单。工作点恢复需要独立的对象池。请勿在共享 Docker 宿主机上启动该引擎。

公开版不包含客户端二进制、授权文件、逐请求账本、模型消息、设计副本、参考解、私有测试或裁判原始日志。模拟网关没有供应商上游。保留原有 `native_gcd/run_native.sh` 的校准行为。
