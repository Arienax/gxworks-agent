# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Process meaning shared by analysis, manual lookup and fact discovery.

The vocabulary describes operations and relationships. Literal instruction
families are used in the reverse direction, for names already in the request.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re


FAMILIES = {
    "pulse": {"PLSY", "DPLSY", "PLSV", "DPLSV", "PLSR", "DPLSR"},
    "position": {"DRVI", "DDRVI", "DRVA", "DDRVA"},
    "zero_return": {"ZRN", "DZRN"},
    "dog_search": {"DSZR", "DDSZR"},
    "interrupt_position": {"DVIT", "DDVIT"},
}
LITERAL_NAMES = frozenset().union(*FAMILIES.values())
_LITERAL = re.compile(r"(?<![A-Za-z0-9_.$])(?:" + "|".join(sorted(LITERAL_NAMES))
                      + r")(?![A-Za-z0-9_$]|\.[A-Za-z0-9_$])", re.I)

# The first phrase is the primary catalogue heading. Keep variants from
# different editions together, including the FX "Drive to Increment" title.
ACTION_TERMS = {
    "relative_positioning": ("relative positioning", "incremental positioning", "drive to increment"),
    "absolute_positioning": ("absolute positioning", "drive to absolute"),
    "zero_return": ("zero return", "home position return", "mechanical opr", "hpr"),
    "variable_speed_pulse_output": ("variable speed pulse output", "variable speed pulse"),
    "variable_speed": ("variable speed operation", "variable speed control"),
    "ramped_pulse_output": ("acceleration deceleration", "pulse decelerate"),
    "pulse_output": ("pulse Y output", "pulse output"),
    "jog": ("jog", "jog operation"),
    "interrupt_positioning": ("interrupt positioning", "interrupt constant quantity feed"),
    "positioning": ("positioning control", "position control"),
}
COORDINATION_TERMS = {
    "independent_point_to_point": ("independent positioning", "independent operation", "point to point"),
    "simultaneous_start": ("simultaneous start", "simultaneous activation", "simultaneous operation"),
    "wait_all_done": ("completion of positioning", "positioning complete"),
    "path_interpolation": ("interpolation",),
    "master_slave": ("synchronous control", "synchronous gearing", "electronic cam", "master slave"),
}
MOTION_TERMS = {**ACTION_TERMS, **COORDINATION_TERMS}

_AXIS = re.compile(
    r"(?:第\s*)?[一二三四五六七八九十百\d]+\s*号?轴|(?<![a-z0-9_])[a-z]\s*轴|"
    r"轴\s*(?:[a-z]|\d+)(?![a-z0-9_])|\baxis\s*#?\s*(?:[a-z]|\d+)\b|\b(?:[a-z]|\d+)[ -]axis\b", re.I)
_MULTIPLE = re.compile(
    r"双轴|多轴|[a-z]\s*[、和与/]\s*[a-z]\s*轴|(?<!第)(?:两|[二三四五六七八九十百]|[2-9]|\d{2,})\s*[根个条路]?\s*轴|"
    r"\b(?:(?:dual|double|multi|twin|two|three|four|both|[2-9]|\d{2,})[ -]?(?:axis|axes)|axes)\b", re.I)
_SUBJECT = re.compile(
    r"定位(?!符|到.{0,5}(?:代码|报错|行号|章节|页面))|伺服|步进(?:电机|马达|驱动)|运动控制|同步运动|"
    r"回原点|原点回归|原点复归|寻原点|点位启动|回坐标|"
    r"\b(?:servo[s]?|stepper[s]?|positioning|homing|motion control|axis|axes)\b", re.I)
_DATA_ZERO = re.compile(
    r"(?:寄存器|计数(?:器|值)?|当前值|数值|信号|结果|编码|状态|[DMRTC]\d+)\s*"
    r"(?:会|已|需|需要|自动|重新|必须|先|要|的值|值)?\s*(?:回零|归零|回到零|zero return)", re.I)
_ACTION_PATTERNS = {
    "relative_positioning": r"(?:相对|增量(?:式)?)\s*(?:位置|坐标)?(?:定位|移动|运动|位移|进给)|"
                            r"\b(?:relative|incremental)[ -]+(?:position(?:ing)?|move(?:ment)?s?|motion|feed)\b",
    "absolute_positioning": r"绝对\s*(?:位置|坐标)?(?:定位|移动|运动|位移|进给)|"
                            r"\babsolute[ -]+(?:position(?:ing)?|move(?:ment)?s?|motion|feed)\b",
    "zero_return": r"回原点|原点(?:回归|复归)|回零|寻原点|回到原点|\b(?:homing|(?:mechanical )?zero return|"
                   r"home (?:position )?return|return (?:to )?(?:the )?(?:home|origin)|home (?:both |the )?ax(?:is|es))\b",
    "variable_speed_pulse_output": r"变(?:速|频)脉冲|脉冲(?:输出)?变速|变速输出脉冲|\bvariable[ -]speed pulse",
    "ramped_pulse_output": r"加减速脉冲|带加减速的?脉冲|\b(?:ramped|acceleration/deceleration) pulse",
    "pulse_output": r"脉冲(?:串|列)?输出|输出(?:高速)?脉冲|发(?:送)?(?:定位)?脉冲|"
                    r"\bpulse(?: train)?[ -]output\b|\boutput(?:ting)? (?:a )?pulse(?:s| train)?\b",
    "jog": r"点动|寸动|\bjog(?:ging)?\b",
    "interrupt_positioning": r"中断(?:式|定长)?(?:定位|进给)|\binterrupt[ -](?:positioning|constant quantity feed)\b",
}
_INTERRUPT = re.compile(r"中断(?:输入|条件|信号|触发)|外部中断|输入中断|[Xx]\d+\s*(?:触发)?中断|"
                        r"\b(?:interrupt[ -](?:input|signal|condition|trigger)|(?:input|external) interrupt)\b", re.I)
