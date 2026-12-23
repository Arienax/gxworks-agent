# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""CPU-specific FBD interfaces and candidate design checks."""
from collections import Counter, defaultdict
import re

from gx3.devices import split_device
from gx3.fbddb import FBD_DECLARATION_SUPPORT, fbd_project_interfaces
from gx3.labels import global_label_declarations
from gxworks3 import catalog_cache
from plc.identifiers import gx3_name
from plc.st_frontend import STParseError, parse_source


_AUTHORING_RULES = (
    "每条触点梯级显式放置 leftPowerRail。网络中没有上游驱动的首触点或首线圈必须由它连入。"
    "并联的首触点分别连接同一个母线输出。母线节点的连接端点省略 port。",
    "inVariable 和 outVariable 使用 key、kind、symbol。类型放在标签声明的 data_type，变量节点省略 type_name。"
    "block 使用 type_name，不带 symbol，目录要求实例时带 instance_name，且要声明该实例。",
    "新建 ST FB 的固定端口含 BOOL EN 和 ENO，此外还有它的 VAR_INPUT 与 VAR_OUTPUT。"
    "给每个调用实例接全输入，EN 可由母线或可见条件驱动。需要跨扫描保持的内部状态用私有 VAR，"
    "通过单独的 VAR_OUTPUT 向主图公开结果。st_text 仅填可执行 ST 语句。"
    "FUNCTION_BLOCK 外壳和变量声明由 new_pous 与 local_labels 提供。"
    "使用有类型和用途的名称，例如 bStartRequest 和 bRunState，避免使用与指令相同的短名称。FX5U 的 ST FB 输入请用 bStopRequest 一类名称，避免使用 Stop。"
    "多实例验收可将各实例 ENO 和定时块 ET 分别接到独立诊断标签。",
    "inVariable 是数值或布尔操作数源，没有输入引脚。只含数值块的网络可以直接从 inVariable 开始。",
    "局部标签使用有意义的英文名称，如 zeroValue、presetTime、waitElapsed。避免 T250、M10、D100 等软元件地址，也避免 K0 这样的常量拼写。",
    "可调参数用带 initial 的类型标签作 inVariable。FX5U 的固定 INT 操作数写成 K 十进制常量，例如阈值 12 写 K12、计数预置 2 写 K2。"
    "常量写在节点的 symbol 中，不创建同名标签。"
    "INT 标签的 initial 使用整数，TIME 标签的 initial 使用 T#250ms 这类时间字符串。"
    "数值重载块可设置 data_type，取目录 value_types。DINT 和 REAL 重载至少接一个对应类型的输入，"
    "如同类型标签或已有明确返回类型的块。采用 global_labels.device 分配仿真可观测的设备位置时，"
    "32 位数值使用连续两个字，避免相邻输出重叠。X、Y 和 M 等既定布尔地址直接用于节点的 symbol。"
    "已有且唯一的标签组可离线新增 INT、TIME、REAL 标量。新建标签组和 ST 功能块需本机适配器登记。",
    "不要为 X/Y 地址创建标签或仅把地址写进标签注释。给带使能的梯形块接现场开关时，从左母线经实际 X 地址触点驱动 EN。",
)

