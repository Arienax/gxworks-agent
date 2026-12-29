# GX Works2 与 GX Works3 的工程请求恢复

首次提交前，客户端为本次操作生成一个非空的 `request_key`，最长 128 个字符。断线后可凭它查询结果，即使客户端没收到首次响应、没有任务编号也能查询。省略此参数时沿用原调用方式。

找回版本或文件后，按[工程交付判定](engineering-delivery.md)核对保存、原生编译、冷重开与指定场景的结果。

```mermaid
flowchart TD
    A["客户端保存 request_key"] --> B{"按平台、工作区、调用方查找请求"}
    B -->|已有记录| C{"操作及参数一致？"}
    C -->|是| D["取原回执或报告当前状态"]
    C -->|否| E["报告冲突和变更字段"]
    B -->|首次提交| F{"登记请求并按平台执行"}
    F --> G["GX Works2 · 选定工程与版本"]
    G --> H["创建提案，按现有权限保存或执行"]
    H --> I["提案、执行任务及保存版本"]
    I --> J["get_operation_status"]
    F --> K["GX Works3 · 保存输入副本"]
    K --> L["编译、冷重开及发布新文件"]
    L --> M["编译回执及输出路径"]
    M --> N["get_gx3_compile_status"]
    J --> P["返回各阶段已有结果，缺少完成证据时保留待核实状态"]
    N --> P
```

| 操作 | 提交入口 | 重连查询 |
|---|---|---|
| GX2 保存或修改工程 | MCP `local`、`service` 或工作台 Agent API | 选择原工程，调用 `get_operation_status` |
| GX2 请求原生导入或工程操作 | 同上，沿用现有审批设置 | 同上，可查看提案及已有执行结果 |
| GX3 编译并发布文件 | 本地 MCP 的 `compile_gx3_project`，提供 `save_output_path` | 调用 `get_gx3_compile_status`，无需选择工程。详见 [GX3 编译示例](gx3-compile-requests.md) |

## GX2 提交和查询

下列工具可以在原有参数中加入 `request_key`。

| 用途 | 工具 |
|---|---|
| Ladder 生成与修改 | `create_program_candidate`、`patch_program` |
| ST、FBD、SFC 候选 | `create_st_candidate`、`create_fbd_candidate`、`create_sfc_candidate` |
| GXW 工程编辑 | `edit_gxw_project` |
| 原生操作 | `import_current_program_to_gxworks2`、`execute_native_engineering` |

例如，在已选定工程的客户端中，为准备好的修改增加标识。下面的 `call_tool` 表示客户端现有的 MCP 调用方法。

```python
key = "line-a-edit-001"
call_tool("patch_program", {"request_key": key, "patch": patch})

# 断线后选回原工程，可单独执行这一行
call_tool("get_operation_status", {"request_key": key})
```

通过工作台 Agent API 调用时，`request_key` 放在 `arguments` 内。每次连接可使用新的 `call_id`。查询时在 `request_key`、`proposal_id` 和 `execution_job_id` 中任选一项。

成功响应的 `data.request` 包含 `task_id`、`state`、`base_version_id` 和 `replayed`。按原参数重发时返回首次调用的结果。操作员随后批准或拒绝了提案时，用 `get_operation_status` 查看最新进度。提高新会话的权限不会自动批准旧请求。

| `request.state` | 如何解读 |
|---|---|
| `pending` | 提案待确认。按原审批流程处理 |
| `submitted`、`dispatched` | 已提交执行任务或正在处理。查询已有的 `proposal_id`、`execution_job_id` 和进度 |
| `completed` | 该次保存或操作已完成。查看 `version_id` 或 `execution_result` |
| `failed` | 查看错误、提案状态或执行结果，确认失败或拒绝原因 |
| `outcome_unknown` | 调用中断且结果待核实。检查版本和原生执行情况，系统不会自动重新执行 |

保存的版本可能含有诊断。查询时按版本实际记录返回 `validation.gx_compile`、`validation.native_save`、`validation.cold_reopen` 和 `activation_blocked`。例如 `gx_compile` 为 `not_run` 表示未执行原生编译。行为测试和仿真需要各自的结果。

## GX2 梯形图候选的运动诊断

FX3U 和 FX3UC 的单指令检查读取指令注册表中已核实的脉冲、方向和频率操作数。新建与局部编辑都按合并后的梯形图定位。Python Core 候选返回 `diagnostics.motion_diagnostics`，完整校验返回 `motion_diagnostics`。Web 版本记录使用 `validation.motion_diagnostics`，本地复审的 `motion` 条目保留原始 `motion_diagnostic`。

给模型的生成回执仅转发确定错误。通过 MCP 主动查询 `get_diagnostics`、`validate_current_program` 或 `validate_project` 可在 `data.motion_diagnostics` 读取三类结果。候选用 `branches` 下的操作数路径，离线 GXW 回读使用保存后的 `ordered_instructions` 路径和记录序号。共享型号菜单 `FX3U/FX3UC` 优先使用该版本已确认的型号。具体型号缺省时，两个型号都能确定的冲突仍会报错，结论有差异时才需要核对型号。

