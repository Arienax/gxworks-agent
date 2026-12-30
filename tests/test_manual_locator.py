# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

import gzip
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

import pytest

from knowledge.fact_corpus import public_source_ref
from knowledge.manual_locator import locate_manuals


def test_catalog_uses_direct_official_pdf_urls():
    catalog_path = Path(__file__).resolve().parents[1] / "resources/manuals/catalog.json.gz"
    with gzip.open(catalog_path, "rt", encoding="utf-8") as stream:
        manuals = json.load(stream)["manuals"]
    assert manuals
    for manual in manuals.values():
        url = urlsplit(manual["official_url"])
        assert (url.scheme, url.netloc) == ("https", "dl.mitsubishielectric.com")
        assert url.path.startswith("/dl/") and url.path.endswith(".pdf")


def test_catalog_prefers_gzip_and_falls_back_to_legacy_json(tmp_path, monkeypatch):
    from knowledge import manual_locator

    monkeypatch.setattr(manual_locator, "resource_path", lambda name: tmp_path / Path(name).name)
    legacy = tmp_path / "catalog.json"
    compressed = tmp_path / "catalog.json.gz"
    catalog = {
        "schema_version": 1, "catalog_kind": "official_manual_locator_v1",
        "manuals": {"example": {"manual_number": "legacy"}},
        **{name: [{"manual_id": "example", "pdf_pages": [1]}] for name in manual_locator.SECTIONS},
    }
    legacy.write_text(json.dumps(catalog), encoding="utf-8")
    catalog["manuals"]["example"]["manual_number"] = "compressed"
    with gzip.open(compressed, "wt", encoding="utf-8") as stream:
        json.dump(catalog, stream)

    assert manual_locator.official_manual("example")["manual_number"] == "compressed"
    compressed.unlink()
    assert manual_locator.official_manual("example")["manual_number"] == "legacy"


@pytest.fixture(autouse=True)
def public_mode(monkeypatch):
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "references_only")


@pytest.mark.parametrize(("query", "manual", "target"), [
    ("BMOVP", "fx3_programming_r", "BMOVP"),
    ("DRVI 操作数", "fx3_positioning_k", "DRVI"),
    ("DRVA", "fx3_positioning_k", "DRVA"),
    ("ZRN", "fx3_positioning_k", "ZRN"),
    ("TBL", "fx3_programming_r", "TBL"),
    ("PLSY 操作数", "fx3_programming_r", "PLSY"),
    ("M8000", "fx3_programming_r", "M8000"),
    ("错误码 3802", "fx3_programming_r", "3802"),
    ("3802", "fx3_programming_r", "3802"),
    ("高速计数", "fx3_programming_r", "hsc"),
])
def test_official_locator(query, manual, target):
    data = locate_manuals(query, plc_model="FX3U", language="ladder", top_k=1, debug=True)
    ref, = data["references"]
    assert ref["manual_id"] == manual
    assert target in ref["matched_targets"]
    assert ref["pdf_pages"] and ref["section_number"] and ref["outline_path"]
    assert ref["official_url"].startswith("https://")
    assert ref["source_ref"] == public_source_ref(ref)
    assert ref["lookup_state"] == "located_read_manual_to_verify"
    assert "match_trace" in data
    if query in {"DRVI 操作数", "DRVA", "ZRN", "TBL"}:
        assert data["match_trace"]["authority_rules"][0]["manual_id"] == manual
    if query == "BMOVP":
        assert data["match_trace"]["route_tokens"]["opcodes"] == {"BMOVP": "BMOV"}


def test_locator_checks_cpu_scope_before_ranking_and_prefers_language():
    q = locate_manuals("BMOV", plc_model="Q03UDV", language="st", top_k=1, debug=True)
    assert q["references"][0]["manual_id"] == "sh080783engp"
    assert q["match_trace"]["manual_filters"]["fx3_programming_r"]["cpu"] == "outside_document_scope"
    assert not locate_manuals("Siemens S7-1200", plc_model="FX3U")["references"]


@pytest.mark.parametrize(("query", "manual", "pages", "targets"), [
    ("WSFL", "JY997D55801", [181, 182], {"WSFL"}),
    ("SM409 SM410 SM411 SM412", "JY997D55401", [843], {"SM409", "SM410", "SM411", "SM412"}),
    ("T0 T200 timer", "JY997D55401", [62, 63, 64], {"T0", "T200"}),
    ("BMOV", "JY997D55801", [411, 412], {"BMOV"}),
    ("MOV", "JY997D55801", [403, 404], {"MOV"}),
    ("MOVP", "JY997D55801", [403, 404], {"MOVP"}),
    ("DMOV", "JY997D55801", [405, 406], {"DMOV"}),
    ("OUT_T", "JY997D55801", [138, 139, 140], {"OUT_T"}),
    ("OUTH", "JY997D55801", [138, 139, 140], {"OUTH"}),
    ("OUT_C", "JY997D55801", [141, 142], {"OUT_C"}),
    ("OUT", "JY997D55801", [136, 137], {"OUT"}),
    ("SET", "JY997D55801", [147, 148], {"SET"}),
    ("RST", "JY997D55801", [149, 150], {"RST"}),
    ("FMOV", "JY997D55801", [413, 414], {"FMOV"}),
    # AC separates the symbol's two- and three-operand entries from
    # the named operation. Do not return the whole AB chapter for both.
    ("+", "JY997D55801", list(range(214, 218)), {"+"}),
    ("-", "JY997D55801", list(range(220, 224)), {"-"}),
    ("*", "JY997D55801", [238, 239], {"*"}),
    ("/", "JY997D55801", [242, 243], {"/"}),
    ("ADD", "JY997D55801", [218, 219], {"ADD"}),
    ("SUB", "JY997D55801", [224, 225], {"SUB"}),
    ("MUL", "JY997D55801", [240, 241], {"MUL"}),
    ("DIV", "JY997D55801", [244, 245], {"DIV"}),
])
def test_fx5u_manual_pages(query, manual, pages, targets):
    reference, = locate_manuals(query, plc_model="FX5U", language="ladder", top_k=1)["references"]
    assert reference["manual_number"] == manual
    assert reference["pdf_pages"] == pages
    assert set(reference["matched_targets"]) == targets
    assert reference["official_url"].startswith("https://dl.mitsubishielectric.com/")


