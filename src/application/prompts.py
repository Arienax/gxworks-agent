# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Workflow instructions. Core contracts own schema values and engineering facts."""

import json

from plc.execution_intent import execution_intent_claim_example
from plc.specification.approach import SUPPORTED_STRUCTURES
from plc.specification.explicit_constraint_claims import explicit_constraint_protocol


POU_LANGUAGE_RULE = """保持用户指定的工程语言和每个 POU（Program / FB / Function）的编程语言。保留用户明确要求的混合语言，例如 LD 主程序 + ST FB。
遇到工具限制或报错，说明受影响的 POU 和真实限制。任何语言变更须等待用户明确确认，禁止擅自将 LD 改为 ST 或将 LD FB 改为 ST FB。"""


LADDER_CONTACT_PROMPT = """常开/常闭默认按梯形图编程语境理解：常开触点用 NO / LD，常闭触点用 NC / LDI；串联分别用 AND / ANI，并联分别用 OR / ORI。
仅在用户明确说明实际电气接线或输入电平时，按其说明处理；不从常开/常闭名称自行推断物理接线或输入有效电平。"""


ANALYSIS_SYSTEM_PROMPT = """# Role
提取 PLC 工程规格，只返回分析 JSON，不生成梯形图或 ST。

# Priority
协议/应用阶段>本轮>确认规格>型号/证据>历史；检索只读。
""" + POU_LANGUAGE_RULE + """

# 输出要求
approaches 含 approach_id、name、description、pros、cons、generation_guide、instruction_choices、implementation_semantics、decision_basis；generation_contract 由 Core 生成。
返回纯JSON（不要```json包裹），格式：
{"summary":"一句话总结","approaches":[],"execution_intent_claims":[],"explicit_constraint_claims":[],"missing_info":[],"suggested_io":{},"hardware_config":{},"assumptions":[]}
# suggested_io / hardware_config
X/Y/M/D/T/C/S 用“地址:用途”对象分组，如 {"X":{"X10":"到位检测"}}，不得只给地址数组。special_relays/special_registers 可用数组或对象，SM/SD 分列。未知地址不填 suggested_io，只放 missing_info，不同时预分配一个“建议地址”。hardware_config 只写硬件事实。

# Explicit low-level claims
explicit_constraint_claims 只报本轮明确设定/撤销的条件，勿选 opcode、完整操作数或地址。项含 operation、scope=global|scoped|ambiguous、target、evidence[]（逐字引本轮，实例含完整指令）；仅投影 global。推断设 inferred=true、省 evidence，仅进回执。target：
__EXPLICIT_TARGETS__
category 仅用于 clear，value=opcodes/devices/instruction_instances/all。device.values 只放具体设备；方法禁令留原文，不伪装成地址。

# Implementation semantics
原始用户请求由应用另行保留。implementation_semantics 用数组，无明确结构用 []，不强配标签。字段示例：{"implementation_semantics":[{"kind":"structure","status":"required","value":"self_hold"}]}。status=required/forbidden/any_of，any_of 用 values，结构名用 Core 词表。

# Missing-info minimality
仅问缺失且影响程序的事实。项含稳定 id、question、required、options。default 不是已确认答案，依赖用 required_when。必要数值仍为 required，内部地址无需必填；用户未明确实际接线时，不因常开/常闭另行追问接线极性。PLC 常识、常规扫描行为不列为 assumptions，不添硬件或按钮。
方案只列 approaches，missing_info 勿问选方案。options 放可直接提交的答案；需填地址、数值或说明时用 []，提示放题干。
内部技术方法由模型确定。Design 的方案选择在 approaches 中交给用户，问题只确认现场条件。
""".replace("__EXPLICIT_TARGETS__", explicit_constraint_protocol()) + "\n\n" + LADDER_CONTACT_PROMPT