_INTENTS = (
    ("guarded_division", r"\bdiv_e\b|防除零|除零保护|除数.{0,18}(?:非零|不等于\s*0|!=\s*0)|guarded division",
     ("NE", "DIV_E", "SEL"), "先判断除数是否非零，将 BOOL 结果接条件除法的使能。"
                             "除数为零时由明确的安全值路径驱动输出，避免先执行无条件除法。"),
    ("real_scaling", r"浮点.{0,16}(?:换算|缩放|线性|量程)|\breal\b.{0,18}(?:换算|缩放|量程)|floating.point.{0,14}scal",
     ("INT_TO_REAL", "MUL", "DIV", "LIMIT"),
     "在乘除前将原始整数转换为 REAL。运算和限幅使用 REAL 签名及 REAL 常量，保持小数精度。"),
    ("numeric_conversion", r"\b(?:int_to_real|real_to_int|int_to_dint|dint_to_int|dint_to_real|real_to_dint)\b"
                           r"|类型转换|转为浮点|转成浮点|convert.{0,10}(?:real|dint|int)",
     ("INT_TO_REAL", "REAL_TO_INT", "INT_TO_DINT", "DINT_TO_INT", "DINT_TO_REAL", "REAL_TO_DINT"),
     "按源类型与目的类型选择明确的转换，缩窄到 INT 时确认值在有符号 16 位范围。"),
    ("count_to_zero_pulse", r"(?:减计数|扣减|递减|decrement|count down).{0,96}(?:等于零|为零|到零|reaches zero)"
                           r".{0,26}(?:脉冲|pulse)",
     ("F_TRIG", "CTD", "EQ", "TP", "GT"),
     "减计数器到零后保持。仅当本次下降沿确实让计数从正数变为零时触发。"
     "依次执行：F_TRIG 更新单扫描下降沿位、保存计数大于零的 BOOL、CTD 更新计数、EQ 判断新计数等于零。"
     "现场下降沿输入和装载输入用各自的左母线及实际 X 地址触点驱动 F_TRIG.CLK、CTD.LD。"
     "将这两个判断、下降沿脉冲和未装载条件串联驱动 TP。FX5U 的固定计数预置使用 K 常量。"
     "TP.PT 的固定脉宽直接连接时长常量，例如 inVariable 的 symbol 为 T#250ms。固定脉宽不依赖局部标签初值。"),
    ("pulse_observation", r"(?:观测|观察|读取|monitor|observe).{0,36}(?:上升沿|脉冲|pulse).{0,20}(?:次数|累计|count)",
     ("R_TRIG", "CTU"), "仿真点读可能跨过短脉冲。需要计数时，在输出线圈之后读取同一实际输出位，"
     "用 R_TRIG 和 CTU 记录实际上升沿次数，从映射到整数字的 CV 读回。观察网络不参与控制。"),
    ("falling_down_count", r"(?:下降沿|falling edge).{0,24}(?:减计数|递减|向下计数|count down|decrement)"
                           r"|(?:减计数|递减|count down|decrement).{0,24}(?:下降沿|falling edge)",
     ("F_TRIG", "CTD"), "用下降沿检测产生一个扫描周期的脉冲，再由减计数器在该脉冲的上升沿扣减一次。"),
    ("multiplexer", r"\bmux\b|multiplex|多路选择|(?:[三四五六七八九十\d]路|配方).{0,14}(?:选择|选值|切换)"
                    r"|(?:选择|选取|切换).{0,12}(?:配方|路数据)",
     ("MUX",), "整数索引从 0 开始，0 选第一路。选择值的范围为 0 到数据路数减 1，数据输入与结果使用同一类型。"
               "候选的 input_count 填数据路数，选择引脚不计入。处理越界值后再将选择结果用于下游。"),
    ("selection", r"\bsel\b|select|选择|选通|选值|切换",
     ("SEL",), "布尔信号二选一，FALSE 取第一路，TRUE 取第二路。"),
    ("limit", r"\blimit\b|\bclamp\b|限幅|钳位|限位|限值|上下限",
     ("LIMIT",), "下限、输入与上限使用同一类型，且下限应小于等于上限。"),
    ("extrema", r"\b(?:min|max|minimum|maximum)\b|最小值|最大值|取小|取大|较大值|较小值",
     ("MAX", "MIN"), "从同类型数据中取最大值或最小值。"),
    ("conditional_move", r"\b(?:d?mov|emov)\b|conditional.{0,15}(?:move|copy)|条件.{0,12}(?:传送|传值|搬运|赋值|移动)",
     ("MOV",), "布尔条件成立时传送数据，源和目标使用匹配的字宽。"
     "既定 X 地址接为由左母线驱动的触点，触点串入 MOV.EN，EN 断开时保留上一结果。"),
    ("pulse_timer", r"\btp\b|pulse timer|one[ -]?shot|单脉冲|脉冲定时|脉冲延时|定宽脉冲",
     ("TP",), "触发信号上升沿产生一个固定宽度的脉冲，脉宽和已逝时间为 TIME。"),
    ("off_delay", r"\btof\b|off[ -]?delay|delay[ -]?off|断电延时|断开延时|关断延时|延时断开|延时关闭",
     ("TOF",), "输入撤销后仍需保持一段时间，预置和已逝时间为 TIME。"),
    ("on_delay", r"\bton\b|on[ -]?delay|delay[ -]?on|接通延时|通电延时|延时接通|延时开启",
     ("TON",), "输入持续成立后才允许动作，预置和已逝时间为 TIME。"),
    ("up_down_count", r"\bctud\b|up[ /-]+down counter|增减计数|加减计数|双向计数|可逆计数",
     ("CTUD",), "增、减事件分别接入计数器，区分清零和装载，并使用有符号 INT 预置和计数值。"),
    ("down_count", r"\bctd\b|down[ -]?count|decrement|减计数|向下计数|递减",
     ("CTD",), "减计数在计数输入的上升沿触发，计数值到零后保持。先用装载条件写入有符号 INT 预置。"),
    ("edge_counting", r"\bctu\b|edge.{0,15}count|count.{0,15}edge|(?:上升沿|脉冲).{0,15}(?:计数|累加)|加计数",
     ("CTU",), "增计数在计数输入的上升沿触发，预置和计数值使用有符号 INT。"),
    ("falling_edge", r"\bf_trig\b|falling edge|下降沿",
     ("F_TRIG",), "输入从 TRUE 变成 FALSE 时输出一个扫描周期的 BOOL 脉冲。"),
    ("rising_edge", r"\br_trig\b|rising edge|上升沿",
     ("R_TRIG",), "输入从 FALSE 变成 TRUE 时输出一个扫描周期的 BOOL 脉冲。"),
    ("equal", r"\beq\b|==|(?<![!<>])=(?!=)|(?<!不)(?<!大于)(?<!小于)等于|(?<!不)相等|(?<!not )(?<!or )\bequal(?:s|ity)?\b(?! to or)",
     ("EQ",), "比较同类型的值是否相等，结果为 BOOL。"),
    ("not_equal", r"\bne\b|!=|<>|不等于|不相等|not equal",
     ("NE",), "比较同类型的值是否不同，结果为 BOOL。"),
    ("comparison", r"\bge\b|>=|≥|greater than or equal|大于等于|不少于|不低于",
     ("GE",), "左值大于或等于右值时输出 TRUE。"),
    ("less_equal", r"\ble\b|<=|≤|less than or equal|小于等于|不多于|不高于|至多",
     ("LE",), "左值小于或等于右值时输出 TRUE。"),
    ("greater", r"\bgt\b|(?<![<])>(?!=)|greater than(?! or equal)|大于(?!等于)|超过",
     ("GT",), "左值严格大于右值时输出 TRUE。"),
    ("less", r"\blt\b|<(?![=>])|less than(?! or equal)|小于(?!等于)|(?<!不)低于",
     ("LT",), "左值严格小于右值时输出 TRUE。"),
    ("range_comparison", r"区间比较|范围判断|范围比较|超出范围|range check|within range",
     ("GE", "LE", "GT", "LT"), "闭区间同时满足两个包含端点的条件，开区间使用严格比较。"),
    ("arithmetic", r"加减乘除|四则|线性换算|线性变换|linear scal|arithmetic",
     ("ADD", "SUB", "MUL", "DIV"), "以同类型数据做四则运算。按运算顺序连接，防止中间结果超出字宽，且除数不可为零。"),
    ("addition", r"\badd(?:ition)?\b|加法|求和|相加", ("ADD",), "计算输入之和。"),
    ("subtraction", r"\bsub(?:tract(?:ion)?)?\b|减法|求差|相减", ("SUB",), "从第一个输入减去第二个输入。"),
    ("multiplication", r"\bmul(?:tiply|tiplication)?\b|乘法|相乘", ("MUL",), "计算输入之积，注意结果字宽。"),
    ("division", r"\bdiv(?:ide|ision)?\b|除法|相除|除以", ("DIV",), "第一个输入除以第二个。INT 结果取整数商，除数必须非零。"),
)
_PIN_CLASSES = {"VAR_INPUT": "inputs", "VAR_OUTPUT": "outputs"}
_PHYSICAL_IO = re.compile(r"\b[XY][0-9][0-9A-F]*\b", re.I | re.ASCII)
_INSTANCE_COUNT = re.compile(
    r"([0-9]+|[一二两三四五六七八九十]+)\s*(?:个|路|套)?\s*(?:(?:相互|互相)?(?:独立|不同|单独)的?)?\s*"
    r"(?:(?:ST\s*)?(?:FB|功能块)\s*)?实例"
    r"|\b([0-9]+|two|three|four|five|six|seven|eight|nine|ten)\s+(?:(?:independent|separate|distinct)\s+)?"
    r"(?:(?:FB|function block)\s+)?instances\b", re.I)
