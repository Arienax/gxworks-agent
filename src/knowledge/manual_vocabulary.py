# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Vocabulary and normalization for the public PLC manual metadata index."""

from functools import lru_cache
import re

from knowledge.motion_intent import MOTION_TERMS, motion_intent


# The first heading is preferred vocabulary. Other headings are searchable
# alternatives used in different manual generations.
_DOMAINS = {
    "sequence and data": (
        ("顺控|顺序控制", "sequence control", "sequence instruction"),
        ("位左移|bit shift left", "bitvector shift left", "bit shift left"),
        ("位右移|bit shift right", "bitvector shift right", "bit shift right"),
        ("字左移|word shift left", "wordvector shift left", "word shift left"),
        ("字右移|word shift right", "wordvector shift right", "word shift right"),
        ("移位寄存器|shift register", "shift"),
        ("移位", "shift"),
        ("区间比较", "zone comparison", "range compare"),
        ("高速比较", "highspeed compare", "counter coincidence output"),
        ("比较", "compare"),
        ("数据块传送|块传送|成批传送|block move", "block data transfer"),
        ("数据传送|传送", "transfer"),
        ("先进先出|FIFO 队列", "fifo", "first in first out"),
        ("后进先出|LIFO 堆栈", "lifo", "last in first out"),
        ("数据表", "data table"),
        ("排序", "sort"),
        ("平均值|求平均", "mean", "average"),
        ("交替输出|alternate|flip", "invert bit device output"),
    ),
    "motion and counting": (
        ("手动脉冲发生器|手轮|脉冲发生器", "manual pulse generator"),
        ("加减速", "acceleration deceleration", "variable speed pulse"),
        ("脉宽调制", "pwm", "pulse width modulation"),
        ("高速计数器|高速计数|hsc", "high speed counter"),
        ("计数器", "counter"),
        ("定时器|时间基准", "timer", "time base"),
    ),
    "networks": (
        ("串口通信|串行通信|串口|串行", "serial communication", "rs232 rs485"),
        ("无协议通信|无协议|non protocol|no protocol", "nonprotocol", "nonprocedural"),
        ("RS-232|RS232", "rs232"),
        ("RS-485|RS485", "rs485"),
        ("以太网通信|以太网", "ethernet"),
        ("套接字|Socket 通信|Socket", "socket", "fixedbuffer openconnection"),
        ("Modbus RTU", "modbusrtu", "modbus"),
        ("Modbus TCP|Modbus/TCP", "modbustcp", "modbus"),
        ("SLMP 通信|SLMP 协议", "slmp", "seamless message protocol"),
        ("MC 协议", "mcprotocol"),
        ("简易 PLC 间链接|简易 PLC 通信|PLC 间链接", "simple cpu communication", "simple plc link"),
        ("变频器通信|变频器", "inverter communication"),
        ("通信|通讯", "communication"),
    ),
    "analog and control": (
        ("模拟量输入|模拟输入|AD 转换|A/D|analog input", "analoginput", "convert"),
        ("模拟量输出|模拟输出|DA 转换|D/A|analog output", "analogoutput", "convert"),
        ("模拟量", "analog"),
        ("缓冲存储器", "buffer memory"),
        ("温度控制", "temperature control", "pid"),
        ("温控模块|温控", "temperature control", "temperature input"),
        ("热电偶", "thermocouple", "temperature input"),
        ("测温电阻", "resistance temperature detector", "temperature input"),
        ("温度输入", "temperature input", "thermocouple"),
        ("PID 控制", "pid control"),
    ),
    "program flow and languages": (
        ("外部中断", "inputinterrupt interrupt", "interruptprogram external"),
        ("定时中断", "fixedscan scheduledprogram", "timer interrupt"),
        ("中断指针", "interrupt pointer"),
        ("中断", "interrupt"),
        ("子程序", "subroutine"),
        ("循环", "loop", "for next"),
        ("结构化文本|结构化程序|ST 编程|VAR_IN_OUT", "stlanguage"),
        ("功能块|函数块|FB 编程", "function block"),
        ("函数块图|FBD 编程", "fbd"),
        ("顺序功能图|SFC 编程|SFC", "sfcprogram sfc"),
        ("结构体", "structure", "structured data"),
    ),
    "math, conversion and diagnostics": (
        ("浮点转换|实数转换", "floating point convert", "real number convert"),
        ("浮点|实数", "floating point", "real number"),
        ("三角函数", "trigonometric function", "sine cosine tangent"),
        ("ASCII 转换", "ascii convert"),
        ("格雷码|Gray code|Grey code", "gray code", "gry", "gbin"),
        ("十六进制转换|HEX 转换", "hexadecimal convert", "hex convert"),
        ("循环冗余校验|CRC 校验", "crc", "cyclic redundancy check"),
        ("校验和", "checksum"),
        ("实时时钟|RTC|日历", "clock", "rtc calendar"),
        ("看门狗|WDT", "watchdog", "wdt"),
        ("斜坡", "ramp"),
        ("转换", "convert"),
        ("错误码|报警", "error code", "diagnostics"),
    ),
    "devices and retention": (
        ("特殊继电器", "special relay", "special auxiliary relay"),
        ("特殊寄存器", "special register"),
        ("文件寄存器", "file register"),
        ("变址寄存器|索引寄存器", "index register"),
        ("时钟脉冲", "clock pulse", "scan information"),
        ("初始脉冲|首扫描", "initial pulse", "first scan"),
        ("断电保持定时器|积算定时器", "retentive timer"),
        ("断电保持|掉电保持|保持性", "retentive", "latch power failure"),
        ("软元件", "device list", "device detail"),
    ),
}

