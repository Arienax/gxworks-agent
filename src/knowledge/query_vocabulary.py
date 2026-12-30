# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Case-derived vocabulary expands recall without assigning implementations."""
import json
import re
from functools import lru_cache
from dataclasses import dataclass

from knowledge.mode import resolve_knowledge_resource
from knowledge.motion_intent import LITERAL_NAMES, MOTION_TERMS, motion_intent


UP_DOWN_COUNTER = r"加减计数|增减计数|双向计数|可逆计数|up[ /-]*down\s+count"


def entries():
    path = resolve_knowledge_resource('knowledge/retrieval_vocabulary.json')
    return _read_entries(path) if path is not None else []


@lru_cache(maxsize=1)
def _read_entries(path):
    return json.loads(path.read_text(encoding='utf-8'))['entries']


def matching_entries(query):
    text = str(query)
    return [entry for entry in entries() if any(
        re.search(r'(?<![A-Za-z0-9_])' + re.escape(phrase) + r'(?![A-Za-z0-9_])', text, re.I)
        if phrase.isascii() else phrase in text for phrase in entry['phrases'])]


def expand_query(query):
    expansions = dict.fromkeys(entry['terms'] for entry in matching_entries(query))
    expansions.update(dict.fromkeys(ROLE_TERMS[i.role] for i in process_intents(query).values()))
    return ' '.join([str(query), *expansions])


def purpose_terms(function):
    return sorted({term for entry in entries() if entry['function'] == function
                   for term in entry['terms'].split()})


def resource_queries(function):
    return list(dict.fromkeys(query for entry in entries() if entry['function'] == function
                             for query in entry.get('resource_queries', ())))


# These describe a process role, not a preferred mnemonic. Width inferred
# from a total/accumulator is a tie-break only. An explicit width is a filter.
ROLE_TERMS = {
    **{name: " ".join(terms) for name, terms in MOTION_TERMS.items()},
    "move": "scalar data transfer copy source destination",
    "block_move": "block move copy consecutive devices",
    "fill": "fill move replicate same value consecutive destinations",
    "increment": "increment one in place",
    "decrement": "decrement one in place",
    "count": "count events accumulate increment one",
    "addition": "addition summand addend sum",
    "subtraction": "subtraction minuend difference",
    "range_shift": "word bit block shift register source insertion",
    "shift": "shift left right",
    "zone_compare": "zone comparison upper lower interval bounds",
    "compare": "compare greater equal less",
}
ROLE_ALIASES = {
    "move": ("字传送", "数据传送", "双字传送"),
    "increment": ("加一", "递增"), "decrement": ("减一", "递减"), "count": ("加一", "递增"),
    "fill": ("填充传送", "多点同值传送"), "block_move": ("块传送", "批量传送"),
    "range_shift": ("字移位", "位移位", "移位寄存器"),
    "zone_compare": ("区间比较",), "addition": ("加法",), "subtraction": ("减法",),
}

_FILL = re.compile(r"填满|填充|同值.{0,12}(?:写|传)|(?:同一|相同).{0,8}(?:写入|传送).{0,8}(?:连续|多个)|\bfill\s+(?:a\s+)?(?:range|block|array)", re.I)
_COPY = re.compile(r"复制|拷贝|搬移|搬运|传送|传入|转存|抄到|传到|(?:数值|数据|寄存器|[DR]\d+).{0,8}(?:送到|送入|写入)|\b(?:copy|transfer)\b", re.I)
_BLOCK = re.compile(r"连续|成批|批量|整段|一段|数据块|块(?:传送|复制|搬移)|数组|多个(?:字|寄存器)|[DR]\d+\s*(?:至|到|~|–|-)\s*[DR]\d+|\b(?:array|block)\b", re.I)
_RANGE_SHIFT = re.compile(r"历史|记录区|(?:移位|位|字)寄存器|移位链|补入|插入|移入|压入|补新|送入|字区|位区|连续|寄存器组|寄存器区|移.{0,3}(?:个字|字节)|\b(?:register|insert|history|region)\b", re.I)
_SHIFT = re.compile(r"移位|(?:左|右)移|(?:向左|向右).{0,4}移|(?:历史|记录).{0,12}移入|\bshift\b", re.I)
_ZONE = re.compile(r"区间|上[、和与]?下限|范围(?:内|外|判定)|越界判断|分档判定|三段判定|\b(?:zone|interval)\b", re.I)
_SCALAR = re.compile(r"寄存器|数据|当前值|累计值|累积值|总量|数值|采样值|测量值|存储区|字值|单字|双字|另一区|[DRW]\d+|\b(?:value|register|word)\b", re.I)
_PAIR = (r"(?:两|二|2)\s*个?\s*(?:(?:单字|双字|(?:16|32|64)\s*位)\s*)?(?:无符号|有符号)?\s*"
         r"(?:数值?|字|寄存器|整数|实数|浮点数|变量|操作数)\s*(?:的|之)?")
