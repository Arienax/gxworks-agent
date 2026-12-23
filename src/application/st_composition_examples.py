# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Short ST examples with compatible interfaces across consecutive scan phases."""
from __future__ import annotations

from application.st_advanced_examples import block_definition
from application.st_example_catalog import Example


def _record(name, fields):
    members = "".join(f"    {field} : {kind};\n" for field, kind in fields)
    return (f"TYPE {name} : STRUCT\n{members}END_STRUCT; END_TYPE\n",
            ({"name": name, "fields": [{"name": f, "data_type": t} for f, t in fields]},))


_PORT_TYPE, _PORT_STRUCTS = _record("T_Port", (("iWaiting", "INT"), ("iGrant", "INT")))
_PORTS = ("aPort", "ARRAY[1..2] OF T_Port")
_CALL_2, _CALL_3 = block_definition(
    "FB_Call",
    """IF NOT(bSignal) OR bGrantedLast THEN
    iPending := 0;
ELSIF NOT(bPrevious) THEN
    iPending := 1;
END_IF;
bPrevious := bSignal;""",
    inputs=(("bSignal", "BOOL"), ("bGrantedLast", "BOOL")),
    outputs=(("iPending", "INT"),), locals_=(("bPrevious", "BOOL"),))

_SAMPLE = """fbWest({en}bSignal := X2, bGrantedLast := (aPort[1].iGrant = 1));
fbEast({en}bSignal := X3, bGrantedLast := (aPort[2].iGrant = 1));
aPort[1].iWaiting := fbWest.iPending;
aPort[2].iWaiting := fbEast.iPending;"""
REQUESTS = Example(
    "port_requests", "多个申请口共用一种 FB，各实例独立记忆",
    "先采样。每个申请口每扫描调用自己的实例一次，暂停分配时仍采样。iGrant 是本口上拍获准标志，"
    "读完后再由分配阶段刷新。请求断开即撤销，持续接通时已获准的不再申请。未获准的保持等待。",
    (_PORTS, ("fbWest", "FB_Call"), ("fbEast", "FB_Call")), _SAMPLE.format(en=""),
    gx2_definitions=_PORT_TYPE + _CALL_2, gx3_body=_SAMPLE.format(en="EN := TRUE, "),
    gx3_structs=_PORT_STRUCTS, gx3_pous=(_CALL_3,))

GRANT = Example(
    "port_grant", "从等待表轮流批准一项",
    "接在采样后。aPort 是同一张表，iWaiting、iGrant 用 0/1 表示。bPermit 由本拍资源和运行条件决定。"
    "只有选中才改变轮次，iWinner 为 0 表示未分配。按本拍结果更新资源和显示。",
    (_PORTS, ("bPermit", "BOOL"), ("iLast", "INT"), ("iWinner", "INT"), ("iPos", "INT"), ("iTry", "INT")),
    """FOR iPos := 1 TO 2 DO
    aPort[iPos].iGrant := 0;
END_FOR;
iWinner := 0;
IF bPermit THEN
    FOR iTry := 0 TO 1 DO
        iPos := ((iLast + iTry) MOD 2) + 1;
        IF aPort[iPos].iWaiting = 1 THEN
            iWinner := iPos;
            iLast := iPos;
            aPort[iPos].iWaiting := 0;
            aPort[iPos].iGrant := 1;
            EXIT;
        END_IF;
    END_FOR;
END_IF;""", gx2_definitions=_PORT_TYPE, gx3_structs=_PORT_STRUCTS)


_UNIT_TYPE, _UNIT_STRUCTS = _record("T_Unit", (("iActual", "INT"), ("iLimit", "INT"), ("iTrip", "INT")))
_TRIP_2, _TRIP_3 = block_definition(
    "FB_Trip",
    """IF iValue > iHigh THEN
    iLatched := 1;
ELSIF bReset THEN
    iLatched := 0;
END_IF;""",
    inputs=(("iValue", "INT"), ("iHigh", "INT"), ("bReset", "BOOL")), outputs=(("iLatched", "INT"),))
_CHECK = """fbLeft({en}iValue := aUnit[1].iActual, iHigh := aUnit[1].iLimit, bReset := X2);
fbRight({en}iValue := aUnit[2].iActual, iHigh := aUnit[2].iLimit, bReset := X3);
aUnit[1].iTrip := fbLeft.iLatched;
aUnit[2].iTrip := fbRight.iLatched;
iTotal := 0;
FOR iUnit := 1 TO 2 DO
    iTotal := iTotal + aUnit[iUnit].iTrip;
END_FOR;"""
UNIT_BANK = Example(
    "unit_bank", "设备表与独立报警实例",
    "每台设备的测量值、限值和报警放在同一行。上游更新实测和限值，复位互不干扰，故障仍在时不清锁存。"
    "实例保存各自的历史，主程序汇总各行。按实际工艺替换检测和复位条件。",
    (("aUnit", "ARRAY[1..2] OF T_Unit"), ("fbLeft", "FB_Trip"), ("fbRight", "FB_Trip"),
     ("iUnit", "INT"), ("iTotal", "INT")), _CHECK.format(en=""),
    gx2_definitions=_UNIT_TYPE + _TRIP_2, gx3_body=_CHECK.format(en="EN := TRUE, "),
    gx3_structs=_UNIT_STRUCTS, gx3_pous=(_TRIP_3,))


