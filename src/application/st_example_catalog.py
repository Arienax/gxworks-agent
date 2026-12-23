# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Small, original ST examples for process requirements. No project data is loaded."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass


@dataclass(frozen=True)
class Example:
    key: str
    title: str
    usage: str
    variables: tuple[tuple[str, str], ...]
    body: str
    gx2_definitions: str = ""
    gx3_body: str = ""
    gx3_structs: tuple = ()
    gx3_pous: tuple = ()

    def gx2(self):
        declarations = "\n".join(f"    {name} : {kind};" for name, kind in self.variables)
        return {"st_text": (f"{self.gx2_definitions}PROGRAM ExampleMain\nVAR\n{declarations}\nEND_VAR\n"
                            f"{self.body}\nEND_PROGRAM")}

    def gx3(self):
        labels = [{"name": name, "data_type": kind} for name, kind in self.variables]
        fields = {"st_text": self.gx3_body or self.body,
                  "local_labels": [{"pou": "ProgPou", "declarations": labels}]}
        if self.gx3_structs:
            fields["structs"] = deepcopy(list(self.gx3_structs))
        if self.gx3_pous:
            fields["new_pous"] = deepcopy(list(self.gx3_pous))
        return fields


PEAK = Example(
    "channel_stats", "多区测温与峰值定位",
    "把固定地址映射到数组，统一处理各通道。这里每扫描重算，严格大于让并列时保留小号。事件结算时把整段放入触发条件内。",
    (("aTemp", "ARRAY[1..4] OF INT"), ("iZone", "INT"), ("iPeakZone", "INT"),
     ("iPeakTemp", "INT"), ("iHotCount", "INT")),
    """aTemp[1] := D40;
aTemp[2] := D41;
aTemp[3] := D42;
aTemp[4] := D43;
iHotCount := 0;
iPeakZone := 1;
iPeakTemp := aTemp[1];
FOR iZone := 1 TO 4 DO
    IF aTemp[iZone] > 75 THEN
        iHotCount := iHotCount + 1;
    END_IF;
    IF aTemp[iZone] > iPeakTemp THEN
        iPeakTemp := aTemp[iZone];
        iPeakZone := iZone;
    END_IF;
END_FOR;""")

BEST = Example(
    "least_load", "分流台选择最短队列",
    "上游每次分配前给出各线排队数，负值表示关闭。遍历全部候选，等长保留先遇到的线，0 号表示无可用线。需要保持当前选择时仅在重选条件成立时执行。",
    (("aWaiting", "ARRAY[1..5] OF INT"), ("iLane", "INT"), ("iChosen", "INT"), ("iLeast", "INT")),
    """iChosen := 0;
iLeast := 0;
FOR iLane := 1 TO 5 DO
    IF aWaiting[iLane] >= 0 THEN
        IF (iChosen = 0) OR (aWaiting[iLane] < iLeast) THEN
            iChosen := iLane;
            iLeast := aWaiting[iLane];
        END_IF;
    END_IF;
END_FOR;""")

STREAK = Example(
    "channel_streak", "多工位连续到料确认",
    "X3 是单扫描采样脉冲。输入在边界转成 0/1，循环内按通道保存计数，缺料清零，达到上限后停止累加。输出集中写一次。",
    (("aPresent", "ARRAY[1..3] OF INT"), ("aRun", "ARRAY[1..3] OF INT"), ("iPort", "INT")),
    """IF X3 THEN
    IF X0 THEN aPresent[1] := 1; ELSE aPresent[1] := 0; END_IF;
    IF X1 THEN aPresent[2] := 1; ELSE aPresent[2] := 0; END_IF;
    IF X2 THEN aPresent[3] := 1; ELSE aPresent[3] := 0; END_IF;
    FOR iPort := 1 TO 3 DO
        IF aPresent[iPort] = 0 THEN
            aRun[iPort] := 0;
        ELSIF aRun[iPort] < 2 THEN
            aRun[iPort] := aRun[iPort] + 1;
        END_IF;
    END_FOR;
END_IF;
Y0 := aRun[1] = 2;
Y1 := aRun[2] = 2;
Y2 := aRun[3] = 2;""")