_COORDINATION = {
    "independent_point_to_point": r"独立(?:的)?(?:点位|定位|运动|移动|点对点)|(?:各自|分别)(?:独立)?(?:点位|定位|移动)|"
                                  r"(?:独立|各自)控制各?轴|\bindependent(?:ly)?[ -](?:point[ -]to[ -]point|moves?|positioning|axes|ptp)\b",
    "simultaneous_start": r"(?:同时|同步|共同|一起|同一扫描(?:周期)?)(?:发出)?(?:启[动用]|起动|起步|开始|触发)|"
                          r"\b(?:simultaneous(?:ly)?[ -]start|co[ -]?start|start(?:ed|ing)? (?:both (?:axes )?)?(?:together|simultaneously|at the same time))\b",
    "wait_all_done": r"(?:全部|全都|均|都|所有(?:轴)?|两轴|双轴)(?:已|运动|定位|全部|都|均)?(?:到位|完成|结束)"
                     r"(?:之后|后|才能|才|再|再继续)|(?:等待|等到|等)(?:所有|全部|两|双|各)轴?(?:都|均)?(?:到位|完成)|"
                     r"\b(?:wait[ -](?:for )?(?:all|both)(?:[ -]axes)?(?: to)?[ -](?:be |are )?(?:done|complete|finish|in position)|"
                     r"all[ -]complete[ -]join|(?:after|when|once) (?:both|all)(?: axes)? (?:are )?(?:done|complete|finish))\b",
    "path_interpolation": r"插补|(?:路径|轨迹)(?:必须|要求|要|需|应)?(?:走|为|是|保持|呈)?(?:一条)?(?:直线|圆弧)|"
                          r"(?:走|沿)(?:一条)?(?:直线|圆弧)|\b(?:interpolation|interpolate|straight[ -]line (?:path|trajectory)|"
                          r"(?:path|trajectory) (?:must be |is |stays? )?(?:a )?(?:straight|linear|circular))\b",
    "master_slave": r"主从(?:轴|同步|跟随|联动)|从轴跟随主轴|电子(?:齿轮|凸轮)|同步齿轮|"
                    r"\b(?:master[ /-]slave|(?:synchronous|electronic) gearing|electronic cam|camming)\b",
}
_SEQUENCE = re.compile(r"先后|依次|顺次|按顺序|顺序(?:运动|移动|定位)|先.{1,40}(?:再|然后)|先轴.{0,40}后轴|轴先.{0,40}轴后|"
                       r"(?:到位|完成)后(?:再)?轴?(?:启动|移动|运行|驱动)|\b(?:sequential(?:ly)?|in sequence|one after (?:the )?other|first .{1,48}then)\b", re.I)
_SYNC = re.compile(r"同步|\bsync(?:hroni[sz](?:e|ed|ation)|hronous(?:ly)?)?\b", re.I)
_ARRIVAL = re.compile(r"(?:同时|同步)(?:到位|到达|完成)|\bsimultaneous (?:arrival|completion)\b", re.I)


@dataclass(frozen=True)
class MotionIntent:
    axes: tuple[str, ...] = ()
    multiple_axes: bool = False
    actions: tuple[str, ...] = ()
    coordination: tuple[str, ...] = ()
    path: str = ""
    sequential: bool = False
    simultaneous_arrival: bool = False
    feedback: bool = False
    completion: bool = False
    interrupt_condition: bool = False
    ambiguous: bool = False
    needs_clarification: bool = False
    excluded_actions: tuple[str, ...] = ()
    excluded_literals: tuple[str, ...] = ()
    literals: tuple[str, ...] = ()

    @property
    def active(self):
        return bool(self.actions or self.coordination or self.literals)

    @property
    def roles(self):
        return self.actions + self.coordination

    @property
    def wiring_only(self):
        """A generic pulse label can be incidental to a single wiring question."""
        return not self.multiple_axes and set(self.roles) <= {"pulse_output", "positioning"}

    def as_dict(self):
        return {key: list(value) if isinstance(value, tuple) else value for key, value in asdict(self).items()}