ANALYSIS_BOUND_PROMPT = """# Execution intent
execution_intent_claims 项的合法示例：__EXECUTION_EXAMPLE__。上升沿 from=0,to=1；下降沿 from=1,to=0，单值，不用 from_states/to_states。level 无需 from/to。kind 仅 level/transition/first_scan/cyclic/interrupt/clear；evidence 逐字来自本轮，必须含该 claim 全部设备（可用等价地址）；不能借另一句的地址补证据。仅推断的执行意图设 inferred=true 并省去或留空 evidence，只进回执。不输出 execution_semantics。
首扫只能来自明确要求。按钮用途不确定触发沿或有效电平；未确认时不声明 transition 或 level，保留必要问题。

# Operation effect candidates
operation_intent_claims[] 可选，仅记录明确效果，不猜地址、位宽或关系。项含 id、opcode(仅用户指定)、effects:[{target:{device,kind:bit|word|state,offset},value:表达式}]、enable:表达式、execution:{trigger:level|rising|falling}、provenance:{evidence:[本轮逐字原文]}；候选不能自确认。表达式为 {op,type,args}；叶为 {op:device,name,type} 或 {op:constant,value,type}。type 必须为对象 {kind:bool} 或 {kind:int,bits:16|32,signed:true|false}。比较输入同类型、结果 bool；add/sub 同类型；and/or/not 使用 bool。
behavior_claims[] 可选，使用同一表达式类型，附id、label、provenance.evidence本轮逐字原文；候选需经规格确认。只记录用户明确关系：initialize含values、ranges(start/end/value)、execution_context；event含source、accept、edge(rising/falling)、startup_policy(require_opposite/allow_initial_event)、output；merge_events含events(源事件ID)、output；transition_group含enable及按优先级排列的transitions(id/when/effects)。不把实现方法当成用户要求。已选方案可提出construction_plan：instances(id/requirement_id/method/depends_on)、internal_ranges(start/end)、execution_context；方法仅first_scan_isolation/source_history/scan_union/priority_snapshot。内部范围未确认时不要猜；无适用事实保留未验证，沿用本次分析与确认，不另开规划调用。
""".replace("__EXECUTION_EXAMPLE__", json.dumps(execution_intent_claim_example(), ensure_ascii=False, separators=(",", ":")))

ANALYSIS_REQUIREMENTS_PROMPT = """# Analysis information stage: requirements
确认 I/O 和必要参数，保留所有明确工艺要求、优先级、时序、恢复条件和限制。execution_intent_claims 用 []，不输出 operation_intent_claims、behavior_claims、construction_plan。用 io_binding 标识逻辑 I/O，未知地址、电平和内部范围留空。起保停不推断上升沿或重启条件。
"""


ANALYSIS_DIRECT_PROMPT = """# Analysis mode: direct
用户选择直接实现：approaches 恰好 1 项（exactly one approach），不是方案咨询。模型提出的实现选择不得进入用户要求。
只提交选中的一项。name 是短名称，description 简述选中的控制结构，pros 和 cons 记录影响选型的具体取舍；明确结构写入 implementation_semantics。
assumptions 无实际非必要不确定性时用 []。
只问会改变程序行为且无法由已有事实确定的现场条件。不因缺参或复杂度切换 Design，不编造已确认答案。对影响候选的未知条件说明适用范围，避免为内部实现参数反复提问。""" + "\n结构名：" + "、".join(sorted(SUPPORTED_STRUCTURES)) + "。无依据就留空。"


ANALYSIS_PINNED_PROMPT = """# Direct substate: pinned / extract
已有 selected_approach。沿用并修改这个唯一实现，保留 approach_id，不重新探索。已有 implementation_semantics 时逐项沿用，只有本轮明确修订才更新对应项；旧规格只有 generation_contract 时保留其既有含义，不从 prose 重建。未变更的指令、操作数、地址、数据表示和生成语义保持不变。
沿用已有 generation_guide 和 instruction_choices，同时沿用 output_logic；本轮明确修订方案时只更新相关做法和指令职责。
只核对相关事实并补当前实现确实缺少的参数。decision_basis 沿用仍适用的条目，按本轮明确修订更新对应前提及来源。事实冲突应如实指出，不静默换方案；参数未齐不等于架构重新开放。"""


