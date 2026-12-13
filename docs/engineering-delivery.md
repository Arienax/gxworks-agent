# GX Works2 与 GX Works3 的交付判定

一次调用可以执行完毕、保存成功，同时有一条行为断言失败。先从[工程请求回执](engineering-requests.md)确认执行进度，再看 `engineering_delivery`，即可知道交付的是哪一版工程、要求哪些检查、哪些已完成。

| 读取字段 | 回答的问题 |
| --- | --- |
| `request.state` 或任务状态 | 操作是否执行完毕，是否需要先核实中断结果 |
| `artifact` | 本次检查针对哪个工程版本或发布文件，来源是什么 |
| `checks.save` | 是否已保存版本或发布文件 |
| `required_checks`、`checks` | 哪些检查是本次目标所需，每项得到什么结果 |
| `goal_status` | 全部必需项是否满足。分别报告 `passed`、`failed`、`blocked`、`unverified`、`pending`、`running` |
| `scenarios` | 每组的标识、修订、执行环境和结果。断言失败时查看 `failure` |

没有执行记录的检查显示为 `not_run`。缺少必需结果时目标为 `unverified`，执行环境或证据异常时为 `blocked`。已确认的失败优先保留在总判定中，各组仍列出各自的中断或失败原因。离线保存可以只要求 `save`。现有工程验收分层、静态诊断和原生工具回执仍分别保留。

## GX Works2

选择工程后，用 `get_operation_status` 查询保存的版本。也可以把 `version_id` 换成一个已关联该版本的 `request_key`、`proposal_id` 或 `execution_job_id`。下面的 ID 需换成实际记录。

```json
{
  "version_id": "v0002",
  "required_checks": ["compile", "native_save", "cold_reopen", "simulator2"],
  "run_ids": ["run-start", "run-stop"]
}
```

- 使用工作台对启用的梯形图版本执行已批准的测试，拿到运行记录。查询本身不会批准提案或启动 Simulator2。
- `save` 表示已保存工程版本，`native_save` 表示原生保存。编译、原生保存、冷重开分开判断。
- `scenarios` 核对所选测试的断言和不变量，逐项显示执行后端。要求实际 Simulator2 执行时选 `simulator2`，内存测试和只读波形无法满足这一项。
- 省略 `run_ids` 时，每个测试套件修订取本版本最近一次结果。提供 `run_ids` 时逐条核对，禁止混用不同版本。省略 `required_checks` 时，默认要求保存，已有测试记录时也计入用例结果。明确只要求离线保存时传 `["save"]`，无需传运行标识。
- 新版本即使程序内容相同也须重新测试。核对失败步骤的 `step_id`、`at_ms`、`expected`、`actual` 和 `writers`，再按 `run_id` 打开原回放。

工作台的工程交付摘要和下载的 Markdown 展示同一判定。HTTP 接口 `GET /api/projects/{project_id}/versions/{version_id}/delivery` 支持重复的查询参数，如 `?required_checks=compile&required_checks=simulator2&run_ids=run-start&run_ids=run-stop`。[自动化评测](benchmark-runtime.md)把独立回放单列为 `held_out`，保留首轮、修复后和最终保存版本的结果。

## GX Works3

`compile_gx3_project` 在未指定 `save_output_path` 时可执行隔离编译，此时 `checks.save` 为 `not_requested`，没有成品标识。需要验证行为时，在本地 MCP 传入新输出路径、请求标识和明确的场景。示例假设工程将 X0 的状态传递给 Y3，实际使用时请根据目标程序调整地址、等待时间和期望值。

```json
{
  "request_key": "sequence-v1",
  "path": "D:\\PLC\\Sequence.edited.gx3",
  "save_output_path": "D:\\PLC\\Sequence.v1.gx3",
  "scenarios": [
    {
      "id": "start",
      "steps": [
        {"label": "启动", "writes": {"X0": 1}, "reads": ["Y3"], "expect": {"Y3": 1}}
      ]
    },
    {
      "id": "restart",
      "steps": [
        {"label": "初始", "writes": {"X0": 0}, "reads": ["Y3"], "expect": {"Y3": 0}},
        {"label": "启动", "writes": {"X0": 1}, "reads": ["Y3"], "expect": {"Y3": 1}},
        {"label": "停止", "writes": {"X0": 0}, "reads": ["Y3"], "expect": {"Y3": 0}},
        {"label": "再次启动", "writes": {"X0": 1}, "reads": ["Y3"], "expect": {"Y3": 1}}
      ]
    }
  ]
}
```

每次可提交 1 至 8 组，每组 1 至 32 步、至少一项 `expect`，场景 ID 各不相同。步骤规则与 `run_gx3_simulator_scenario` 一致。先检查全部场景，再编译、冷重开、发布。每一组使用同一份成品内容，分别启动独立的 Simulator3 会话，按顺序执行。每组的 `timeout` 默认 180 秒，可设 15 至 300 秒。省略场景参数时不会启动仿真。

在同一工作区和调用方下用 `get_gx3_compile_status` 查询。省略 `scenario_id` 时返回汇总，指定后同时返回 `scenario.plan` 和 `scenario.observation`。处理较大的回执时，若首个编译响应标明 `scenario_details_truncated`，请用此查询读取完整记录。

```json
{"request_key": "sequence-v1", "scenario_id": "restart"}
```

如果第二组第 4 步不符，`result.engineering_delivery.scenarios[1].failure` 会给出 `step_number=4`、`step_index=3`、地址、期望值、实际值及可定位的写入位置。第一组仍可用 `scenario_id=start` 查询。覆盖统计用于发现缺少激励或观测的地址。行为通过需要实际断言成立。

超时、未启动、无法确认仿真已停止或观测不完整会阻止后续组执行。查看 `reason` 和原始回执。进程中断时按[请求恢复说明](gx3-compile-requests.md)核实，查询和重发不会再次执行。只有可定位的断言失败才提供代码修复线索，`repair_allowed` 不会授权工具自行改写工程。修改前先核对需求、测试条件和允许编辑的范围。

修复并另存工程后，用新标识和新输出路径调用 `compile_gx3_project`。以下请求从相同 CPU 的原任务复制全部场景定义，再次编译、冷重开并执行每一组。原任务的读数和结论保持不变。若要改变测试条件，请在新请求中传入新的 `scenarios`，与 `recheck_of` 二选一。

```json
{
  "request_key": "sequence-v2",
  "recheck_of": "sequence-v1",
  "path": "D:\\PLC\\Sequence.repaired.gx3",
  "save_output_path": "D:\\PLC\\Sequence.v2.gx3"
}
```
