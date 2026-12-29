# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Public tool declarations grouped by their stable capabilities."""
from __future__ import annotations
from itertools import chain
from agent_runtime.tool_policy import REQUEST_KEY_SCHEMA, SAFE_TOOL_NAMES
from agent_runtime.tool_registry import ToolDefinition
from application.candidate_edits import REPAIR_GUIDANCE
from knowledge.manual_locator import PDF_READ_GUIDANCE
from simulator.io_example import IO_EXAMPLE_SCHEMA
from agent_runtime.engineering_schema import (
    _engineering_object,
    _engineering_native_schema,
    _engineering_st_schema,
    _engineering_fbd_schema,
    _engineering_declaration_edits,
    _sfc_child_edit_schema,
    _source_instruction_edit_schema,
    _gxw_edit_schema,
)
from agent_runtime.program_tools import (
    _get_operation_status,
    _get_native_engineering_session,
    _pause_native_engineering_session,
    _get_current_project,
    _get_current_program_info,
    _validate_current_program,
    _read_network,
    _get_diagnostics,
    _validate_project,
    _compile_project,
)
from agent_runtime.manual_tools import (
    _read_official_manual_pages,
    _search_plc_manual,
)
from agent_runtime.native_tools import (
    _inspect_native_environment,
    _configure_native_environment,
    _request_native_engineering,
    _request_gxworks2_import,
    _get_fbd_catalog,
    _read_fbd_project,
    _read_fbd_libraries,
    _read_fbd_definition,
    _read_sfc_project,
    _create_sfc_candidate,
    _read_st_project,
    _create_st_candidate,
)