def test_iqr_manual_scope_and_no_match_status():
    reference, = locate_manuals("MOV", plc_model="R04CPU", language="ladder", top_k=1)["references"]
    assert reference["manual_number"] == "SH-081266ENG"
    assert reference["pdf_pages"] == [528, 529]

    uncovered = locate_manuals("MOV", plc_model="RJ72GF15-T2")
    assert not uncovered["references"]
    assert uncovered["coverage"] == {
        "plc_model": "RJ72GF15-T2", "manual_count": 0, "status": "model_not_covered",
    }
    no_match = locate_manuals("unindexed", plc_model="R04CPU")
    assert not no_match["references"]
    assert no_match["coverage"]["status"] == "no_matching_locations"
    assert no_match["coverage"]["manual_count"] > 0


@pytest.mark.parametrize(("query", "manual", "first_pages", "second_pages"), [
    ("bit shift left", "JY997D55801", [171, 172], [177, 178]),
    ("word shift left", "JY997D55801", [174], [181, 182]),
    ("位左移 移位寄存器", "JY997D55801", [171, 172], [177, 178]),
    ("shift register", "JY997D55801", [163, 164], [165, 166]),
    ("文件寄存器", "JY997D55401", [70], None),
    ("数据块传送", "JY997D55801", [411, 412], [413, 414]),
])
def test_fx5_concept_metadata(query, manual, first_pages, second_pages):
    refs = locate_manuals(query, plc_model="FX5U", language="ladder", top_k=5)["references"]
    assert refs[0]["manual_number"] == manual
    assert refs[0]["pdf_pages"] == first_pages
    if second_pages:
        assert refs[1]["pdf_pages"] == second_pages
    assert all("character string data" not in ref["section"].casefold() for ref in refs)


@pytest.mark.parametrize(("query", "pages", "related_pages"), [
    ("SFTL", [177, 178], [171, 172]),
    ("WSFR", [179, 180], [173]),
    ("LEFT", [646, 647, 648], None),
    ("left", [646, 647, 648], None),
    ("bit shift left LEFT", [646, 647, 648], [171, 172]),
])
def test_explicit_instruction_beats_natural_language(query, pages, related_pages):
    refs = locate_manuals(query, plc_model="FX5U", language="ladder")["references"]
    assert refs[0]["pdf_pages"] == pages
    assert "legacy_fallback_from" not in refs[0]
    if related_pages:
        assert refs[1]["pdf_pages"] == related_pages


@pytest.mark.parametrize(("model", "query", "legacy", "device", "pages"), [
    ("FX5U", "M8012 100ms 时钟脉冲", "M8012", "SM410", [843]),
    ("FX5U", "M8002 初始脉冲", "M8002", "SM402", [843]),
    ("R04CPU", "M8013", "M8013", "SM412", [941]),
    ("FX5U", "M8014", "M8014", "SM8014", [150, 862]),
    ("Q03UDV", "M8012", "M8012", "SM410", [383]),
    ("L02", "D8000", "D8000", "SD", [318]),
])
def test_legacy_special_devices(model, query, legacy, device, pages):
    refs = locate_manuals(query, plc_model=model, language="ladder")["references"]
    assert refs[0]["pdf_pages"] == pages
    assert refs[0]["legacy_fallback_from"] == [legacy]
    assert device in refs[0]["search_terms"]
    assert all("internal relay" not in ref["section"].casefold() for ref in refs)


@pytest.mark.parametrize(("query", "legacy", "pages"), [
    ("ALT", "ALT", [197, 198]),
    ("block move", "BMOV", [541, 542, 543]),
])
def test_iqr_cross_series_concept(query, legacy, pages):
    from shared.model_context import technical_value

    ref, = locate_manuals(query, plc_model="R04CPU", language="ladder", top_k=1)["references"]
    assert ref["manual_number"] == "SH-081266ENG"
    assert ref["pdf_pages"] == pages
    assert ref["lookup_state"] == "legacy_concept_read_manual_to_verify"
    assert ref["legacy_fallback_from"] == [legacy]
    assert technical_value({"mode": "references_only", "references": [ref]})["references"] == [ref]


@pytest.mark.parametrize("cpu,language,query,edition,start", [
    ("R04CPU", "ladder", "SFTL", "sh081266engaf", 381),
    ("R04CPU", "ladder", "WSFL", "sh081266engaf", 389),
    ("R04CPU", "ladder", "DBKCMP>=P_U", "sh081266engaf", 234),
    ("R04CPU", "ladder", "WAND", "sh081266engaf", 301),
    ("R04CPU", "st", "WAND", "sh081266engaf", 303),
    ("R04CPU", "sfc", "BMOV", "sh081266engaf", 1317),
    ("L04HCPU", "ladder", "BMOV", "sh082172chnc", 508),
    ("L04HCPU", "ladder", "LD<>_U", "sh082172chnc", 200),
    ("MXR300-16", "ladder", "WANDP", "sh082644enge", 326),
    ("MXR300-16", "fbd", "M+MX-SQ_ConnectionClose", "sh082644enge", 1806),
    ("MXR500-128", "st", "S_DATEMINUS", "sh082644enge", 1025),
    ("MXF100-8", "ladder", "D*P_U", "sh082691engf", 294),
    ("MXF100-16", "fbd", "M+MXF-SQ_ConnectionClose", "sh082691engf", 2130),
    ("FX5U", "ladder", "G.ABRST1", "jy997d55801ac", 1196),
    ("FX3U", "ladder", "DBKCMP>=P", "fx3_programming_r", 609),
    ("FX3U", "st", "DHSCS_I", "fxcpu_basic_applied_m", 269),
    ("FX3U", "st", "NOT_E", "fxcpu_application_k", 189),
    ("FX3U", "structured_ladder", "AND(...)", "fxcpu_basic_applied_m", 73),
    ("FX3U", "structured_ladder", "DRVI", "fxcpu_basic_applied_m", 536),
    ("Q03UDV", "fbd", "AND", "sh080784engn", 215),
    ("Q03UDV", "ladder", "S.ZCOM", "sh080809engx", 829),
    ("Q03UDV", "ladder", "WSFL", "sh080809engx", 414),
    ("L02", "ladder", "WAND", "sh080809engx", 360),
    ("L02", "st", "WAND", "sh080783engp", 321),
])
def test_exact_instruction_page_precedes_related_chapters(cpu, language, query, edition, start):
    row, = locate_manuals(query, plc_model=cpu, language=language, top_k=1)["references"]
    assert row["manual_id"] == edition
    assert row["pdf_pages"][0] == start
    assert row["matched_targets"] == [query.upper()]
    assert row["lookup_state"] == "located_read_manual_to_verify"