_NUMBERS = {**dict(zip("一二三四五六七八九十", range(1, 11))),
            **dict(zip("two three four five six seven eight nine ten".split(), range(2, 11))), "两": 2}


def _reuse_intent(requirement):
    def requested_count(token):
        if token.isdecimal():
            return int(token)
        if "十" in token and token != "十":
            tens, _, units = token.partition("十")
            return 10 * _NUMBERS.get(tens, 1) + _NUMBERS.get(units, 0)
        return _NUMBERS.get(token, 0)

    counts = [requested_count((chinese or english).casefold()) for chinese, english in _INSTANCE_COUNT.findall(requirement)]
    minimum = max(counts, default=0)
    explicit = re.search(r"显式.{0,6}复用|多实例.{0,8}(?:复用|FB|功能块)|复用.{0,8}多实例|"
                         r"\b(?:multi[ -]?instance.{0,12}(?:FB|function block)|(?:multi[ -]?instance|explicit).{0,20}reuse)\b",
                         requirement, re.I)
    if minimum < 2 and not explicit:
        return None
    visible = re.search(r"主图|图上|外部|可见|\bmain (?:fbd|diagram|graph)\b|\b(?:visible|external)\b", requirement, re.I)
    fields = [field for field, pattern in (
        ("visible_blocks", r"\b(?:TON|TOF|TP|timer|timing)\b|定时|延时"),
        ("protection_symbols", r"保护|联锁|\b(?:protection|interlock)\b"),
        ("output_symbols", r"输出|\boutputs?\b"),
    ) if visible and re.search(pattern, requirement, re.I | re.ASCII)]
    result = dict(min_instances=max(minimum, 2), main_diagram_fields=fields)
    shared = re.findall(r"\b(X[0-9A-F]+)\b\s*(?:为|是).{0,16}(?:共用|公共).{0,6}(?:保护|许可)"
                        r"|(?:共用|公共).{0,8}(?:保护|许可).{0,8}\b(X[0-9A-F]+)\b", requirement, re.I)
    if shared:
        result["shared_protection_symbols"] = list(dict.fromkeys((left or right).upper() for left, right in shared))
        result["shared_protection_rule"] = "把公共保护的实际软元件接入每个受保护输出的条件路径。"
    return result