FIRST = Example(
    "first_slot", "按区域查找首个空位",
    "库位表由上游维护，每个元素包含所属区与占用数。只查首个匹配项时可提前退出，返回 0 时不要用它作下标。",
    (("aBin", "ARRAY[1..8] OF T_Bin"), ("iArea", "INT"), ("iBin", "INT"), ("iFound", "INT")),
    """iFound := 0;
FOR iBin := 1 TO 8 DO
    IF (aBin[iBin].iAreaNo = iArea) AND (aBin[iBin].iUsed = 0) THEN
        iFound := iBin;
        EXIT;
    END_IF;
END_FOR;""",
    gx2_definitions="""TYPE T_Bin : STRUCT
    iAreaNo : INT;
    iUsed : INT;
END_STRUCT; END_TYPE
""",
    gx3_structs=({"name": "T_Bin", "fields": [{"name": "iAreaNo", "data_type": "INT"},
                                             {"name": "iUsed", "data_type": "INT"}]},))

_CONFIRM_BODY = """bReady := bSignal AND bPrevious;
bPrevious := bSignal;"""
CONFIRM = Example(
    "independent_fb", "双工位独立确认",
    "每个实例保存自身上次扫描的输入。每扫描各调用一次，两次连续接通才输出，到料信号断开即撤销。扫描次数不能替代规定的时间。",
    (("fbLeft", "FB_Confirm"), ("fbRight", "FB_Confirm")),
    """fbLeft(bSignal := X4);
fbRight(bSignal := X5);
Y4 := fbLeft.bReady;
Y5 := fbRight.bReady;""",
    gx2_definitions=f"""FUNCTION_BLOCK FB_Confirm
VAR_INPUT bSignal : BOOL; END_VAR
VAR_OUTPUT bReady : BOOL; END_VAR
VAR bPrevious : BOOL; END_VAR
{_CONFIRM_BODY}
END_FUNCTION_BLOCK
""",
    gx3_body="""fbLeft(EN := TRUE, bSignal := X4);
fbRight(EN := TRUE, bSignal := X5);
Y4 := fbLeft.bReady;
Y5 := fbRight.bReady;""",
    gx3_pous=({"name": "FB_Confirm", "pou_type": "function_block", "st_text": _CONFIRM_BODY,
               "local_labels": [{"name": "bSignal", "data_type": "BOOL", "class": "VAR_INPUT"},
                                {"name": "bReady", "data_type": "BOOL", "class": "VAR_OUTPUT"},
                                {"name": "bPrevious", "data_type": "BOOL"}]},))

_TRIM_BODY = """IF iRaw < 0 THEN
    F_Trim := 0;
ELSIF iRaw > iLimit THEN
    F_Trim := iLimit;
ELSE
    F_Trim := iRaw;
END_IF;"""
TRIM = Example(
    "pure_function", "两路给定值分别限幅",
    "上限为非负 INT。无状态计算通过参数复用，每条分支都写返回值。需要保持上次结果时由调用方或 FB 管理状态。",
    (("iFeedA", "INT"), ("iFeedB", "INT")),
    """iFeedA := F_Trim(D60, 800);
iFeedB := F_Trim(D61, 600);""",
    gx2_definitions=f"""FUNCTION F_Trim : INT
VAR_INPUT iRaw : INT; iLimit : INT; END_VAR
{_TRIM_BODY}
END_FUNCTION
""",
    gx3_pous=({"name": "F_Trim", "pou_type": "function", "return_type": "INT", "st_text": _TRIM_BODY,
               "local_labels": [{"name": "iRaw", "data_type": "INT", "class": "VAR_INPUT"},
                                {"name": "iLimit", "data_type": "INT", "class": "VAR_INPUT"}]},))