| `severity` | 处理方式 |
|---|---|
| `error` | 按 `path`、`rung_id`、`opcode` 和 `operands` 定位确定冲突。可请求局部修正或保存禁止激活的诊断草稿 |
| `warning` | 硬件声明存在矛盾，依据 `conditions` 核对配置 |
| `unverified` | `missing_fields` 列出影响判定的资料。保留用户的程序和配置，不因缺项请求修复 |

`generation_structural` 的 `structural_checks_passed` 表示结构检查结果。仅缺运动硬件资料时，候选仍可保存，完整校验返回 `valid=false`、`status=unverified`。普通网络补丁保留这份校验结果和缺失字段。确定错误、不可用的目标型号或其他未验证项仍会阻止补丁。原生编译和行为验证有独立的结果。

`HardwareProfileV1.modules_state` 记录未填或待定（`unknown`）、确认无模块（`none`）或已填写模块清单（`configured`）。新的模块参数可明确提交空列表。旧快照的裸 `modules: []` 无法证明用户确认过无模块，保留未知。“无（仅主机）”和“无特殊模块”都表示无模块。“无高速输出适配器”单独记作 `pulse_adapter_absent=true`，其他模块仍按实际填写内容处理。

适配器型号与数量分开核对。仅填写一个型号无法确定块数。多条独立安装记录会合计并与明确填写的总数核对。选了型号但数量为零表示未安装。已安装清单列有该适配器却填写零块、清单数量与总数不符或同时声明无模块和已装适配器时，两个型号都会报告配置矛盾。检查不会增补模块或改写配置。

两款 CPU 的 PLSY、PLSR 及其双字形式均使用 Y0 或 Y1，见 [JY997D16601-R 第 377–378 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16601/jy997d16601r.pdf#page=377)和[第 385–386 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16601/jy997d16601r.pdf#page=385)。DRVI、DRVA 及其双字形式的主机晶体管脉冲端子为 Y0–Y2。FX3U 可接 FX3U-2HSY-ADP，第二块适配器提供 Y2、Y3 高速输出，FX3UC 不能接该适配器。见 [JY997D16801-K 第 166–167 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16801/jy997d16801k.pdf#page=166)和[第 171 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16801/jy997d16801k.pdf#page=171)。

方向操作数 D2 可使用 Y、M、S 或 D 寄存器的指定位（如 `D0.1`）。X 输入、整个 D 字和脉冲端子自身均不能作为方向输出。主机路径允许不冲突的 Y 点，方向信号需要实际的晶体管输出。M、S 和 D 位是合法的软件目的地，单凭操作数无法核实物理接线，记录为 `unverified`。未提供映射时列出 `motion_wiring_mapping`，已有映射时仍需核对实际接线。见 [JY997D16801-K 第 143–144 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16801/jy997d16801k.pdf#page=143)和[第 187–188 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16801/jy997d16801k.pdf#page=187)。

确认走 FX3U-2HSY-ADP 时，按手册配对 Y0→Y4、Y1→Y5、Y2→Y6、Y3→Y7。以晶体管主机的 Y2、100 kHz、方向 Y10 为例，装一块时 Y2 走主机，装两块时 Y2 走适配器且方向必须为 Y6。块数未定时提示补充 `positioning_module_quantity`。

常数频率按指令和输出路径核对。PLSY 从 1 Hz 起，PLSR、DRVI、DRVA 及 [ZRN 的回零与爬行速度](https://dl.mitsubishielectric.com/dl/fa/document/manual/plc_fx/jy997d16801/jy997d16801k.pdf#page=154)从 10 Hz 起，16 位上限为 32,767 Hz。PLSV 允许 −32,768 至 −1 Hz 和 1 至 32,767 Hz。已登记的双字形式按主机 100 kHz 或适配器 200 kHz 核对上限，DPLSV 可正反向运行，频率不含零。脉冲数和位移有各自的规则，寄存器运行值不能由静态检查确定。

## 重试边界

- 重发时使用原来的接入方式、工程、版本选择、变更范围和参数。首次使用活动版本时，重发仍省略显式版本，即使保存已推进活动版本也能找回原操作。同一标识换参数会返回 `GX2_REQUEST_CONFLICT` 和 `changed_fields`。
- 正在执行时，重复提交可能收到 `GX2_REQUEST_IN_PROGRESS`。原始调用回执不完整时，先用 `get_operation_status` 查提案和版本。能找到已保存版本时可直接继续，无法确认时不要盲目换标识重提。
- 保持相同工作区、应用状态目录和本机用户。多个客户端可用 `GXWORKS_MCP_CALLER_SCOPE` 区分请求，重连时保持原值。GX2 和 GX3 分开存储。查不到请求时，先核对这些设置以及 GX2 的工程选择。
- GX2 的 `gx2_operation_requests` 索引关联原调用、提案和任务记录。GX3 的 `gx3_compile_requests` 另存编译输入副本。删除这些本地状态会影响查询与防重复执行。
