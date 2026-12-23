# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Select ST process examples for GX2 and GX3 generation requests."""
from __future__ import annotations

import json
import re
from itertools import islice

from application import st_advanced_examples as advanced
from application import st_composition_examples as composed
from application import st_example_catalog as catalog
from plc.target_identity import target_members


EXAMPLE_GUIDANCE = (
    "以下为局部工艺范例。只借鉴与需求相符的数据组织和扫描逻辑，独立确定地址、通道数、极性、时序和复位。"
    "范例假定状态初始为零或 FALSE。按 usage 接入上游信号，单扫描脉冲须由事件或边沿产生。"
    "示例常量、上游输入和初值均不构成工程要求。采用前按实际型号检查。"
)

_MANY = re.compile(
    r"(?:[二两三四五六七八九十百多]|[2-9]|\d{2,})\s*(?:台|路|通道|个(?!扫描|周期|脉冲|小时)|组|站|工位|只|套|区|支|轴|条|秤|泵|缸|点位)"
    r"|各(?:路|台|工位|通道|泵|秤)|每(?:台|路|个通道|个工位)|批量|多通道|同构"
    r"|\b(?:several|multiple|two|three|four|five|six|seven|eight|[2-9]|\d{2,})\s+"
    r"(?:channels|zones|stations|sensors|pumps|units|scales|valves|motors|lines)\b", re.I)


def _advanced_controls(text):
    """Distinguish operations on data from the equipment supplying that data."""
    def mentions(pattern):
        return re.search(pattern, text)

    if mentions(r"分扫描|分多次扫描|跨扫描.{0,8}(?:数组|遍历|运算)|大数组|每(?:次|个)?扫描(?:周期)?(?:最多|只)"
                r".{0,8}(?:处理|遍历|计算|检查)|chunked (?:scan|process)|per.scan budget|large array"):
        yield advanced.CHUNK
    if mentions(r"位掩码|位屏蔽|(?:报警|告警|状态)字(?!节)|逐位拆|按位(?:拆|合|组合)|bit.?mask|(?:alarm|status) word"):
        yield advanced.FLAGS
    if mentions(r"环形缓冲|循环缓冲|滑动(?:平均|均值|窗口)|移动平均|滚动平均|最近.{0,8}(?:平均|均值)"
                r"|ring buffer|circular buffer|(?:moving|rolling) average"):
        yield advanced.MEAN
    if (mentions(r"中值滤波|中位数|插入排序|升序|降序|median|insertion sort|sort an array")
            or mentions(r"排序") and not mentions(r"优先级|按先后|先进先出")):
        yield advanced.MEDIAN
    if mentions(r"二维数组|(?:仓位|库位|货位)(?:管理|编号|坐标)|(?:行列|坐标).{0,8}(?:编号|互换)|编号.{0,8}(?:坐标|行列)"
                r"|(?:仓位|货架|库位).{0,8}(?:存取|入库|出库|行列)|2d array|two.dimensional array|rack address"):
        yield advanced.RACK
    if mentions(r"嵌套结构|结构体嵌套|结构体.{0,6}(?:整体|复制|传参|传递)|整体(?:复制|赋值).{0,4}结构体"
                r"|设备参数.{0,5}(?:传递|传参|下发)|nested struct|struct(?:ure)? (?:copy|assignment)"):
        yield advanced.DEVICE
    if mentions(r"var_in_out|多层\s*(?:fb|功能块)|(?:fb|功能块).{0,6}(?:嵌套|调用另一|调用子)|嵌套\s*(?:fb|功能块)"
                r"|公共(?:功能模块|功能块|fb)|共用库存|共享库存|nested (?:fb|function block)|in.out parameter"):
        yield advanced.SHARED_FB
    if mentions(r"通[信讯].{0,8}(?:握手|超时|重试|重发|应答)|超时.{0,6}(?:重试|重发|重传)|应答.{0,8}(?:序号|匹配)"
                r"|报文.{0,8}(?:重发|确认|应答)|timeout.{0,12}retr|communication handshake"):
        yield advanced.LINK
    if mentions(r"(?:数据|报文|寄存器|字节|字).{0,5}(?:打包|解包|拆包)|(?:打包|解包|拆包).{0,6}(?:数据|报文|字节)"
                r"|高低字节|高字节.{0,8}低字节|字节序|byte order|(?:un)?pack.{0,12}(?:byte|word|data)"):
        yield advanced.CODEC
    if mentions(r"浮点|实数(?:运算|转换|计算)|数据类型转换|精度.{0,6}溢出|(?:d?int|real)_to_(?:d?int|real)"
                r"|(?:满量程|百分比).{0,8}(?:精度|换算|溢出)|float(?:ing.point)? (?:math|conversion)|type conversion"):
        yield advanced.SCALE