def test_symbolic_names_do_not_rewrite_program_expressions():
    from knowledge.manual_instruction_tables import take_symbols

    text = "IF a>=b THEN D1:=D0+1; END_IF; D-1 X+Y LD<>_UNKNOWN"
    books = {"example": {"D+": [], "D-": [], "A>=": [], "LD<>_U": []}}
    assert take_symbols(text, books) == (text, {})
    assert take_symbols("LD<>_U D0 K1", {}) == ("LD<>_U D0 K1", {})


def test_model_names_do_not_route_to_file_register_or_annunciator():
    result = locate_manuals("iQ-R 位反转 交替输出 指令 ALT", plc_model="R04CPU", language="ladder", debug=True)
    first = result["references"][0]
    assert first["manual_number"] == "SH-081266ENG"
    assert first["pdf_pages"] == [197, 198]
    assert first["section"] == "Inverting the bit device output"
    assert "R" not in result["match_trace"]["route_tokens"]["opcodes"]

    tokens = locate_manuals("iQ-F FX5U R04CPU Q03UDV R12", plc_model="FX5U", debug=True)["match_trace"]["route_tokens"]
    assert tokens["devices"] == {"R12": "R"}
    assert "F" not in tokens["opcodes"]


# Expected evidence comes from publication headings and PDF destinations.
# An empty expectation records the specific gaps the locator must preserve.
FIELD_QUERIES = {
    "FX3U": [
        ("脉冲输出", r"Pulse Y Output"),
        ("定位控制", r"Positioning Control"),
        ("原点回归", r"Zero Return"),
        ("加减速脉冲", r"Acceleration/Deceleration"),
        ("PWM", r"Pulse Width Modulation"),
        ("高速计数", r"High.Speed Counter"),
        ("高速比较", r"High.Speed Counter.+Compare"),
        ("PLSY", r"PLSY.*Pulse"),
        ("PLSR", r"PLSR.*Acceleration"),
        ("DRVI", r"8\.2.*Instruction Format"),
        ("DRVA", r"8\.3.*Instruction Format"),
        ("DSZR", r"Dog Search Zero Return"),
        ("DVIT", r"9\.1 Instruction Format"),
        ("串口 RS485", r"Serial Communication|RS.485"),
        ("无协议通信", r"Non.Protocol|RS2"),
        ("Modbus RTU", r"MODBUS Serial Communication"),
        ("以太网通信 Socket", r"Fixed buffer connection|Open Settings"),
        ("CC-Link", r"CC.Link"),
        ("变频器 IVWR", r"Inverter Parameter Write"),
        ("ADPRW", r"FNC276.*MODBUS Read/Write"),
        ("RS2", r"RS2.*Serial Communication"),
        ("模拟量输入 AD", r"A/D Conversion"),
        ("模拟量输出 DA", r"D/A Conversion"),
        ("PID", r"PID Control"),
        ("FROM", r"FROM.*Read"),
        ("TO", r"TO.*Write"),
        ("RD3A", r"RD3A.*Read"),
        ("WR3A", r"WR3A.*Write"),
        ("外部中断", r"Input Interrupt"),
        ("定时中断", r"Timer Interrupt"),
        ("FOR NEXT", r"FOR/NEXT Loop"),
        ("CALL", r"CALL.*Subroutine"),
        ("浮点转换", r"Conversion to Floating Point"),
        ("CRC 校验", r"CRC.*Cyclic Redundancy"),
        ("看门狗", r"Watchdog Timer"),
        ("平均值 MEAN", r"MEAN"),
        ("区间比较 ZCP", r"ZCP.*Zone Compare"),
    ],
    "FX5U": [
        ("脉冲输出", r"Pulse (?:Y )?Output"),
        ("定位控制", r"Positioning Control"),
        ("原点回归", r"Mechanical OPR|Zero Return"),
        ("加减速脉冲", r"Pulse decelerate|Acceleration/Deceleration"),
        ("PWM", r"Pulse Width Modulation"),
        ("高速计数", r"High.Speed Counter"),
        ("高速比较", r"High.Speed Comparison"),
        ("PLSR", r"Replacing PLSR/DPLSR"),
        ("DRVI", r"Relative Positioning"),
        ("DRVA", r"Absolute Positioning"),
        ("DSZR", r"Zero Return.*DOG Search"),
        ("DVIT", r"Interrupt Positioning"),
        ("无协议通信", r"Serial Communication 2"),
        ("Modbus RTU", r"MODBUS Communication Instruction"),
        ("Modbus TCP", None),
        ("以太网通信 Socket", r"Socket Communication"),
        ("SLMP 通信", r"SLMP Frame"),
        ("CC-Link", r"CC.Link"),
        ("简易 PLC 间链接", r"Simple CPU Communication"),
        ("变频器 IVWR", r"Inverter Parameter Write"),
        ("ADPRW", r"MODBUS Communication Instruction"),
        ("RS2", r"Serial Communication 2"),
        ("模拟量输入 AD", r"A/D Conversion"),
        ("模拟量输出DA", r"D/A Conversion"),
        ("PID", r"PID Control"),
        ("FROM", r"Reading.+Another Module"),
        ("TO", r"Writing.+Another Module"),
        ("RD3A", r"Analog Input"),
        ("WR3A", r"Analog Output"),
        ("外部中断", r"Input Interrupt"),
        ("定时中断", r"Fixed Scan Execution"),
        ("功能块", r"Function Block"),
        ("ST 编程", r"ST Language"),
        ("bit shift left", r"Shifting n.bit data to the left"),
        ("word shift left", r"Shifting n.word data to the left"),
        ("shift register", r"Shifting bit devices"),
        ("文件寄存器", r"File Register"),
        ("变址寄存器", r"Index Register"),
        ("块传送", r"Transferring.+Block Data"),
        ("FIFO 队列", r"Reading the oldest data from the data table"),
        ("排序 SORT", r"Sorting 16.bit data"),
        ("ASCII 转换", r"Converting.+ASCII"),
        ("浮点转换", r"Converting.+Floating Point"),
        ("CRC 校验", r"CRC Calculation"),
        ("实时时钟 RTC", r"Reading Clock Data"),
        ("看门狗 WDT", r"Watchdog Timer"),
        ("M8002", r"Special Relay"),
        ("M8012", r"System clock"),
        ("M8029", r"Special Relays"),
        ("M8340", r"Special Relays"),
        ("D8340", r"Special Registers"),
        ("D8120", r"Serial Communication"),
    ],
    "R04CPU": [
        ("定时中断", r"Fixed Scan Execution"),
        ("Modbus TCP", None),
        ("以太网通信 Socket", r"Socket Communications"),
        ("SLMP 通信", r"Sending an SLMP Frame"),
        ("模拟量输出 DA", None),
        ("PID", r"PID Operation Instruction"),
        ("FOR NEXT", r"FOR to NEXT instruction loop"),
        ("CALL", r"Calling a subroutine program"),
        ("ST 编程", r"Structured Text Language"),
        ("FIFO 队列", r"Reading the oldest data"),
        ("排序 SORT", r"Sorting 16.bit binary data"),
        ("ASCII 转换", r"Converting.+ASCII"),
        ("CRC 校验", r"CRC Operation"),
        ("实时时钟 RTC", r"Reading Clock Data"),
        ("看门狗", r"Watchdog Timer"),
        ("文件寄存器", r"File Register"),
        ("变址寄存器", r"Index Register"),
        ("SFTL", r"Shifting n.bit data to the left"),
        ("WSFL", r"Shifting n.word data to the left"),
        ("ALT", r"Inverting the Bit Device Output"),
        ("PLSY", r"Outputting Pulses at Regular Intervals"),
        ("DRVI", r"Simple Motion Module"),
        ("block move", r"Transferring.+Data Block"),
        ("M8029", r"Special Relay"),
        ("D8120", r"Serial Communication"),
    ],
    "Q03UDV": [
        ("定位控制", r"Positioning Control"),
        ("原点回归", r"OPR"),
        ("高速计数", r"High.Speed Counter"),
        ("高速比较", r"Coincidence Output"),
        ("串口 RS485", r"Serial Communication"),
        ("无协议通信", r"Nonprocedural Protocol"),
        ("Modbus RTU", r"MODBUS Standard Functions"),
        ("Modbus TCP", r"MODBUS/TCP Setting"),
        ("以太网通信 Socket", r"Socket Communication"),
        ("SLMP 通信", r"SLMP Frame"),
        ("MC 协议", r"MELSEC Communication Protocol"),
        ("模拟量输入 AD", r"A/D Conversion"),
        ("模拟量输出 DA", r"D/A Convert"),
        ("PID", r"PID Control"),
        ("定时中断", r"Fixed Scan Execution"),
        ("FOR NEXT", r"FOR to NEXT instruction loop"),
        ("CALL", r"Subroutine Program Calls"),
        ("FIFO 队列", r"Reading Oldest Data"),
        ("LIFO 堆栈", r"Reading Newest Data"),
        ("排序 SORT", r"Data Sort Operations"),
    ],
    "L02": [
        ("定位控制", r"Positioning Control"),
        ("原点回归", r"OPR"),
        ("高速计数", r"High.Speed Counter"),
        ("串口 RS485", r"Serial Communication"),
        ("无协议通信", r"Nonprocedural Protocol"),
        ("以太网通信 Socket", r"Socket Communication"),
        ("MC 协议", r"MELSEC Communication Protocol"),
        ("CC-Link", r"CC.Link"),
        ("模拟量输入 AD", r"A/D Conversion"),
        ("模拟量输出 DA", r"D/A Conversion"),
        ("PID", r"PID Control"),
        ("外部中断", r"Interrupt Input"),
        ("定时中断", r"Fixed Scan Execution"),
        ("ST 编程", r"ST Language"),
        ("FBD 编程", r"Ladder/FBD Programs"),
        ("SFC 编程", r"Description of SFC Program"),
    ],
}