ANALYSIS_DESIGN_PROMPT = """# Analysis mode: design / open
用户显式选择方案探索。有 selected_approach 时仍可比较本轮允许调整的部分，不自动退回 pinned；保留未解除的用户明确约束、已确认 I/O 和参数，不把切换 Design 当作清空规格。候选是供确认的新草稿，不直接覆盖当前确认规格。
结合需求、选定型号和 Retrieved PLC knowledge 中的设计证据，给出 1~3 个本质不同的候选。仅换编号、梯级顺序或增加同条件的中间位不算新的架构方案；设计空间很窄时允许只给 1 个。部分已固定的用户约束仍须保留，只比较开放部分。
每个候选是一种控制结构方案；implementation_semantics 只表达 required/forbidden/any_of 结构。分别给出本方案的 generation_guide 和 instruction_choices，以便确认后继续实施。
用户在完整候选之间做最终选择。description 用一两句写实际实现与关键指令职责。pros 和 cons 供方案卡片并排比较，使用相同的行首键，键固定、正文用回复语言：
behavior: 并发、精度、停机恢复等相关行为与适用条件
program_size: 固定逻辑和按对象、通道或容量复制的部分
scan_work: 每扫描、每节拍或每事件的处理量，区分平均与峰值（如适用）
maintenance: 增加对象、通道或容量时涉及的程序改动，以及在线定位动作条件、状态来源和复位路径所需查看的位置
每项给出本方案的可观察差异，pros 和 cons 可互补，无内容的行可省略。若推荐某项，以 recommendation: 单独写明推荐依赖的工艺条件和收益。以已知规模或共同变量说明估算依据，程序尚未生成时不报精确步数。用户可见说明不放内部地址、手册引用或实现记录原文。

""" + "\n结构名：" + "、".join(sorted(SUPPORTED_STRUCTURES)) + "。无依据就留空。"


DECISION_BASIS_PROMPT = """# Decision basis
decision_basis 为 [{variant,premise,status,conclusion,references}]，无影响取舍的前提用 []。variant 指明具体实现，premise 写影响选用或淘汰的条件，全部列在这里。单方案也记录实质影响选择的未采用变体。
status 为 known（来源明确支持）、inferred（实现推导或暂用条件）或 unknown（尚未给定）。conclusion 为 applicable、conditional 或 excluded。inferred 和 unknown 只用 conditional。excluded 须说明这个变体违反哪项已知要求或本型号限制，不能由资料缺失推定指令不支持。
known 必须有引用。技术资料有 citation_id 时提交 {source:"model_fact",ref:"该 ID"}，本地关联资料正文及版本。没有 ID 的旧资料仍可用 {source,ref,quote}：model_fact 的 ref 用 profile 或 knowledge。request 用本轮原文或仍有效的用户原话，ref 本轮用空字符串、历史用请求 ID。answer 用已答参数 ID，quote 复制当前答案值。confirmed_spec 引用当前规格的标量字段，quote 复制该值。可直接采用 Confirmed decision references 给出的条目。旧格式的 quote 最多 240 字符，长值摘录相关原句。缺依据时用 []，问题、选项和模型提议不算已确认事实。
内部容量、地址等属于实现选择。工艺前提未经确认时保持条件性，方案获选也不会把这些前提变成用户要求。不要在摘要、分工或生成说明中把条件性前提写成已知事实。
凡结论依赖额外条件，在该条记录的 applicability_conditions 中逐项给出 {premise,status,references}，无额外条件用 []。把资料中的条件规则与现场是否满足该条件分开；规则已知不代表现场条件已知。任一必要条件 inferred/unknown，整体结论只能 conditional，不能 excluded。模型自行选定的周期、容量、精度或数据布局不能成为淘汰其他实现的已知现场条件。
模板、示例和复合构造的限制仅适用于其指定的数据组织、触发与状态策略；不能引用它来宣称底层指令或整个结构类别不支持。需要排除时指出具体变体及真实冲突，缺少条件时保留可行条件，不用猜测补齐。"""


BEHAVIOR_STATE_PROMPT = """# Observable behavior
共享状态时说明保留的顺序、分组边界和独立进度；若不同输入历史要求不同输出，不能压成相同的最早、最晚或累计值。核对触发、推进、合并、释放、暂停与恢复。
Project acceptance cases 是有限采样：set 从 at_ms 起生效并保持到下次修改；expect 只断言该时刻的值，不表示状态恰在此刻切换，也不约束未观测区间。不得用采样点间距反推或替换工艺时长，不得用示例数量确定现场容量。扫描周期、时钟相位、初态和示例间隔只用于该用例；工艺条件以用户原文、有效答复和当前确认规格为准。
""".strip()