def _process_controls(text, many):
    """Prefer a recognisable process over an incidental count, timer or array."""
    def mentions(pattern):
        return re.search(pattern, text)

    yield from _advanced_controls(text)
    if mentions(r"先进先出|入队|出队|队满|队空|环形队列|任务队列|任务排队|先到先|先来先"
                r"|按(?:登记|到达|到站|进站|到料|提交|接单|申请)(?:的)?(?:先后|顺序)"
                r"|(?:取走|取出|处理|调出|交付)最早|\bfifo\b|enqueue|dequeue|first.come|arrival order"):
        yield catalog.FIFO
    if (mentions(r"抢占|任务调度|优先级调度|任务占用|preempt|priority schedul")
            or mentions(r"任务|工位|请求|task|job") and mentions(r"优先级|按优先|priority")):
        yield catalog.PRIORITY
    if (mentions(r"轮换|轮选|轮值|轮流|主备切换|故障接替|备用切换|一用一备|round.robin|duty rotation|failover")
            or many and mentions(r"故障.{0,6}(?:跳过|切换|替补|备用)|跳过故障|切换到备用")):
        yield catalog.ROTATION
    if (mentions(r"首报警|首报记录|报警管理|报警汇总|first.out alarm|alarm bank")
            or many and mentions(r"报警|告警|alarm") and mentions(
                r"各路|分别|锁存|首个|最[小先]|复位|总数|汇总|统计|latch|reset|first|count")):
        yield catalog.ALARM_BANK
    if mentions(r"气缸|油缸|双向执行器|伸出.{0,10}缩回|cylinder|actuator feedback"):
        yield catalog.CYLINDER
    if mentions(r"交接|站间握手|工位握手|上下游握手|移交物料|请求.{0,6}接收|下游.{0,8}(?:允许|许可|接收)|hand.?off|transfer handshake"):
        yield catalog.HANDOFF
    if (mentions(r"保温曲线|温度曲线|分段控温|跳步|保温.{0,8}循环|ramp.and.soak|temperature profile")
            or mentions(r"(?:多|各|每|[两二三四五六七八九十]|\d+)\s*段|分段|multi.stage|\bstages\b")
            and mentions(r"保温|温度|目标值|保压|工艺曲线|保持时间|时长|setpoint|hold time")):
        yield catalog.PROFILE
    if mentions(r"配方|recipe"):
        yield catalog.RECIPE
    if mentions(r"模拟量|工程量|电流环|回差报警|断线.{0,6}(?:滤波|换算)|4\s*[-~～至到…]+\s*20\s*ma|analog|analogue|hysteresis"):
        yield catalog.ANALOG
    if mentions(r"换批|批次(?:切换|计数|结算|产量)|批内|分批计数|产量统计|生产(?:数据)?统计|累计产量|完工计数|结批|"
                r"(?:每批|本批|上一批).{0,8}(?:数量|件数|产量|计数)|\bbatch (?:counter|count|total|change)|production count"):
        yield catalog.BATCH
    if mentions(r"手自动|手/自动|手动.{0,12}自动|自动.{0,12}手动|切换模式|模式切换|manual.{0,12}auto|auto.{0,12}manual"):
        yield catalog.MODE
    if mentions(r"步序|顺控|顺序控制|工步|工序切换|自动流程|状态机|依次.{0,12}完成|进入下一步|state machine|step sequence"):
        yield catalog.SEQUENCE