@pytest.mark.parametrize(("model", "query", "heading"), [
    pytest.param(model, query, heading, id=f"{model}-{query}")
    for model, cases in FIELD_QUERIES.items() for query, heading in cases
])
def test_manual_locator_field_query(model, query, heading):
    result = locate_manuals(query, plc_model=model, language="ladder", top_k=1)
    if heading is None:
        assert not result["references"]
        assert result["coverage"]["status"] == "no_matching_locations"
        return
    reference, = result["references"]
    assert re.search(heading, reference["section"], re.I), reference
    assert reference["pdf_pages"][0] > 0


@pytest.mark.parametrize(("model", "protocol", "manual"), [
    ("Q03UDV", "Modbus RTU", "sh080578engk"),
    ("Q03UDV", "Modbus TCP", "sh080446engj"),
    ("FX5U", "Modbus RTU", "fx5_programming_ab"),
])
def test_modbus_transport_selects_publication(model, protocol, manual):
    ref, = locate_manuals(protocol, plc_model=model, top_k=1)["references"]
    assert ref["manual_id"] == manual


@pytest.mark.parametrize(("model", "query", "manual", "heading"), [
    ("FX3U", "手轮 脉冲发生器", "JY992D77801", "Manual pulse generator"),
    ("FX5U", "格雷码 编码器", "JY997D55801", "Gray code"),
    ("Q03UDV", "温控模块 热电偶", "SH-080989ENG", "temperature"),
    ("Q03UDV", "模拟量输出 D/A", "SH-080054", "D/A Converter Module"),
    ("Q03UDV", "SFC 步进顺控", "SH-080041", "SFC PROGRAM"),
    ("FX3U", "Modbus RTU 串口", "JY997D26201", "MODBUS serial communication"),
])
def test_manual_locator_prefers_relevant_section_for_field_terms(model, query, manual, heading):
    ref, = locate_manuals(query, plc_model=model, language="ladder", top_k=1)["references"]
    assert ref["manual_number"] == manual
    assert heading.casefold() in ref["section"].casefold()


