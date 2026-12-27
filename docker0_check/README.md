# IC-Atlas GCD 规格读取与 EDA 接入验证

2026-12-25 UTC · 两台独立 CPU 实例 · Docker 28.5.2 · IC-Atlas [固定提交](https://github.com/UniPat-AI/IC-ATLAS/tree/f3bbecdc3f7805ac51711cc6afc59c52d3067754)

**启动求解前，应使用实际求解账号打开三份规格并核对 SHA-256。** 本次官方环境自检在目录权限修复前后都通过，无法发现这次读取故障。验证没有调用受测模型、运行后训练、装入参考解、提交检查点或运行官方裁判。结果独立于 [Phase 1.2](../docs/PHASE1_2.md) 的实验记录和评分。

## 在公开仓库复核

从仓库根目录用 Python 3.10+ 执行。只使用标准库，无需 Docker、网络、平台账号或模型凭据。

```bash
python3 -B docker0_check/compare.py
```

程序校验[文件清单](SHA256SUMS)，对比[本机](snapshot/local.json)与[第二台实例](snapshot/docker0.json)的逐文件结果、工具检查和隔离字段，再核对[两次 Harbor 接入](snapshot/harbor.json)的仿真计数、回读信息和产物摘要。发布前已在私有工作区核验主机不同、原始记录校验和、测量程序相同，以及两次导出的网表和初始数据库分别逐字节相同。公开数据只保留核验所需的摘录和摘要，无法独立证明主机身份或重算未上传的二进制文件摘要。

## 跨实例结果

| 镜像与目录模式 | 本机可读数 | 第二台实例可读数 | 官方自检 |
|---|---:|---:|---|
| 历史镜像，0644 | 0/3 | 0/3 | 均通过 |
| 历史镜像，0555 | 3/3 | 3/3 | 均通过 |
| 禁用缓存重建，0644 | 0/3 | 0/3 | 均通过 |
| 禁用缓存重建，0555 | 3/3 | 3/3 | 均通过 |

目录归 root 所有。模式 0644 允许 UID 2000 列出文件名，却没有遍历目录所需的执行位。实际打开 `functional.md`、`interface.md` 和 `ir_supply.json` 都返回 `EACCES`。仅修改目录后，三份文件均保持 0644，对求解账号只读，内容与[冻结输入摘要](inputs.json)匹配。源代码等工作目录仍可写，隐藏路径仍不可读。

两台实例复用同一份历史镜像和固定摘要的基础镜像。构建参数为 `--no-cache --pull=false --network=none`，只有 FROM 步骤标为 CACHED，复制规格的步骤实际重新执行。两台机器得到的重建镜像 ID 不同，测量结果一致。在这个版本和构建环境下，无需旧镜像残留即可复现问题。

## 如何接入

1. 在独立构建副本中应用[补丁](spec_fix.patch)。原构建上下文、归档镜像和正式实验记录保持不变。

   ```dockerfile
   COPY --chmod=0644 spec/ /app/spec/
   RUN chmod 0555 /app/spec
   ```

2. 用 `ic_atlas` 执行[读取检查](inside.py)。检查目录可遍历、文件名集合和三个哈希，确认文件不可写。验证通过后再进入求解阶段。
3. 每次独立 Bash 会话加载 `source /OpenROAD-flow-scripts/env.sh`，指定 `PLATFORM_DIR=/app/pdk`，显式列出本次输入文件。默认 PATH 缺少 OpenROAD，其余四项工具可直接找到。加载环境后五项工具均可用，KLayout 仅验证版本启动。
4. 运行[自写 RTL 和测试台](atlas_gcd_integration/design)，按[步骤脚本](atlas_gcd_integration/design/steps.sh)执行 Icarus Verilog、Yosys 技术映射、sky130hd 门级仿真和 OpenROAD 初始平面规划，再用另一个 OpenROAD 进程回读数据库。

### 带旧文件的 Harbor 验证

使用 Harbor 0.21.0 的 `GuardedDockerEnvironment`，Compose 可使用已有构建缓存。两次各用一个临时容器，网络模式 none，16 CPU，24 GiB，进程上限 4096。容器内人为放入同名旧模块、旧输出标记并传入失效 PDK 路径。显式指定本次输入后，保留前次产物再跑一次 RTL。两次均使用自写验证设计，未取用其他实验的求解代码。

| 运行 | 启动时读取 | 求解阶段读取 | RTL、门级、保留旧文件复跑 |
|---|---:|---:|---|
| 原构建，在临时容器中修复 | 0/3 | 3/3 | 各 128 笔通过 |
| 构建副本中修复 | 3/3 | 3/3 | 各 128 笔通过 |

每轮仿真另测两种复位中断，样本最大延迟 30 周期。两次回读均为 420 个实例、35 行、54 个端口位。网表和 `floorplan.odb` 的摘要分别一致。**仅验证到初始平面规划**，未完成布局布线、DRC、LVS 或官方验收。该数据库不能当作 `6_final.odb` 提交。

两个容器均在求解阶段封存和产物复制后，因保活进程未在 10 秒内退出而由 Docker 强制结束。已确认容器移除、虚拟机正常退出、导出校验通过。标准对照的耗时主要来自 FUSE 上稀疏盘的小块写入，连续测量确认解包持续推进。

## 在独立离线虚拟机中重跑

公开目录保留客体内的两份测量程序与一份共享探针。平台连接器、主机标识、原始日志、磁盘、二进制制品和上游私有评测材料均未发布。以下操作需要自行准备[上游检出和离线工具](../docs/REPRODUCE.md)及[客体环境](../phase1_4models/cpu_docker/vm/README.md)。

- 每轮使用独立客体和空的 `/out` 结果目录。将固定检出放在客体的 `/inputs/atlas`，使用 Python 3.12，保证 Harbor 0.21.0 在 Python 搜索路径中。启用客体内部的 Docker、BuildKit 和 Compose，预载固定的 ORFS 基础镜像及未修复的任务镜像。不要把宿主机目录、凭据或 Docker 套接字挂入求解容器。
- 在客体内从本目录执行下方命令。这里假设可用的未修复任务镜像已标记为 `gcd-original:local`。从历史归档复验时，使用与 `inputs.json` 一致的镜像并省略 `--image`。使用自行构建的镜像时，应另行记录其 ID 和来源。
- `permissions` 运行标准对照，分别检查已有镜像和禁用缓存重建的镜像。`runtime` 与 `build` 运行两种 Harbor 接入方式，后者只在客体临时副本中改 Dockerfile。不要使用 Python 的 `-O` 选项，断言用于校验隔离与输入。

```bash
set -eu
mode=permissions   # 每轮选择 permissions、runtime 或 build
image=$(docker image inspect --format '{{.Id}}' gcd-original:local)
cp inside.py /inside.py
python3.12 -B prepare_guest.py "$mode" --image "$image" > /params.json
if [ "$mode" = permissions ]; then
    python3.12 -Bu guest_check.py
    test "$(wc -l < /out/checks.jsonl)" -eq 4
else
    python3.12 -Bu atlas_gcd_integration/guest_check.py
    test -s /out/integration.json
fi
```

标准对照在重建失败时仍保留历史镜像的两条记录。必须核对四条记录齐全，缺失时检查客体的 `/out/build.log`。新运行的数据与本分支历史快照分开保管。