# A station count is different from a queue capacity or the number of scans.
_UNITS = re.compile(
    r"(?:[两二三四五六七八九十百多]|\d{2,}|[2-9])\s*台"
    r"|(?:工位|机台|通道|站点)\s*\d+\s*(?:至|到|[-~～])\s*\d+"
    r"|(?:[两二三四五六七八九十百多]|\d{2,}|[2-9])\s*(?:(?:路|座|套|个|只|条|组)\s*[^，。；、\n\d]{0,6})?"
    r"(?:工位|站点|申请口|设备|机组|电机|泵|风机|气缸|油缸|阀|输送线|通道|机器人|机台)"
    r"|(?:各|每)(?:个|台|路|套)?(?:工位|设备|机组|通道|申请口|站点|电机|泵|风机|气缸|阀)"
    r"|(?:同型|同构|多实例|多工位)|\b(?:stations|units|pumps|motors|channels|valves|cylinders)\b")
_INDEPENDENT = re.compile(
    r"各自|独立|分别|每台|每个工位|各工位|各台|互不影响|多实例|共用|复用|公共|independent|per.station|each |shared ")
_HELD = re.compile(
    r"等待|等候|撤销|取消|松开|不重复|不得再|(?:保持|持续).{0,4}(?:申请|请求)"
    r"|(?:申请|请求).{0,5}(?:保持|持续|断开)|pending|held|remain|cancel|release")
_STATE = re.compile(r"锁存|复位|启停|(?:各自|独立).{0,6}(?:计时|状态|记忆)|多实例|功能块|fb|latch|reset|function block")
_FIELDS = re.compile(
    r"结构体数组|设备表|参数表|状态表|array of struct|record per|每台.{0,12}(?:限值|阈值|设定|参数)"
    r"|(?:每台|各台|每个工位|各工位).{0,12}(?:编号|状态|故障码|工时|产量|参数).{0,10}(?:状态|故障码|工时|产量|参数)")


def _composition(text, controls):
    """Match compatible scan phases before generic themes consume both slots."""
    if catalog.RECIPE in controls and catalog.PROFILE in controls:
        # A cyclic profile must not inherit the terminating scan from RUN_PLAN.
        cycle = re.sub(r"(?:不再|不|非|禁止)(?:自动)?(?:循环|重复运行|重复执行)|do not repeat|non.cyclic", "", text)
        if (re.search(r"目标|设定值|setpoint|target", text)
                and re.search(r"时长|时间|秒|duration|hold time", text)
                and not re.search(r"循环|重复运行|重复执行|回到首段|cyclic|repeat forever", cycle)):
            return composed.LOAD_PLAN, composed.RUN_PLAN
    if not _UNITS.search(text) and not re.search(r"结构体数组|array of struct", text):
        return ()
    if (catalog.ROTATION in controls and not any(c in controls for c in (catalog.FIFO, catalog.PRIORITY))
            and re.search(r"请求|申请|request|demand", text) and _HELD.search(text)
            and not re.search(r"未.{0,8}(?:重新申请|重新请求|丢弃)|不(?:保留|等待|排队)|重发请求"
                              r"|共用(?:一个|同一).{0,4}请求|single (?:run )?request", text)):
        return composed.REQUESTS, composed.GRANT
    if (_INDEPENDENT.search(text) or _FIELDS.search(text)) and _STATE.search(text):
        if catalog.CYLINDER in controls:
            return composed.UNIT_BANK, catalog.CYLINDER
        if (_FIELDS.search(text) or re.search(r"锁存|(?:独立|各自).{0,6}复位|latch|(?:公共|共用|复用).{0,6}(?:fb|功能块)"
                                              r"|多实例|shared function block", text)):
            if catalog.ALARM_BANK in controls and re.search(r"首报|首个|汇总|总数|first.out", text):
                return composed.UNIT_BANK, catalog.ALARM_BANK
            if (all(c in (catalog.ALARM_BANK, advanced.SHARED_FB, advanced.DEVICE) for c in controls)
                    and not re.search(r"var_in_out|多层|嵌套|共用库存|共享库存|nested", text)):
                return (composed.UNIT_BANK,)
    if (_FIELDS.search(text) and not controls
            and not re.search(r"首个|第一个|空位|查找|first |find ", text)):
        return (composed.DEVICE_TABLE,)
    return ()