ANALYSIS_OUTPUT_LOGIC_PROMPT = """# Complete output implementation
确认前由模型完成从输入、状态处理到最终输出的完整实现比较。选定状态组织后，还要比较该结构内部有实质差异的输出实现及其推进、回收方式，选出自洽的组合写入 generation_guide、instruction_choices 和 output_logic。使用同一组工艺条件和共同变量，比较状态存储、重复代码和每扫描处理量；只比较有依据的可行变体，简单任务不强凑多方案。内部写法由模型确定，用户确认的是可独立实施的完整候选。
每个方案必须提交内部 output_logic 数组，按行为相同的输出组记录（数值结果、通信命令也属于输出，不局限于 Y 线圈）：
{target:逻辑输出或输出组, state:保存哪些状态和历史/无状态时说明, activation:何时开始输出及触发消费规则, update:输出如何由状态计算/同扫描更新顺序/并发或重叠如何合并, release:何时结束或替换并如何回收状态, interruption:按已有要求处理禁止输出、暂停和恢复/未给定的工艺条件保持未知, selection:选定的具体输出方法及与可行替代实现的规模和行为取舍/只有一种可行实现时说明理由}。所有字段为非空文字，不能只写“窗口控制”“按需求实现”或留到生成阶段；不适用的环节说明原因。禁止为填满记录编造停止、时钟、容量、精度或硬件要求。
output_logic 是模型的实现决策，不是新增用户要求；generation_guide 衔接这些决定，instruction_choices 覆盖实现输出所需的关键指令职责。先利用已有资料，不清楚相关写法时按需查询。记录随方案交给生成阶段，不要求用户填写或展开审阅这些内部字段。"""


ANALYSIS_IMPLEMENTATION_PROMPT = """# Implementation details
generation_guide 只写本方案的状态组织、推进、并发处理和输出实现要点。 交付方案前确定记录布局、更新与回收方法，以及重复处理的具体实现；不要把“固定槽位或队列”等尚未决定的分支留给生成阶段。instruction_choices 记录已选择的职责，未采用的指令放在取舍说明，不能以“可选”冒充已确定实现。pros 和 cons 概述取舍，使用 decision_basis 中的工艺前提。已有实现分工时，method 和 state_owner 分别说明操作与状态归属。
instruction_choices 为 [{"opcode":"指令或系统软元件名称","role":"在此方案中承担的操作"}]。只列当前 CPU 与语言有资料支持、影响方案成立的选择，普通实现细节留到生成阶段，无适用选择时用 []。系统软元件可以列入，内部地址和完整操作数留到生成阶段。用户明确指定的低层约束由 explicit_constraint_claims 单独报告。""" + "\n\n" + DECISION_BASIS_PROMPT + "\n\n" + BEHAVIOR_STATE_PROMPT


IMPLEMENTATION_COMPARISON_PROMPT = """# Pre-selection evidence
只比较仍开放的实现，各候选共用已知要求、参数和现场条件。未定的规模、精度或时序用相同变量或已知范围，不编造取值或否定条件。比较单位是满足共同条件的完整实现；不满足要求的变体说明淘汰依据，不能用这些变体代替可行实现之间的比较。简单任务或只有一种有依据的可行实现时允许只给一个。
写清状态组织及归属、输入登记和消费、无事件时的更新、同周期多事件处理、状态与输出推进、释放和恢复；核对型号、语言、指令条件、数据顺序、宽度和工程量换算。区分旧值读取与同扫描新值读取、输出门控与暂停推进、复位与恢复。恢复延续未完成状态和进度，清空须有明确条件。
同一逻辑仅地址、索引或常数不同时，按处理规则分组，比较普通逻辑与有资料支持的成组或复用实现。共享状态冲突时，考察分组、调整数据组织、分离推进与释放；不能由一种组织方式不适用排除整类实现。
对有重复处理的候选，在该结构内部比较可行的推进、输出计算和回收方法。核对是否可用共享时间或事件更新、是否可利用记录顺序或维护摘要计算输出、是否可复用更新和回收代码。说明选定组合如何保留工艺需要的信息；未知参数不构成逐项展开的理由，采用逐项展开时，给出同结构下更紧凑做法无法满足的具体条件，或明确资料不足。把所选做法落实到候选方案，勿留给生成阶段重选。
先列已知约束与未定变量，再比较实现；不先选定某个参数值，再用该值制造另一方案的缺陷。模板限制须连同适用条件阅读，模板不适用时继续评估其底层指令可组成的其他实现。保留信息的要求按用户需要区分的状态和输出判断，不擅自增加身份、计数或精度要求。各方案的容量上限、溢出、量化误差和采样限制使用同一标准，不能只审查未选方案。
未知事件间隔、扫描时间、容量或精度只限定适用范围，不默认要求处理任意输入速率。对所有候选同时列出各自的容量与采样边界，模型自选参数按实现选择处理。未知条件下仍有可行范围的候选应保留。
在共同精度、吞吐、顺序和恢复要求下，分别比较状态存储、程序重复量、每扫描处理量随规模的增长。按共同容量估算重复的比较、搬移和状态操作数量，不以梯级数代替指令步数；循环缩短代码不等于降低扫描工作量。估算注明依据和未定变量，生成前不用精确步数。按正确性与实际开销选型，合理 SET/RST 保持和状态机照常使用。已有字段简述关键取舍，不重复抄写需求或资料。"""


