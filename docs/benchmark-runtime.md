# 对照 DSH 与 Python 工作流的梯形图生成结果

`scripts/benchmark_runtime.py` 通过工作台的 `direct_generation` 任务提交完整需求，按保存版本回放独立用例。每次执行都有自己的工程、工作区和会话。

| `--runtime` | 谁编排生成步骤 |
|---|---|
| `dsh`（默认） | DeepSeek Harness 调用工作台工具完成生成和修改 |
| `python_workflow` | 工作台的 Python 代码组织模型请求、候选检查和修复 |
| `both` | 以上两条路径用相同的题目和模型配置，按题串行运行 |

工作台环境变量 `GXWORKS_GENERATION_RUNTIME` 可选 `dsh` 或 `python_workflow`。旧配置和评测命令中的 `legacy` 仍可使用，新的工作台事件和评测结果统一写作 `python_workflow`。

## 查看任务

在仓库根目录使用已安装工作台依赖的 Python。先设置知识模式。切换模式时启动新的进程，并给结果指定不同目录。

```powershell
$env:GXW2_KNOWLEDGE_MODE = 'references_only'
python scripts/benchmark_runtime.py --runtime both
```

默认命令检查题目并列出计划，不读取模型密钥，不发送模型请求。[内置题目](../scripts/runtime_cases.json)涵盖触点跟随、自保持与停止优先、互斥和数值边界。两个运行时各执行四题，共八项任务。

## 运行模型评测

`--live` 会使用指定的已保存模型配置，可能产生费用。工作台沿用正常的工程交付流程，本机原生编译能力可用时可能调用 GX Works2。DSH 需要工作台的 DSH 运行环境。使用仓库外的新目录保存评测数据，包含工程、生成内容和模型调用记录。以下命令中的配置 ID 需要替换为本机的实际值。

```powershell
python scripts/benchmark_runtime.py --runtime both --live --profile-id '<profile-id>' --output 'D:\gxworks-evaluations\direct-01'
```

可以指定 `--repeats 2` 或 `--cases <题目文件>`。`benchmark_user_path.py` 和 `benchmark_direct_generation.py` 实验继续默认走 Python 工作流。后者的 `direct`、`legacy` 分组代表生成步骤，与这里选择的执行器是两个独立维度。

## 编写题目

输入 JSON 的顶层为 `cases` 数组。每题使用唯一的 `case_id`、具体型号 `plc_model` 和完整需求 `initial_request`。两类用例都使用现有的扫描周期、输入和预期输出格式。

- 可选的 `acceptance_cases` 会随工程交给生成流程。模型可看到这些要求，工作台可根据反例请求修复。
- 必填的 `held_out_cases` 由评测程序保管，任务结束后才对保存的程序判分。模型输入和工程验收文件均不包含这组数据。设计题目时应将参考程序和隐藏期望留在题库侧。

当前评测针对一次直接生成任务。若模型要求补充输入，则记录 `needs_input`，评测程序不会代用户作答。

## 阅读结果

`suite.json` 保存本次选题与配置标识。各子目录的 `jobs/` 保留工作台事件和回放结果，`assessment.json` 给出单次判分。`summary.json` 汇总各组的任务总数、结果分布、首次通过率、最终通过率和模型调用数。

| 字段 | 含义 |
|---|---|
| `requested_runtime` / `runtime` | 请求的执行器和工作台实际分派的执行器。分派前失败时实际值可为空 |
| `project_id` / `version_id` | 被评估的工程与版本。不同工程的版本号可相同 |
| `first_candidate` | 首次提交被拒绝、保存为诊断版本或独立回放的结果。缺少对应程序时不套用后续版本成绩 |
| `repair_attempts` | DSH 统计拒绝或诊断保存之后的重新提交，已拦截的重复无效提交不增加次数。Python 工作流沿用生成流程报告的修复次数，含格式或决策修复。两者的修复粒度有差异 |
| `native_compile` | 已保存版本的原生编译状态。未运行、无记录和编译通过分开保留 |
| `engineering_delivery` | [本次交付判定](engineering-delivery.md)。保存版本成功时仍须检查独立回放 `checks.held_out` 与 `goal_status` |
| `held_out_behavior` / `behavior_detail` | 最终保存版本的独立回放结论，以及反例的步骤时间、地址、期望值和实际值或未验证原因 |
| `job_ms` / `model_calls` / `tokens` | 从提交到工作台任务结束的耗时、观测到的模型请求数、供应商用量。缺失用量保留为空 |

首次通过率按一次提交且未进入修复、成功交付并通过隐藏用例的任务计算。最终通过率另外计入修复后通过和其他多次提交后通过的任务。两项都以该组所有任务为分母。失败、追问、未验证、诊断版本和执行器不符都保留在结果中。

回放使用保存的梯形图和题目指定的有限输入序列。通过代表这些用例在离线扫描模型中满足预期。原生编译、Simulator 和设备行为需要各自的执行结果。