def _select(requirement, *, gx3):
    text = requirement.casefold()
    many = _MANY.search(text)

    def mentions(pattern):
        return re.search(pattern, text)

    controls = list(_process_controls(text, many))
    pair = _composition(text, controls)
    if pair:
        yield from pair
        return
    yield from controls
    if controls:
        # Keep a second example for an independent part of the requirement.
        if catalog.ALARM_BANK in controls and mentions(r"连续|采样次数|consecutive"):
            yield catalog.STREAK
        if catalog.ROTATION in controls and mentions(r"最少|最短|最低负载|负载均衡|least|shortest"):
            yield catalog.BEST
        if catalog.ANALOG in controls and many and mentions(r"各路|各通道|多路|峰值|统计"):
            yield catalog.PEAK
        return

    if mentions(r"矩阵|阵列|行列|码垛|托盘.{0,10}(?:行|列|坐标)|\d+\s*行.{0,8}\d+\s*列|matrix|grid|pallet pattern"):
        yield catalog.GRID
    if mentions(r"历史(?:数据|记录|值|曲线|样本)|移位寄存器|滑动窗|最近.{0,8}(?:次|笔|个读数)|sample history|shift register"):
        yield catalog.HISTORY
    if mentions(r"(?:首个|第一个).{0,6}(?:空|可用|匹配|满足|有效)|空(?:闲)?(?:仓位|库位|槽位|货位)|查找空|结构体数组|first (?:free|available|match)|array of struct"):
        yield catalog.FIRST
    if (mentions(r"选优|择优|负载均衡|优先分配|最低负载|运行时间最小|排队最短|最短队列|least (?:load|used)|shortest queue|load balancing")
            or (many or mentions(r"选择|候选|可用|分配")) and mentions(r"优先级|最少|最短|优先选|按.{0,6}最小")):
        yield catalog.BEST
    if mentions(r"独立(?:状态|控制|实例|计时)|各自(?:保持|计时|独立|状态)|实例化|多实例|功能块|function[ _]block|independent (?:state|instances)"):
        yield catalog.CONFIRM
    if many and mentions(r"连续|累计次数|各自计数|分别计数|逐路|去抖|消抖|consecutive|debounc"):
        yield catalog.STREAK
    if mentions(r"限幅|钳位|无状态|自定义函数|重复(?:换算|计算)|clamp|saturat|pure function"):
        yield catalog.TRIM
    if many and mentions(r"统计|总数|计数|数量|最大|最小|峰值|最重|合格|均值|平均|采集|计量|测温|count|peak|average|maximum|minimum"):
        yield catalog.PEAK
    if mentions(r"分步|定时器|延时|超时|持续.{0,8}秒|连续.{0,8}秒|\bton\b|timeout|delay|sequence"):
        yield catalog.GX3_WAIT if gx3 else catalog.GX2_WAIT


def process_examples(requirement, *, gx3=False, plc_model=None):
    result = []
    for ex in islice(_select(requirement, gx3=gx3), 2):
        # GX Works2 Structured Project, SH-080781ENG-AG §5.5.2, note 1.
        if ex is advanced.SCALE and not gx3 and {"FX1N", "FX1NC", "FX1S"}.intersection(target_members(plc_model)):
            ex = advanced.FIXED_SCALE
        result.append({"id": ex.key, "title": ex.title, "usage": ex.usage,
                       "example": ex.gx3() if gx3 else ex.gx2()})
    return result


def _gx3_declaration_guidance(examples):
    notes = [
        "GX3 主程序变量和循环下标按 ProgPou 分组，结构体用 structs。"
        "global_labels.device 不能直接绑定数组或结构体。"
    ]
    for row in examples:
        sample = row["example"]
        for pou in sample.get("new_pous", ()):
            if pou["pou_type"] != "function_block":
                continue
            instance = next((d for d in sample["local_labels"][0]["declarations"]
                             if d["data_type"] == pou["name"]), None)
            if instance is None:
                continue
            # Show the two shapes with the same names as the block being reused.
            labels = [{"pou": "ProgPou", "declarations": [instance]}]
            port = [pou["local_labels"][0]]
            notes.append(
                f'主程序实例写在顶层 local_labels={json.dumps(labels, separators=(",", ":"))}。'
                f'{pou["name"]} 的 new_pous[].local_labels 是扁平列表，例如 {json.dumps(port, separators=(",", ":"))}。'
                "每个输入、输出和局部变量各一行，name、data_type、class 同级。"
                "块内单行不含 pou 或 declarations，也不按 class 分组。按实际数量补齐实例和全部接口，随正文一起提交。")
            return "".join(notes)
    notes.append("主程序顶层 local_labels 用 [{pou:'ProgPou',declarations:[…]}]，随正文提交完整声明。")
    return "".join(notes)