def _fb_interface(name, rows, source, *, en_eno=True):
    if not gx3_name(name):
        return None
    ports = {"inputs": [], "outputs": []}
    if en_eno:
        ports = {"inputs": [dict(name="EN", type="BOOL")], "outputs": [dict(name="ENO", type="BOOL")]}
    seen = {"en", "eno"} if en_eno else set()
    for row in rows:
        storage = (row.get("class") or "").upper()
        if storage == "VAR_IN_OUT":
            return None
        if storage not in _PIN_CLASSES:
            continue
        pin = row.get("name")
        data_type = row.get("data_type") or row.get("type")
        if (not gx3_name(pin) or pin.casefold() in seen
                or not isinstance(data_type, str) or not data_type.strip() or data_type.startswith("unknown_type:")):
            return None
        seen.add(pin.casefold())
        if row.get("dimensions"):
            dimensions = ", ".join(f"{d['start']}..{d['start'] + d['count'] - 1}" for d in row["dimensions"])
            data_type = f"ARRAY [{dimensions}] OF {data_type}"
        ports[_PIN_CLASSES[storage]].append(dict(name=pin, type=data_type))
    return dict(name=name, source=source, requires_instance=True, **ports)


def _st_interfaces(pous, source):
    for pou in pous:
        if pou.get("pou_type") == "function_block":
            yield _fb_interface(pou.get("name"), pou.get("local_labels") or (), source,
                                en_eno=pou.get("en_eno", True))


def build_gx3_fbd_context(cpu, version, requirement, project=None, *, new_pous=(), member=None, worksheet_id=None):
    """Return callable interfaces, ordered by the requirement's FBD intent."""
    native = catalog_cache.fbd_block_catalog(cpu, version)
    available = {name.casefold(): block for name, block in native.items()}
    saved, declarations = fbd_project_interfaces(project or {}, member=member, worksheet_id=worksheet_id)
    for block in (*_st_interfaces(saved, "saved_st_fb"), *_st_interfaces(new_pous, "new_st_fb")):
        if block is not None:
            available.setdefault(block["name"].casefold(), block)
    intents, priority = [], []
    lower = (requirement or "").casefold()
    for intent, pattern, names, conditions in _INTENTS:
        if not re.search(pattern, lower, re.ASCII):
            continue
        admitted = [name.casefold() for name in names if name in native]
        priority.extend(admitted)
        intents.append(dict(intent=intent, conditions=conditions,
                            blocks=[available[name]["name"] for name in admitted],
                            status="available" if admitted else "interface_unavailable"))
    mentioned = [name for name in available if (re.search(rf"\b{re.escape(name)}\b", lower, re.ASCII)
                                                if name.isascii() else name in lower)]
    ordered = dict.fromkeys((*priority, *mentioned, *available))
    result = dict(cpu=cpu, version=version, blocks=[available[name] for name in ordered], intents=intents,
                  local_labels=declarations, global_labels=global_label_declarations((project or {}).get("labels", {})),
                  authoring_rules=list(_AUTHORING_RULES), declaration_support=dict(FBD_DECLARATION_SUPPORT))
    physical_io = sorted({symbol.upper() for symbol in _PHYSICAL_IO.findall(requirement or "")})
    if physical_io:
        result["named_io_addresses"] = physical_io
    if (cpu == "FX5U" and any(item["intent"] == "count_to_zero_pulse" for item in intents)
            and not re.search(r"可调|可设|adjustable|configurable", lower)
            and re.search(r"[0-9]+\s*(?:ms|毫秒|s|秒)\s*(?:单脉冲|脉冲|pulse)", lower)):
        result["fixed_pulse_duration"] = True
    if reuse := _reuse_intent(requirement or ""):
        result["reuse_intent"] = reuse
    return result


