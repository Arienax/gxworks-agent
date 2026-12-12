# 来源与维护

本技能随 GXWorks Agent 源码提供。可用工具和参数以当前连接服务公布的工具列表和 schema 为准。

## 按问题查源码

| 入口 | 负责内容 |
| --- | --- |
| `src/agent_runtime/tool_policy.py`, `tool_catalog.py`, `engineering_schema.py` | 共享工具集合、描述、参数合同。 |
| `src/application/engineering_session.py` | local 会话扩展、选择版本、提案与共享保存。 |
| `src/application/cam_creation.py`、`src/plc/iut.py`、`src/gxw/pcw.py`、`src/gx3/motion.py` | PCW 和 GX3 共用坐标、求解、多表和轴参数处理。格式写入和示例见 `docs/pcw-creation.md`。 |
| `src/plc/motion_fields.py`、`src/plc/motion_positioning.py`、`src/plc/motion_settings.py` | 工程参数、定位和块启动编码、系统配置导入、同步绑定与引用检查。见 `docs/motion-project.md` 和 `docs/examples/motion-project.json`。 |
| `src/plc/motion_interpolation.py` | 配轴、插补数据、连续运动和跳转条件。方法与实例见 `docs/motion-positioning.md`、`docs/examples/motion-positioning.json` 和 `docs/examples/motion-positioning-rd.json`。 |
| `src/agent_runtime/bus_motion_tools.py`、`src/application/bus_motion.py`、`src/application/cam_adjustment.py` | 本地通信审计、以太网改写、凸轮诊断、采样限值与文件输出策略。约束搜索见 `src/plc/cam_sampling.py` 和 `docs/flying-shear-sampling.md`。 |
| `src/agent_runtime/live_editor_tools.py`, `src/gxworks2/live_st.py`, `src/gxworks2/live_ladder.py`, `src/gxworks3/live.py` | local 活动编辑器工具注册、GX Works2 ST/LD 与 GX Works3 ST 的读取、修改和回读合同。 |
| `src/integrations/mcp/server.py` | local/service/context 的 instructions 与权限边界。 |
| `src/application/design_session.py` | Design 草稿、修复、确认方案与 parameter_answers。 |
| `src/agent_runtime/specification_tools.py` | 规格读取、draft_revision、草稿修改和确认。 |
| `src/agent_runtime/generation_tools.py` | 语言/版本对应的生成输入、output_contract 和 review 合同。 |
| `src/application/read_delivery.py` | 文档分页、游标与引用交付。 |
| `src/shared/model_context.py` | 生成上下文中的手册引用与技术内容。 |
| `src/knowledge/manual_locator.py` | 三菱官方手册定位、匹配调试与原文核对指引。 |
| `src/plc/instruction_knowledge.py` | 指令族组合及编程通则的运行时读取。 |
| `src/application/source_plan.py` | 用户显式实现约束与实际源码映射检查。 |
| `src/application/gxw_delivery.py` | 四语言 GXW 优先交付、降级和原生结果。 |
| `src/application/gxw_files.py`, `src/gxw/offline_authoring.py` | 联合源码修改、完整列表/省略保留规则。 |
| `src/agent_runtime/program_tools.py`, `native_tools.py`, `inspection_tools.py` | Core 检查、原生计划、来源发现和模拟器观察。 |
| `src/model_runtime/provider.py`, `src/storage/config.py` | 内置模型请求、保存配置和 usage；不是 MCP 宿主模型配置。 |

## 维护规则

同步仓库 `skills/gxworks-mcp-router/` 与实际安装目录；仅修改文档不会重新加载 MCP 服务。新增或调整工具时从上述注册处核对，不在多份文件中复制完整 schema。`tool-names.txt` 为共享工具、local 扩展与 MCP 会话资料恢复工具名称的并集，实际连接仍可能是其中一部分。

`SKILL.md` 的 `mitsubishi-programming-system:start/end` 标记区块会被 `programming_system_prompt()` 直接放入内置生成模型的 system prompt。路由、架构和操作说明放在标记外。修改区块内文字会影响生成行为。

维护后检查 frontmatter、相对链接、工具注册名称，以及运行时是否仍能提取编程通则。文档更新无需运行整个 PLC 测试集，更不能因此默认启动原生 IDE 或模拟器。