_EMPTY_OBJECT_SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def project_definitions(generation):
    yield ToolDefinition(
        "get_current_project",
        "查询 Agent 工程选择状态。已选工程的版本、仿真或交付结果直接用 get_operation_status。"
        "未选中时正常返回 selection_status=none 和发现入口，不代表 GX Works2 没有打开工程。",
        _EMPTY_OBJECT_SCHEMA,
        _get_current_project,
    )
    yield ToolDefinition('get_operation_status',
    '直接核对已选 GX2 工程的版本、仿真结果或操作回执。给出 version_id 时无需先查询工程列表或选择状态。'
    '用 request_key、proposal_id 或 execution_job_id 找回原回执，或用 version_id 汇总该版本交付证据。'
    '可指定 run_ids 和 required_checks。要求 Simulator2 实际执行时使用 simulator2，内存测试不能满足此项。查询不会执行编译、仿真或审批。',
    {'type': 'object', 'properties': {
        'request_key': REQUEST_KEY_SCHEMA,
        'version_id': {'type': 'string', 'minLength': 1, 'maxLength': 128},
        'run_ids': {'type': 'array', 'minItems': 1, 'uniqueItems': True,
                    'items': {'type': 'string', 'minLength': 1, 'maxLength': 128}},
        'required_checks': {'type': 'array', 'minItems': 1, 'uniqueItems': True,
                            'items': {'type': 'string', 'enum': ['save', 'compile', 'native_save', 'cold_reopen',
                                                                 'scenarios', 'simulator2']}},
        'proposal_id': {'type': 'string', 'minLength': 1, 'maxLength': 128,
                        'pattern': r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}'},
        'execution_job_id': {'type': 'string', 'minLength': 1, 'maxLength': 128,
                             'pattern': r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}'}},
        'oneOf': [{'required': [key]} for key in ('request_key', 'proposal_id', 'execution_job_id', 'version_id')],
        'additionalProperties': False}, _get_operation_status)
    yield ToolDefinition('get_native_engineering_session',
    '读取选定工程的持续原生会话、当前确认修订、未保存状态和真实执行回执；省略 session_id 时查询该工程唯一的活动会话，不操作原生页面。',
    _engineering_object({'session_id': {'type': 'string', 'pattern': r'^[a-f0-9]{32}$'}}),
    _get_native_engineering_session)
    yield ToolDefinition('pause_native_engineering_session',
    '请求持续原生会话在当前操作完成并核对后暂停；不打断已发出的原生修改。恢复和单步通过既有 execute_native_engineering 的已审批 continue 请求完成。',
    _engineering_object({'session_id': {'type': 'string', 'pattern': r'^[a-f0-9]{32}$'}}, ['session_id']),
    _pause_native_engineering_session)


def program_definitions(generation):
    yield ToolDefinition(
        "get_current_program_info",
        "读取保存版本或 source_ref 分析快照的程序摘要、Network、覆盖和来源；不读取实时值，不把快照认作可编辑版本。",
        _EMPTY_OBJECT_SCHEMA,
        _get_current_program_info,
    )
    yield ToolDefinition(
        "read_network",
        "按稳定 Network ID 读取当前程序中的一个完整网络。",
        {
            "type": "object",
            "properties": {
                "network_id": {
                    "type": "string",
                    "description": "例如 N0001。",
                    "minLength": 2,
                    "maxLength": 32,
                }
            },
            "required": ["network_id"],
            "additionalProperties": False,
        },
        _read_network,
    )
    yield ToolDefinition(
        "search_plc_manual",
        "查询三菱 PLC 指令、软元件或错误码时优先调用。按实际 CPU 和语言提供三菱官方在线 PDF 下载直链、章节与页码定位，"
        "定位不依赖本地 RAG 或 web_search。"
        + PDF_READ_GUIDANCE
        + "仅抽取 pdf_pages 指定的页面核对原文与图示。已知的基础 Ladder 指令形式可在 instruction_forms 中返回。",
        {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "要检索的 PLC 指令、软元件、错误码或问题。",
                    "minLength": 1,
                    "maxLength": 500,
                },
                "top_k": {
                    "type": "integer",
                    "description": "返回的手册定位条数上限，1 到 8。",
                    "minimum": 1,
                    "maximum": 8,
                },
                "debug": {
                    "type": "boolean", "default": False,
                    "description": "仅在显式调试手册定位时设为 true，返回匹配依据 match_trace。常规查询保持 false。",
                },
                "language": {'type': 'string', 'enum': ['ladder', 'st', 'fbd', 'sfc'],
                    'description': '默认继承当前保存版本或工程的编程语言，可显式指定其他语言。无工程时从问题识别。'},
                "aspects": {'type': 'array', 'items': {'type': 'string', 'enum': [
                    'arity', 'order', 'roles', 'purpose', 'unit', 'encoding', 'devices', 'types',
                    'effects', 'execution', 'constraints', 'st_call', 'fbd_call', 'operand_range', 'operand_condition',
                    'timing_state', 'same_scan', 'first_execution', 'disabled', 'jump']},
                    'description': '指定需要重点核对的方面，用于生成相应的 check_items。'},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        _search_plc_manual,
    )
    yield ToolDefinition(
        "read_official_manual_pages",
        "读取已登记的三菱官方手册原文。传入 search_plc_manual 返回的 manual_id 和 1 至 6 个 PDF 页码。"
        "自动复用本地缓存或下载官方 PDF。需要核对图表时设置 render_images=true，返回服务器本地 PNG 路径。",
        {
            "type": "object",
            "properties": {
                "manual_id": {"type": "string", "minLength": 1, "description": "公开目录登记的 manual_id。"},
                "pdf_pages": {"type": "array", "minItems": 1, "items": {"type": "integer"},
                              "description": "从 1 开始的 PDF 页码，去重排序后最多 6 页。"},
                "render_images": {"type": "boolean", "default": False},
                "download_if_missing": {"type": "boolean", "default": True},
            },
            "required": ["manual_id", "pdf_pages"],
            "additionalProperties": False,
        },
        _read_official_manual_pages,
    )
    yield ToolDefinition(
        "get_diagnostics",
        "执行确定性程序静态检查；不读取 RUN 或实时软元件。运行问题需另调用 get_simulator_status/read_simulator_devices。",
        _EMPTY_OBJECT_SCHEMA,
        _get_diagnostics,
    )
    yield ToolDefinition(
        "validate_project",
        (
            '默认运行当前语言的本地检查。旧 native=true 后台检查返回 CAPABILITY_UNSUPPORTED。需要厂商编译结果时使用可见 GX Works2 编译。'
        ),
        {"type": "object", "properties": {
            "native": {"type": "boolean", "description": "兼容旧参数。公开版后台原生检查已停用，默认 false。"},
            "program": {"type": "string", "minLength": 1, "maxLength": 256,
                        "description": "native=true 时的请求 POU；默认使用版本所选 Program。"},
        }, "additionalProperties": False},
        _validate_project,
    )
    yield ToolDefinition(
        "compile_project",
        "运行 Core 本地管线：Ladder IR 可生成 JSON、SVG、衍生 ST 和 CSV 等临时产物，其他源码形式按当前实现返回静态检查或未编译状态。以 compiled/status/validation 为准；此工具不保存版本。兼容的 GXW 交付由候选确认保存流程完成。",
        _EMPTY_OBJECT_SCHEMA,
        _compile_project,
    )
    yield ToolDefinition(
        "validate_current_program",
        "按当前语言运行本地检查：Ladder 校验网络或有序指令；ST 结合声明、类型与调用上下文检查正文；FBD/SFC 返回结构、接口及 issues。返回静态检查与语义覆盖状态。",
        _EMPTY_OBJECT_SCHEMA,
        _validate_current_program,
    )


def generation_definitions(generation):
    yield ToolDefinition(
        "get_generation_context",
        (
            "读取 Ladder/ST/FBD/SFC 的生成或离线编辑上下文，按 output_contract 提交候选或联合事务。无 GXW 的 ST/SFC 返回 operation=generate；FBD 返回语言、地址规则、完整接口及关联源码。"
            "确认保存优先交付离线 GXW，无法生成时按语言交付源码。保存、原生编译和冷重开分别以回执为准。"
            "编译失败仍保留 GXW 与诊断，失败版本不激活。结果的 delivery 含 preferred_format/actual_format/primary_artifact/degraded/reason，validation 返回验证状态。上下文读取只读。"
        ),
        {
            "type": "object",
            "properties": {
                "user_requirement": {
                    "type": "string", "maxLength": 64000,
                    "description": "新 Direct 任务传用户原文，编辑只传本轮用户修改。确认后的 Design 直接沿用保存的规格和选中方案。不得加入模型提出的方案、容量、地址或检索词。",
                },
                "instruction_details": {"type": "boolean", "description": "完整库模式可随上下文读取候选指令事实与缺项。公开手册模式直接按 manual_workflow.page_requests 选取参数调用 read_official_manual_pages。"},
                "workflow": {"type": "string", "enum": ["direct_generation", "detailed", "plan_review"],
                             "description": "新程序直接生成（含跨品牌代码移植转写与已给定完整规格）使用 direct_generation；Ladder/ST/FBD/SFC 处于未确认 Design 会话时，均可显式传 direct_generation 配合 user_requirement 退出 Design 切换为直接生成；已确认 Design 规格按 detailed 实施（确认后的 Design 工程省略此项时也默认返回 compact_ladder），已保存的 canonical Ladder 返回 compact 局部编辑合同，只需传入本次修改；原生有序源码沿用来源补丁入口。"},
                "program": {"type": "string", "minLength": 1, "description": "已有 GXW 中要规划或修改的完整逻辑程序名。"},
                "execution_mode": {"type": "string", "enum": ["background", "live"],
                    "description": "选择保存版本的后台上下文或持续原生会话当前确认的源码。省略时优先使用已启动的原生会话。"},
                "catalog_scope": {"type": "string", "enum": ["task", "full"], "default": "task",
                    "description": "FBD 目录范围：task 按本次需求及当前源码依赖选择完整接口，full 请求全目录；最终保留项以 generation_input.catalog 为准。缺项在 missing_templates 报告。"},
                "templates": {"type": "array", "items": {"type": "string", "minLength": 1},
                    "description": "FBD 只取这些模板及其完整依赖闭包；省略表示按 catalog_scope 取。"},
            },
            "additionalProperties": False,
        },
        generation.context,
    )
    yield ToolDefinition(
        "create_program_candidate",
        "提交完整或局部 ladder JSON，经共享解析、结构检查和本地编译生成待确认候选。可用 generation_context_id 或 implementation_review 引用本次上下文；多个任务并行时明确引用。有对应 CPU 的离线模板时可保存 GXW，无法生成时查看程序与注释 CSV 及降级原因。型号是否支持 Program 工程见 output_contract.gxw_delivery。device_comments 填最多16字符的软元件用途短名称。",
        {
            "type": "object",
            "properties": {
                "program_name": {
                    "type": "string", "default": "MAIN",
                    "minLength": 1, "maxLength": 64,
                },
                "ladder": {
                    "type": "object",
                    "description": "按 output_schema 直接传程序对象。Direct 使用 result 对象，含 decisions、program 和 open_items。已确认的 Design 使用 {r:[...]}，兼容 ladder_v1 {rungs:[...]}。device_comments 兼容 [{address,comment}] 与 {address:comment}。不要空调用。" + REPAIR_GUIDANCE,
                },
                "io_example": IO_EXAMPLE_SCHEMA,
                "workflow": {"type": "string", "enum": ["direct_generation", "detailed"],
                    "description": "新工程默认先确认规格；仅用户明确要求直接生成时选择 direct_generation。已有保存版本的维护入口保持兼容。"},
                "generation_context_id": {
                    "type": "string", "maxLength": 128,
                    "description": "Optional task reference. Supply it only to select among concurrent generation tasks.",
                },
            },
            "required": ["ladder"],
            "additionalProperties": False,
        },
        generation.candidate,
        confirmation_required=True,
    )
    yield ToolDefinition(
        "patch_program",
        "在当前保存版本上修改 Network 或来源绑定的 GXW 指令，生成差异及候选。GXW 补丁使用 patch.instruction_edits 的原始 record_index；已绑定的源码由后端读取旧记录，省略 expected。新增记录写在 instructions，P/I 标签用 op=P0 或 I0、args=[]。declaration_edits 使用既有表名及 upserts/renames/remove；指令、标签、声明、注释联合离线写回。确认后保存离线新版本，保留原文件。",
        {
            "type": "object",
            "properties": {
                "generation_context_id": {
                    "type": "string", "maxLength": 128,
                    "description": "Optional task reference to select among concurrent reads of this source version.",
                },
                "save_policy": {
                    "type": "string", "enum": ["draft", "checked"],
                    "description": "兼容写法，等同 patch.save_policy。两处都提供时必须相同。",
                },
                "patch": {
                    "type": "object",
                    "description": "基于当前版本的补丁。图形 IR 使用 operations；有序 GXW Ladder 使用原始 record_index 提交 instruction_edits，可与 device_comments、declaration_edits 联合提交。",
                    "properties": {
                        "base_revision": {"type": "integer"},
                        "base_ir_sha256": {"type": "string"},
                        "target_revision": {"type": "integer"},
                        "operations": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "operation": {
                                        "type": "string",
                                        "enum": [
                                            "add_network",
                                            "modify_network",
                                            "replace_network",
                                            "delete_network",
                                        ],
                                    },
                                    "network": {"type": "string"},
                                    "after": {"type": "string"},
                                    "ladder": {
                                        "type": "object",
                                        "description": "新增或替换 Network 的完整 ladder rung 对象。",
                                    },
                                },
                                "required": ["operation", "network"],
                            },
                        },
                        "device_comments": {
                            "type": "object",
                            "description": "软元件地址到注释；null 表示删除注释。",
                        },
                        'comment_table': {'type': 'string', 'maxLength': 512},
                        'declaration_edits': _engineering_declaration_edits(),
                        'instruction_edits': {'type': 'array', 'maxItems': 512, 'items': _source_instruction_edit_schema(bound=True)},
                        'save_policy': {'type': 'string', 'enum': ['draft', 'checked'],
                            'description': '已有 GXW 的离线保存策略，直接调用默认 checked。'},
                    },
                    'anyOf': [{'required': ['operations']}, {'required': ['instruction_edits']},
                              {'required': ['device_comments']}, {'required': ['declaration_edits']}],
                }
            },
            "required": ["patch"],
            "additionalProperties": False,
        },
        generation.patch,
        confirmation_required=True,
    )