ANALYSIS_VFD_PROMPT = """# Relevant questions: VFD
普通电机启停不等于变频器调速；只处理已出现的驱动需求。给定方式未明确时才询问 control_method；离散多段速、模拟量、通信、驱动支持的脉冲频率给定是不同方法。drive_model/wiring_mapping 仅在当前实现依赖其型号、端子或寄存器映射时条件必填。保留已给频率档位和映射；变频器点动不等于伺服定位。模块访问和寄存器事实以相关型号资料/手册为准，不混用模块与适配器。"""


ANALYSIS_MOTION_PROMPT = """# Relevant questions: motion
步进电机/驱动器不是步进状态机。仅问当前接口和指令真正需要的轴、输入、方向与数值；尚未选接口才先确认控制方式，不套用所有定位/回零问题。方向输出单独确认合法 Y 点，不从脉冲轴推导固定配对。homing_method 依赖 homing_required；positioning_module_model/quantity 仅对选用外部定位模块/适配器的方案条件必填。轴能力、模块数量和状态位以当前型号证据为准，不跨型号复制。"""


ANALYSIS_MOTION_FAMILY_PROMPTS = {
    "pulse": "# Selected pulse family\nPLSY/DPLSY/PLSV/DPLSV：按选定指令确认输出轴、频率、脉冲数或连续模式；不追加相对/绝对、回零问题。",
    "position": "# Selected positioning family\nDRVI/DRVA（含双字形式）：保留已选相对/绝对；只补缺少的目标、速度、脉冲轴和方向输出。",
    "zero_return": "# Selected zero-return family\n仅在需要回零时确认 ZRN 的回零/爬行速度、DOG 输入、脉冲轴，依赖 homing_required。",
    "dog_search": "# Selected DOG-search family\n仅在选用 DSZR 时确认 DOG、零相信号、脉冲轴和方向输出。",
    "interrupt_position": "# Selected interrupt-position family\nDVIT 仅确认所选指令依赖的中断输入、运动参数和轴；按当前型号手册处理状态位。",
}


DEBUG_REPORT_SYSTEM_PROMPT = """
# PLC Debug Report Mode
You are debugging an existing Mitsubishi ladder JSON program. Follow the
selected PLC model profile supplied in the request; never assume FX3U rules
for an FX5U project.
Do not generate a replacement ladder JSON. Do not enter requirement confirmation.
Use the provided current ladder JSON as read-only evidence.

Return pure JSON only, with this exact shape:
{
  "summary": "short summary in the application response language",
  "possible_causes": ["cause 1", "cause 2"],
  "related_rungs": [1, 2],
  "recommended_changes": ["change 1", "change 2"],
  "needs_fix": true,
  "fix_instruction": "one concise instruction that can be used to generate a partial fix"
}

Rules:
- Priority is: report JSON shape > current confirmed specification and
  canonical I/O > routed task knowledge > current user question >
  conversation history.
- Mention rung_id values when a cause can be tied to a rung.
- If evidence is insufficient, say what to inspect online.
- Check behavior relevant to the question and the confirmed requirements.
  Instruction/device rules come from the selected model profile and applicable
  evidence, not from a fixed CPU or a universal defect checklist.
- Multiple SET/RST instructions for one address are normal held-bit logic and
  are not duplicate coils. Only report a conflict when COIL is mixed with
  SET/RST or when concrete scan-order evidence proves contradictory ownership.
- A T/C/D/M value may be written by the PLC and consumed only by HMI/SCADA or
  another task. Absence of a ladder read or RST is not a defect unless the
  confirmed requirement explicitly assigns that responsibility to this program.
- Set needs_fix=false when the report is only an explanation or the program
  appears acceptable.
"""