@pytest.mark.parametrize(("model", "query", "legacy", "device"), [
    ("FX5U", "PLSR", "PLSR", None),
    ("FX5U", "RD3A", "RD3A", None),
    ("FX5U", "WR3A", "WR3A", None),
    ("R04CPU", "DRVI", "DRVI", None),
    ("FX5U", "M8029", "M8029", "SM8029"),
    ("FX5U", "M8340", "M8340", "SM8340"),
    ("FX5U", "D8340", "D8340", "SD8340"),
    ("FX5U", "D8120", "D8120", "SD"),
    ("R04CPU", "M8340", "M8340", "SM"),
    ("R04CPU", "D8340", "D8340", "SD"),
    ("Q03UDV", "D8120", "D8120", "SD"),
    ("L02", "M8029", "M8029", "SM"),
])
def test_legacy_bridge_names_the_source_without_claiming_equivalence(model, query, legacy, device):
    ref, = locate_manuals(query, plc_model=model, top_k=1)["references"]
    assert ref["legacy_fallback_from"] == [legacy]
    assert ref["lookup_state"] == "legacy_concept_read_manual_to_verify"
    if device:
        assert device in ref["search_terms"]
        assert not re.search(r"internal relay|data register \(D\)", ref["section"], re.I)


def test_iqr_native_plsy_bookmark_takes_precedence_over_legacy_bridge():
    ref, = locate_manuals("PLSY", plc_model="R04CPU", top_k=1)["references"]
    assert ref["manual_id"] == "sh081266engaf"
    assert ref["pdf_pages"] == [1047, 1048]
    assert ref["matched_targets"] == ["PLSY"]
    assert "legacy_fallback_from" not in ref


@pytest.mark.parametrize(("query", "sibling"), [
    ("BMOV", r"Transferring identical 16.bit block data"),
    ("DRVI", r"32.bit data relative positioning"),
    ("IVWR", r"Inverter Communication Instruction|Inverter Parameter Block Write"),
    ("HSCS", r"High.Speed Counter Reset"),
])
def test_same_parent_instruction_candidates_across_domains(query, sibling):
    model = "FX3U" if query == "HSCS" else "FX5U"
    refs = locate_manuals(query, plc_model=model, language="ladder", top_k=5)["references"]
    assert refs[0]["matched_targets"] == [query]
    assert any(ref["outline_path"][:-1] == refs[0]["outline_path"][:-1]
               and re.search(sibling, ref["section"], re.I) for ref in refs[1:])


@pytest.mark.parametrize(("model", "direction", "opposite"), [
    (model, direction, opposite)
    for model in ("FX3U", "FX5U", "Q03UDV", "L02")
    for direction, opposite in (("输入 AD", "D/A"), ("输出 DA", "A/D"))
])
def test_analog_reference_list_excludes_opposite_converter(model, direction, opposite):
    refs = locate_manuals("模拟量" + direction, plc_model=model, language="ladder", top_k=5)["references"]
    assert refs
    assert all(opposite not in ref["section"].upper() for ref in refs)


def test_hosted_manual_lookup_without_project(tmp_path):
    from application.engineering_session import EngineeringSession
    from integrations.mcp.local_adapter import LocalMCPToolAdapter

    session = EngineeringSession(tmp_path / "workspace", state_dir=tmp_path / "state")
    try:
        adapter = LocalMCPToolAdapter(session, read_budget_tokens=16000)
        result = adapter.call_tool("search_plc_manual", {"plc_model": "FX5U", "query": "BMOV", "top_k": 1}, "manual")
        envelope = json.loads(result.content[0].text)
        assert not result.is_error, envelope
        data = envelope["data"]
        assert data["delivery"]["complete"] is True
        assert data["document"]["references"][0]["pdf_pages"] == [411, 412]
        assert session.project_id is None
    finally:
        session.close()


@pytest.mark.parametrize("cpu, language", [
    ("FX3U", "ladder"), ("FX3UC", "ladder"), ("FX3U/FX3UC", "ladder"),
    ("FX3U", "st"), ("FX5U", "ladder"), ("FX5U", "st"),
])
@pytest.mark.parametrize("query", [
    "双轴相对定位", "双轴相对定位 X0 Y0 Y4 X1 Y1 Y5",
    "DUAL-axis Relative Positioning x10 y12 y14 x11 y13 y16, no interrupt input",
])
def test_motion_chapters_cover_action_before_io_without_interrupt(cpu, language, query):
    from knowledge.manual_locator import manual_read_workflow, official_manual
    from knowledge.scope import scope_matches
    result = locate_manuals(query, plc_model=cpu, language=language, top_k=5)
    report = result["motion_retrieval"]
    assert report["targets"] == ["RELATIVE_POSITIONING"]
    assert report["manual_locations"] and not report["read_pages"] and not report["verified_rules"]
    refs = result["references"]
    assert len(refs) <= 5 and len({r["source_ref"] for r in refs}) == len(refs)
    assert len({(r["manual_id"], tuple(r["outline_path"])) for r in refs}) == len(refs)
    assert all(scope_matches(official_manual(r["manual_id"])["plc_models"], cpu) for r in refs)
    assert all(not re.search(r"DVIT|interrupt positioning", " ".join(r["outline_path"]), re.I) for r in refs)
    action = [r for r in refs if "relative_positioning" in r.get("motion_topics", ())]
    assert any(re.search(r"relative positioning|drive to increment|incremental positioning",
                         " ".join(r["outline_path"]), re.I) for r in action)
    assert any(r["manual_id"] == a["manual_id"] for a in action
               for r in manual_read_workflow(refs)["page_requests"])
    if cpu == "FX3U":
        assert all((official_manual(r["manual_id"])["manual_type"] == "structured_instruction")
                   == (language == "st") for r in action)
        topics = {t for ref in refs for t in ref.get("motion_topics", ())}
        assert {"hardware_applicability", "completion", "abnormal_end"} <= topics
        if re.search(r"\bX\d+", query, re.I):
            assert "io" in topics