_ROW_TYPE, _ROW_STRUCTS = _record("T_Status", (("iEnabled", "INT"), ("iFault", "INT"), ("iHours", "DINT")))
DEVICE_TABLE = Example(
    "device_table", "同一设备的状态和累计量按行汇总",
    "每行由对应设备更新，iEnabled 用 0/1 表示，故障码非零表示异常。只读状态表，"
    "按设备号关联多个字段。需要逐台保留历史时再分配独立实例。",
    (("aStatus", "ARRAY[1..4] OF T_Status"), ("iUnit", "INT"),
     ("iFaultCount", "INT"), ("diMaxHours", "DINT")),
    """iFaultCount := 0;
diMaxHours := 0;
FOR iUnit := 1 TO 4 DO
    IF aStatus[iUnit].iEnabled = 1 THEN
        IF aStatus[iUnit].iFault <> 0 THEN
            iFaultCount := iFaultCount + 1;
        END_IF;
        IF aStatus[iUnit].iHours > diMaxHours THEN
            diMaxHours := aStatus[iUnit].iHours;
        END_IF;
    END_IF;
END_FOR;""", gx2_definitions=_ROW_TYPE, gx3_structs=_ROW_STRUCTS)


_STEP_TYPE, _STEP_STRUCTS = _record("T_Phase", (("iTarget", "INT"), ("iHold", "INT")))
_PLAN = ("aPlan", "ARRAY[1..3] OF T_Phase")
_ACCEPTED = ("bAccepted", "BOOL")
_RUNNING = ("bRunning", "BOOL")
LOAD_PLAN = Example(
    "phase_snapshot", "分段配方的校验和整批快照",
    "上游按配方依次提供各段目标，再提供对应时长。示例两套各三段，aWords 是已映射的输入，"
    "每套占两倍段数的字。空闲时用单拍 bLoad 申请。先检查整套，成功后按原段号复制结构体元素。"
    "禁用段的目标是否检查、参数范围和报警保持以需求为准。",
    (("aWords", "ARRAY[0..11] OF INT"), ("iRecipe", "INT"), ("bLoad", "BOOL"), _RUNNING,
     ("aDraft", "ARRAY[1..3] OF T_Phase"), _PLAN, _ACCEPTED, ("iBase", "INT"), ("iRow", "INT"),
     ("bValid", "BOOL"), ("bAny", "BOOL")),
    """bAccepted := FALSE;
IF bLoad AND NOT(bRunning) AND (iRecipe >= 1) AND (iRecipe <= 2) THEN
    iBase := (iRecipe - 1) * 6;
    bValid := TRUE;
    bAny := FALSE;
    FOR iRow := 1 TO 3 DO
        aDraft[iRow].iTarget := aWords[iBase + iRow - 1];
        aDraft[iRow].iHold := aWords[iBase + 3 + iRow - 1];
        IF (aDraft[iRow].iHold < 0) OR (aDraft[iRow].iHold > 300) THEN
            bValid := FALSE;
        ELSIF aDraft[iRow].iHold > 0 THEN
            bAny := TRUE;
            IF (aDraft[iRow].iTarget < 10) OR (aDraft[iRow].iTarget > 500) THEN
                bValid := FALSE;
            END_IF;
        END_IF;
    END_FOR;
    IF bValid AND bAny THEN
        FOR iRow := 1 TO 3 DO
            aPlan[iRow] := aDraft[iRow];
        END_FOR;
        bAccepted := TRUE;
    END_IF;
END_IF;""", gx2_definitions=_STEP_TYPE, gx3_structs=_STEP_STRUCTS)

RUN_PLAN = Example(
    "phase_run", "执行段表，跳过禁用段并在末段结束",
    "只读已生效的 aPlan。bAccepted 是本扫描装载成功脉冲，bSkip 和 bTick 是单扫描事件。"
    "bInBand 根据当前段目标计算。启动、跳段和到时共用向后查找，切换当拍不扣新段时间。"
    "零号表示还未选段，不用作下标。复位条件由上层处理。",
    (_PLAN, _ACCEPTED, _RUNNING, ("bSkip", "BOOL"), ("bTick", "BOOL"), ("bInBand", "BOOL"),
     ("iStep", "INT"), ("iLeft", "INT"), ("iNext", "INT"), ("iTargetNow", "INT"), ("bDone", "BOOL")),
    """IF bAccepted THEN
    bRunning := TRUE;
    bDone := FALSE;
    iStep := 0;
    iLeft := 0;
ELSIF bRunning THEN
    IF bSkip THEN
        iLeft := 0;
    ELSIF bTick AND bInBand AND (iLeft > 0) THEN
        iLeft := iLeft - 1;
    END_IF;
END_IF;
IF bRunning AND (iLeft = 0) THEN
    FOR iNext := 1 TO 3 DO
        IF (iNext > iStep) AND (aPlan[iNext].iHold > 0) THEN
            iStep := iNext;
            iLeft := aPlan[iStep].iHold;
            iTargetNow := aPlan[iStep].iTarget;
            EXIT;
        END_IF;
    END_FOR;
    IF iLeft = 0 THEN
        bRunning := FALSE;
        bDone := TRUE;
        iStep := 0;
        iTargetNow := 0;
    END_IF;
END_IF;""", gx2_definitions=_STEP_TYPE, gx3_structs=_STEP_STRUCTS)
