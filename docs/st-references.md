# GX2 与 GX3 的 ST 引用和编辑影响

从一次变量读写可以查到两件事。第一件是它绑定到哪条声明，第二件是能否由声明确定软元件。局部变量可以有明确的类型和声明，同时没有已知地址。

| 来源 | 选择方式 | 查询和编辑结果 |
|---|---|---|
| GX2 的 ST Program、FB、FUNCTION | 用 `program` 指定 GXW 中的逻辑来源名 | `read_st_project` 传 `include_references=true`，读取 `references.items`。每页 32 条，用 `reference_offset` 翻页。离线修改见对应的 `source_checks[].reference_impact` |
| GX3 ST 与梯形图中的 Inline ST | 用 `source` 指定 POU、成员或清单中的 `source_id`。Inline ST 选择所属梯形图 | `read_gx3_source` 查看块内引用和静态诊断，`trace_gx3_device` 追踪已确定的地址。修改结果见 `edit_gx3_project` 的 `static_checks[].reference_impact` |

对已有 GX3 工程调用 `validate_gx3_st` 时一并传入 `path` 或 `gx3_ref`。同语言有多个候选时选择 `source`。续读同一段源码的引用时，将 `item_offset` 和 `next_detail_offset` 分别传给 `read_gx3_source` 的 `offset` 和 `detail_offset`。只拿到一段 GX2 源码时，仍可查询源码内声明和直接地址，结果不借用另一个版本的标签。

## 读懂返回值

- `binding.status` 为 `bound`、`ambiguous` 或 `unverified`。声明来源包括作用域、可用的表名或组 ID、行号或声明跨度。重名时用 `candidates` 查看冲突来源。GX2 按工程的 `global_variable_hiding` 选项决定是否允许局部遮蔽。GX3 按所属程序选择局部标签，局部声明没有地址时也不会借用同名全局地址。
- `address_status` 描述静态地址映射。只有能确定地址时才返回 `device`。CPU 指令形式单独看 `cpu_form`，例如 `OUTHS` 在 FX5U 和 R04CPU 上的检查结果不同。调用实参方向无法确定时保留 `unknown`。
- `offset` 与 `end_offset` 按原文字符计数，从 0 开始，结束位置不包含在内。`line` 和 `column` 从 1 开始。能对应到具体引用的诊断会带上绑定和建议检查的范围 `repair_scope`。GX2 的 `ST_DECLARATION_BINDING` 可指出编辑前使用的表和改绑后的声明。
- `reference_impact` 比较同一个程序或块修改前后的读写对象。相同对象的重复读写只计一次，读写兼有的对象分开计入两类。用 `added_count`、`removed_count` 和 `truncated` 判断展示是否完整。出现未确定引用时标记 `partial`，无法解析或 GX3 同批声明仍待导入时标记 `unverified`。这项比较不能判断赋值常量或执行条件变化带来的行为差异。

## 实现位置

[STAnalysis](../src/plc/st_references.py) 持有当前源码、CPU、语法树及作用域。[Symbols](../src/plc/st_semantics.py) 按作用域解析声明。[GXW 离线编辑](../src/gxw/offline_authoring.py) 分别使用原工程和候选声明，检查是否改绑。[GX3 快照](../src/gx3/st_context.py) 按成员、语言和块复用解析结果。静态检查、原生编译、冷重开和仿真结果分别记录。
