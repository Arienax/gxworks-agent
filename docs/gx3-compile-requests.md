# GX3 编译请求与重连

两端共用请求标识与重试规则。GX2 用户可直接查看[双平台流程和 GX2 工程查询](engineering-requests.md)。

本地 MCP 的 `compile_gx3_project` 支持为一次编译保存输入副本和回执。调用仍同步等待编译、冷重开和文件发布。使用 `request_key` 时需要指定 `save_output_path`。省略 `request_key` 时沿用原来的单次调用方式，仍可执行不发布文件的隔离编译。

## 发起编译

需要一起验证行为时可传入 `scenarios`。原任务完成后，修复版可用 `recheck_of` 重新执行原场景。参见[两组场景与修复后复测示例](engineering-delivery.md#gx-works3)。

在首次调用前由客户端生成并保存请求标识。为每次新编译使用一个新值，最长 128 个字符。以下是传给 `compile_gx3_project` 的参数示例。

```json
{
  "request_key": "line-a-main-20261212-001",
  "path": "D:\\PLC\\LineA.gx3",
  "save_output_path": "D:\\PLC\\LineA.compiled.gx3",
  "check_program": true
}
```

也可以将 `path` 换成当前会话中的 `gx3_ref`。目标应为尚不存在的绝对路径。工具会返回 `request.task_id`、`request.state`、编译及冷重开结果。首次成功发布时还会返回当前会话可用的 `gx3_ref`。

## 连接中断后

在同一工作区和调用方下调用 `get_gx3_compile_status`，无需选择 Agent 工程、提供源文件或知道首次请求的任务 ID。

```json
{"request_key": "line-a-main-20261212-001"}
```

| `request.state` | 如何处理 |
|---|---|
| `accepted`、`dispatched`、`returned` | 已受理、已分派或原生调用已返回。等待最终回执，可继续查询 |
| `verifying` | 成品已发布，正在逐组执行场景。传 `scenario_id` 可读取已保存的观测 |
| `completed` | 当次编译、冷重开和文件发布成功。按 `result.engineering_delivery.goal_status` 判断包含行为要求的交付目标是否满足 |
| `failed` | 查看 `result.code`、各阶段结果或 `error`。修正后发起新请求 |
| `interrupted` | 在分派前中断。确认源文件和目标路径后使用新标识提交 |
| `outcome_unknown` | 已分派，但结果不完整。先核实目标文件与原生执行情况。同名文件存在不足以确认成功，系统不会自动再次编译 |

若返回 `GX3_REQUEST_NOT_FOUND`，先确认请求是否已被受理，以及工作区、状态目录和调用方是否一致。首次调用尚未写入受理记录时也可能暂时查不到。

按原参数重发 `compile_gx3_project` 可取回完成的回执，`request.replayed` 为 `true`。正在执行时会返回 `GX3_COMPILE_IN_PROGRESS`。更改输入选择、目标路径、超时或编译选项会返回 `GX3_REQUEST_CONFLICT`，`changed_fields` 列出差异。相同路径的源文件后来发生变化，原标识仍指向首次受理的任务。

历史回执中的 `gx3_ref` 为空。若要继续编辑或仿真，请用 `inspect_gx3_project` 重新读取输出路径，确认当前文件。编译回执记录的是发布当时的结果，仿真行为需要单独验证。

## 本地存储

请求按工作区和本机用户区分。同一用户下的多个 MCP 客户端可在启动服务时设置不同的 `GXWORKS_MCP_CALLER_SCOPE`，重连时保持原值。这是命名空间设置，同一系统用户下的客户端仍共享文件访问权限。

带标识的请求在本机应用状态目录的 `gx3_compile_requests` 下保留输入工程副本、调用参数和回执。目录包含工程源码，应按原工程的访问要求管理。当前不会自动清理，删除请求记录会失去原请求的查询与去重能力。
