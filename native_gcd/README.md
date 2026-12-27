# Phase 1.3A · IC-Atlas GCD 原生 DinD

本目录独立于正式 CO55 实验。以主线 `04dc5ef69fb2b32c21572fccbfc927dd0e300d27` 和规格权限分支 `46c0c51939c5f45618ff7b0f50e91467951d6fc2` 为基准。所有入口均只运行离线工具、空交付和官方参考解。无需模型密钥。

## 先复核已发布的结果

在仓库根目录执行以下命令。只读核对不需要 Docker、启智登录、私有实验文件或 EDA 许可证。

```bash
python3 -B docker0_check/compare.py
python3 -B native_gcd/test_offline.py
python3 -B native_gcd/compare.py
```

[实验报告](REPORT.md)记录切换建议、限制和实测环境。[各轮计时表](TIMINGS.md)由[计时记录](measurements/)生成。权限修改复用[原补丁](../docker0_check/spec_fix.patch)和[原检查函数](../phase1_4models/gcd_guard.py)。请勿重复叠加补丁。

## 复现实验

需要原工程缓存目录 `CACHE`，其中包含锁定版本的 `atlas`、`.venv`、`.tools/orfs`、`evidence/{orfs,amd64}.json` 和 `cpu_docker/tools`。首先确认 IC-Atlas 提交为 `f3bbecdc3f7805ac51711cc6afc59c52d3067754`，Harbor 为 0.21.0。脚本根据 Git 树和本地内容验证文件，禁用按需下载。原工程另有私有证据目录 `ORIGINAL`，含 B 交接快照和 TCG 磁盘包。两者可以位于不同位置。

原始材料由实验管理员在本地保管。仓库没有发布裁判、参考解、用户工作区、虚拟盘、原始终端日志、平台凭据或模型请求。执行下列命令时使用自己的路径。原生端要求独占、具备 DinD 能力的临时 Linux x86-64 CPU 实例，cgroup v2 可委派，允许私有挂载命名空间、tmpfs、OverlayFS 和目录重定向。本次使用系统 Bash、Git、Python 3、tar、util-linux 和可写的 /tmp。

```bash
umask 077
mkdir -p .private/inputs
python3 -IB native_gcd/snapshot.py "$ORIGINAL/evidence/p12/gcd-B-handoff" .private/inputs/B
python3 -IB native_gcd/inspect_host.py >.private/capabilities.json
bash native_gcd/run_native.sh "$CACHE" "$PWD/.private/native2" "$PWD/.private/inputs/B"
```

运行前先核实当前终端属于指定实例。该脚本只在专用实例启动自管的 Unix socket 和回环镜像源，拒绝复用宿主默认 socket。不要在有其他任务的共享 Docker 宿主上执行。镜像基础层从本地只读缓存按摘要加载。首次任务构建禁用缓存，后续两次使用同一引擎。仅将 environment 送入构建。脚本会在需要时把实例已有进程放进没有额外限制的叶子 cgroup，委派 CPU、内存、PID、I/O 控制器，成功结束时撤销自己建立的委派。

遇到问题先查 `engine.log`、`daemon.log`、`experiment.log`、`series/done.json` 与 `series/timing.jsonl`。引擎在失败时保留，以便检查。原生端重新用相同目录调用会识别已完成步骤及已建镜像。未完成步骤的同名输出需要先归入本次私有故障记录。丢失引擎后，内存中的镜像也会丢失，不能把下一次构建计作热启动。确认无需恢复且没有活动任务后，可在专用实例创建状态目录下的 `stop` 文件，等待本次引擎退出。若该目录有 `delegation` 标记且叶子组仍存在，执行 `bash native_gcd/delegate.sh restore`。停止临时引擎不会自动销毁实例。

在原 TCG 测量主机的同一检出目录运行下列命令。需要管理员身份、debugfs、e2fsck、mkfs.ext4 和足够的临时空间。每组分别创建独立私有磁盘副本，源包按 [SHA-256](disks.sha256) 校验。只读挂载输入盘，禁止网卡和共享文件系统。控制组使用校准启动参数，独立工具计时使用原来的 bridge 参数。