def example_guidance(examples, *, gx3=False):
    """Explain the handoff between these examples in the caller's declaration format."""
    keys = {ex["id"] for ex in examples}
    notes = [EXAMPLE_GUIDANCE]
    if composed.REQUESTS.key in keys:
        notes.append(
            "本组按采样、分配的顺序组合。优先复用一个公共请求 FB 类型，每个实际工位各声明一个命名实例，"
            "每扫描各调用一次。不要在循环中共用一个有记忆的实例。"
            "将同一工位的等待和获准字段放在同一结构体数组元素里，两个阶段共用一张表。"
            "先读上拍获准再清除，统一轮询和更新共享资源，当前拍只统计分配后的等待。")
    elif composed.LOAD_PLAN.key in keys:
        notes.append(
            "这两例共用段表、运行位和装载成功脉冲，同名类型与变量各声明一次。"
            "优先用结构体数组表达各段的关联参数，以原段号为下标，避免用多组平行数组维护同一段。"
            "按真实地址和排列在入口映射原始字，调整套数、段数、偏移和范围。"
            "若只在启动时取配方，先校验编号，仅在装载时读取所选一套，避免每扫描搬运整张参数表。"
            "先整批校验并锁定，运行只读快照。结束、复位和跳段以实际工艺为准。")
    elif composed.UNIT_BANK.key in keys:
        notes.append(
            "把每台设备相同的状态逻辑写成一个公共 FB 类型，每台声明独立实例，按设备号汇入同一结构体数组。"
            "有配套工艺例时，把单机逻辑放进该 FB，整组统计留在主程序。不要引入需求没有的报警。")
    elif composed.DEVICE_TABLE.key in keys:
        notes.append("同一设备的数据按行声明为结构体数组，用同一下标读写关联字段。只做汇总时直接遍历，不必创建 FB。")
    elif {catalog.FIFO.key, catalog.BATCH.key} <= keys:
        notes.append(
            "以成功出队事件衔接批计数，空队操作和清空不产生完工事件。环形寻址随容量调整，"
            "按需求核对换批、出队和登记的同拍顺序。简单编号队列可保留标量数组。")
    elif keys.intersection({catalog.CONFIRM.key, advanced.SHARED_FB.key}):
        notes.append(
            "相同有状态逻辑复用一个 FB 类型，每个独立设备用不同实例。公共资源只在批准后更新一次。"
            "无状态换算可由各实例调用同一函数。")
    elif {catalog.PROFILE.key, catalog.RECIPE.key} <= keys:
        notes.append("把每段目标和时长作为同一结构体数组元素，装载时锁定整套，运行时按段取值。是否循环按需求决定。")

    if gx3:
        notes.append(_gx3_declaration_guidance(examples))
    elif keys.intersection({composed.REQUESTS.key, composed.UNIT_BANK.key, composed.DEVICE_TABLE.key, composed.LOAD_PLAN.key}):
        notes.append("GX2 在同一源码前部声明 TYPE 和所需 FUNCTION_BLOCK，只保留一个入口 PROGRAM，包含所有实例和下标声明。")
    return "".join(notes)


def gx2_process_context(requirement, confirmed=None, *, web=False, plc_model=None):
    summary = confirmed.get("summary") if isinstance(confirmed, dict) else ""
    examples = process_examples(f"{requirement or ''}\n{summary or ''}", plc_model=plc_model)
    if web:
        for row in examples:
            row["example"] = {"st_code": row["example"]["st_text"]}
    return {"st_examples": examples, "example_guidance": example_guidance(examples)} if examples else {}