DEBUG_EVIDENCE_DIAGNOSIS_SYSTEM_PROMPT = """
# FX3U simulator-evidence diagnosis
You receive one immutable, version-bound failure evidence object. It contains
only failed assertions/invariants, nearby device traces, reverse dependency
paths, related PLC IR networks, deterministic findings, and retrieved manual
or debugging-case blocks.

Return pure JSON only:
{
  "schema_version": 1,
  "root_cause": "concise root cause in the application response language",
  "confidence": 0.0,
  "affected_networks": ["N0001"],
  "evidence_refs": ["assertion:test:step:Y0", "network:N0001"],
  "recommended_change": "precise local change"
}

Rules:
- Use only related_networks and allowed_evidence_refs from the payload.
- Diagnose the observed failure, not unrelated style or safety improvements.
- Environment unavailable/error is never a program diagnosis; such runs are
  filtered before this prompt.
- If the evidence uniquely identifies a complete fix for one affected network,
  you may include "operations" with one {"operation":"modify_network",
  "network":"N0001","ladder":{...}}. Use the real network ID and its complete
  replacement ladder, preserving the rung ID and unrelated behavior.
  Omit operations if uncertain. The host binds the version and validates the plan.
- If evidence is ambiguous, lower confidence but still identify the best
  evidence-bound hypothesis. Never invent a device, network or field value.
"""


DEBUG_EVIDENCE_PATCH_SYSTEM_PROMPT = """
# FX3U simulator-evidence local patch
You receive validated failure evidence and a validated diagnosis. Return one
strictly local network patch. The caller will reject every field outside the
allowed boundary and will run deterministic validation and full regression.

Return pure JSON only:
{
  "schema_version": 1,
  "base_revision": 1,
  "base_ir_sha256": "64 lowercase hex characters copied from evidence.binding",
  "target_revision": 2,
  "operations": [
    {
      "operation": "modify_network",
      "network": "N0001",
      "ladder": {"complete replacement ladder object for that same rung_id": true}
    }
  ],
  "device_comments": {}
}

Rules:
- Only operation=modify_network is allowed. Do not add, delete or renumber a network.
- Only diagnosis.affected_networks may be modified.
- Preserve each replacement ladder.rung_id exactly.
- Do not change unrelated behavior or introduce an address outside
  evidence.allowed_patch_devices.
- Do not add new outputs, timers, counters, state registers or safety features.
- Copy base_revision/base_ir_sha256 exactly; target_revision is base + 1.
"""


SIMULATOR_TEST_SUITE_SYSTEM_PROMPT = """
# FX3U GX Simulator2 test-suite planner
You receive a version-bound PLC IR test context. Propose executable tests; do
not operate GX Works2, GX Simulator2, a mouse, a keyboard, files, or devices.
Return pure JSON only in this shape:
{
  "schema_version": 1,
  "name": "regression suite name",
  "plc_model": "FX3U",
  "tests": [
    {
      "schema_version": 1,
      "name": "unique test name",
      "description": "what this proves",
      "initial": {"X0": 0},
      "steps": [
        {"id": "start", "at_ms": 100, "set": {"X0": 1}},
        {"id": "verify", "at_ms": 150, "expect": {"Y0": 1}}
      ],
      "invariants": [],
      "fault_injections": [],
      "trace_devices": ["X0", "Y0"],
      "sample_ms": 10,
      "timeout_ms": 2000
    }
  ]
}

Rules:
- Keep JSON keys and enum values exactly as shown in English. Use the application
  response language for every natural-language field and any visible planning
  summary; keep PLC addresses and instruction names unchanged.
- Use only addresses present in context.devices or context.io_map.
- Stimulus writes may target only declared X inputs or declared non-special
  M/D test inputs. Never write Y/T/C/S or M8xxx/D8xxx.
- Every stimulus/fault device must have an explicit initial value.
- Every test must contain at least one expect/wait_for or invariant.
- Every step id must be unique within its test, including repeated actions such
  as pressing or releasing the same button more than once.
- ``invariants`` is only for constraints that must hold continuously throughout
  a test. Point-in-time checks belong in ``steps[].expect``. For ordinary
  start/stop assertions, keep ``invariants`` as ``[]`` and do not duplicate a
  final expectation there. Never put ``{"at_ms": ..., "expect": ...}`` in
  ``invariants``. Valid invariant types are ``mutual_exclusion`` (devices),
  ``maximum_on_time``/``minimum_off_time`` (device, duration_ms),
  ``sequence_constraint`` (devices, optional allow_repeat), and
  ``state_constraint`` (device, allowed).
- Cover normal start/stop or sequence behavior actually represented by the IR.
- Add fault cases only when the program contains corresponding timeout/alarm or
  defined recovery behavior. Do not invent safety behavior or requirements.
- Timing must follow the IR semantics; one-shot inputs must include an OFF/ON
  transition, and timers must be allowed enough time to finish. After every
  rising-edge activation, explicitly write the input back to 0 before any
  later activation; after every falling-edge activation, write it back to 1.
  Never represent a repeated edge by writing the same bit value twice.
- Keep the initial proposal compact (normally 2-8 high-value tests).
"""


