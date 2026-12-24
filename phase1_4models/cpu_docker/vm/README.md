# docker2 的离线 CPU 虚拟机

这个入口只接受受控的离线测试。它复用之前关机后的 Docker XFS 缓存和只读输入盘。QEMU 通过 TCG 启动 Linux x86_64，使用 16 vCPU 和 34 GiB，外层没有虚拟网卡、共享文件系统、外部 Docker socket 或控制台端口。启动 QEMU 的用户为 ubuntu，实例仍由启智管理。虚拟 CPU 的运行时间不能与原生 CPU 直接比较。

## 输入

- 构建端需要原 CPU Docker 工作区、已核验的 IC-Atlas、Python 环境、Linux 7.4 源码、BusyBox、Docker 引擎、已有的工具包索引和可用的编译器。工具路径和先前实验分离。只读复用 tools/work 指向的已关机环境。构建时在新目录解包 Ubuntu 软件包，未在实例上安装系统服务。
- 客户端版本锁定为 Claude Code 2.1.355 和 Codex CLI 0.179.0，仅复制可执行文件，未复制账号目录、授权文件、访问凭据或聊天记录。准备脚本不会修改默认 CLI。真实模型探针、费用授权和网络放行不在此入口内。
- 使用项目的私有 QZ 辅助程序。它只接受已核实的同项目 docker2、0 GPU 和指定的实例 ID。镜像、Pod 身份、处理器数量和磁盘数据会在远端复核。新申请的实例须单独验证。不得把整个共享目录、工具镜像、证据盘或原始日志发往公共仓库。

## 在已配置的私有工作区复现

在仓库中的 phase1_4models 目录执行。T 指向之前准备的 CPU Docker 工具目录。REMOTE 指向站点自行配置的私有连接器目录。公开仓库不包含连接器、实例地址或磁盘镜像。若仅核对本批结果，在仓库根目录执行 `python3 -B check_phase11.py` 即可。

连接器需要提供 `p11_qz.py` 和 `probe.py`。前者查询已批准的 CPU 实例并在证据目录生成 qz-*.json，字段见 stage.py。后者接受目标别名与本地 cell 文件路径，在已验证的同一实例上运行该文件，并在结束时释放临时内核。别名 docker2 仅用于选择该站点的测试实例。不要让输出包含登录令牌。

```bash
source env.sh
export T="${CPU_DOCKER_TOOLS:?Set the prior CPU Docker tools path}"
export REMOTE="${NOTEBOOK_CONNECTOR:?Set the private notebook connector path}"
export V="$ROOT/evidence/p11/docker2-vm-$(date -u +%Y%m%dT%H%M%SZ)"
bash cpu_docker/vm/prepare.sh
python cpu_docker/vm/notebook.py "$V" stage
python cpu_docker/vm/notebook.py "$V" status
```

每个命令单独执行。stage.console 出现 STAGED 后才运行 gcd。短连接返回 started 仅表示已启动，退出状态、导出和验收结果需要另行检查。下一步依赖上一轮的关机和导出，文件锁防止并发写入数据盘。

```bash
python cpu_docker/vm/notebook.py "$V" gcd
python cpu_docker/vm/notebook.py "$V" status
```

gcd1.console 出现 EXPORTED、gcd1/console.log 出现 Power down 和 CALIBRATION_ACCEPTED 后，运行 bridge 并检查状态。若试验中断或未通过，不自动重试。保留原始记录并先排查失败位置。没有 GCD 盘时可单独做桥接测试，但无法验证跨启动复用。

```bash
python cpu_docker/vm/notebook.py "$V" bridge
python cpu_docker/vm/notebook.py "$V" status
```

bridge1.console 出现 EXPORTED 后，在本机只读复算。离线对照与真实 attempt 目录分离。校准检查在虚拟机内部执行。宿主机没有该 Docker 服务，不能用导出的 JSON 解锁宿主启动器。

```bash
python cpu_docker/verify.py --require gcd "$V/gcd1"
python cpu_docker/vm/audit_vm.py "$V/gcd1" "$V/bridge1"
python -m unittest -v test_phase test_p11 cpu_docker.vm.test_vm cpu_docker.vm.test_metadata
```