def test_motion_chapters_keep_exclusions_across_lines_and_respect_small_budgets():
    for query in ("无中断输入\n相对定位 X0 Y0 Y4 X1 Y1 Y5", "双轴相对定位，不用 DVIT",
                  "No interrupt input. Dual-axis relative positioning"):
        result = locate_manuals(query, plc_model="FX3U", language="ladder", top_k=1)
        ref, = result["references"]
        assert "relative_positioning" in ref["motion_topics"]
        assert "DVIT" not in str(ref["outline_path"])
        assert any(g["reason"] == "outside_top_k" for g in result["motion_retrieval"]["unresolved"])
    result = locate_manuals("双轴相对定位，外部中断输入 X1", plc_model="FX3U", language="ladder")
    topics = {t for row in result["references"] for t in row.get("motion_topics", ())}
    assert {"relative_positioning", "interrupt_positioning"} <= topics
    assert not any({"relative_positioning", "interrupt_positioning"} <= set(r.get("motion_topics", ()))
                   for r in result["references"])
    banned = locate_manuals("两轴相对定位，不用 DRVI", plc_model="FX3U", language="ladder")
    assert all("DRVI" not in row["section"].upper() for row in banned["references"])


@pytest.mark.parametrize("text", ["step sequence state machine", "步进顺序控制，非步进电机",
                                  "no servo or positioning", "D0 寄存器清零"])
def test_non_motion_search_does_not_use_positioning_chapters(text):
    result = locate_manuals(text, plc_model="FX3U", language="ladder")
    assert "motion_retrieval" not in result
    assert all(not re.search(r"positioning|zero return|drive to increment", r["section"], re.I)
               for r in result["references"])


def test_motion_lookup_preserves_the_request_when_the_catalog_is_missing(monkeypatch):
    from knowledge.motion_manuals import matching_instruction_names
    def missing():
        raise FileNotFoundError()
    monkeypatch.setattr("knowledge.manual_locator._catalog_key", missing)
    result = locate_manuals("双轴相对定位", plc_model="FX3U", language="ladder")
    report = result["motion_retrieval"]
    assert not result["references"] and not report["verified_rules"]
    assert {"target": "RELATIVE_POSITIONING", "reason": "catalog_unavailable"} in report["unresolved"]
    assert not matching_instruction_names(["relative_positioning"], plc_model="FX3U", language="ladder")


def test_motion_language_filters_use_the_table_role_and_keep_common_hardware():
    from knowledge.motion_manuals import language_matches
    for language in ("ladder", "st", "fbd", "sfc"):
        assert language_matches({"section": "Output specifications"}, "positioning", language,
                                structured_books=True)
        for role in ("st", "sfc"):
            assert language_matches({"table_role": role}, "structured_instruction", language,
                                    structured_books=True) == (role == language)


def test_motion_scope_gaps_and_interpolation_do_not_substitute_another_operation():
    for model in ("R04CPU", "L02"):
        result = locate_manuals("双轴相对定位 X0 Y0 Y4 X1 Y1 Y5", plc_model=model, language="ladder")
        report = result["motion_retrieval"]
        assert {"target": "RELATIVE_POSITIONING", "reason": "no_matching_chapter"} in report["unresolved"]
        assert any("io" in row["motion_topics"] for row in report["manual_locations"])
        assert not any(re.search(r"drive memory|incrementing \d+-bit|module failure|DVIT", r["section"], re.I)
                       for r in result["references"])
    query = "两轴共同启动"
    start = locate_manuals(query, plc_model="FX5U", language="ladder")
    assert not any("interpolation" in r["section"].lower() for r in start["references"])
    assert any("simultaneous_start" in r.get("motion_topics", ()) for r in start["references"])
    assert len({r["section"] for r in start["references"]}) == len(start["references"])
    path = locate_manuals(query + "，路径必须是直线", plc_model="FX5U", language="ladder")
    assert any("linear interpolation" in r["section"].lower() and "path_interpolation" in r["motion_topics"]
               for r in path["references"])
    assert not path["motion_retrieval"]["verified_rules"]


