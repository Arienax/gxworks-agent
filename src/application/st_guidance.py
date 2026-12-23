# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""ST design choices shared by source generation, editing and GX3 direct authoring."""

ST_GUIDANCE = (
    "先按工艺组织数据、接口和正文。沿用工程命名，分清请求、允许、命令、反馈及复位，保留地址与扫描顺序。"
    "同构通道比较 ARRAY + 有界 FOR、批量指令和逐项写法，同时声明整数索引与上下界，核对映射、每扫描开销和在线排障。"
    "关联字段考虑 STRUCT，同型同形数据可考虑整体赋值。无状态换算考虑 Function，独立有状态设备即使单实例也可用 FB，"
    "多个设备分配独立实例。简单联锁可留在 Program。"
    "互斥条件可用 ELSIF，离散值或范围可用 CASE。WHILE/REPEAT 必须能在本扫描结束，循环内可用 EXIT，跨扫描等待用状态和定时器。"
    "按目标类型选择 MOD、掩码、XOR、类型化常量和显式转换。前缀取反统一写 NOT(expr)，保留原运算范围。"
    "MOD 用整数且除数非零，位运算先核对位宽，转换先核对输入类型和目标范围。按目标工程支持的接口传参。"
    "脉冲和复位先确定优先级，物理输出每扫描集中写一次。局部状态位和数组成员同样检查多处写入，"
    "轮询可先记录选中编号，再在一次遍历中按编号赋值。"
    "unverified 表示需核对型号、手册或原生编译，保留符合需求的语义。"
)

GX2_STRUCTURE_GUIDANCE = (
    "结构体类型写成 TYPE T_Data : STRUCT iValue : INT; END_STRUCT; END_TYPE，END_STRUCT 后必须带分号。"
    "GX2 自定义函数按声明顺序传位置实参。FB 可用命名输入，调用后读取实例输出成员。"
    "避免 SUM 等保留字。ASC 注释用 (* … *)。计数、加减和 CASE 选择量按范围用 INT 或 DINT，"
    "同步核对关联赋值，WORD、DWORD 用于位串。字软元件比较先确定符号，默认有符号比较可先读入 INT。"
)

GX2_SOURCE_GUIDANCE = (
    "新建 GXW 用 operation=generate，st_text 内必须有一个完整的 PROGRAM 名称 … END_PROGRAM。"
    "按需定义 TYPE/STRUCT、FUNCTION、FUNCTION_BLOCK，"
    "接口及实例随源码声明，独立全局标签放入 declarations。确认后通过 GX Works2 读取 ASC、编译、保存和冷重开。"
    "仅交正文与 declarations 时保留源码。标签 CSV 不能代替 POU 接口。"
    + GX2_STRUCTURE_GUIDANCE
)