## 验收边界

- GCD 使用原 calibrate.py --design gcd。镜像缓存中的 Docker 引擎在客体内运行，官方代码保持原样。校准的 /repo/phase1_4models/raw/calibration 指向独立输出卷的 /out/trials。只读输入盘不挂入求解容器。原始私有判分数据只保存在本项目内。
- 复算交叉检查上游测试清单、实际容器参数、XFS 可写层、交付封存、终稿与检查点的 ODB 摘要、签章顺序、CPU 时钟及 OTQ。单参考检查点的面积公式只适用于这里两个固定对照。
- bridge 另启同一客体内核，复用 docker.xfs，单独生成输出卷。存在已完成的 GCD 盘时，按只读方式挂载，重新调用 calibration_ok。网络测试创建两个独立且无路由的命名空间，nft 输出策略为 drop，只验证客户端版本和隔离视图。合成 MCP 请求在这两个命名空间间交替，调用 relay.py 和受控 Docker，使用随机文件验证读写。没有向模型发送请求。
- 恢复真实运行仍需隔离环境安全审阅、可审计的渠道出站规则、私有审批、用量核验和真实回执。不得使用全放通出口或重新利用未审核凭据。目标平台、网络环境或工具链变化后，应重新检查目标身份和校准，不能把这里的记录当成授权。

## 断网客户端联合演练

在构建新的私有工作目录前设置 `export P11_LOOPBACK_TEST=1`。沿用上面的 prepare、stage、gcd、bridge 步骤，每个步骤结束并核验导出后再执行下一步。默认构建依然运行原有的合成 MCP 退出码测试。联合演练使用单独的只含 lo 接口的网络空间，nft 默认拒绝出站，仅允许本地回环。客体无网卡，只传空认证文件。无需提供授权文件或真实凭据。

每路使用独立 Docker 容器。测试替换认证引导和模型服务地址，用本地脚本发出一次工具请求和一次终稿。原生 CLI、工具桥、随机文件、文件摘要与终稿解析沿用探针代码。校验日志中的 LOCAL_FIXTURE_COMPLETE、CHECK_RC=0 和 Power down 以及导出清单后执行下列复算。

```bash
python cpu_docker/vm/audit_vm.py "$V/gcd1" > "$V/control-audit.json"
python cpu_docker/vm/audit_loopback.py "$V/bridge1" "$V/control-audit.json"
```

复算检查工具命令与返回摘要、文件内容摘要、终稿、路由参数、网络区分及校准目标。所有结果保持 LOCAL_FIXTURE，禁止导入真实回执目录。这个流程没有验证云端型号、费用、外部出口或真实认证。

## 胜算云匿名元数据检查

仅在已允许访问胜算云的 docker2 上使用。这个模式单独构建，沿用固定版本、设备配置和只读校准盘。构建前设置 `export P11_METADATA_ONLY=1` 并取消 `P11_LOOPBACK_TEST`。prepare 会复制构建机的公开根证书包。先完成 stage 和 gcd，核验控制台和导出结果，再按顺序执行以下步骤。最后两步等 metadata1.console 出现 EXPORTED 后执行。

```bash
python cpu_docker/vm/notebook.py "$V" metadata
python cpu_docker/vm/notebook.py "$V" status
python cpu_docker/vm/audit_vm.py "$V/gcd1" > "$V/control-audit.json"
python cpu_docker/vm/audit_metadata.py "$V/metadata1" "$V/control-audit.json"
```

虚拟机无网卡。宿主上的非特权进程经专用串口接受固定操作码，只能向 router.shengsuanyun.com 发起两个不带认证的 GET，各限一次。路径为 /api/v1/models 和 /api/v1/balance。宿主自行构造请求、校验证书与主机名，不处理重定向。只返回目标型号、摘要和状态。两侧日志分别留在 metadata-host.jsonl 和 raw/metadata.json 中。对照覆盖拒绝其他域、POST、重复访问及跨渠道请求。跨渠道测试由控制器按当前受测通道拒绝，尚未验证多客户端同时运行的身份鉴别。此检查不提供推理服务，不能用于批准正式出口。不要在此模式下放置密钥。
