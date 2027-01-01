# Phase 2B v3.1 离线代码

[实验报告与适用范围](../docs/PHASE2B_V31.md) · [汇总数据](../docs/phase2b_v31/)

## 核对公开结果

仓库根目录的脚本只使用 Python 标准库。

```sh
python3 -B check_phase2b_v31.py
```

## 运行合成测试

测试使用 Linux、Python 3.12 和 CPU 版 PyTorch。以下命令从仓库根目录开始。安装步骤需要访问软件包源，测试本身不下载权重，不访问教师服务。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.10.0
python -m pip install -r phase2b_v31/requirements-cpu.txt
cd phase2b_v31
export CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
python -B -m unittest discover -s trainer -t . -v
python -B -m unittest discover -s audit -v
```

训练测试使用合成输入、小型随机模型与本地回调。数值复核测试构造已知更新，并检查篡改计数、梯度、张量和导出文件时能否拒绝。四臂矩阵测试只验证程序行为。本批没有执行正式四臂实验。

| 入口 | 可检查的行为 |
|---|---|
| [student.py](trainer/student.py) | 冻结主干、专家路由、LoRA 投影及学生推理 |
| [schedule.py](trainer/schedule.py)、[slots.py](trainer/slots.py) | SFT 位置分配和每步 1,024 个目标位置的组装 |
| [online.py](trainer/online.py)、[guard.py](trainer/guard.py) | 访问状态、选择现场、收集反馈的顺序与选点复算 |
| [live.py](trainer/live.py)、[post/](trainer/post/) | 开发阶段、后续训练计划、保存与恢复 |
| [matrix_check.py](trainer/matrix_check.py) | 四臂步数、策略连续性、请求去重和监督计数 |
| [audit/](audit/) | 热身与纯 SFT 回填更新的独立数值检查 |

## 公开版的边界

本目录提取了学生训练和检查逻辑。调度、选择复算和矩阵检查改用包内导入。真实运行需要调用方显式提供已验证的模型清单、校准顺序、数据和回调。测试使用临时目录，省略了原机器的固定 CPU 核号检查和依赖完整模型快照的模板测试。

公开版不含原始工程或样本、教师请求与回复、盲测材料、模型权重、适配器、平台控制程序、账号资料和运行归档。离线测试无法复现整批 H100 实验。