def native_definitions(generation):
    install_path = {'type': 'string', 'minLength': 1, 'maxLength': 4096,
                    'description': 'GX Works2/3 安装根目录或 GD2.exe/GXW3.exe 的绝对路径。省略时自动发现。'}
    yield ToolDefinition(
        'inspect_native_environment',
        '只读检查本机 GX Works2/3 安装、文件版本、签名、COM 注册和兼容能力。',
        _engineering_object({'installation': install_path}), _inspect_native_environment,
    )
    yield ToolDefinition(
        'configure_native_environment',
        '检查本机 GX Works 安装并保存当前用户的兼容性报告。',
        _engineering_object({'installation': install_path, 'verify_project': {
            'type': 'string', 'minLength': 1, 'maxLength': 4096, 'description': '兼容旧请求字段。公开版后台工程校验已停用。'}}),
        _configure_native_environment,
    )
    yield ToolDefinition(
        "import_current_program_to_gxworks2",
        "请求把当前所选梯形图版本导入已打开的 GX Works2 工程。该工具只生成确认请求；用户明确确认后才会由既有高层导入服务执行。",
        {"type": "object", "properties": {
            "project_path": {"type": "string", "minLength": 1, "maxLength": 4096,
                "description": "当前 GX Works2 打开的 .gxw 完整绝对路径。标题被截断或只有文件名时必须提供，并核对该进程的文件占用；不会打开或切换工程。"},
        }, "additionalProperties": False},
        _request_gxworks2_import,
        confirmation_required=True,
    )
    yield ToolDefinition('execute_native_engineering',
    (
        '在已保存的 FX3U 工程上请求可见批次。FBD/ST 可用 create_st_fb 创建 ST 功能块。带标签的简单梯形图可用 create_ladder_fb 和 source_name 新建空 FB，再离线编辑正文。'
        '原 background 和依赖进程内存的 live 请求返回 CAPABILITY_UNSUPPORTED。'
        '计划绑定当前版本，原生操作仍需要用户确认。'
    ),
    _engineering_native_schema(),
    _request_native_engineering, confirmation_required=True)
    yield ToolDefinition('get_fbd_catalog',
    '读取当前 CPU 与工程的 FBD 对象目录、源码端口、声明和 parameter_schema；默认 full，task 或 templates 可选取接口及依赖闭包，缺项见 missing_templates。生成前通过 get_generation_context 取得语言、地址规则及可用路径；目录中的模板表示可调用对象及其接口。',
    {'type': 'object', 'properties': {'program': {'type': 'string'},
        'user_requirement': {'type': 'string', 'description': '用于 task 目录裁剪的用户需求。'},
        'catalog_scope': {'type': 'string', 'enum': ['task', 'full'], 'default': 'full',
            'description': 'task 只返回当前程序依赖闭包，full 返回完整模板表。'},
        'templates': {'type': 'array', 'items': {'type': 'string', 'minLength': 1},
            'description': '只取这些模板及其完整依赖闭包；省略表示按 catalog_scope 取。'}},
     'additionalProperties': False},
    _get_fbd_catalog)
    yield ToolDefinition('read_fbd_project',
    '读取当前已保存 GXW 或上传 GXW 的 FBD 图形、标签、具名引脚和 SVG；不运行 GX Works2。',
    {'type': 'object', 'properties': {'program': {'type': 'string'}, 'data_base64': {'type': 'string'}},
     'additionalProperties': False}, _read_fbd_project)
    yield ToolDefinition('read_fbd_libraries',
    '只读列出当前或上传 GXW 的用户库、FB/FUNCTION 定义、IN_OUT 两侧形参、结构和库全局表；include_source=true 返回已支持的 ST 实现。不会导入来源工程。',
    {'type': 'object', 'properties': {'data_base64': {'type': 'string'},
     'library_name': {'type': 'string', 'minLength': 1, 'maxLength': 255}, 'include_source': {'type': 'boolean'}},
     'additionalProperties': False}, _read_fbd_libraries)
    yield ToolDefinition('read_fbd_definition',
    '读取当前版本自主创建的项目结构和 FB 定义；返回声明、具名接口及 ST 正文或 FBD 图形。source_name 省略时列出全部项目定义。',
    {'type': 'object', 'properties': {'source_name': {'type': 'string', 'minLength': 1, 'maxLength': 255}},
     'additionalProperties': False}, _read_fbd_definition)
    yield ToolDefinition('create_fbd_candidate',
    (
        '工艺联锁、定时、计数和输出优先使用当前 CPU 的标准块与原生触点、线圈。'
        '仅为多个独立实例复用或复杂纯算法编写自定义 ST FB。保持和中间状态用 FB 私有 VAR，外部映射输出集中赋值以避免 C9300。'
        '保存后的 FB 类型和端口随主图生成上下文提供；明确要求复用时使用 reuse_constraints 校验独立实例、外部保护、定时和输出。'
        '新工程可使用兼容的离线 FBD 模板。已有定义和主图的修改以当前保存的 GXW 为准。'
        '先读取 get_generation_context，按其中 FBD 语言、地址和接口规则编写工程副本。ST 接口/正文与受影响 FBD 调用者联合修改用 edit_gxw_project。generate/edit 的 model 可只填 networks：calls 用 id/type/instance/argum'
        'ents，组合逻辑用 nodes 和 from/to 端口连接。Core 从当前定义生成接口、IN_OUT、分块和布线，不需要坐标；参数 schema 见 ge'
        't_fbd_catalog.parameter_schema。原有 v2 对象编辑仍支持。create_st_fb 离线新建 ST FB（source_name、declarations、st_text），可作为首个操作。'
        '已有 FBD 工程用 create_fb 和 source_name 离线新建空图形 FB，再选中该源码编辑。edit_st_fb 省'
        '略 declarations 时保留接口；edit_st_function/edit_st_source 编辑既有 FUNCTION 或明确选中的 ST 正文。已有图形、ST 和声明编辑使用离线事务；'
        '确认保存优先交付离线 GXW，无法生成时返回结构化候选及已有预览。edit_global_labels 用表名和 declarations 更新已有全局表，结构设备映射用 member_devices。'
        'edit_pou_labels 用 POU 名和 declarations 更新局部表。两者可用 remove_declarations 删除本表已有行。'
        '公开版已停用依赖后台 COM 的 compile、native_save=true、import_library、create_program、create_structure、create_global_labels 和 configure_project。'
        '请在 GX Works2 中完成库导入、普通 Program 注册或工程配置后重新导入。厂商编译使用已绑定工程的可见 GX Works2 窗口。'
    ),
    _engineering_fbd_schema(),
    generation.fbd, confirmation_required=True)
    yield ToolDefinition('read_st_project',
    '读取 GXW 的 ST Program、FB 或 FUNCTION 正文、返回类型、局部声明、资源及任务成员。program 可用完整逻辑来源名或唯一的程序名。'
    '选择单个来源后 include_references=true 可查询读写位置、声明和地址，使用 reference_offset 翻页。只读。',
    {'type': 'object', 'properties': {'program': {'type': 'string'}, 'data_base64': {'type': 'string'},
        'include_references': {'type': 'boolean'}, 'reference_offset': {'type': 'integer', 'minimum': 0}},
     'additionalProperties': False}, _read_st_project)
    yield ToolDefinition('create_st_candidate',
    (
        '新工程用 generate，必填 operation="generate" 和 st_text。声明可放在源码内，独立声明用 declarations。'
        '完整工程源码包含一个 PROGRAM 名称 … END_PROGRAM，可附 TYPE/STRUCT、FUNCTION、FUNCTION_BLOCK。'
        '公开版已停用本工具的 create_st_program。'
        '明确要求可见操作时，可在支持的 execute_native_engineering 批次中使用 create_st_program 和已有工程的实际 resource/task。'
        'edit_st_program/edit_st_fb/edit_st_function/edit_st_source 离线写入时 st_text 只传正文，不含 PROGRAM/END_PROGRAM 或 VAR 块，不传 implementation_review。'
        '编辑保留源码身份及 FUNCTION 返回类型，declarations 给出完整列表则替换，省略则保留。'
        '先用 read_st_project 读取准确的逻辑 source_name。operation=import 导入 GXW，传 program 与 data_base64。'
        'from_candidate 接受 v2 的 program、declaration_edits.upserts 和 task_binding。'
        '已有 GXW 的正文和声明绑定实际 Program 与任务。'
        '新建时完整 PROGRAM 经确认后由可见 GX Works2 导入 ASC、全部编译、保存和冷重开。'
        '仅正文或无可用环境时保留 ST 源码和全局标签 CSV。交付和检查见 delivery、validation、st_check。'
        '按 validation.native_summary 分别报告错误、编译警告、程序检查警告与合计，未知计数不可报零。'
    ),
    _engineering_st_schema(),
    _create_st_candidate, confirmation_required=True)
    yield ToolDefinition('read_sfc_project',
    '读取当前 GXW 或上传工程中 SFC 的 CPU、声明、图形引用和子程序。默认离线读取。native=true 可复用已有原生格点，缺失时公开版无法通过后台 COM 补读。',
    {'type': 'object', 'properties': {'program': {'type': 'string'}, 'data_base64': {'type': 'string'}, 'native': {'type': 'boolean'}},
     'additionalProperties': False}, _read_sfc_project)
    sfc_definition = ToolDefinition('create_sfc_candidate',
    (
        'generate 新建 SFC：graph_edits 中的 rebuild 提交完整 symbols，child_edits 写子程序与注册；block 默认 Block/0/SFC，用户可指定 data_name/title/number。'
        '没有已保存的 GXW 时交付结构化候选及已有预览。'
        'import 导入 GXW；edit 离线编辑既有 SFC。child_edits 按 kind/name 定位内部 action/zoom/transition，可 create/edit/delete/rename/renumber；'
        'zoom/transition 正文用 instructions、来源绑定 instruction_edits 或原有 records_hex，action 用 number/registrations 绑定 zoom。'
        'graph_edits 的 rebuild 用完整 symbols 增删步骤/条件/分支/汇合/跳转并联合维护内部注册；FX步骤可显式 action_number。'
        'renumber 用 steps/transitions/actions 的 before/after 列表联合编号；swap_steps 保留旧契约。'
        'declaration_edits 按既有局部或全局表名联合增删声明，使用 upserts/renames/remove。'
        'edit 作用于既有 POU 的内部对象、声明和注册，具体范围见当前源码与 CPU 的对象能力。'
    ),
    {'type': 'object', 'properties': {'operation': {'type': 'string', 'enum': ['import', 'edit', 'generate']},
     'data_base64': {'type': 'string'}, 'program': {'type': 'string'}, 'summary': {'type': 'string'},
     'device_comments': {'type': 'object', 'additionalProperties': {'oneOf': [{'type': 'string'}, {'type': 'null'}]}},
     'comment_table': {'type': 'string'},
     'block': _engineering_object({'data_name': {'type': 'string', 'minLength': 1, 'maxLength': 32}, 'title': {'type': 'string', 'maxLength': 128}, 'number': {'type': 'integer', 'minimum': 0, 'maximum': 319}}),
     'save_policy': {'enum': ['draft', 'checked']},
     'declaration_edits': _engineering_declaration_edits(),
     'child_edits': {'type': 'array', 'minItems': 1, 'maxItems': 8192, 'items': _sfc_child_edit_schema()},
     'graph_edits': {'type': 'array', 'minItems': 1, 'maxItems': 8192, 'items': {'oneOf': [{'type': 'object',
         'properties': {'step_reference': {'type': 'integer', 'minimum': 0, 'maximum': 65535},
                        'action_number': {'type': 'integer', 'minimum': 0, 'maximum': 65535}},
         'required': ['step_reference', 'action_number'], 'additionalProperties': False},
         {'type': 'object', 'properties': {'kind': {'type': 'string', 'enum': ['jump']},
             'x': {'type': 'integer', 'minimum': 0, 'maximum': 65535},
             'y': {'type': 'integer', 'minimum': 0, 'maximum': 65535},
             'source_offset': {'type': 'integer', 'minimum': 0},
             'before_step_reference': {'type': 'integer', 'minimum': 0, 'maximum': 65535},
             'target_step_reference': {'type': 'integer', 'minimum': 0, 'maximum': 65535}},
          'required': ['kind', 'before_step_reference', 'target_step_reference'],
          'anyOf': [{'required': ['source_offset']}, {'required': ['x', 'y']}],
          'additionalProperties': False},
         {'type': 'object', 'properties': {'kind': {'type': 'string', 'enum': ['rebuild']},
             'symbols': {'type': 'array', 'minItems': 1, 'maxItems': 8192, 'items': {'type': 'object',
                 'properties': {'kind': {'type': 'string', 'enum': ['initial_step', 'step', 'transition', 'jump', 'end', 'line',
                     'parallel_branch', 'parallel_coupling', 'selective_branch', 'selective_coupling']},
                     **{key: {'type': 'integer', 'minimum': 0, 'maximum': 32767}
                        for key in ('x', 'y', 'number', 'start', 'end', 'action_number')}},
                 'required': ['kind'], 'additionalProperties': False}}},
          'required': ['kind', 'symbols'], 'additionalProperties': False},
         {'type': 'object', 'properties': {'kind': {'type': 'string', 'enum': ['swap_steps']},
             'left_step_reference': {'type': 'integer', 'minimum': 0, 'maximum': 32767},
             'right_step_reference': {'type': 'integer', 'minimum': 0, 'maximum': 32767}},
          'required': ['kind', 'left_step_reference', 'right_step_reference'], 'additionalProperties': False},
         _engineering_object({'kind': {'enum': ['renumber']}, **{key: {'type': 'array', 'minItems': 1,
             'maxItems': 8192, 'items': _engineering_object({field: {'type': 'integer', 'minimum': 0, 'maximum': 32767}
                 for field in ('before', 'after')}, ['before', 'after'])}
             for key in ('steps', 'transitions', 'actions')}}, ['kind'])]}}},
     'required': ['operation'], 'additionalProperties': False}, _create_sfc_candidate, confirmation_required=True)
    yield sfc_definition
    from application.gxw_files import transaction_candidate, read_source_tool
    yield ToolDefinition('read_gxw_source',
        '读取当前保存 GXW 中指定既有程序、FB或FUNCTION的离线编辑模型和声明；program使用逻辑源码身份。'
        '梯形图分别返回正文覆盖 coverage 和实例引脚 fb_calls。返回同一工程全部源码清单，不切换或保存版本，不调用原生组件。',
        _engineering_object({'program': {'type': 'string', 'minLength': 1, 'maxLength': 512}}),
        read_source_tool)
    yield ToolDefinition('edit_gxw_project',
        '在明确 version_id 的 GXW 上联合编辑多个既有 Ladder/ST/FBD/SFC 源码、接口、声明和注释。'
        'edits 的 source_name 使用检查返回的逻辑身份，command 复用该语言的已有编辑契约；'
        '带标签的简单工程或 Q/L 结构化工程的传统 LD 可单独提交一项，source_name 选调用 Program，command 填 operation=create_ladder_fb、name、declarations、instructions（op/args，标签加单引号前缀，不含 END），可选 calls 逐实例填 instance 和 arguments。'
        '已有定义用 wire_ladder_fb 指定首个 FEND 或末尾 END 的 before_record_index。rewire_ladder_fb 传调用起点 start_record_index 和原 expected_arguments。两者均填 name、instance、arguments，逐针绑定 BOOL、INT、DINT 或 REAL，INT 输入可用 K-3，DINT 和 REAL 可用连续双字的起始 D 地址。'
        '同时修改 ST 接口/正文和 FBD 调用者时在一次事务提交；从 get_generation_context.output_contract 取得版本和可编辑源码。'
        'save_policy 默认 draft，保留诊断；checked 拒绝新增已知源码错误，两种策略均拒绝新增非法 FBD 字面量。旧错误保留不表示编译通过。'
        '返回联合离线写回的差异和候选，确认后保存新版本。请分别核对保存和原生编译结果。',
        _gxw_edit_schema(graph_edits=sfc_definition.parameters['properties']['graph_edits']),
        transaction_candidate, confirmation_required=True)


def default_tool_definitions(generation):
    from agent_runtime.specification_tools import specification_definitions
    definitions = chain(project_definitions(generation), specification_definitions(), program_definitions(generation),
                        generation_definitions(generation), native_definitions(generation))
    return sorted(definitions, key=lambda tool: SAFE_TOOL_NAMES.index(tool.name))