_NORMAL_FORMS = {
    "analogue": "analog", "comparison": "compare", "conversion": "convert", "converted": "convert",
    "transmission": "transfer", "move": "transfer", "moving": "transfer", "moved": "transfer",
    "communication": "communicate", "operation": "operate", "operating": "operate",
    "writing": "write", "written": "write", "reading": "read", "resetting": "reset",
    "setting": "set", "controlling": "control", "acceleration": "accelerate",
    "deceleration": "decelerate", "variable": "vary", "inversion": "invert",
}
_STOP = frozenset(
    "a an by for from in is of on or and the to with n s use using lookup find manual instruction "
    "please show explain about can how do what function functions chapter edition part user manual "
    "specification specifications overview general setting settings fx series melsec cpu module".split()
)
_TOKEN = re.compile(r"[a-z][a-z0-9_]*|[0-9]+(?:ms|hz|khz|s)\b")
_COMPOUNDS = (
    (r"\ba\s*/\s*d\b|\banalog(?:ue)?[- /]?(?:input|digital)\b", "analoginput"),
    (r"\bd\s*/\s*a\b|\b(?:digital[- /]?analog(?:ue)?|analog(?:ue)?[- /]?output)\b", "analogoutput"),
    (r"\bmodbus(?:\s*/\s*|\s+)?tcp\b", "modbustcp"),
    (r"\bmodbus\s+(?:rtu|serial)\b", "modbusrtu"),
    (r"\b(?:mc|melsec communication) protocol\b", "mcprotocol"),
    (r"\b(?:structured[- ]text|st language)\b", "stlanguage"),
    (r"\bfunction block diagrams?\b", "fbd"),
    (r"\bfunction[/ ]blocks?\b", "functionblock"),
    (r"\b(?:sfc programs?|sequential function charts?)\b", "sfcprogram sfc"),
    (r"\breading (?:the )?oldest data from (?:the )?(?:data )?tables?\b|\bfirst[- ]in[- ]first[- ]out\b", "fifo"),
    (r"\breading (?:the )?newest data from (?:the )?(?:data )?tables?\b|\blast[- ]in[- ]first[- ]out\b", "lifo"),
    (r"\b(?:zero|origin|home position) return\b|\b(?:mechanical\s+)?(?:opr|hpr)\b", "homereturn"),
    (r"\bpulse (?:y )?output\b", "pulseoutput"),
    (r"\b(?:simple )?motion modules?\b", "motionmodule"),
    (r"\bserial communications? 2\b", "serial communication nonprotocol rs232 rs485"),
    (r"\b(?:input interrupt|interrupt input)\b", "inputinterrupt interrupt"),
    (r"\binterrupt programs?\b", "interruptprogram interrupt"),
    (r"\bfixed[- ]scan execution type programs?\b", "fixedscan scheduledprogram"),
    (r"\bfixed[- ]scan\b", "fixedscan"),
    (r"\bfixed[- ]buffer\b", "fixedbuffer"),
    (r"\bopen settings\b", "openconnection"),
    (r"\bopen(?:ing)? (?:a |the )?connections?\b", "openconnection"),
    (r"\bcoincidence output\b", "coincidence compare output"),
    (r"\bby\s+\(?n\)?\s+(bit|word)s?\b", r"multistep \1"),
    (r"\bn[- ](bit|word)\b", r"\1 \1vector"),
    (r"\bhigh[- ]speed\b", "highspeed"),
    (r"\b(file|index|special)\s+(register|relay)s?\b", r"\1\2"),
    (r"\brs[ -]?(232|422|485)c?\b", r"rs\1"),
    (r"\bcc[- ]?link\b", "cclink"),
    (r"\bnon[- ]?protocol\b", "nonprotocol"),
    (r"\bnon[- ]?procedural(?:\s+protocol)?\b|\bprotocol[- ]less\b", "nonprotocol"),
)
_COMPOUNDS = tuple((re.compile(pattern), replacement) for pattern, replacement in _COMPOUNDS)
_LATIN_TOKEN = re.compile(r"[a-z0-9_]")