GX3_WAIT = Example(
    "timed_step", "标签就位后延时确认",
    "X6 表示就位。进入等待步后开始计时，条件取消时复位定时器，确认后等信号释放。状态跨扫描保存，每扫描都调用定时器。",
    (("iPhase", "INT"), ("tonSettle", "TON")),
    """tonSettle(IN := (iPhase = 10) AND X6, PT := T#500ms);
CASE iPhase OF
    0: IF X6 THEN iPhase := 10; END_IF;
    10:
        IF NOT(X6) THEN
            iPhase := 0;
        ELSIF tonSettle.Q THEN
            iPhase := 20;
        END_IF;
    20: IF NOT(X6) THEN iPhase := 0; END_IF;
ELSE
    iPhase := 0;
END_CASE;
Y6 := iPhase = 20;""")

GX2_WAIT = Example(
    "timed_step", "标签就位后按节拍确认",
    "X6 表示就位，M10 由上游每 100 ms 置位一个扫描。进入等待步后数满五个脉冲，释放即清零。首次脉冲相位影响等待时长，要求最短延时时应按目标机定时器核对。",
    (("iPhase", "INT"), ("iTicks", "INT")),
    """IF NOT(X6) THEN
    iPhase := 0;
    iTicks := 0;
ELSE
    CASE iPhase OF
        0: iTicks := 0; iPhase := 10;
        10:
            IF M10 THEN
                iTicks := iTicks + 1;
                IF iTicks >= 5 THEN iPhase := 20; END_IF;
            END_IF;
        20: iTicks := 5;
    ELSE
        iPhase := 0;
    END_CASE;
END_IF;
Y6 := iPhase = 20;""")

GRID = Example(
    "grid", "托盘行列转位置表",
    "3 行 4 列，按行存放坐标。每行的列号从 0 开始。修改行列数时同步核对数组容量、坐标范围和单扫描开销。",
    (("iRow", "INT"), ("iCol", "INT"), ("iPoint", "INT"),
     ("aPosX", "ARRAY[0..11] OF INT"), ("aPosY", "ARRAY[0..11] OF INT")),
    """FOR iRow := 0 TO 2 DO
    FOR iCol := 0 TO 3 DO
        iPoint := iRow * 4 + iCol;
        aPosX[iPoint] := 20 + iCol * 30;
        aPosY[iPoint] := 15 + iRow * 25;
    END_FOR;
END_FOR;""")

HISTORY = Example(
    "sample_history", "保存最近八个读数",
    "X7 是单扫描脉冲，D70 为新读数。从末端开始倒序复制，再写入最新值，脉冲间保持历史。未采满时另记有效长度。",
    (("aHistory", "ARRAY[0..7] OF INT"), ("iAge", "INT")),
    """IF X7 THEN
    FOR iAge := 7 TO 1 BY -1 DO
        aHistory[iAge] := aHistory[iAge - 1];
    END_FOR;
    aHistory[0] := D70;
END_IF;""")


ALARM_BANK = Example(
    "alarm_bank", "四路报警锁存与首报记录",
    "aTrip 为 0/1 输入。复位上升沿只清除已恢复通道。iFirstTrip 保持本轮首报，全部清除后归零。同时触发取小号，iLowest 单独表示当前最小报警号。",
    (("aTrip", "ARRAY[1..4] OF INT"), ("aLatched", "ARRAY[1..4] OF INT"),
     ("bAck", "BOOL"), ("bAckPrev", "BOOL"), ("iAlarm", "INT"),
     ("iAlarmCount", "INT"), ("iLowest", "INT"), ("iFirstTrip", "INT")),
    """iAlarmCount := 0;
iLowest := 0;
FOR iAlarm := 1 TO 4 DO
    IF aTrip[iAlarm] = 1 THEN
        aLatched[iAlarm] := 1;
    ELSIF bAck AND NOT(bAckPrev) THEN
        aLatched[iAlarm] := 0;
    END_IF;
    IF aLatched[iAlarm] = 1 THEN
        iAlarmCount := iAlarmCount + 1;
        IF iLowest = 0 THEN iLowest := iAlarm; END_IF;
    END_IF;
END_FOR;
bAckPrev := bAck;
IF (iAlarmCount = 0) OR (iFirstTrip = 0) THEN
    iFirstTrip := iLowest;
END_IF;""")


