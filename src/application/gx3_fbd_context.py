# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Version-bound FBD interfaces and candidate design checks."""
from collections import Counter, defaultdict
import re

from gx3.fbddb import fbd_project_interfaces
from gxworks3 import catalog_cache
from plc.st_frontend import STParseError, parse_source


_INTENTS = (
    ("selection", r"\b(?:sel|mux)\b|select|选择|选通|选值|切换", ("SEL", "MUX")),
    ("limit", r"\blimit\b|\bclamp\b|限幅|限位|限值|上下限", ("LIMIT", "MIN", "MAX")),
    ("conditional_move", r"\b(?:d?mov|emov)\b|conditional.{0,15}(?:move|copy)|条件.{0,12}(?:传送|传值|搬运|赋值|移动)",
     ("MOV", "DMOV", "EMOV")),
    ("off_delay", r"\btof\b|off[ -]?delay|delay[ -]?off|断电延时|断开延时|关断延时|延时断开|延时关闭", ("TOF",)),
    ("on_delay", r"\bton\b|on[ -]?delay|delay[ -]?on|接通延时|通电延时|延时接通|延时开启", ("TON",)),
    ("edge_counting", r"\bct(?:u|d|ud)\b|edge.{0,15}count|count.{0,15}edge|(?:上升沿|下降沿|脉冲).{0,15}(?:计数|累加)|计数.{0,15}(?:沿|脉冲)",
     ("CTU", "CTD", "CTUD", "R_TRIG", "F_TRIG")),
    ("comparison", r">=|greater than or equal|大于等于|不少于|不低于", ("GE",)),
)
_INTENT_CONDITIONS = {
    "selection": "有布尔选择信号时使用二选一。SEL 在 FALSE 时取 IN0，在 TRUE 时取 IN1。",
    "limit": "有同类型的下限、输入和上限时使用 LIMIT。限制前应保证 MN 不大于 MX。",
    "conditional_move": "将允许条件连接 EN，将数据来源连接 s，d 和 ENO 可分别回接数据与布尔状态。",
    "off_delay": "输入撤销后仍需保持一段时间时使用 TOF，PT 接 TIME。",
    "on_delay": "输入持续成立后才允许动作时使用 TON，PT 接 TIME。",
    "edge_counting": "每个上升沿计一次时将事件接 CU，R 接复位，PV 用本表列出的计数类型。",
    "comparison": "比较量均可选用本表已验证的 INT 形态。GE 用于左值大于等于右值，输出 BOOL。",
}
_PIN_CLASSES = {"VAR_INPUT": "inputs", "VAR_OUTPUT": "outputs"}
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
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
        ("visible_blocks", r"\b(?:TON|TOF|timer|timing)\b|定时|延时"),
        ("protection_symbols", r"保护|联锁|\b(?:protection|interlock)\b"),
        ("output_symbols", r"输出|\boutputs?\b"),
    ) if visible and re.search(pattern, requirement, re.I | re.ASCII)]
    return dict(min_instances=max(minimum, 2), main_diagram_fields=fields)


def _fb_interface(name, rows, source, *, en_eno=True):
    if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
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
        if (not isinstance(pin, str) or not _IDENTIFIER.fullmatch(pin) or pin.casefold() in seen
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
    for intent, pattern, names in _INTENTS:
        if not re.search(pattern, lower, re.ASCII):
            continue
        admitted = [name.casefold() for name in names if name in native]
        priority.extend(admitted)
        intents.append(dict(intent=intent, conditions=_INTENT_CONDITIONS[intent],
                            blocks=[available[name]["name"] for name in admitted],
                            status="available" if admitted else "interface_unavailable"))
    mentioned = [name for name in available if re.search(rf"\b{re.escape(name)}\b", lower, re.ASCII)]
    ordered = dict.fromkeys((*priority, *mentioned, *available))
    result = dict(cpu=cpu, version=version, blocks=[available[name] for name in ordered], intents=intents,
                  local_labels=declarations)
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


def _signal_type(node, port, direction, interfaces, declarations):
    kind = node.get("kind")
    if kind == "block":
        block = interfaces.get((node.get("type_name") or "").casefold())
        pins = block[direction] if block else ()
        if port is None and len(pins) == 1:
            return pins[0]["type"]
        return next((pin["type"] for pin in pins if pin["name"] == port), None)
    if kind in {"contact", "coil", "leftPowerRail"}:
        return "BOOL"
    symbol = (node.get("symbol") or "").upper()
    if symbol in declarations:
        return declarations[symbol]
    if symbol in {"TRUE", "FALSE"}:
        return "BOOL"
    prefix = symbol.partition("#")[0] if "#" in symbol else ""
    if prefix in {"T", "TIME"}:
        return "TIME"
    if prefix in {"INT", "DINT", "WORD", "DWORD", "BOOL", "REAL"}:
        return prefix
    return None


def lint_gx3_fbd_candidate(candidate, context, *, reuse_requirements=()):
    """Check candidate interfaces, one-off ST wrappers and explicit graph requirements."""
    issues, calls = [], defaultdict(list)
    visible = defaultdict(set)
    interfaces = {row["name"].casefold(): row for row in context.get("blocks", ())}
    new_pous = candidate.get("new_pous") or ()
    declarations = {row["name"].upper(): row["data_type"].upper()
                    for row in (*context.get("local_labels", ()), *(candidate.get("local_labels") or ()))}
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
        for edge_index, edge in enumerate(connections):
            source, target = edge["source"], edge["target"]
            source_type = _signal_type(by_key.get(source["node"], {}), source.get("port"), "outputs",
                                       interfaces, declarations)
            target_type = _signal_type(by_key.get(target["node"], {}), target.get("port"), "inputs",
                                       interfaces, declarations)
            if source_type and target_type and source_type.upper() != target_type.upper():
                issues.append(_issue("FBD_PORT_TYPE_MISMATCH", f"{root}.connections[{edge_index}]",
                                     f"连线输出为 {source_type}，目标引脚需要 {target_type}。",
                                     "使用与当前 CPU 形态匹配的类型标签、字面值或已准入的转换。",
                                     evidence={"source": source, "target": target, "actual": source_type,
                                               "expected": target_type}))
            for side, direction in (("source", "outputs"), ("target", "inputs")):
                end = edge[side]
                node = by_key.get(end["node"], {})
                spec = interfaces.get((node.get("type_name") or "").casefold())
                if node.get("kind") != "block" or spec is None:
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
                                     "从当前 CPU 和 GX Works3 版本的上下文选择块，或提供带类型的 ST FB 声明。"))
                continue
            instance = node.get("instance_name")
            calls[name.casefold()].append((instance, path))
            if block["requires_instance"] and not instance:
                issues.append(_issue("FBD_INSTANCE_REQUIRED", f"{path}.instance_name", f"{name} 需要实例。",
                                     "指定独立的局部 FB 实例，并声明其数据类型。"))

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

    if (reuse_intent and "visible_blocks" in reuse_intent["main_diagram_fields"]
            and not {"ton", "tof"} & visible["visible_blocks"]):
        issues.append(_issue("FBD_REUSE_VISIBLE_TIMER", "networks", "主图缺少带输入和输出接线的定时块。",
                             "将要求的 TON 或 TOF 放在 FBD 主图并连接相应条件和结果。"))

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