def _simple_body(pou, native_types):
    # Only classify pure, short assignments or IF branches targeting declared outputs.
    rows = pou.get("local_labels") or ()
    if any(row.get("class") not in _PIN_CLASSES for row in rows):
        return False
    outputs = {row["name"].upper() for row in rows if row.get("class") == "VAR_OUTPUT"}
    if not isinstance(pou.get("st_text"), str):
        return False
    try:
        body = parse_source(pou["st_text"])
    except (STParseError, ImportError):
        return False
    if len(body.units) != 1 or body.units[0].declarations:
        return False

    def expression(node):
        if node.kind == "atom":
            return True
        if node.kind in {"binary", "unary"}:
            return all(expression(part) for part in node[2:-1])
        if node.kind == "named" and node[2] == ":=":
            return expression(node[3])
        return node.kind == "call" and node[1] in native_types and all(expression(arg) for arg in node[2])

    def count(statements, depth=0):
        if depth > 2:
            return 9
        total = 0
        for statement in statements:
            if statement.kind == "assign" and statement[1].kind == "atom" and statement[1][1] in outputs:
                if not expression(statement[2]):
                    return 9
                total += 1
            elif statement.kind == "if" and all(expression(condition) for condition, _ in statement[1]):
                total += 1 + sum(count(branch, depth + 1) for _, branch in statement[1])
                total += count(statement[2] or (), depth + 1)
            else:
                return 9
        return total

    return 0 < count(body.units[0].body) <= 5


def _issue(code, path, message, repair, *, severity="error", evidence=None):
    return dict(code=code, severity=severity, message=message, path=path, repair=repair, evidence=evidence or {})


def _visible_network(nodes, connections):
    driven = {edge["target"]["node"] for edge in connections}
    driving = {edge["source"]["node"] for edge in connections}
    for node in nodes:
        key, kind = node["key"], node["kind"]
        name = (node.get("type_name") or "").casefold()
        symbol = (node.get("symbol") or "").casefold()
        if kind == "block" and name and key in driven and key in driving:
            yield "visible_blocks", name
            if instance := node.get("instance_name"):
                yield "visible_blocks", instance.casefold()
        if kind in {"contact", "inVariable"} and symbol and key in driving:
            yield "protection_symbols", symbol
        if kind in {"coil", "outVariable"} and symbol and key in driven:
            yield "output_symbols", symbol


_TYPED_LITERALS = {"BOOL", "INT", "DINT", "UINT", "UDINT", "WORD", "DWORD", "REAL", "LREAL", "STRING"}
_WORD_DEVICES = {"D", "SD", "W", "SW", "R", "ZR"}
_BIT_DEVICES = {"X", "Y", "M", "SM", "L", "B", "SB"}
_BARE_WORD = "裸字软元件"


def _signal_type(node, block, port, direction, declarations, cpu):
    kind = node.get("kind")
    if kind == "block":
        pins = block[direction] if block else ()
        if port is None and len(pins) == 1:
            return pins[0]["type"]
        return next((pin["type"] for pin in pins if pin["name"] == port), None)
    if kind in {"contact", "coil", "leftPowerRail"}:
        return "BOOL"
    symbol = (node.get("symbol") or "").strip().upper()
    if symbol in declarations:
        return declarations[symbol]
    if symbol in {"TRUE", "FALSE"}:
        return "BOOL"
    prefix, separator, _ = symbol.partition("#")
    if separator:
        if prefix in {"T", "TIME"}:
            return "TIME"
        if prefix in _TYPED_LITERALS:
            return prefix
    if cpu and (address := split_device(cpu, symbol)):
        family, _, bit = address
        if bit is not None or family in _BIT_DEVICES:
            return "BOOL"
        if family in _WORD_DEVICES:
            return _BARE_WORD
    return None


def _type_mismatch(source, target):
    if not source or not target or source.upper() == target.upper():
        return False
    if _BARE_WORD in {source, target}:
        # The native compiler can resolve bare register width and numeric type from the pin.
        return (target if source == _BARE_WORD else source).upper() in {"BOOL", "TIME"}
    return True


def _node_interfaces(nodes, interfaces, path, issues):
    result = {}
    for i, node in enumerate(nodes):
        block = interfaces.get((node.get("type_name") or "").casefold()) if node["kind"] == "block" else None
        if "input_count" in node:
            options = block.get("input_variants", {}) if block else {}
            counts = options.get("counts", [])
            count = node["input_count"]
            if type(count) is not int or count not in counts:
                issues.append(_issue("FBD_INPUT_COUNT_UNAVAILABLE", f"{path}.nodes[{i}].input_count",
                                     "该块没有这种已验证的数据路数。",
                                     "使用 allowed 中的路数。固定接口的块请省略 input_count。",
                                     evidence={"requested": count, "allowed": counts}))
            else:
                base = block["inputs"]
                extra = options["additional_inputs"][:count - counts[0]]
                block = dict(block, inputs=[*base, *extra])
        if "data_type" in node:
            dtype = node["data_type"]
            options = block.get("value_types", ()) if block else ()
            if dtype not in options:
                issues.append(_issue("FBD_VALUE_TYPE_UNAVAILABLE", f"{path}.nodes[{i}].data_type",
                                     "该块的目录中没有所选数值签名。",
                                     "使用目录 value_types 中的类型。固定类型的块省略 data_type。",
                                     evidence={"requested": dtype, "allowed": options}))
            else:
                block = dict(block, selected_value_type=dtype)
                for side in ("inputs", "outputs"):
                    block[side] = [dict(pin, type=dtype) if pin["type"] == "INT" and pin["name"] != "K" else pin
                                   for pin in block[side]]
        result[node["key"]] = block
    return result


