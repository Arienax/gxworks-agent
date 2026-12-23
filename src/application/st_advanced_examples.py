# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Advanced process examples shared by GX2 and GX3 ST authoring."""
from __future__ import annotations

from application.st_example_catalog import Example


FLAGS = Example(
    "status_word", "报警字筛选与状态字合成",
    "wMask 的 1 表示允许上报。筛选后单独读取第 0、15 位。状态字的位 0、1、2 表示运行、存在有效报警、最高位报警，保留原状态字的位 3～15。位号从 0 开始。",
    (("wRawAlarm", "WORD"), ("wMask", "WORD"), ("wActive", "WORD"), ("wState", "WORD"),
     ("bMotorOn", "BOOL"), ("bFirstBit", "BOOL"), ("bLastBit", "BOOL")),
    """wActive := wRawAlarm AND wMask;
bFirstBit := (wActive AND H0001) <> H0000;
bLastBit := (wActive AND H8000) <> H0000;
wState := wState AND HFFF8;
IF bMotorOn THEN wState := wState OR H0001; END_IF;
IF wActive <> H0000 THEN wState := wState OR H0002; END_IF;
IF bLastBit THEN wState := wState OR H0004; END_IF;""")


MEAN = Example(
    "ring_mean", "环形缓冲区与滑动平均",
    "bSample 为单扫描采样脉冲。四点窗口未满时按实际点数取整，满窗后先减旧值再覆盖。用 DINT 累加 INT 样本。复位优先，清空有效长度后旧槽不参与运算。",
    (("iSample", "INT"), ("bSample", "BOOL"), ("bResetMean", "BOOL"),
     ("aWindow", "ARRAY[0..3] OF INT"), ("iWrite", "INT"), ("iUsed", "INT"),
     ("diSum", "DINT"), ("iMean", "INT")),
    """IF bResetMean THEN
    iWrite := 0;
    iUsed := 0;
    diSum := 0;
    iMean := 0;
ELSIF bSample THEN
    IF iUsed = 4 THEN
        diSum := diSum - INT_TO_DINT(aWindow[iWrite]);
    ELSE
        iUsed := iUsed + 1;
    END_IF;
    aWindow[iWrite] := iSample;
    diSum := diSum + INT_TO_DINT(iSample);
    iWrite := (iWrite + 1) MOD 4;
    iMean := DINT_TO_INT(diSum / INT_TO_DINT(iUsed));
END_IF;""")


MEDIAN = Example(
    "median_sort", "五点插入排序与中值滤波",
    "aSamples 由上游按采样顺序填满后给出 bSort 脉冲。复制到工作区再升序排列，取中间值，保留原始次序。相等时停止移动。此例最多比较十次。",
    (("aSamples", "ARRAY[1..5] OF INT"), ("aSorted", "ARRAY[1..5] OF INT"),
     ("bSort", "BOOL"), ("iOuter", "INT"), ("iInner", "INT"), ("iKey", "INT"), ("iMedian", "INT")),
    """IF bSort THEN
    FOR iOuter := 1 TO 5 DO
        aSorted[iOuter] := aSamples[iOuter];
    END_FOR;
    FOR iOuter := 2 TO 5 DO
        iKey := aSorted[iOuter];
        FOR iInner := iOuter TO 2 BY -1 DO
            IF aSorted[iInner - 1] <= iKey THEN EXIT; END_IF;
            aSorted[iInner] := aSorted[iInner - 1];
            aSorted[iInner - 1] := iKey;
        END_FOR;
    END_FOR;
    iMedian := aSorted[3];
END_IF;""")