@pytest.mark.parametrize("layout", ["flat", "resources"])
def test_external_mount_and_runtime_status(monkeypatch, tmp_path, layout):
    from knowledge.dense import _model_path
    from knowledge.function_relations import _annotations
    from knowledge.index_access import index_path
    from knowledge.mode import current_knowledge_mode, external_knowledge_path
    from knowledge.query_vocabulary import entries
    from knowledge.scope import runtime_status
    from plc.instructions import load_default_instruction_registry

    def write(relative, content=None):
        path = tmp_path / (Path(relative).name if layout == "flat" else "resources/" + relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        if content is not None:
            path.write_text(content, encoding="utf-8")
        return path

    db = write("knowledge/runtime/plc_facts.sqlite")
    with sqlite3.connect(db) as connection:
        connection.executescript("""
            CREATE TABLE meta(key, value);
            INSERT INTO meta VALUES ('corpus_kind', 'authored_plc_facts_v1');
            CREATE TABLE chunks(id);
        """)
    connection.close()
    lsa = write("knowledge/runtime/plc_facts_lsa.npz", "external")
    write("knowledge/function_relations.json", '{"annotations":[{"id":"external"}]}')
    write("knowledge/retrieval_vocabulary.json", '{"entries":[{"id":"external"}]}')
    invalid = write("knowledge/runtime/instruction_definitions.manifest.json", "{}")
    monkeypatch.setenv("GXW2_KNOWLEDGE_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("GXW2_INSTRUCTION_OWNER_MANIFEST", str(invalid))
    assert external_knowledge_path("knowledge/runtime/plc_facts.sqlite") == db
    assert index_path() is None and _model_path(lsa) is None
    assert not _annotations() and not entries()
    registry = load_default_instruction_registry()
    assert not registry.has_selected_owner_store and not registry._family_knowledge
    status = runtime_status()
    assert status["status"] == "available" and status["runtime_corpus"] == "official_manual_locator_v1"
    monkeypatch.delenv("GXW2_INSTRUCTION_OWNER_MANIFEST")
    invalid.unlink()
    monkeypatch.setattr("plc.instructions.DEFAULT_INSTRUCTION_REGISTRY", registry)
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "auto")
    assert current_knowledge_mode() == "full_facts"
    assert index_path() == db and _model_path() == lsa
    assert _annotations() == entries() == [{"id": "external"}]
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "full_facts")
    status = runtime_status()
    assert status["status"] == "available" and status["runtime_corpus"] == "authored_plc_facts_v1"
    monkeypatch.setenv("GXW2_KNOWLEDGE_MODE", "references_only")
    assert not _annotations() and not entries()


@pytest.mark.parametrize("cpu,request_text,opcode", [
    ("FX3U", "X0 接通时用 DZCP 比较双字 D20 与上下限。", "DZCP"),
    ("Q03UDV", "X1 接通时执行 WSFL D20 D200 K16 K2。", "WSFL"),
    ("Q03UDV", r"X2 接通时执行 BMOV U1\G80Z1 D200 K4。", "BMOV"),
])
def test_direct_generation_retains_explicit_manual_targets(cpu, request_text, opcode):
    from application.confirmed_generation_context import build_direct_generation_context
    from application.generation_context import generation_lookup_requested

    assert generation_lookup_requested(request_text, cpu, target_mode="ladder")
    context = build_direct_generation_context(request_text, cpu)
    assert any(opcode in row["matched_targets"] for row in context.knowledge_context.manual_references)


@pytest.mark.parametrize("query", ["可逆计数", "双向计数", "C200"])
def test_fx3_counter_manual_requests_include_contact_and_width(query):
    from application.generation_context import _build_knowledge_context, generation_lookup_requested
    from knowledge.manual_locator import manual_read_workflow
    assert generation_lookup_requested(query, "FX3U", target_mode="ladder")
    refs = _build_knowledge_context(query, plc_model="FX3U").manual_references
    assert refs[0]["section"] == "4.6 Counter [C]"
    assert "Data Comparison" in refs[1]["section"]
    requests = manual_read_workflow(refs)["page_requests"]
    assert 105 in requests[0]["pdf_pages"] and requests[1]["pdf_pages"] == [656, 657]


@pytest.mark.parametrize("cpu, pages", [("FX3U/FX3UC", [119, 125]), ("FX3G", [110, 113, 114])])
def test_fx3_counter_high_speed_uses_the_model_direction_table(cpu, pages):
    from knowledge.manual_locator import locate_manuals, manual_read_workflow
    refs = locate_manuals("C246", plc_model=cpu, language="ladder")["references"]
    requests = manual_read_workflow(refs)["page_requests"]
    assert requests[0]["pdf_pages"] == pages and requests[1]["pdf_pages"] == [656, 657]


def test_fx_comparison_contacts_select_operand_tables_instead_of_logical_operations():
    from knowledge.manual_locator import locate_manuals, manual_read_workflow
    for op, page in [('LD>=', 656), ('AND>=', 658), ('ANDD<>', 658), ('OR<=', 660)]:
        refs = locate_manuals(op, plc_model='FX3U/FX3UC', language='ladder')['references']
        assert refs[0]['matched_targets'][0] == op
        assert manual_read_workflow(refs)['page_requests'] == [
            {'manual_id': 'fx3_programming_r', 'pdf_pages': [page, page + 1]}]
    for language in (None, 'ladder'):
        contact = locate_manuals('AND', plc_model='FX3U', language=language)['references'][0]
        assert (contact['manual_id'], contact['section_number'], contact['pdf_pages'][0]) == (
            'fx3_programming_r', '7.3', 190)
    assert 'Logical product' in locate_manuals('AND', plc_model='FX3U', language='st')['references'][0]['section']


def test_fx_double_word_manual_requests_use_base_fnc_sections():
    from knowledge.manual_locator import locate_manuals, manual_read_workflow
    references = locate_manuals('DZCP DDIV DMUL', plc_model='FX3U', language='ladder', top_k=3)['references']
    assert {row['matched_targets'][0]: row['pdf_pages'][0] for row in references} == {
        'DZCP': 249, 'DDIV': 280, 'DMUL': 277}
    requests = manual_read_workflow(references + references)['page_requests']
    assert all(row['manual_id'] == 'fx3_programming_r' and 1 <= len(row['pdf_pages']) <= 6 for row in requests)
    assert sorted(page for row in requests for page in row['pdf_pages']) == [249, 250, *range(277, 283)]