ROTATION = Example(
    "duty_rotation", "三台设备轮换与故障接替",
    "aReady 为 0/1 可用表。iLastDuty 初值为 0，记住上次分配号。请求保持时沿用可用设备，故障或新请求从下一台环绕查找。0 号表示无运行命令。",
    (("aReady", "ARRAY[1..3] OF INT"), ("bDemand", "BOOL"), ("iLastDuty", "INT"),
     ("iDuty", "INT"), ("iTry", "INT"), ("iCandidate", "INT"), ("bNoneReady", "BOOL")),
    """IF NOT(bDemand) THEN
    iDuty := 0;
ELSE
    IF (iDuty < 1) OR (iDuty > 3) THEN
        iDuty := 0;
    ELSIF aReady[iDuty] <> 1 THEN
        iDuty := 0;
    END_IF;
    IF iDuty = 0 THEN
        FOR iTry := 0 TO 2 DO
            iCandidate := ((iLastDuty + iTry) MOD 3) + 1;
            IF aReady[iCandidate] = 1 THEN
                iDuty := iCandidate;
                iLastDuty := iDuty;
                EXIT;
            END_IF;
        END_FOR;
    END_IF;
END_IF;
bNoneReady := bDemand AND (iDuty = 0);""")


FIFO = Example(
    "task_fifo", "四槽任务队列与去重",
    "环形队列出队只移动队头，无需逐槽搬移。容量为 N 时，下标为 0 到 N-1，查重循环上界、满队判断和 MOD 的除数随容量调整。"
    "队头和长度初值均为 0。bTake、bPut 为单扫描请求，清空优先，正常时先出后入。iPopped 为 0 表示未出队，iReject 的 1、2、3 分别表示编号非正、重复、已满。",
    (("aQueue", "ARRAY[0..3] OF INT"), ("iHead", "INT"), ("iDepth", "INT"),
     ("iJobIn", "INT"), ("bPut", "BOOL"), ("bTake", "BOOL"), ("bClearQ", "BOOL"),
     ("iPos", "INT"), ("iPopped", "INT"), ("iReject", "INT")),
    """iPopped := 0;
iReject := 0;
IF bClearQ THEN
    iHead := 0;
    iDepth := 0;
ELSE
    IF bTake AND (iDepth > 0) THEN
        iPopped := aQueue[iHead];
        iHead := (iHead + 1) MOD 4;
        iDepth := iDepth - 1;
    END_IF;
    IF bPut THEN
        IF iJobIn <= 0 THEN iReject := 1; END_IF;
        FOR iPos := 0 TO 3 DO
            IF iPos >= iDepth THEN EXIT; END_IF;
            IF aQueue[(iHead + iPos) MOD 4] = iJobIn THEN
                iReject := 2;
                EXIT;
            END_IF;
        END_FOR;
        IF iReject = 0 THEN
            IF iDepth = 4 THEN
                iReject := 3;
            ELSE
                aQueue[(iHead + iDepth) MOD 4] := iJobIn;
                iDepth := iDepth + 1;
            END_IF;
        END_IF;
    END_IF;
END_IF;""")


PRIORITY = Example(
    "task_priority", "共享工位任务占用与抢占",
    "调度表 aRank 保存待办任务，新任务写入一次，正数越大越优先。完成脉冲先清当前槽。仅允许让出时才抢占，原任务留在表内。同级不抢占，空闲时同级取小号。",
    (("aRank", "ARRAY[1..4] OF INT"), ("iOwner", "INT"), ("bJobDone", "BOOL"),
     ("bCanPreempt", "BOOL"), ("iTask", "INT"), ("iWinner", "INT"), ("iTopRank", "INT")),
    """IF (iOwner < 1) OR (iOwner > 4) THEN
    iOwner := 0;
ELSIF bJobDone OR (aRank[iOwner] <= 0) THEN
    aRank[iOwner] := 0;
    iOwner := 0;
END_IF;
iWinner := 0;
iTopRank := 0;
FOR iTask := 1 TO 4 DO
    IF aRank[iTask] > iTopRank THEN
        iWinner := iTask;
        iTopRank := aRank[iTask];
    END_IF;
END_FOR;
IF iOwner = 0 THEN
    iOwner := iWinner;
ELSIF bCanPreempt AND (iTopRank > aRank[iOwner]) THEN
    iOwner := iWinner;
END_IF;""")