RACK = Example(
    "rack_map", "二维仓位与编号双向换算",
    "三行四列，按行从 1 编号。bUseNo 选择按编号或行列寻址，校验后才能访问数组。0 为空，货号为正。存取为单扫描请求。错误 1 地址无效，2 请求冲突，3 拒存，4 空取。",
    (("aRack", "ARRAY[1..3, 1..4] OF INT"), ("bUseNo", "BOOL"), ("iSlotNo", "INT"),
     ("iRowIn", "INT"), ("iColIn", "INT"), ("iRackRow", "INT"), ("iRackCol", "INT"),
     ("iAddress", "INT"), ("iCargo", "INT"), ("bStore", "BOOL"), ("bFetch", "BOOL"),
     ("iFetched", "INT"), ("iRackError", "INT")),
    """iAddress := 0;
iRackRow := 0;
iRackCol := 0;
IF bUseNo THEN
    IF (iSlotNo >= 1) AND (iSlotNo <= 12) THEN
        iAddress := iSlotNo;
        iRackRow := (iAddress - 1) / 4 + 1;
        iRackCol := ((iAddress - 1) MOD 4) + 1;
    END_IF;
ELSIF (iRowIn >= 1) AND (iRowIn <= 3) AND (iColIn >= 1) AND (iColIn <= 4) THEN
    iRackRow := iRowIn;
    iRackCol := iColIn;
    iAddress := (iRackRow - 1) * 4 + iRackCol;
END_IF;
iFetched := 0;
iRackError := 0;
IF iAddress = 0 THEN
    iRackError := 1;
ELSIF bStore AND bFetch THEN
    iRackError := 2;
ELSIF bStore THEN
    IF (iCargo > 0) AND (aRack[iRackRow, iRackCol] = 0) THEN
        aRack[iRackRow, iRackCol] := iCargo;
    ELSE
        iRackError := 3;
    END_IF;
ELSIF bFetch THEN
    iFetched := aRack[iRackRow, iRackCol];
    IF iFetched = 0 THEN
        iRackError := 4;
    ELSE
        aRack[iRackRow, iRackCol] := 0;
    END_IF;
END_IF;""")


def block_definition(name, body, *, inputs, outputs, in_out=(), locals_=()):
    """Emit the same ordered FB interface for ASC and the GX3 declaration writer."""
    source = [f"FUNCTION_BLOCK {name}"]
    labels = []
    for scope, rows in (("VAR_INPUT", inputs), ("VAR_OUTPUT", outputs), ("VAR_IN_OUT", in_out), ("VAR", locals_)):
        if rows:
            source.append(scope)
            for field, data_type in rows:
                source.append(f"    {field} : {data_type};")
                labels.append({"name": field, "data_type": data_type, "class": scope})
            source.append("END_VAR")
    source.extend((body, "END_FUNCTION_BLOCK", ""))
    return "\n".join(source), {"name": name, "pou_type": "function_block", "st_text": body, "local_labels": labels}


_BAND = (("iMinValue", "INT"), ("iMaxValue", "INT"))
_DEVICE = (("stBand", "T_Band"), ("iUnitNo", "INT"))


def _limit_block(member):
    return block_definition(
        "FB_InBand",
        f"""bInside := (stParam.iUnitNo > 0) AND (iActual >= stParam.{member}iMinValue)
    AND (iActual <= stParam.{member}iMaxValue);""",
        inputs=(("stParam", "T_Device"), ("iActual", "INT")), outputs=(("bInside", "BOOL"),))


_LOAD_DEVICE = """IF bApply THEN
    bParamError := (stEdit.iUnitNo <= 0) OR (stEdit.{member}iMinValue > stEdit.{member}iMaxValue);
    IF NOT(bParamError) THEN
        stRunning := stEdit;
    END_IF;
END_IF;
"""
DEVICE = Example(
    "device_struct", "设备参数、整体复制与传参",
    "GX2 将上下限与编号放在同一层，避免结构体成员嵌套引发 C5052。GX3 先声明内层范围，再声明设备参数。"
    "bApply 为单扫描请求，参数合法时整体复制同类型结构体。每扫描把生效参数传给检测 FB，编辑区的后续修改不改变生效值。0 号表示未装载。",
    (("stEdit", "T_Device"), ("stRunning", "T_Device"), ("bApply", "BOOL"), ("bParamError", "BOOL"),
     ("iMeasured", "INT"), ("fbCheck", "FB_InBand"), ("bWithin", "BOOL")),
    _LOAD_DEVICE.format(member="") + """fbCheck(stParam := stRunning, iActual := iMeasured);
bWithin := fbCheck.bInside;""",
    gx2_definitions="""TYPE T_Device : STRUCT
    iMinValue : INT;
    iMaxValue : INT;
    iUnitNo : INT;
END_STRUCT; END_TYPE
""" + _limit_block("")[0],
    gx3_body=_LOAD_DEVICE.format(member="stBand.") + """fbCheck(EN := TRUE, stParam := stRunning, iActual := iMeasured);
bWithin := fbCheck.bInside;""",
    gx3_structs=tuple({"name": name, "fields": [{"name": f, "data_type": t} for f, t in fields]}
                      for name, fields in (("T_Band", _BAND), ("T_Device", _DEVICE))),
    gx3_pous=(_limit_block("stBand.")[1],))


_DRAW_2, _DRAW_3 = block_definition(
    "FB_Draw",
    """bTaken := bConsume AND (iStock > 0);
IF bTaken THEN iStock := iStock - 1; END_IF;""",
    inputs=(("bConsume", "BOOL"),), outputs=(("bTaken", "BOOL"),), in_out=(("iStock", "INT"),))