```bash
bash native_gcd/run_tcg.sh "$ORIGINAL" baseline
bash native_gcd/run_tcg.sh "$ORIGINAL" micro
bash native_gcd/run_tcg.sh "$ORIGINAL" recovery
python3 -B native_gcd/compare.py --publish .private
python3 -B native_gcd/compare.py
```

`--publish` 只在本地生成计时文件。正式对照取计时虚拟机的构建数据和校准虚拟机的官方验收数据。首次构建前基镜像可用，机器页缓存不清空。保留历史状态，不在共用引擎执行清理或删除镜像。

## 统一启动 OpenROAD

把 [flow/orfs.sh](flow/orfs.sh) 和需要的只读探针放进可写的 /app/flow。每次调用单独加载 ORFS 环境，进入 /app，使用已提供的 sky130hd PDK。OpenROAD 的线程数固定为 2。容器资源上限仍为 16 CPU。

```bash
export PROBE_ODB=/app/out/3_grt.odb
bash flow/orfs.sh tcl flow/odb.tcl
bash flow/orfs.sh python flow/odb.py
mkdir -p out/probe
bash flow/orfs.sh tcl flow/continue.tcl
PROBE_ODB=/app/out/probe/continued.odb bash flow/orfs.sh tcl flow/odb.tcl
```

普通 `python3 -c 'import odb'` 在本镜像缺少 OpenDB 绑定。使用 OpenROAD 的 `-python` 模式，保留 `Tech` 对象直到 `Design` 的读写结束。Tcl 可用 `read_db`、`ord::get_db_block`、`write_db`。继续分析执行独立脚本，绝不运行 B 快照内的模型代码。原始快照只读，工作文件和恢复输出均位于副本中。

## 计时与复核接口

[compare.py](compare.py) 的默认模式会拒绝漏项、重复轮次、未知事件字段、变化的规格摘要及与原始采样不符的统计值。使用常规 Python 3.10 或更新版本，保留断言。完整性检查采用 SHA-256，公开的摘要不能替代私有原件。

- `measurements/native.jsonl`、`tcg.jsonl` 每行是一个原始事件，用 `kind, stage, run` 定位。计时和 CPU 用秒，`*_B` 和 `rbytes/wbytes` 用字节。空值表示计数不可用。构建、固定设计、B 恢复、官方参考解、空交付分别为 `docker`、`flow`、`recovery`、`oracle`、`noop`。
- `measurements/telemetry.jsonl.gz` 保存 12 次正式校准中实际看见容器时的 cgroup 样本。解压后每行依次为环境、交付类型、轮次、相对 Harbor 启动的秒数、所处阶段和累计计数。阶段可为空。可直接运行 `gzip -dc native_gcd/measurements/telemetry.jsonl.gz | head` 查看。
- `measurements/engine.json` 保存引擎能力、预检与镜像层摘要。镜像层指纹对 Docker 返回的有序 RootFS.Layers 数组使用 Python 默认 JSON 编码再计算 SHA-256。正式运行期间从专用引擎旁路只读提取。复现脚本在退出前执行相同提取。
- `measurements/audit.json` 保存正式验收回执摘要、隔离参数、工具进程观测、产物尺寸与校验值。原始 GDS 和清除两个日期记录类型内时间值后的摘要分别保留。
- `measurements/diagnostic.jsonl` 为早期权限模式不同的单独试验，仅作问题定位。其 B 探针早于完整归档计时，未纳入正式统计。

独立测试全部使用同一套 [RTL 与测试台](../docker0_check/atlas_gcd_integration/design/) 和 [物理实现脚本](flow/)。仅验证权限补丁时，可另执行下列命令，检查逆向应用补丁后 Dockerfile 与原件逐字节相同，并验证规格文件被篡改时会拒绝运行。

```bash
GCD_ENV="$CACHE/atlas/tasks/spec2gds/digital/gcd/environment" python3 -B native_gcd/test_offline.py
```
