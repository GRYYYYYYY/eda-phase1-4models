# 复现与核查

所有命令从仓库根目录开始。公开快照、当前机器重跑的结果分别保存在 `published/`、`phase1_4models/` 下。请使用独立的私有工作区运行 EDA，保留本机原始输出。以下命令不需要受测模型推理授权。

## Phase 1.1 增量验证

在仓库根目录运行 `python3 -B check_phase11.py` 核对[阶段性结果](PHASE1_1.md)。在完成下方第 2 节的工具和依赖准备后，从 phase1_4models 目录加载 `source env.sh`，再运行 `python -m unittest -v test_phase test_p11 cpu_docker.vm.test_vm cpu_docker.vm.test_metadata`。在新建、无真实授权的副本内执行负对照。新一轮的[虚拟机流程](../phase1_4models/cpu_docker/vm/README.md)需另行准备私有运行环境。

## 1. 只核对已发布数据

```bash
python3 -B check_public.py
```

需要 Python 3.10+，启用断言。该检查核对计划和摘要间的一致性，不会下载任务、启动 Docker 或调用任何模型。公开快照包含从上游裁判记录提取的必要字段、文件摘要及失败分类。它无法代替从原始输入重新执行 EDA 流程。

## 2. 准备固定检出和离线测试

Linux amd64。需要 Bash、Python 3、Git、curl、unzip、Bubblewrap、允许使用的用户及挂载命名空间。安装步骤访问 GitHub 与 Python 软件仓库。setup.sh 在项目内获取固定工具和依赖，稀疏检出 IC-Atlas 适配器与四个开发工程。请勿把含有裁判与参考解的目录暴露给求解客户端。

```bash
cd phase1_4models
bash setup.sh
source env.sh
python -m unittest -v test_phase
python manage.py compile
python dry_trial.py
bash guardcheck.sh
```

测试使用脱敏的客户端协议记录，检查清单、路由、证据、恢复和零分判定等逻辑。dry_trial.py 在进入实际求解前截断。guardcheck.sh 用缺少授权的负例测试拦截，仅在没有本地授权文件的工作区使用。公开快照不提供受测模型授权或推理凭据。

## 3. 独立 CPU Docker 校准

仅适用于可信离线程序。原运行环境使用 Ubuntu 22.04 amd64、GCC、make、flex、bison、APT、dpkg-deb、GnuPG、gpgv、e2fsprogs、flock、tar、xz、可执行的本地临时分区和足够的本地磁盘。内核构建会并行编译，按实测机器资源规划。客体分配 16 vCPU 和 34 GiB 内存，并使用 64 GiB XFS 稀疏盘、系统盘、输入盘与结果盘。预构建还需要临时副本。

```bash
cd phase1_4models
source env.sh
python registry.py
python layers.py
cd cpu_docker
bash build.sh
bash tiny.sh
bash run.sh smoke
bash run.sh bridge
bash run.sh gcd
bash run.sh rest
```

先完成第 2 节安装。registry.py 与 layers.py 从公开镜像仓库获取按摘要固定的 ORFS 索引、amd64 配置和 24 个镜像层。build.sh 在项目目录准备用户态 Linux 内核、Docker Engine 和插件。tiny.sh 覆盖构建、启动、断网和限额。smoke 检查完整工具镜像，bridge 使用合成任务。正式对照由 gcd 与 rest 两次命令依次执行。

运行结束后，控制台给出新建的 `results/` 批次路径。每批会自动检查导出文件和上游裁判记录，可用以下命令再次核对两批结果。请使用实际输出的两个路径。

```bash
cd phase1_4models
source env.sh
cd cpu_docker
python verify.py --require all results/GCD_BATCH results/REST_BATCH
```

每次运行生成独立容器和试验名。CPU 客体没有外网或宿主 Docker socket。UML 多核模式仅限可信用户空间，详见 [Linux 7.4 的 seccomp 启动说明](https://github.com/torvalds/linux/blob/v7.4/arch/um/os-Linux/start_up.c)。脚本不会为宿主机安装常驻 Docker 服务。实际复现了同机独立目录的内核与小容器重建，尚未验证另一台机器的完整部署。

## 4. 公开版与本地实验工作区的区别

- 公开的 plan.py 校验四题输入摘要、A/B 附录和 96 槽位。完整的候选分配表与其他题目留在本地。公开清单与本地排期的 SHA-256 一致，为 `b8c3f28d771c88b524939a3b3f35c101e5f52bf84d6614c232ff437d5b2cdf15`。
- `published/fixtures/` 仅含筛选过的目录字段、模拟协议结果和工具摘要。模型调用 ID 均待真实探针确认。Qwen 只读接口通过 `QWEN_MODEL_DIR` 选择本地目录，未启用训练。
- `published/docker.csv` 移除了容器实例 ID 与本机原始文件位置。`cpu_docker/verify.py` 通过 `published/supplemental_odb.csv` 核对历史制品摘要。它会检查新运行生成的原始记录和独立判分结果。
- `report.py` 和 `recount.py` 处理当前工作区 `raw/` 中的运行数据。它们不会把发布的历史对照当成当前机器的校准授权。公开快照使用第 1 节命令核对。
- 接入脚本保留单独的客户端、模型和授权检查，使用可配置的本地路径。没有任何真实推理命令包含在复现步骤中。