_DEVICE_PAIR = r"[DRW]\d+\s*[和与及]\s*[DRW]\d+\s*[的之]"
_MATH = {
    "increment": re.compile(r"(?:加|递增)\s*(?:一|1)(?![\d.个次条段秒分时套台份种组行点])|自增|原位递增|\bincrement\b", re.I),
    "decrement": re.compile(r"(?:减|减少|递减)\s*(?:一|1)(?![\d.个次条段秒分时套台份种组行点])|自减|原位递减|\bdecrement\b", re.I),
    "addition": re.compile(r"求和|相加|加法|加起来|" + _PAIR + r"和|" + _DEVICE_PAIR + r"和|\b(?:sum|addition)\b", re.I),
    "subtraction": re.compile(r"求差|相减|减法|" + _PAIR + r"差|" + _DEVICE_PAIR + r"差|\b(?:difference|subtraction)\b", re.I),
}
_SELECTION = re.compile(r"对比(?!度|数值|大小|上下限)|选型|备选|替代(?:方案|指令|写法|品)?|"
                        r"比较.{0,15}(?:方案|选项|优劣|优缺点|适用性|区别|其他指令|同类指令)|(?:方案|选项).{0,6}比较|"
                        r"还有哪些.{0,8}(?:选择|指令|写法)|\b(?:alternative[s]?|compare options|versus)\b", re.I)


def selection_requested(text):
    from knowledge.analysis_router import positive_requirement_text
    return bool(_SELECTION.search(positive_requirement_text(text)))


def _roles(clause):
    if _SHIFT.search(clause):
        scalar = re.search(r"字内|单个寄存器|单字寄存器|单个字内", clause)
        yield "range_shift" if _RANGE_SHIFT.search(clause) and not scalar else "shift"
    if _FILL.search(clause):
        yield "fill"
    elif _COPY.search(clause):
        if _BLOCK.search(clause):
            yield "block_move"
        elif _SCALAR.search(clause) or re.search(r"(?:16|32|64)\s*位", clause):
            yield "move"
    math = [role for role, pattern in _MATH.items() if pattern.search(clause)]
    yield from math
    # An open tally can use a word increment. A hardware counter, a value
    # readout or a request to clear an existing count has different semantics.
    if (not math and re.search(r"(?:计件|计数|累计次数)\s*$", clause)
            and not re.search(UP_DOWN_COUNTER, clause, re.I)
            and not re.search(r"高速|硬件|通道|环形|读取|显示|清除|清空|清零|复位|倒计|递减|减计数|计数器|[CT]\d+", clause, re.I)):
        yield "count"
    if _ZONE.search(clause) and not re.search(r"日期|时刻|时间段|时区|高速计数", clause):
        yield "zone_compare"


@dataclass(frozen=True)
class ProcessIntent:
    role: str
    bits: int = 0
    preferred: int = 16
    direction: str = ""
    trigger: str = ""
    target: str = ""
    encoding: str = ""

    @property
    def function(self):
        return {"zone_compare": "compare", "count": "counter"}.get(self.role, self.role)

    @property
    def roles(self):
        if self.role == "shift":
            return ("shift", "range_shift")
        return ("increment",) if self.role == "count" else (self.role,)


def _intent(role, text, excluded_trigger=""):
    widths = {int(w) for w in re.findall(r"(?<!\d)(8|16|32|64)\s*(?:位|bits?)", text, re.I)}
    if re.search(r"双字(?!节)|(?<![a-z])(?:DINT|DWORD)(?![a-z])", text, re.I):
        widths.add(32)
    if re.search(r"单字(?!节)|双字节|(?<![a-z])(?:INT|WORD)(?![a-z])", text, re.I):
        widths.add(16)
    if re.search(r"双精度|(?<![a-z])(?:LINT|LREAL|LWORD)(?![a-z])", text, re.I):
        widths.add(64)
    if role == "range_shift" and not widths:
        if re.search(r"按位|(?<!移)位(?:区|寄存器|串|移位|信号)|布尔|\b(?:bool|bit)\b", text, re.I):
            widths.add(1)
        elif re.search(r"字区|按字|字移位|字寄存器|移.{0,3}字", text):
            widths.add(16)
    bits = next(iter(widths)) if len(widths) == 1 else 0
    preferred = 32 if re.search(r"累[计积]值|累计总量|长整数|大数值", text) else 16
    left, right = re.search(r"向左|左移|\bleft\b", text, re.I), re.search(r"向右|右移|\bright\b", text, re.I)
    pulse = re.search(r"上升沿|脉冲(?:执行|方式|形式|型|触发)|单次触发|仅执行一次|\b(?:pulsed?|rising edge)\b", text, re.I)
    level = re.search(r"电平|每(?:个)?扫描|每周期|连续执行|持续执行|\bcontinuous\b", text, re.I)
    trigger = "pulse" if pulse and not level else "level" if level and not pulse else ""
    if not (pulse or level) and excluded_trigger:
        trigger = "level" if excluded_trigger == "脉冲" else "pulse"
    # The first 到 may delimit a source range, as in “D20 到 D29 复制到 D80”.
    targets = re.findall(r"(?:到|写入|存入|传入|送入|放入|填充|补入|目标(?:寄存器|设备|软元件)?[为是]?)"
                         r"\s*([A-Z]+\d[0-9A-F]*)(?![A-Z0-9.])", text, re.I)
    encoding = "bcd" if re.search(r"(?<![a-z])BCD(?![a-z])", text, re.I) else "real" if re.search(
        r"浮点|实数|(?<![a-z])(?:L?REAL|float)(?![a-z])", text, re.I) else "binary" if re.search(r"整数|整型|二进制", text) else ""
    return ProcessIntent(role, bits, preferred, "left" if left and not right else "right" if right and not left else "",
                         trigger, targets[-1].upper() if targets else "", encoding)