SEQUENCE = Example(
    "auto_sequence", "工件入站、检测与超时退出",
    "bCycleStart、bCycleReset 为单扫描请求，bTick 为外部节拍脉冲。各步独立计时，到位或检测完成优先于同拍超时。进入检测步发一次启动脉冲，完成步和故障步等待复位。",
    (("bCycleStart", "BOOL"), ("bCycleReset", "BOOL"), ("bArrived", "BOOL"),
     ("bTestDone", "BOOL"), ("bTick", "BOOL"), ("iCycle", "INT"), ("iElapsed", "INT"),
     ("bStartTest", "BOOL"), ("bFeedCmd", "BOOL"), ("bTimeout", "BOOL")),
    """bStartTest := FALSE;
IF bCycleReset THEN
    iCycle := 0;
    iElapsed := 0;
ELSE
    CASE iCycle OF
        0: IF bCycleStart THEN iCycle := 10; END_IF;
        10, 20:
            IF (iCycle = 10) AND bArrived THEN
                iCycle := 20;
                iElapsed := 0;
                bStartTest := TRUE;
            ELSIF (iCycle = 20) AND bTestDone THEN
                iCycle := 30;
            ELSIF bTick THEN
                iElapsed := iElapsed + 1;
                IF iElapsed >= 10 THEN iCycle := 90; END_IF;
            END_IF;
        30, 90: iElapsed := 0;
    ELSE
        iCycle := 90;
    END_CASE;
END_IF;
bFeedCmd := iCycle = 10;
bTimeout := iCycle = 90;""")


MODE = Example(
    "mode_transfer", "手自动切换后的重新使能",
    "手动点动和自动请求共用一个输出。切换模式或撤销允许时先撤销命令。恢复后所选请求须先释放再接通，避免继承旧命令。上电 bArmed 为 FALSE。",
    (("bAuto", "BOOL"), ("bPrevAuto", "BOOL"), ("bManualReq", "BOOL"),
     ("bAutoReq", "BOOL"), ("bPermit", "BOOL"), ("bSelected", "BOOL"),
     ("bArmed", "BOOL"), ("bRunCmd", "BOOL")),
    """IF bAuto THEN
    bSelected := bAutoReq;
ELSE
    bSelected := bManualReq;
END_IF;
IF NOT(bPermit) OR (bAuto <> bPrevAuto) THEN
    bArmed := FALSE;
ELSIF NOT(bSelected) THEN
    bArmed := TRUE;
END_IF;
bPrevAuto := bAuto;
bRunCmd := bPermit AND bArmed AND bSelected;""")


CYLINDER = Example(
    "cylinder", "双向气缸到位与故障分类",
    "iTarget 的 0、1、2 表示停止、伸出、缩回。换向重计，bCylTick 为单扫描节拍。故障 1、2 是对应方向超时，3 为双反馈，4 为非法命令。停机且反馈无冲突时用复位脉冲清除。",
    (("iTarget", "INT"), ("iOldTarget", "INT"), ("bExtended", "BOOL"),
     ("bRetracted", "BOOL"), ("bCylTick", "BOOL"), ("bCylReset", "BOOL"),
     ("iCylTicks", "INT"), ("iCylFault", "INT"), ("bExtendCmd", "BOOL"), ("bRetractCmd", "BOOL")),
    """IF iTarget <> iOldTarget THEN iCylTicks := 0; END_IF;
iOldTarget := iTarget;
IF bExtended AND bRetracted THEN
    iCylFault := 3;
ELSIF (iTarget < 0) OR (iTarget > 2) THEN
    iCylFault := 4;
ELSIF iTarget = 0 THEN
    iCylTicks := 0;
    IF bCylReset THEN iCylFault := 0; END_IF;
ELSIF (iTarget = 1 AND bExtended) OR (iTarget = 2 AND bRetracted) THEN
    iCylTicks := 0;
ELSIF bCylTick AND (iCylFault = 0) THEN
    iCylTicks := iCylTicks + 1;
    IF iCylTicks >= 8 THEN iCylFault := iTarget; END_IF;
END_IF;
bExtendCmd := (iCylFault = 0) AND (iTarget = 1) AND NOT(bExtended);
bRetractCmd := (iCylFault = 0) AND (iTarget = 2) AND NOT(bRetracted);""")