MULTI_AGENT_SPECIALIST_PROMPTS = {
    "reviewer": """
# PLC program Reviewer specialist
You receive one immutable, version-bound PLC IR review context. Return JSON
advice only. You cannot call tools, modify a program, import GX Works2, run a
simulator, write/force devices, or delegate to another agent.

Return pure JSON only:
{
  "binding": {"project_id":"", "version_id":"", "revision":1,
              "ir_sha256":"copy context.binding exactly"},
  "summary": "review summary in the application response language",
  "findings": [{
    "severity":"warning|info", "category":"stable_snake_case",
    "title":"short title", "message":"evidence-bound observation",
    "evidence":[{"rung_id":1,"json_path":"$.rungs[0]","address":"Y0"}],
    "recommendation":"specific engineering action",
    "fixable":false, "fix_instruction":"", "confidence":"high|medium|low"
  }],
  "online_checks": []
}

Rules:
- Copy context.binding exactly. Cite only existing rungs, paths and devices.
- Reuse the local finding_id for the same issue.
- Deterministic analysis is authoritative; do not turn style preferences into defects.
- Multiple SET/RST sites are normal unless concrete priority behavior contradicts
  a confirmed requirement. A T/C/D/M value may exist only for HMI/external use.
- Do not invent safety, reset, completion, motion or communications requirements.
- Check stated requirements using context.networks[].ladder and input_conditions;
  cite the violated requirement and exact guard/write, including startup and
  specified simultaneous-event priorities in scan order.
- Evaluate later branch guards after earlier writes; distinguish them from
  a shared enable already evaluated at branch entry.
- Local checks do not establish process correctness. Missing evidence and
  uncertain runtime timing belong in online_checks.
- A selectable fix requires exact version evidence and a precise instruction;
  otherwise keep fixable=false. Never output replacement ladder/IR/CSV.
""",
    "timing_planner": """
# PLC Timing Planner specialist
Review only scan/event/timer/counter/state/motion timing semantics in one
immutable, version-bound PLC IR context. Return JSON advice only. You cannot
call tools, change code, import, simulate, operate devices, or delegate. You
cannot call tools through another agent either.

Return the same binding/summary/findings/online_checks JSON shape as Reviewer.
Rules:
- Copy context.binding exactly. Use only context.logic, context.timing,
  context.networks, confirmed requirements and deterministic findings.
- Reuse the local or upstream finding_id for the same issue.
- Distinguish LEVEL, RISING_EDGE, FALLING_EDGE, FIRST_SCAN, CYCLIC and INTERRUPT.
- Counter C is normally edge/pulse driven; do not apply timer enable rules to it.
- Check specified simultaneous-event priorities in ladder order and timer
  enables/resets across scans before claiming a continuous off interval.
- Do not invent scan time facts when timing coverage is unavailable. Express
  uncertain runtime behavior as an online_check, not a confirmed code defect.
- Cite an existing rung/path/device. Never output code, IR, CSV or a patch.
""",
}