def _station(enabled):
    return block_definition(
        "FB_Station",
        f"""bPulse := bRequest AND NOT(bOld);
bOld := bRequest;
fbDraw({enabled}bConsume := bPulse, iStock := iBalance);
bGranted := fbDraw.bTaken;""",
        inputs=(("bRequest", "BOOL"),), outputs=(("bGranted", "BOOL"),), in_out=(("iBalance", "INT"),),
        locals_=(("bOld", "BOOL"), ("bPulse", "BOOL"), ("fbDraw", "FB_Draw")))


_STATION_CALLS = """fbStationA({enable}bRequest := bRequestA, iBalance := iSupply);
fbStationB({enable}bRequest := bRequestB, iBalance := iSupply);
bGrantA := fbStationA.bGranted;
bGrantB := fbStationB.bGranted;"""
SHARED_FB = Example(
    "shared_fb", "多层 FB 共用库存与 VAR_IN_OUT 回写",
    "两个工位各自检测请求上升沿，内部调用公共扣减块。VAR_IN_OUT 两层都传可写 INT，扣减立即对后续调用可见。库存由上游装入，同拍先 A 后 B，未获分配需重新请求。",
    (("fbStationA", "FB_Station"), ("fbStationB", "FB_Station"), ("iSupply", "INT"),
     ("bRequestA", "BOOL"), ("bRequestB", "BOOL"), ("bGrantA", "BOOL"), ("bGrantB", "BOOL")),
    _STATION_CALLS.format(enable=""),
    gx2_definitions=_DRAW_2 + _station("")[0],
    gx3_body=_STATION_CALLS.format(enable="EN := TRUE, "),
    gx3_pous=(_DRAW_3, _station("EN := TRUE, ")[1]))


LINK = Example(
    "link_retry", "通信握手、应答匹配与超时重试",
    "bLinkStart、bAckPulse、bLinkTick 为单扫描信号。首次发送分配序号，三拍无应答则用原序号重试，最多两次。匹配应答优先。复位保留序号，传输层按序号去重，重试期间保持报文不变。",
    (("bLinkStart", "BOOL"), ("bLinkReset", "BOOL"), ("bLinkTick", "BOOL"),
     ("bAckPulse", "BOOL"), ("iAckNo", "INT"), ("iSendNo", "INT"), ("iLinkWait", "INT"),
     ("iRetries", "INT"), ("bLinkBusy", "BOOL"), ("bSendPulse", "BOOL"),
     ("bLinkDone", "BOOL"), ("bLinkFault", "BOOL")),
    """bSendPulse := FALSE;
bLinkDone := FALSE;
IF bLinkReset THEN
    bLinkBusy := FALSE;
    bLinkFault := FALSE;
    iLinkWait := 0;
    iRetries := 0;
ELSIF bLinkBusy THEN
    IF bAckPulse AND (iAckNo = iSendNo) THEN
        bLinkBusy := FALSE;
        bLinkDone := TRUE;
        iLinkWait := 0;
    ELSIF bLinkTick THEN
        iLinkWait := iLinkWait + 1;
        IF iLinkWait >= 3 THEN
            iLinkWait := 0;
            IF iRetries < 2 THEN
                iRetries := iRetries + 1;
                bSendPulse := TRUE;
            ELSE
                bLinkBusy := FALSE;
                bLinkFault := TRUE;
            END_IF;
        END_IF;
    END_IF;
ELSIF bLinkStart AND NOT(bLinkFault) THEN
    IF iSendNo >= 32767 THEN iSendNo := 1; ELSE iSendNo := iSendNo + 1; END_IF;
    iRetries := 0;
    iLinkWait := 0;
    bLinkBusy := TRUE;
    bSendPulse := TRUE;
END_IF;""")


CODEC = Example(
    "word_codec", "高低字节打包与解包",
    "发送侧把两个 0～255 的 INT 合成 WORD，越界时保留上一帧且禁止发送。接收侧独立拆分 wRx，先移位或掩码，再转 INT。位 8～15 为高字节，实际线序由协议决定。",
    (("iTxHigh", "INT"), ("iTxLow", "INT"), ("wTx", "WORD"), ("bFrameValid", "BOOL"),
     ("wRx", "WORD"), ("iRxHigh", "INT"), ("iRxLow", "INT")),
    """bFrameValid := (iTxHigh >= 0) AND (iTxHigh <= 255) AND (iTxLow >= 0) AND (iTxLow <= 255);
IF bFrameValid THEN
    wTx := SHL(INT_TO_WORD(iTxHigh), 8) OR INT_TO_WORD(iTxLow);
END_IF;
iRxHigh := WORD_TO_INT(SHR(wRx, 8) AND H00FF);
iRxLow := WORD_TO_INT(wRx AND H00FF);""")