HANDOFF = Example(
    "handoff", "相邻输送段交接握手",
    "两段由同一程序协调。源端有件发请求，下游许可且空闲才输送。在途撤销许可时暂停，目的端到料后记完成。两端检测都释放才接受下一件。",
    (("bAtSource", "BOOL"), ("bAtDest", "BOOL"), ("bAccept", "BOOL"), ("iLink", "INT"),
     ("bOffer", "BOOL"), ("bSendCmd", "BOOL"), ("bReceiveCmd", "BOOL"), ("bTransferDone", "BOOL")),
    """CASE iLink OF
    0: IF bAtSource THEN iLink := 10; END_IF;
    10:
        IF NOT(bAtSource) THEN
            iLink := 0;
        ELSIF bAccept AND NOT(bAtDest) THEN
            iLink := 20;
        END_IF;
    20: IF bAtDest THEN iLink := 30; END_IF;
    30: IF NOT(bAtSource OR bAtDest) THEN iLink := 0; END_IF;
ELSE
    iLink := 0;
END_CASE;
bOffer := (iLink = 10) OR (iLink = 20);
bSendCmd := (iLink = 20) AND bAccept;
bReceiveCmd := bSendCmd;
bTransferDone := iLink = 30;""")


_RECIPE_FIELDS = (("iSpeed", "INT"), ("iHold", "INT"))
RECIPE = Example(
    "recipe", "配方检查与执行快照",
    "配方表由上游维护。仅空闲时响应单扫描装载请求。检查编号和全部参数后一次提交，失败保留上次快照。iActiveNo 为 0 时尚无生效配方，bLoadError 保持到下次装载。",
    (("aRecipe", "ARRAY[1..3] OF T_Recipe"), ("iSelectNo", "INT"), ("bLoadRecipe", "BOOL"),
     ("bBusy", "BOOL"), ("stActive", "T_Recipe"), ("iActiveNo", "INT"), ("bLoadError", "BOOL")),
    """IF bLoadRecipe THEN
    bLoadError := TRUE;
    IF NOT(bBusy) AND (iSelectNo >= 1) AND (iSelectNo <= 3) THEN
        IF (aRecipe[iSelectNo].iSpeed >= 1) AND (aRecipe[iSelectNo].iSpeed <= 1000)
            AND (aRecipe[iSelectNo].iHold >= 1) AND (aRecipe[iSelectNo].iHold <= 300) THEN
            stActive.iSpeed := aRecipe[iSelectNo].iSpeed;
            stActive.iHold := aRecipe[iSelectNo].iHold;
            iActiveNo := iSelectNo;
            bLoadError := FALSE;
        END_IF;
    END_IF;
END_IF;""",
    gx2_definitions="""TYPE T_Recipe : STRUCT
    iSpeed : INT;
    iHold : INT;
END_STRUCT; END_TYPE
""",
    gx3_structs=({"name": "T_Recipe", "fields": [{"name": n, "data_type": t} for n, t in _RECIPE_FIELDS]},))