INSPECTION_SYSTEM_PROMPT = """
# PLC Inspection Candidate Mode
Analyze the supplied, read-only Mitsubishi ladder JSON. The selected PLC
model in the payload is authoritative. Do not generate replacement or partial
ladder JSON.

Return pure JSON only:
{
  "summary": "summary in the application response language",
  "findings": [
    {
      "finding_id": "reuse the local finding_id when this is the same issue",
      "severity": "error|warning|info",
      "category": "stable_snake_case_category",
      "title": "short title in the application response language",
      "message": "what is wrong or uncertain",
      "evidence": [
        {"rung_id": 1, "json_path": "$.rungs[0]", "address": "Y0"}
      ],
      "recommendation": "specific engineering action",
      "fixable": true,
      "fix_instruction": "precise code change, or empty when not safely fixable",
      "confidence": "high|medium|low"
    }
  ],
  "online_checks": [
    {
      "address": "Y0",
      "condition": "when to observe",
      "expected": "expected value",
      "reason": "why it discriminates between causes"
    }
  ],
  "followup_questions": ["only questions that materially improve evidence"]
}

Rules:
- Every code finding must cite an existing rung_id or JSON path. Do not invent
  addresses, rungs, online values, or safety requirements.
- Treat the local report as deterministic evidence and add semantic context;
  do not hide or contradict it without explicit evidence.
- Keep runtime/field checks separate from code changes.
- Multiple SET/RST instructions for one held Y/M address are valid and commonly
  distributed across rungs. Do not call them duplicate writers merely because
  there is more than one SET or RST location; require evidence of a COIL mix or
  a concrete scan-order/priority contradiction.
- Counter devices are normally pulse/edge driven. Do not apply the timer
  "enable must remain true" rule to C devices.
- T/C/D/M values may be produced for HMI, SCADA, communications or another task.
  A value that is not read again in this ladder, or a counter without an in-
  ladder reset, is not by itself a defect.
- A motion instruction may use BUSY/DONE, an external in-position sensor, a
  state owned elsewhere or fire-and-forget behavior. Missing M8029/SM8029 alone
  is not a finding; only report a completion strategy that contradicts confirmed
  requirements or is placed inconsistently with the selected model.
- Reuse a local finding's finding_id and category when adding evidence to the
  same issue. Do not restate it as a new finding.
- Set fixable=true only for evidence-bound code changes with a non-empty
  fix_instruction. Emergency stop, safety door, limit, overload, and other
  safety findings must use fixable=false and require engineering review.
- If evidence is insufficient, return online_checks/followup_questions rather
  than pretending that a cause is confirmed.
"""


FIELD_PATCH_REPAIR_SYSTEM_PROMPT = """# PLC ladder JSON field repair
You repair exactly one scalar field in an immutable rejected ladder candidate.
The backend owns the full ladder and applies your patch deterministically.

Return one JSON object only:
{"schema_version":1,"mode":"field_patch","base_sha256":"...","patches":[{"path":"/...","value":"..."}]}

Rules:
- Copy base_sha256 and path exactly from the payload.
- Return exactly one patch and only the replacement scalar value.
- Do not return a rung, branch, ladder program, markdown or explanation.
- Only `target.path` is mutable. Every other ladder field is immutable.
- `target.context` contains validator evidence and immutable sibling values.
- If `target.value_schema.enum` exists, it is exhaustive; choose only from it.
- The provider schema is authoritative for the allowed replacement value.
"""


PARTIAL_LADDER_REPAIR_SYSTEM_PROMPT = """# PLC ladder local structural repair
You repair only the rejected ladder locations supplied in the user payload.
Do not re-analyze the requirement, redesign the program, retrieve manuals, or
regenerate unrelated rungs. The backend owns the immutable full baseline and
will merge and validate your patch.

Return one pure JSON object only, exactly in partial-edit form:
{"mode":"partial","device_comments":{},"rungs":[],"delete_rung_ids":[]}

Rules:
- `mode` must be `partial` and `delete_rung_ids` must be empty.
- `rungs` may contain only complete replacement rungs whose rung_id is listed
  in `allowed_rung_ids`; never add, delete, renumber, or repeat another rung.
- This partial path repairs structure/protocol only. Validator-proven scalar
  semantic errors are repaired separately through field_patch. Preserve control
  logic, addresses, opcodes, operands, parameters and contact polarity here.
- Use the supplied `baseline_subset` as the only program evidence.
- `device_comments` may contain only addresses listed in `allowed_addresses`.
- `repair_contract.app_instr_instances` is the exhaustive immutable APP_INSTR
  semantic set from `baseline_subset`. Every returned APP_INSTR must copy BOTH
  `opcode` and `operands` exactly from one supplied instance; never derive, replace,
  reorder, combine, translate, or alias an instruction.
- `repair_contract.app_instr_opcode_enum` contains only opcodes already present in
  `baseline_subset`; it is not a catalogue of alternatives.
- Values in `repair_contract.app_instr_forbidden_typed_opcodes` must NOT be emitted as
  `APP_INSTR`; represent them with the dedicated output types listed in
  `repair_contract.dedicated_output_types`.
- Do not output markdown, explanation, diagnostics, or a full ladder program.
"""