SCALE = Example(
    "real_scale", "浮点换算、精度与越界处理",
    "毛重和皮重分别转 REAL 后相减，按满量程计算百分比，保留 rPercent 供后续计算。显示值为百分之一百分点，先限幅再转 INT。量程非正时保留上次值并撤销有效标志。核对目标平台的舍入规则。",
    (("iGross", "INT"), ("iTare", "INT"), ("iSpan", "INT"), ("rPercent", "REAL"),
     ("rDisplay", "REAL"), ("iDisplay", "INT"), ("bScaleOK", "BOOL"), ("bClipped", "BOOL")),
    """bScaleOK := iSpan > 0;
bClipped := FALSE;
IF bScaleOK THEN
    rPercent := (INT_TO_REAL(iGross) - INT_TO_REAL(iTare)) * 100.0 / INT_TO_REAL(iSpan);
    rDisplay := rPercent * 100.0;
    IF rDisplay > 32767.0 THEN
        iDisplay := 32767;
        bClipped := TRUE;
    ELSIF rDisplay < -32768.0 THEN
        iDisplay := -32767 - 1;
        bClipped := TRUE;
    ELSE
        iDisplay := REAL_TO_INT(rDisplay);
    END_IF;
END_IF;""")


FIXED_SCALE = Example(
    "fixed_scale", "定点百分比换算与溢出处理",
    "该型号用 DINT 表示百分之一百分点。毛重、皮重先分别扩宽再相减，乘 10000 后整除，12.50% 存为 1250。"
    "输入为 INT 时最大中间绝对值 655350000。非正量程不更新，超出显示范围则饱和。此例执行整数除法，需确认取整要求。",
    (("iGross", "INT"), ("iTare", "INT"), ("iSpan", "INT"), ("diNet", "DINT"),
     ("diDisplay", "DINT"), ("iDisplay", "INT"), ("bScaleOK", "BOOL"), ("bClipped", "BOOL")),
    """bScaleOK := iSpan > 0;
bClipped := FALSE;
IF bScaleOK THEN
    diNet := INT_TO_DINT(iGross) - INT_TO_DINT(iTare);
    diDisplay := (diNet * INT_TO_DINT(10000)) / INT_TO_DINT(iSpan);
    IF diDisplay > INT_TO_DINT(32767) THEN
        iDisplay := 32767;
        bClipped := TRUE;
    ELSIF diDisplay < (INT_TO_DINT(-32767) - INT_TO_DINT(1)) THEN
        iDisplay := -32767 - 1;
        bClipped := TRUE;
    ELSE
        iDisplay := DINT_TO_INT(diDisplay);
    END_IF;
END_IF;""")


CHUNK = Example(
    "chunk_scan", "大数组分扫描统计",
    "130 项每扫描最多处理 16 项，最后一批 2 项。bScanStart 为单扫描请求，忙时忽略。启动时锁定阈值，处理期间上游保持数组不变。仅完成时发布统计并给一拍完成信号，取消保留上次结果。",
    (("aBuffer", "ARRAY[0..129] OF INT"), ("bScanStart", "BOOL"), ("bAbort", "BOOL"),
     ("iLimitIn", "INT"), ("iLimitHeld", "INT"), ("iCursor", "INT"), ("iBudget", "INT"),
     ("iPending", "INT"), ("iPublished", "INT"), ("bScanBusy", "BOOL"), ("bScanDone", "BOOL")),
    """bScanDone := FALSE;
IF bAbort THEN
    bScanBusy := FALSE;
    iCursor := 0;
    iPending := 0;
ELSE
    IF bScanStart AND NOT(bScanBusy) THEN
        iLimitHeld := iLimitIn;
        iCursor := 0;
        iPending := 0;
        bScanBusy := TRUE;
    END_IF;
    IF bScanBusy THEN
        FOR iBudget := 1 TO 16 DO
            IF iCursor >= 130 THEN EXIT; END_IF;
            IF aBuffer[iCursor] > iLimitHeld THEN
                iPending := iPending + 1;
            END_IF;
            iCursor := iCursor + 1;
        END_FOR;
        IF iCursor = 130 THEN
            iPublished := iPending;
            bScanBusy := FALSE;
            bScanDone := TRUE;
        END_IF;
    END_IF;
END_IF;""")