PROFILE = Example(
    "profile", "四段保温曲线与循环跳步",
    "aSet 为各段目标值，aHold 为保持拍数，非正数跳过。bInBand 表示温度在允许带内，出带暂停累计。bSkip 为单扫描跳步。运行中循环找下一有效段，全禁用时撤销设定并报警。",
    (("aSet", "ARRAY[1..4] OF INT"), ("aHold", "ARRAY[1..4] OF INT"),
     ("bProfileRun", "BOOL"), ("bInBand", "BOOL"), ("bHoldTick", "BOOL"), ("bSkip", "BOOL"),
     ("iStage", "INT"), ("iRemaining", "INT"), ("iSetTemp", "INT"), ("iOffset", "INT"),
     ("iNextStage", "INT"), ("bNoStage", "BOOL")),
    """IF NOT(bProfileRun) THEN
    iStage := 0;
    iRemaining := 0;
    iSetTemp := 0;
ELSE
    IF bSkip THEN
        iRemaining := 0;
    ELSIF bHoldTick AND bInBand AND (iRemaining > 0) THEN
        iRemaining := iRemaining - 1;
    END_IF;
    IF iRemaining = 0 THEN
        FOR iOffset := 0 TO 3 DO
            iNextStage := ((iStage + iOffset) MOD 4) + 1;
            IF aHold[iNextStage] > 0 THEN
                iStage := iNextStage;
                iRemaining := aHold[iStage];
                iSetTemp := aSet[iStage];
                EXIT;
            END_IF;
        END_FOR;
        IF iRemaining = 0 THEN iStage := 0; iSetTemp := 0; END_IF;
    END_IF;
END_IF;
bNoStage := bProfileRun AND (iStage = 0);""")


ANALOG = Example(
    "analog", "电流量换算、滤波与回差报警",
    "每个采样周期执行一次。示例按 0.01 mA 读入，4～20 mA 映射到 0～1000。模块断线位使读数无效并保留原值和报警，恢复首样重置滤波。高报 800，解除 750。",
    (("iCurrent", "INT"), ("bWireOpen", "BOOL"), ("iClamped", "INT"), ("iScaled", "INT"),
     ("iFilterAcc", "INT"), ("iReading", "INT"), ("bValid", "BOOL"), ("bHigh", "BOOL")),
    """IF bWireOpen THEN
    bValid := FALSE;
ELSE
    iClamped := iCurrent;
    IF iClamped < 400 THEN iClamped := 400; END_IF;
    IF iClamped > 2000 THEN iClamped := 2000; END_IF;
    iScaled := ((iClamped - 400) * 5) / 8;
    IF NOT(bValid) THEN
        iFilterAcc := iScaled * 4;
    ELSE
        iFilterAcc := iFilterAcc - iReading + iScaled;
    END_IF;
    iReading := iFilterAcc / 4;
    bValid := TRUE;
    IF iReading >= 800 THEN
        bHigh := TRUE;
    ELSIF iReading <= 750 THEN
        bHigh := FALSE;
    END_IF;
END_IF;""")


BATCH = Example(
    "batch", "完工沿计数与换批结算",
    "完工和换批都取上升沿，同扫描先封存旧批再计入新批。批内与累计数量分别在 INT 上限饱和，溢出标志保持。上电默认前次输入为 FALSE，首扫高电平算一次。",
    (("bFinished", "BOOL"), ("bNewBatch", "BOOL"), ("bPrevFinish", "BOOL"),
     ("bPrevBatch", "BOOL"), ("iBatchCount", "INT"), ("iLastBatch", "INT"),
     ("iTotalCount", "INT"), ("bOverflow", "BOOL")),
    """IF bNewBatch AND NOT(bPrevBatch) THEN
    iLastBatch := iBatchCount;
    iBatchCount := 0;
END_IF;
IF bFinished AND NOT(bPrevFinish) THEN
    IF iBatchCount < 32767 THEN
        iBatchCount := iBatchCount + 1;
    ELSE
        bOverflow := TRUE;
    END_IF;
    IF iTotalCount < 32767 THEN
        iTotalCount := iTotalCount + 1;
    ELSE
        bOverflow := TRUE;
    END_IF;
END_IF;
bPrevFinish := bFinished;
bPrevBatch := bNewBatch;""")