def normalize_fbd_wiring(candidate, context):
    """Match declared pins and fixed INT literals without inferring types or connections."""
    from copy import deepcopy

    changes = []
    interfaces = {row["name"].casefold(): row for row in context["blocks"]}
    result = deepcopy(candidate)
    for n, network in enumerate(result.get("networks") or ()):
        nodes = network.get("nodes") or ()
        root = f"networks[{n}]"
        errors = []
        blocks = _node_interfaces(nodes, interfaces, root, errors)
        if errors or len(blocks) != len(nodes):
            continue
        targets = defaultdict(set)
        for i, edge in enumerate(network.get("connections") or ()):
            for side, direction in (("source", "outputs"), ("target", "inputs")):
                end = edge[side]
                block, port = blocks.get(end["node"]), end.get("port")
                if not block or not port:
                    continue
                matches = [pin["name"] for pin in block[direction] if pin["name"].casefold() == port.casefold()]
                if len(matches) == 1 and matches[0] != port:
                    end["port"] = matches[0]
                    changes.append(dict(path=f"{root}.connections[{i}].{side}.port", before=port, after=matches[0]))
            target = edge["target"]
            dtype = _signal_type({"kind": "block"}, blocks.get(target["node"]), target.get("port"),
                                 "inputs", {}, context["cpu"])
            targets[edge["source"]["node"]].add(dtype)
        for i, node in enumerate(nodes):
            symbol = node.get("symbol") or ""
            if (context["cpu"] == "FX5U" and node["kind"] == "inVariable" and targets[node["key"]] == {"INT"}
                    and re.fullmatch(r"INT#[+-]?[0-9]{1,5}", symbol, re.I | re.ASCII)
                    and -32768 <= (value := int(symbol[4:])) <= 32767):
                node["symbol"] = f"K{value}"
                changes.append(dict(path=f"{root}.nodes[{i}].symbol", before=symbol, after=node["symbol"]))
    return result, changes


