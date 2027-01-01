# Phase 2B.0R · 五组训练核心的 CPU 测试

这里提供 v3.3 的选点、组批、更新与重放代码，附带合成输入。真实 H100 实验及未执行的对照见[研究报告](../docs/PHASE2B_0R.md)。本目录不启动 GPU 作业，不调用外部教师。

## 复核公开表格

在仓库根目录使用 Python 3 标准库执行下列命令。

```bash
python3 -B check_phase2b_0r.py
```

## 运行训练核心测试

测试环境为 Python 3.12、PyTorch 2.10.0 CPU 和 NumPy。先进入已安装这些依赖的环境，再从仓库根目录运行。

```bash
cd phase2b_0r
export CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -B -m unittest discover -v
python -B -m trainer.demo
```

27 项测试覆盖分层选点、轨迹封存、合格位置分配、失败回填、组批、优化器恢复和开关重放。演示用微型张量给 A–E 各做一次更新，独立等量部分只核计数。输出中的 `synthetic` 为真，`real_training` 和 `qualification` 均为假。

| 入口 | 用途 |
|---|---|
| [selector/choice.py](selector/choice.py) | 确定分层随机次序，按当前状态给出关键选点 |
| [selector/trajectory.py](selector/trajectory.py) | 记录和封存 B 组轨迹，失败时回填普通监督 |
| [trainer/alloc.py](trainer/alloc.py) | 分配两槽目标位置并核对等量限制 |
| [trainer/targets.py](trainer/targets.py) 和 [trainer/batch.py](trainer/batch.py) | 校验动作和监督掩码，组装固定 1,024 位的步骤 |
| [trainer/step.py](trainer/step.py) | 计算更新并重放候选监督的开启、重复、关闭三种条件 |
| [offline_reference.py](offline_reference.py) | 用有理数和独立顺序检查替代测试对私有任务包的依赖 |

公开测试使用合成回调。原始现场、教师回复、模型和适配器、盲题、账户及调度服务均不随代码发布。