def mask_axis_labels(text):
    """Keep axis labels such as A and B out of mnemonic lookup, preserving offsets."""
    def hide_label(match):
        return re.sub(r"(?<![a-z0-9_])[a-z](?![a-z0-9_])", " ", match[0], flags=re.I)
    return _AXIS.sub(hide_label, _MULTIPLE.sub(hide_label, text))


def _actions(text):
    result = [key for key, pattern in _ACTION_PATTERNS.items() if re.search(pattern, text, re.I)]
    if "pulse_output" in result and {"variable_speed_pulse_output", "ramped_pulse_output"}.intersection(result):
        result.remove("pulse_output")
    if "jog" in result and re.search(r"变频器|\b(?:inverter|vfd)\b", text, re.I) and not _SUBJECT.search(text):
        result.remove("jog")
    return tuple(result)


def excludes_motion(requirement):
    from knowledge.analysis_router import negative_requirement_text
    text = negative_requirement_text(requirement)
    return bool(text and (_SUBJECT.search(text) or _actions(text) or _LITERAL.search(text)
                          or any(re.search(pattern, text, re.I) for pattern in _COORDINATION.values())))


def rejects_motion_control(requirement):
    """An edit can withdraw a previous positioning request, or exclude just one spelling."""
    from knowledge.analysis_router import negative_requirement_text
    negative = negative_requirement_text(requirement)
    return bool(negative and _SUBJECT.search(negative) and not motion_intent(requirement).active)


def motion_intent(requirement):
    """Read positive process clauses and retain the exclusions for subsequent searches."""
    from knowledge.analysis_router import negative_requirement_text, positive_requirement_text

    text = _DATA_ZERO.sub(" ", positive_requirement_text(requirement))
    negative = negative_requirement_text(requirement)
    excluded = _actions(negative)
    literals = tuple(dict.fromkeys(name.upper() for name in _LITERAL.findall(text)))
    banned = tuple(dict.fromkeys(name.upper() for name in _LITERAL.findall(negative) if name.upper() not in literals))
    axes = tuple(dict.fromkeys(match[0].upper() for match in _AXIS.finditer(text)))
    multiple = bool(_MULTIPLE.search(text)) or len(axes) > 1
    actions = _actions(text)
    modes = tuple(name for name, pattern in _COORDINATION.items() if re.search(pattern, text, re.I))
    subject = bool(axes or multiple or _SUBJECT.search(text))
    if (multiple and "independent_point_to_point" not in modes
            and re.search(r"各自独立|各轴独立|\b(?:move|moving|operate|operating) independently\b", text, re.I)):
        modes += ("independent_point_to_point",)
    if subject and re.search(r"\bcam\b", text, re.I) and "master_slave" not in modes:
        modes += ("master_slave",)
    if not (subject or actions or literals or set(modes) - {"simultaneous_start", "wait_all_done"}):
        return MotionIntent(excluded_actions=excluded, excluded_literals=banned,
                            ambiguous=bool(_SYNC.fullmatch(text.strip())))
    if not (actions or literals or modes) and _SUBJECT.search(negative):
        # "Two axes, no positioning" does not request generic positioning.
        # Excluding relative positioning alone still leaves other actions open.
        general = not excluded and re.search(r"定位|运动控制|\b(?:positioning|motion control)\b", negative, re.I)
        if general or (not _SUBJECT.search(text) and not re.search(r"运动|移动|进给|\bmove\b", text, re.I)):
            return MotionIntent(excluded_actions=excluded, excluded_literals=banned)
    if subject and re.search(r"变速|\bvariable[ -]speed\b", text, re.I) and "variable_speed_pulse_output" not in actions:
        actions += ("variable_speed",)
    interrupt = bool(_INTERRUPT.search(text))
    if interrupt and "interrupt_positioning" not in actions:
        actions += ("interrupt_positioning",)
    if not actions and subject and not (literals or set(modes) & {"path_interpolation", "master_slave"}):
        actions = ("positioning",)
    path = ""
    if "path_interpolation" in modes:
        if re.search(r"直线|\b(?:linear|straight)\b", text, re.I):
            path = "linear"
        elif re.search(r"圆弧|圆形|\b(?:arc|circular)\b", text, re.I):
            path = "circular"
    arrival = bool(_ARRIVAL.search(text))
    ambiguous = bool(_SYNC.search(text) and not arrival and not set(modes) & {
        "simultaneous_start", "path_interpolation", "master_slave"})
    return MotionIntent(
        axes=axes, multiple_axes=multiple, actions=actions, coordination=modes, path=path,
        sequential=bool(_SEQUENCE.search(_AXIS.sub("轴", text))), simultaneous_arrival=arrival,
        feedback=bool(re.search(r"反馈|编码器|传感器|限位|\b(?:feedback|encoder|sensor|limit switch)\b", text, re.I)),
        completion=bool(re.search(r"到位|完成|结束|\b(?:in[ -]position|done|complete[ds]?|completion|finish)\b", text, re.I)),
        interrupt_condition=interrupt, ambiguous=ambiguous,
        needs_clarification=ambiguous and multiple and "independent_point_to_point" not in modes,
        excluded_actions=tuple(role for role in excluded if role not in actions),
        excluded_literals=banned, literals=literals,
    )