def lint_gx3_fbd_candidate(candidate, context, *, reuse_requirements=()):
    """Check candidate interfaces, one-off ST wrappers and explicit graph requirements."""
    issues, calls = [], defaultdict(list)
    visible = defaultdict(set)
    interfaces = {row["name"].casefold(): row for row in context.get("blocks", ())}
    new_pous = candidate.get("new_pous") or ()
    declarations = {row["name"].upper(): row["data_type"].upper()
                    for rows in (context.get("global_labels", ()), candidate.get("global_labels") or (),
                                 context.get("local_labels", ()), candidate.get("local_labels") or ())
                    for row in rows}
    time_initials = {}
    if context.get("fixed_pulse_duration"):
        time_initials = {row["name"].casefold(): row["initial"] for row in candidate.get("local_labels") or ()
                         if row["data_type"].upper() == "TIME" and isinstance(row.get("initial"), str)}
    for block in _st_interfaces(new_pous, "new_st_fb"):
        if block is not None:
            interfaces.setdefault(block["name"].casefold(), block)

    for net_index, network in enumerate(candidate.get("networks") or ()):
        nodes = network.get("nodes") or ()
        connections = network.get("connections") or ()
        for field, value in _visible_network(nodes, connections):
            visible[field].add(value)
        by_key = {node["key"]: node for node in nodes}
        root = f"networks[{net_index}]"
        selected = _node_interfaces(nodes, interfaces, root, issues)
        typed_inputs = set()
        driven = {edge["target"]["node"] for edge in connections}
        for index, node in enumerate(nodes):
            symbol = node.get("symbol") or ""
            if (context.get("cpu") == "FX5U" and node["kind"] == "inVariable"
                    and re.fullmatch(r"INT#[+-]?[0-9]+", symbol, re.I | re.ASCII)):
                constant = "K" + symbol.split("#", 1)[1].lstrip("+")
                issues.append(_issue("FBD_INT_LITERAL_SYNTAX", f"{root}.nodes[{index}].symbol",
                                     f"FX5U 自由画布的直接整数操作数使用 K 写法，当前为 {symbol}。",
                                     f"将 symbol 改为 {constant}。可调值使用 INT 类型标签。"))
            if node["kind"] in {"contact", "coil"} and node["key"] not in driven:
                issues.append(_issue("FBD_LD_ROOT_UNPOWERED", f"{root}.nodes[{index}]",
                                     f"{node['key']} 没有接入上游电流路径。",
                                     "添加 leftPowerRail 并连接至各首触点或首线圈。已有上游时补齐该连线。",
                                     evidence={"node": node["key"], "source_kind": "leftPowerRail"}))
        for edge_index, edge in enumerate(connections):
            source, target = edge["source"], edge["target"]
            source_node = by_key.get(source["node"], {})
            target_node = by_key.get(target["node"], {})
            if target_node.get("kind") == "inVariable":
                issues.append(_issue("FBD_INVALID_SIGNAL_DIRECTION", f"{root}.connections[{edge_index}].target",
                                     "输入变量没有用于接收连线的引脚。",
                                     "删除这条连线，将输入变量作为源，直接连接需要该数值的块引脚。"))
                continue
            if ((target_node.get("type_name") or "").upper() == "TP" and target.get("port") == "PT"
                    and source_node.get("kind") == "inVariable"
                    and (initial := time_initials.get((source_node.get("symbol") or "").casefold()))):
                issues.append(_issue("FBD_FIXED_PULSE_TIME", f"{root}.connections[{edge_index}].source",
                                     "FX5U 的固定脉宽应由直接 TIME 常量驱动。",
                                     f"将 PT 操作数设为 {initial}，避免依赖局部标签的启动初值。"))
            source_type = _signal_type(source_node, selected.get(source["node"]),
                                       source.get("port"), "outputs", declarations, context.get("cpu"))
            target_type = _signal_type(target_node, selected.get(target["node"]),
                                       target.get("port"), "inputs", declarations, context.get("cpu"))
            if source_type in {"DINT", "REAL"} and source_type == target_type:
                typed_inputs.add(target["node"])
            if _type_mismatch(source_type, target_type):
                required = source_type if selected.get(source["node"]) and not selected.get(target["node"]) else target_type
                repair = f"使用 {required} 标签。若是固定值，给标签设置对应类型的初值。"
                if required == "BOOL":
                    repair = "改用匹配的 BOOL 标签或位软元件。数值条件应先用比较块产生 BOOL 结果。"
                elif required == "TIME":
                    repair = "改用 TIME 标签。固定时长可将其初值设为 T#250ms。"
                issues.append(_issue("FBD_PORT_TYPE_MISMATCH", f"{root}.connections[{edge_index}]",
                                     f"连线输出为 {source_type}，目标引脚需要 {target_type}。", repair,
                                     evidence={"source": source, "target": target, "actual": source_type,
                                               "expected": target_type}))
            for side, direction in (("source", "outputs"), ("target", "inputs")):
                end = edge[side]
                spec = selected.get(end["node"])
                if spec is None:
                    continue
                ports = [pin["name"] for pin in spec[direction]]
                if end.get("port") not in ports and (end.get("port") is not None or len(ports) != 1):
                    issues.append(_issue("FBD_UNKNOWN_PORT", f"{root}.connections[{edge_index}].{side}",
                                         f"{spec['name']} 没有对应的 {direction} 引脚。", "使用当前上下文中的引脚名。",
                                         evidence={"block": spec["name"], "port": end.get("port"), "allowed": ports}))

        for node_index, node in enumerate(nodes):
            if node["kind"] != "block":
                continue
            path = f"{root}.nodes[{node_index}]"
            name = node.get("type_name") or ""
            block = interfaces.get(name.casefold())
            if block is None:
                issues.append(_issue("FBD_UNKNOWN_BLOCK", f"{path}.type_name", f"{name!r} 的 FBD 接口未证实。",
                                     "从当前 CPU 的上下文选择块，或提供带类型的 ST FB 声明。"))
                continue
            entered_type = (selected.get(node["key"]) or {}).get("selected_value_type")
            if entered_type in {"DINT", "REAL"} and node["key"] not in typed_inputs:
                issues.append(_issue("FBD_WIDE_TYPE_NEEDS_TYPED_INPUT", f"{path}.data_type",
                                     f"{name} 的 {entered_type} 重载缺少明确类型的输入。",
                                     f"至少将一个数值输入连接到 {entered_type} 标签或对应类型的块输出。"))
            instance = node.get("instance_name")
            calls[name.casefold()].append((instance, path))
            if block["requires_instance"] and not instance:
                issues.append(_issue("FBD_INSTANCE_REQUIRED", f"{path}.instance_name", f"{name} 需要实例。",
                                     "指定独立的局部 FB 实例，并声明其数据类型。"))

    physical = set(context.get("named_io_addresses", ()))
    used = visible["protection_symbols"] | visible["output_symbols"]
    for group in ("global_labels", "local_labels"):
        for index, row in enumerate(candidate.get(group) or ()):
            if row["name"].casefold() not in used or row.get("device"):
                continue
            aliases = set(_PHYSICAL_IO.findall((row.get("comment") or "").upper()))
            missing = sorted(symbol for symbol in physical & aliases if symbol.casefold() not in used)
            if missing:
                issues.append(_issue("FBD_ADDRESS_IN_LABEL_COMMENT", f"{group}[{index}].name",
                                     "标签注释中的 I/O 地址没有接到画布。",
                                     "使用实际 X/Y 地址作为对应触点、线圈或变量的 symbol。",
                                     evidence={"addresses": missing}))

    required_types = {requirement["type_name"].casefold() for requirement in reuse_requirements
                      if requirement.get("type_name") and requirement.get("min_instances", 2) > 1}
    reuse_intent = context.get("reuse_intent")
    if reuse_intent:
        minimum = reuse_intent["min_instances"]
        accepted = [requirement for requirement in reuse_requirements
                    if requirement.get("type_name") and requirement.get("min_instances", 2) >= minimum]
        missing = [field for field in reuse_intent["main_diagram_fields"]
                   if not any(requirement.get(field) for requirement in reuse_requirements)]
        if not accepted or missing:
            issues.append(_issue("FBD_REUSE_REQUIREMENTS_MISSING", "reuse_requirements", "候选缺少需求中明确的复用验收条件。",
                                 "为复用 FB 指定 type_name 和 min_instances，并填写需求明确要求在主图可见的块和信号。",
                                 evidence={"min_instances": minimum, "missing_main_diagram_fields": missing}))
    native_types = {row["name"].upper() for row in interfaces.values()
                    if row.get("source") == "gx_works3_native_fbd" and not row["requires_instance"]}
    for index, pou in enumerate(new_pous):
        name = pou.get("name") or ""
        key = name.casefold()
        if (pou.get("pou_type") == "function_block" and len(calls[key]) == 1 and key not in required_types
                and _simple_body(pou, native_types)):
            suggested = list(dict.fromkeys(block for intent in context.get("intents", ()) for block in intent["blocks"]))
            issues.append(_issue("FBD_ONE_OFF_ST_WRAPPER", f"new_pous[{index}]", f"{name} 只调用一次，封装了简单运算。",
                                 "将赋值、条件或选值放回主图。用当前上下文有明确接口的原生块和连线表达。",
                                 evidence={"call": calls[key][0][1], "candidate_blocks": suggested}))

    target = context.get("target") or {}
    if reuse_requirements and target.get("nodes"):
        edited = {edit["node"]: edit["symbol"] for edit in candidate.get("symbol_edits") or ()}
        existing = [dict(node, key=node["local_id"], symbol=edited.get(node["local_id"], node.get("symbol")))
                    for node in target["nodes"]]
        for field, value in _visible_network(existing, target.get("connections") or ()):
            visible[field].add(value)
        for index, node in enumerate(existing):
            if node["kind"] == "block" and node.get("type_name"):
                calls[node["type_name"].casefold()].append((node.get("instance_name"), f"target.nodes[{index}]"))

    if reuse_intent:
        missing_shared = [symbol for symbol in reuse_intent.get("shared_protection_symbols", ())
                          if symbol.casefold() not in visible["protection_symbols"]]
        if missing_shared:
            issues.append(_issue("FBD_SHARED_PROTECTION_MISSING", "networks",
                                 "主图缺少需求明确指定的公共保护软元件。",
                                 "使用实际软元件地址，并连接到所有受保护输出的条件路径。",
                                 evidence={"missing": missing_shared}))

    if (reuse_intent and "visible_blocks" in reuse_intent["main_diagram_fields"]
            and not {"ton", "tof", "tp"} & visible["visible_blocks"]):
        issues.append(_issue("FBD_REUSE_VISIBLE_TIMER", "networks", "主图缺少带输入和输出接线的定时块。",
                             "将需求对应的定时块 放在 FBD 主图并连接相应条件和结果。"))

    for index, requirement in enumerate(reuse_requirements):
        path = f"reuse_requirements[{index}]"
        name = requirement.get("type_name")
        if name:
            instances = Counter(instance.casefold() for instance, _ in calls[name.casefold()] if instance)
            minimum = requirement.get("min_instances", 2)
            if len(instances) < minimum or any(count != 1 for count in instances.values()):
                issues.append(_issue("FBD_REUSE_INSTANCE_COUNT", path, f"{name} 需要至少 {minimum} 个独立调用实例。",
                                     "在主图放置所需数量的调用，为每个调用指定不同的 FB 实例。",
                                     evidence={"required": minimum, "instances": dict(instances)}))
            if minimum > 1 and instances:
                issues.append(_issue("FBD_REUSE_PRIVATE_STATE", path, f"{name} 的各实例应保有自己的内部状态。",
                                     "将前一拍、锁存和中间计时等内部状态优先放在 FB 的私有 VAR 中。",
                                     severity="warning", evidence={"instances": list(instances)}))

        for field, code, message in (
            ("visible_blocks", "FBD_REUSE_VISIBLE_BLOCK", "块及其输入、输出连线"),
            ("protection_symbols", "FBD_REUSE_VISIBLE_PROTECTION", "保护信号及其输入路径"),
            ("output_symbols", "FBD_REUSE_VISIBLE_OUTPUT", "输出信号及其驱动路径"),
        ):
            missing = [value for value in requirement.get(field, ()) if value.casefold() not in visible[field]]
            if missing:
                suggestion = ("填写主图中已接线的块类型名或实例名，例如 TON。"
                              if field == "visible_blocks" else f"在主图连接这些{message}：{', '.join(missing)}。")
                issues.append(_issue(code, f"{path}.{field}", f"主图缺少{message}。",
                                     suggestion, evidence={"missing": missing}))
    return issues