@lru_cache(maxsize=8192)
def _stem(word):
    if not word.isalpha():
        return word
    if len(word) > 5 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zzes", "oes")):
        word = word[:-2]
    elif len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if word in _NORMAL_FORMS:
        word = _NORMAL_FORMS[word]
    elif len(word) > 5 and word.endswith(("ing", "ed")):
        word = word[:-3] if word.endswith("ing") else word[:-2]
        if word.endswith(("bb", "dd", "gg", "mm", "nn", "pp", "rr", "tt")):
            word = word[:-1]
    for suffix in ("ation", "tion", "sion", "ment"):
        if word.endswith(suffix) and len(word) > len(suffix) + 3:
            word = word[:-len(suffix)]
            break
    if len(word) > 4 and word.endswith("e"):
        word = word[:-1]
    return word


def words(text):
    """Normalize the same English terms on both sides of the index."""
    text = text.casefold()
    for pattern, replacement in _COMPOUNDS:
        text = pattern.sub(replacement, text)
    terms = [_stem(word) for word in _TOKEN.findall(text) if word not in _STOP]
    for term, family in (("analoginput", "analog"), ("analogoutput", "analog"), ("pulseoutput", "pulse"),
                         ("modbusrtu", "modbus"), ("modbustcp", "modbus")):
        if term in terms:
            terms.append(family)
    return terms


def _aliases():
    rules = []
    for domain in _DOMAINS.values():
        for aliases, *headings in domain:
            for alias in aliases.casefold().split("|"):
                rules.append((alias, headings))
    # The most specific phrase owns its span. Adjacent concepts still expand.
    rules.sort(key=lambda rule: -len(rule[0]))
    patterns = []
    for alias, _ in rules:
        start = r"(?<![a-z0-9_])" if _LATIN_TOKEN.fullmatch(alias[0]) else ""
        end = r"(?![a-z0-9_])" if _LATIN_TOKEN.fullmatch(alias[-1]) else ""
        patterns.append(start + re.escape(alias) + end)
    return re.compile("|".join(patterns)), dict(rules)


_ALIAS_PATTERN, _ALIAS_HEADINGS = _aliases()


def query_vocabulary(text, *, motion=None):
    """Return literal and expanded terms, plus the primary heading phrases."""
    from knowledge.analysis_router import positive_requirement_text
    motion = motion if motion is not None else motion_intent(text)
    normalized = positive_requirement_text(text).casefold()
    weights = {}
    phrases = []
    pos = 0
    for match in _ALIAS_PATTERN.finditer(normalized):
        for word in words(normalized[pos:match.start()]):
            weights[word] = max(weights.get(word, 0), 1.0)
        pos = match.end()
        for idx, heading in enumerate(_ALIAS_HEADINGS[match[0]]):
            terms = tuple(dict.fromkeys(words(heading)))
            if not idx:
                phrases.append(terms)
            for term in terms:
                weights[term] = max(weights.get(term, 0), 1.65 if not idx else 0.55)
    for word in words(normalized[pos:]):
        weights[word] = max(weights.get(word, 0), 1.0)
    for role in motion.roles:
        for heading in MOTION_TERMS[role]:
            terms = tuple(dict.fromkeys(words(heading)))
            phrases.append(terms)
            for term in terms:
                weights[term] = max(weights.get(term, 0), 1.65)
    # Bare AD/DA is normal notation in a mixed-language analog query.
    if "analog" in weights:
        described = weights.keys() & {"analoginput", "analogoutput"}
        for abbreviation, direction in (("ad", "input"), ("da", "output")):
            if abbreviation in weights:
                weights.pop(abbreviation)
                feature = "analog" + direction
                if not described or feature in described:
                    weights[feature] = 1.9
                    phrases.append((feature,))
    return weights, phrases