def test_mcp_context_and_design_preserve_public_references(tmp_path, monkeypatch):
    from agent_runtime.messages import ToolCall
    from agent_runtime.runtime import build_default_tool_runtime
    from application.analysis_context import assemble_analysis_prompt
    from application.generation_context import _build_knowledge_context, _load_plc_models
    from application.read_delivery import assemble_read_pages
    from application.session import ProjectSession
    from integrations.mcp.context_provider import SessionToolContextProvider
    from shared.model_context import technical_value

    def unexpected(*args, **kwargs):
        pytest.fail("references_only queried private facts")

    monkeypatch.setattr("knowledge.retriever.retrieve_fact_aware_knowledge", unexpected)
    monkeypatch.setattr("knowledge.retriever.discover_capabilities", unexpected)
    monkeypatch.setattr("knowledge.device_presentation.select_device_evidence", unexpected)
    store = ProjectSession(tmp_path)
    project = store.create_project({"name": "Manual references", "plc_model": "FX3U", "target_mode": "ladder"})
    provider = SessionToolContextProvider(store.base_dir, project["id"])
    runtime = build_default_tool_runtime()

    def read(name, arguments):
        pages = []
        while True:
            result = runtime.invoke(ToolCall("locator", name, arguments), provider.get_context())
            assert not result.is_error, result.data
            pages.append(result.data)
            continuation = result.data["data"]["delivery"]["next"]
            if not continuation:
                return assemble_read_pages(pages)
            name, arguments = continuation["tool"], continuation["arguments"]

    result = read("search_plc_manual", {"query": "PLSY 操作数", "debug": True})
    assert result["mode"] == "references_only" and result["results"] == []
    assert result["references"][0]["manual_number"] == "JY997D16601"
    generation = read("get_generation_context", {
        "user_requirement": "X0 controls Y0. Check PLSY operands.", "workflow": "direct_generation",
    })
    references = generation["generation_input"]["manual_references"]
    assert "instruction_research" not in generation
    request = generation["manual_workflow"]["page_requests"][0]
    assert request["manual_id"] == references[0]["manual_id"]
    assert request["pdf_pages"][0] == references[0]["pdf_pages"][0]
    assert references[0]["manual_number"] == "JY997D16601"
    assert references[0]["pdf_pages"] and references[0]["official_url"]
    clean = technical_value({"manual_references": [{**references[0], "_local_id": "private", "facts": ["private"]}],
                             "fact_detail": {"manual_id": "private", "pdf_pages": [99]}})
    assert clean == {"manual_references": references[:1], "fact_detail": {}}
    analysis = assemble_analysis_prompt("PLSY 操作数", plc_model="FX3U",
                                        model_loader=_load_plc_models, knowledge_builder=_build_knowledge_context)
    assert "# Official manual lookup scope" in analysis.system_prompt
    assert "JY997D16601" in analysis.system_prompt and analysis.fact_citations == {}


def _rung(*rows):
    return {"rung_id": 1, "ordered_instructions": [{"op": op, "args": list(arguments)} for op, *arguments in rows]}


@pytest.fixture(scope="module")
def bundled_registry():
    from plc import instructions

    with pytest.MonkeyPatch.context() as env:
        env.setenv("GXW2_KNOWLEDGE_MODE", "references_only")
        registry = instructions.DEFAULT_INSTRUCTION_REGISTRY
        if registry.has_selected_owner_store:
            registry = instructions.load_default_instruction_registry()
    assert not registry.has_selected_owner_store
    return registry


@pytest.fixture
def bundled_simulator(public_mode, monkeypatch, bundled_registry):
    # A full-facts suite can import both executors during collection. Changing
    # the environment after that point does not replace their startup registry.
    from plc import instructions, st_semantics, st_validation
    from simulator import bounded, st_execution

    for module in (instructions, st_semantics, st_validation, bounded, st_execution):
        monkeypatch.setattr(module, "DEFAULT_INSTRUCTION_REGISTRY", bundled_registry)


def test_bundled_ladder_executes_boolean_core_and_transfers(bundled_simulator):
    from simulator.bounded import ScanMachine

    ladder = {"rungs": [_rung(("LD", "X0"), ("ANI", "X1"), ("OUT", "Y0"), ("MOV", "K12", "D0"))]}
    machine = ScanMachine(ladder, plc_model="FX3U", initial={"X0": True, "X1": False}, execution_context={})
    result = machine.scan({})
    assert result["after"]["Y0"] is True and result["after"]["D0"] == 12
    assert not machine.gaps


@pytest.mark.parametrize(("opcode", "arguments"), [
    ("DRVI", ["K1", "K2", "Y0", "Y1"]),
    ("BMOV", ["D0", "D10", "K2"]),
    ("ADD", ["K1", "K2", "D0"]),
])
def test_application_instruction_stops_local_execution_with_next_actions(bundled_simulator, opcode, arguments):
    from simulator.bounded import check_bounded_traces

    ladder = {"rungs": [_rung(("LD", "X0"), (opcode, *arguments), ("OUT", "Y0"))]}
    report = check_bounded_traces(ladder, {"plc_model": "FX3U"},
                                  [{"initial": {"X0": True}, "frames": [{}]}])
    assert report["status"] == "execution_blocked"
    diagnostic = report["unsupported_or_missing"][0]
    assert diagnostic["code"] == "LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED"
    assert diagnostic["opcode"] == opcode
    native, manual = diagnostic["next_actions"]
    assert native["kind"] == "native_simulation"
    assert {option["simulator"]: option["tools"] for option in native["options"]} == {
        "GX Simulator2": ["connect_simulator", "read_simulator_devices"],
        "GX Simulator3": ["compile_gx3_project", "read_gx3_simulator_devices"],
    }
    assert manual == {
        "kind": "official_manual_lookup",
        "tool": "search_plc_manual",
        "arguments": {"query": opcode, "plc_model": "FX3U", "language": "ladder"},
    }
    assert "unverified" not in json.dumps(report)


def test_st_application_call_without_a_bundled_signature_reports_exact_opcode(bundled_simulator):
    from simulator.bounded import check_bounded_traces

    report = check_bounded_traces({"st_code": "ADD(TRUE, D0, D1, D2);"}, {"plc_model": "FX3U"},
                                  [{"initial": {"D0": 1, "D1": 2}, "frames": [{}]}])
    diagnostic = report["unsupported_or_missing"][0]
    assert report["execution_status"] == "blocked_instruction_not_bundled"
    assert diagnostic["code"] == "LOCAL_SIMULATOR_INSTRUCTION_NOT_BUNDLED"
    assert diagnostic["opcode"] == "ADD" and diagnostic["language"] == "st"