def process_intents(query):
    """Keep one operation's execution/width qualifiers out of other clauses."""
    from collections import Counter
    from knowledge.analysis_router import positive_requirement_text
    distinct = {}
    for raw in re.split(r"[。；;!！\n]", str(query or "")):
        sentence = positive_requirement_text(raw)
        clauses = re.split(r"[,，]|然后|接着|同时|并?且|再(?=原位|求|递[增减])|"
                           r"(?:[+＋、]|以及|[和与及并再])\s*(?=[把将]|向?[左右]移|(?:16|32|64)\s*位|单字|双字)", sentence)
        matches = [(role, clause) for clause in clauses for role in _roles(clause)]
        prohibited = set(re.findall(r"(?:禁止|避免使用|不用|不使用|不要|不允许|不采用)\s*(?:使用)?(脉冲|电平)", raw))
        for role, clause in matches:
            text = sentence if len(matches) == 1 else clause
            exclusion = next(iter(prohibited)) if len(matches) == len(prohibited) == 1 else ""
            intent = _intent(role, text, exclusion)
            distinct[intent] = None
    counts = Counter(intent.function for intent in distinct)
    intents = {}
    for intent in distinct:
        name = intent.function
        if counts[name] > 1:
            # Only repeated operations need a distinct selection key. Keep the
            # semantic function on the intent for resource and vocabulary lookup.
            parts = (intent.bits, intent.direction, intent.trigger, intent.encoding, intent.target)
            name = ':'.join([name, *(str(part) for part in parts if part)])
            if name in intents:
                name += f':{len(intents) + 1}'
        intents[name] = intent
    for role in motion_intent(query).roles:
        intents[role] = ProcessIntent(role)
    return intents


def exact_instruction_targets(targets):
    """Advisory identities can rank options but never request an exact call."""
    origins = targets.get("_instruction_origins") or {}
    options = {"advisory", "candidate"}
    instructions = targets.get("instructions") or ()
    def advisory(row):
        if not isinstance(row, dict):
            return False
        name = row.get("opcode")
        # A caller may pass the list on its own, without the parallel map.
        if row.get("target_resolution") == "declared_manual_alias" and (
                name in LITERAL_NAMES or motion_intent(row.get("requested_alias")).active):
            return True
        return any(isinstance(origin, str) and origin.casefold() in options for origin in (
            origins.get(name), row.get("_origin"), row.get("origin"), row.get("target_resolution")))

    retained = [row for row in instructions if not advisory(row)]
    if len(retained) == len(instructions):
        return targets
    return {**targets, "instructions": retained,
            "_instruction_origins": {t["opcode"]: origins[t["opcode"]] for t in retained
                                     if isinstance(t, dict) and t.get("opcode") in origins}}


def literal_targets(targets, requirement):
    """Descriptive owner aliases suggest a role, not a user-selected width."""
    targets = exact_instruction_targets(targets)
    instructions = targets.get("instructions") or ()
    if not any(t.get("target_resolution") == "declared_manual_alias" for t in instructions):
        return targets
    aliases = {alias for intent in process_intents(requirement).values()
               for alias in ROLE_ALIASES.get(intent.role, ())}
    retained = [t for t in instructions if t.get("target_resolution") != "declared_manual_alias"
                or t.get("requested_alias") not in aliases]
    origins = targets.get("_instruction_origins") or {}
    return {**targets, "instructions": retained,
            "_instruction_origins": {t["opcode"]: origins[t["opcode"]] for t in retained if t["opcode"] in origins}}
