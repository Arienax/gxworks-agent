# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Find official manual locations using publication and outline metadata."""
from collections import defaultdict
from functools import lru_cache
import gzip
import json
from math import log1p
import re
from types import SimpleNamespace
from typing import NamedTuple
from zlib import error as ZlibError

from knowledge.analysis_router import (
    excluded_instruction_names, instruction_reference_tokens, instruction_reference_text, positive_requirement_text,
    route_analysis_request,
)
from knowledge.fact_corpus import public_source_ref
from knowledge.fact_queries import motion_requirement, positioning_targets
from knowledge.manual_instruction_tables import index_tables, page_candidates, take_symbols
from knowledge.manual_vocabulary import query_vocabulary, words
from knowledge.motion_evidence import motion_report
from knowledge.motion_intent import excludes_motion, motion_intent
from knowledge.motion_manuals import (
    action_heading, chapter_topic, eligible_heading, language_matches, motion_detail, motion_facets, motion_matches,
)
from knowledge.mode import MANUAL_LOCATOR_CORPUS
from knowledge.query_vocabulary import UP_DOWN_COUNTER
from knowledge.scope import query_is_out_of_scope, scope_matches
from knowledge.text_matching import (
    ERROR_CODE_RE, alias_occurs, canonical_error_code, diagnostic_reference_text, error_terms, normalize_text,
)
from plc.device_identity import INDEXED_BASE_PATTERN, canonical_reference_device, reference_device_parts, reference_device_tokens
from plc.target_identity import SERIES_IQF, SERIES_IQR, SERIES_LH, SERIES_MX, gx3_target_identity
from shared.paths import resource_path

CATALOG_RESOURCE = "manuals/catalog.json.gz"
_LEGACY_CATALOG_RESOURCE = "manuals/catalog.json"
SECTIONS = ("instructions", "devices", "chapters", "error_index")
PDF_READ_GUIDANCE = (
    "用 manual_id 和 pdf_pages 调用 read_official_manual_pages 读取官方原文，需要图表时设 render_images=true。"
    "每次最多读取 6 个不同页码。工具会下载或复用本地缓存 PDF。"
    "禁止用 web_fetch 抓取二进制 PDF、现场 pip install 或手写 Python/Node PDF 解密脚本。"
)
GUIDANCE = (
    "这是三菱官方在线 PDF 直链、章节和页码定位结果，定位无需本地 RAG。"
    + PDF_READ_GUIDANCE
    + "仅抽取 pdf_pages 指定的页面核对原文、适用 CPU、操作数顺序、移位方向和标志位。"
    "需要核对操作数表、方向图或时序图时，可渲染指定页为图片。遇到二手资料冲突时以适用的官方原文为准。"
    "若网络受限或无法解析 PDF，请报告手册号、修订版、章节、PDF 页码和 check_items，并明确哪些行为仍待核实。"
)
_GX3_OUTPUT_SECTIONS = {"OUT_T": "Timer", "OUT_C": "Counter"}
_GX3_OPCODE_ALIASES = {
    "OUT_T": "OUT", "OUT_C": "OUT", "OUTH": "OUTH", "RST_WORD": "RST",
    "FF": "FF", "DMOV": "DMOV", "DMOVP": "DMOVP",
}
_IQF_ARITHMETIC = {"+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV"}
_IQR_ARITHMETIC = {name: symbol for symbol, name in _IQF_ARITHMETIC.items()}
_GX3_LADDER_CHAPTER = re.compile(r"\d+ (?:SEQUENCE|BASIC) INSTRUCTIONS")
_GX3_OUTPUT_CHAPTER = re.compile(r"\d+\.\d+ Output Instructions")
_GX3_INDEXED = re.compile(
    rf'(?<![A-Z0-9_])(?:(?:K[1-8])?{INDEXED_BASE_PATTERN})?(?:LZ|ZZ|Z)\d+(?![A-Z0-9_])', re.I)
_GX3_OUT_OPERAND = re.compile(
    r'(?<![A-Z0-9_])OUT\s+([TC])\d+(?:(?:LZ|ZZ|Z)\d+)?(?![A-Z0-9_.])', re.I)
_FX_COMPARISON = re.compile(r"(?<![A-Z0-9_])(LD|AND|OR)D?(?:<>|>=|<=|=|>|<)(?![<>=])", re.I)
_Q_PROCESS_COMPARISON = re.compile(r"(?<![A-Z0-9_.])S\.\s*(>=|<=|=|>|<)(?![<>=])", re.I)
_FX_COMPARISON_HEADING = re.compile(r"\b(LD|AND|OR)\s*=,.*?/\s*Data Comparison\b", re.I)
_CHECK_ITEMS = {
    "instruction": ("核对操作数、设备类型和取值范围", "核对执行条件、状态标志和适用 CPU"),
    "device": ("核对设备范围、编号进制和读写限制", "核对型号及设备的详细说明"),
    "error": ("核对错误码的适用 CPU、触发条件和官方处置步骤",),
    "topic": ("核对章节是否涵盖所问功能及 CPU 适用条件",),
}

_AMBIGUOUS_OPCODES = frozenset(
    "left right and or not out set add sub div mul shift in to from date time end for on off hour "
    "bit word move transfer file register clock run flip invert block data read write call modbus".split()
)
# Shared system devices and the concepts used to find non-identical implementations.
_SYSTEM_RELAYS = {8000: "SM400", 8001: "SM401", 8002: "SM402", 8003: "SM403",
                  8011: "SM409", 8012: "SM410", 8013: "SM412"}
_FX5_COMPATIBLE_DEVICES = {"M8014": "SM8014", "M8029": "SM8029", "M8340": "SM8340", "D8340": "SD8340"}
_SPECIAL_DEVICE_TOPICS = {
    "M8029": "instruction execution completion flag",
    "M8340": "pulse output positioning busy",
    "D8340": "pulse output current position",
    "D8120": "serial communication format",
}
_LEGACY_SPECIAL = re.compile(r"([MD])(\d+)")
_BRIDGE_NOISE = frozenset(words("bit binary function data device set program external special dedicated state processing"))
_NON_OPCODE_REFERENCE = re.compile(
    r"\bmc\s*(?:protocol\b|协议)|\bmodbus(?:\s*/?\s*(?:rtu|tcp)\b)?|\b(?:a\s*/\s*d|d\s*/\s*a)\b", re.I
)
_PLC_MODEL_REFERENCE = re.compile(
    r"(?<![a-z0-9_])(?:iq\s*[-‐‑–—]\s*[fr]|fx\d(?:u|uc|uj|s|g|gc|n|nc)"
    r"|r\d{2,3}(?:en|sf|psf|pc)?cpu|[ql]\d{2,3}u[a-z]{0,5})(?![a-z0-9_])", re.I
)
_DEVICE_FEATURES = frozenset(words("file register index register special relay special register"))
_ANALOG_DIRECTIONS = frozenset(("analoginput", "analogoutput"))
_MOTION_FEATURES = frozenset(words("positioning pulse output motion module"))
_TEMPERATURE = words("temperature")[0]
_FEATURE_NAMES = frozenset(words(
    "modbustcp mcprotocol stlanguage fbd nonprotocol fifo lifo cclink slmp homereturn sfcprogram"
)) - {"modbus"}


def _bind_device_views(catalog):
    """Use the selected CPU's device table for coil, contact and current-value names."""
    from plc.device_profiles import SOURCE_DEVICE_PROFILES
    from plc.target_identity import target_members
    rows = {}
    for cpu, profile in SOURCE_DEVICE_PROFILES.items():
        for family, spec in profile.get('allocation_rules', {}).items():
            if spec.get('kind') != 'structured_device_view':
                continue
            ref = spec['source']
            key = ref['manual_id']
            if catalog['manuals'].get(key, {}).get('revision') == ref['revision']:
                rows.setdefault((key, ref['pdf_page'], family, spec['view']), set()).update(target_members(cpu))
    for (key, page, family, role), models in rows.items():
        title = f'{family} / {role.replace("_", " ")}'
        catalog['devices'].append(dict(manual_id=key, pdf_pages=[page], section=title,
                                       outline_path=['Devices', title], section_number='',
                                       family=family, plc_models=sorted(models), control_device=True))


@lru_cache(maxsize=2)
def _read_catalog(path, modified, size):
    open_catalog = gzip.open if path.suffix == ".gz" else open
    with open_catalog(path, "rt", encoding="utf-8") as stream:
        catalog = json.load(stream)
    if (catalog.get("schema_version") != 1 or catalog.get("catalog_kind") != MANUAL_LOCATOR_CORPUS
            or not isinstance(catalog.get("manuals"), dict) or not catalog["manuals"]):
        raise ValueError("Invalid official manual locator catalog")
    if {'sh081266engaf', 'fx5_programming_ab'} <= catalog['manuals'].keys():
        from knowledge.gx3_control_manuals import extend_control_catalog
        extend_control_catalog(catalog)
    for name in SECTIONS:
        rows = catalog.get(name)
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Missing manual catalog section: {name}")
        for row in rows:
            if row.get("manual_id") not in catalog["manuals"] or not row.get("pdf_pages"):
                raise ValueError(f"Invalid manual location in catalog section: {name}")
    from knowledge.gx2_instruction_sections import bind_gx2_sections
    bind_gx2_sections(catalog)
    _bind_device_views(catalog)
    catalog['page_index'] = index_tables(catalog)
    return catalog


def _catalog_key():
    path = resource_path(CATALOG_RESOURCE)
    if not path.is_file():
        path = resource_path(_LEGACY_CATALOG_RESOURCE)
    stat = path.stat()
    return path, stat.st_mtime_ns, stat.st_size


def _catalog():
    return _read_catalog(*_catalog_key())


def official_manual(manual_id):
    """Resolve a registered ID without accepting caller-supplied paths or URLs."""
    from knowledge.cited_publications import cited_publication
    manuals = _catalog()["manuals"]
    return manuals.get(manual_id) or cited_publication(manual_id, manuals)


@lru_cache(maxsize=2)
def _instruction_rows(catalog_key):
    rows = defaultdict(list)
    for row in _read_catalog(*catalog_key)["instructions"]:
        rows[row["opcode"]].append(row)
    return rows


class _Match(NamedTuple):
    kind: str
    row: dict
    score: float
    leaf: frozenset
    local: frozenset
    publication: frozenset


class _MetadataIndex:
    """BM25 over CPU-scoped locations, with separate leaf and context weights."""

    def __init__(self, catalog, manual_ids, model):
        self.rows = []
        self.postings = defaultdict(list)
        self.lengths = []
        publication_terms = {}
        for key in manual_ids:
            manual = catalog["manuals"][key]
            kind = manual["manual_type"]
            publication_terms[key] = words(manual["title"])
            if kind in {"modbus_rtu", "modbus_tcp"}:
                publication_terms[key].append(kind.replace("_", ""))
        for kind, section in zip(("instruction", "device", "topic", "error"), SECTIONS):
            for row in catalog[section]:
                manual = row["manual_id"]
                if manual not in manual_ids or not scope_matches(row.get("plc_models"), model):
                    continue
                labels = [row["section"], row.get("title", "").rsplit(" > ", 1)[-1]]
                keys = [row.get(key, "") for key in ("opcode", "device", "error_code")]
                leaf = frozenset(words(" ".join([*labels, *keys])))
                context = set(words(" ".join(row["outline_path"][:-1])))
                publication = frozenset(publication_terms[manual])
                terms = dict.fromkeys(publication, 0.18)
                terms.update(dict.fromkeys(context, 0.38))
                terms.update(dict.fromkeys(leaf, 1.5))
                index = len(self.rows)
                self.rows.append((kind, row, leaf, leaf | context, publication))
                self.lengths.append(sum(terms.values()))
                for term, frequency in terms.items():
                    self.postings[term].append((index, frequency))
        self.average_length = (sum(self.lengths) / max(len(self.lengths), 1)) or 1
        self.idf = {term: log1p((len(self.rows) - len(hits) + 0.5) / (len(hits) + 0.5))
                    for term, hits in self.postings.items()}

    def rank(self, weights, phrases=(), *, minimum_matches=1, rows=None):
        scores = defaultdict(float)
        matches = defaultdict(set)
        for term, weight in sorted(weights.items()):
            for index, frequency in self.postings.get(term, ()):
                if rows is not None and index not in rows:
                    continue
                denominator = frequency + 1.2 * (0.70 + 0.30 * self.lengths[index] / self.average_length)
                scores[index] += weight * self.idf[term] * frequency * 2.2 / denominator
                matches[index].add(term)
        ranked = []
        for index, score in scores.items():
            kind, row, leaf, local, publication = self.rows[index]
            if len(matches[index] & local) < minimum_matches:
                continue
            # A complete heading phrase corroborates individually weighted terms.
            for phrase in phrases:
                if len(phrase) > 1 and leaf.issuperset(phrase):
                    score += 0.55 * sum(self.idf.get(term, 0) * weights[term] for term in phrase)
            if kind == "instruction":
                score *= 1.07
            ranked.append(_Match(kind, row, score, leaf, local, publication))
        return sorted(ranked, key=lambda match: (-match.score, match.row["pdf_pages"][0]))


@lru_cache(maxsize=8)
def _metadata_index(catalog_key, manual_ids, model):
    return _MetadataIndex(_read_catalog(*catalog_key), set(manual_ids), model)


def _legacy_device(token, series):
    match = _LEGACY_SPECIAL.fullmatch(token)
    if not match or not 8000 <= (number := int(match[2])) <= 8511:
        return None
    family = "SM" if match[1] == "M" else "SD"
    equivalent = _SYSTEM_RELAYS.get(number) if family == "SM" else None
    if series == SERIES_IQF:
        equivalent = _FX5_COMPATIBLE_DEVICES.get(token, equivalent)
    return family, equivalent, _SPECIAL_DEVICE_TOPICS.get(token, "")


def _source_vocabulary(sources, opcode, index):
    """Make soft evidence from foreign instruction titles and their parents."""
    weights = defaultdict(float)
    phrases = []
    informative = set()
    for row in sources:
        title = row["title"].rsplit(" > ", 1)[-1]
        heading = row["section"].rsplit(" / ", 1)[-1]
        title_terms, concepts = query_vocabulary(" ".join(dict.fromkeys((title, heading))))
        for term, weight in title_terms.items():
            if not term.startswith("fnc") and term != opcode.casefold():
                weights[term] = max(weights[term], weight)
                if term in index.idf and term not in _BRIDGE_NOISE and index.idf[term] >= 1.5:
                    informative.add(term)
        phrases.extend(phrase for phrase in concepts if all(term in weights for term in phrase))
        for term in words(" ".join(row["outline_path"][:-1])):
            if not term.startswith("fnc") and term != opcode.casefold():
                weights[term] = max(weights[term], 0.25)
    if (literal := opcode.casefold()) in index.idf:
        weights[literal] = 1.5
        informative.add(literal)
    return weights, list(dict.fromkeys(phrases)), informative


def _bridge_matches(index, sources, opcode):
    weights, phrases, informative = _source_vocabulary(sources, opcode, index)
    if not informative:
        return
    anchors = set()
    if "analog" in weights:
        anchors = _ANALOG_DIRECTIONS & weights.keys()
        if not anchors:
            if "read" in weights and "writ" not in weights:
                anchors = {"analoginput"}
            elif "writ" in weights and "read" not in weights:
                anchors = {"analogoutput"}
            else:
                anchors = {"analog", *_ANALOG_DIRECTIONS}
        for term in anchors:
            weights[term] = max(weights[term], 1.8)
        informative.update(anchors)
    elif _MOTION_FEATURES & weights.keys():
        anchors = _MOTION_FEATURES
        for term in anchors:
            weights[term] = max(weights[term], 1.35)
        weights[words("motion module")[0]] = max(weights[words("motion module")[0]], 2.3)
        informative.update(anchors)
    best = None
    for hit in index.rank(weights, phrases):
        if hit.kind not in {"instruction", "topic"} or not hit.leaf.intersection(informative):
            continue
        if anchors and not (hit.local | hit.publication).intersection(anchors):
            continue
        if anchors and not hit.leaf.intersection(anchors) and not hit.leaf.intersection({"accelerate", "decelerate"}):
            continue
        if best is None:
            best = hit.score
        if hit.score < 0.52 * best:
            break
        yield hit


def catalog_status():
    try:
        catalog = _catalog()
    except (OSError, EOFError, ZlibError, ValueError, TypeError, AttributeError) as error:
        return {"status": "unavailable", "failure": {
            "code": "manual_catalog_missing" if isinstance(error, FileNotFoundError) else "manual_catalog_invalid",
            "error_type": type(error).__name__,
        }}
    return {"status": "available", "schema_version": catalog["schema_version"],
            "counts": {key: len(catalog[key]) for key in ("manuals", *SECTIONS)}}


@lru_cache(maxsize=1)
def _authority_rules():
    path = resource_path("instructions/mitsubishi/instruction_source_authority.json")
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))["instruction_sources"]


def _language_score(manual_type, language):
    structured = {"structured_instruction", "structured_function", "structured_device",
                  "structured_text", "structured_fundamentals", "gxworks2_structured"}
    if language in {"st", "fbd", "sfc", "structured_ladder", "structured_ladder_block"}:
        return 2 if manual_type in structured else 0
    if language == "ladder":
        return 2 if manual_type in {"programming", "positioning", "gxworks2_simple"} else 0
    return 0


def _reference(row, manual, kind, target, terms, aspects, legacy):
    ref = {key: row[key] for key in ("manual_id", "section", "section_number", "outline_path", "pdf_pages")}
    ref.update(manual_number=manual["manual_number"], revision=manual["revision"],
               manual_title=manual["title"], official_url=manual["official_url"],
               reference_kind=kind, matched_targets=[target], search_terms=list(dict.fromkeys(terms)),
               check_items=[*_CHECK_ITEMS[kind], *([f"在手册核对所选方面：{', '.join(aspects)}"] if aspects else [])],
               lookup_state="located_read_manual_to_verify")
    if manual.get('cache_only'):
        ref['cache_only'] = True
        ref['check_items'].append('中国官网资料页需手动获取对应修订版，读页工具只读取本地 PDF。')
    if row.get('control_device') or row.get('family') == 'INDEXED':
        ref['control_device'] = row['family']
    if legacy:
        ref["legacy_fallback_from"] = [legacy]
        ref["lookup_state"] = "legacy_concept_read_manual_to_verify"
        ref["check_items"].append("跨代概念定位。请在目标手册核对原生名称、等效性和适用条件。")
    return {"source_ref": public_source_ref(ref), **ref}


def locate_manuals(query, *, plc_model="FX3U", language=None, top_k=5, aspects=None, debug=False):
    """Return candidate pages and the lookup scope for the host to verify."""
    model = normalize_text(plc_model).upper()
    gx3 = gx3_target_identity(model)
    series, model = gx3 or (None, model)
    aliases = {}
    if gx3:
        aliases = dict(_GX3_OPCODE_ALIASES)
        if series != SERIES_IQF:
            aliases.update(_IQR_ARITHMETIC)
    language = str(language or "").casefold()
    trace = {"plc_model": model, "language": language, "authority_rules": [], "route_tokens": {},
             "manual_filters": {}}
    coverage = {"plc_model": model, "manual_count": 0, "status": "outside_catalog_scope"}
    result = {"references": [], "guidance": "本次查询超出三菱官方手册目录的适用范围。"}
    if debug:
        result["match_trace"] = trace
    if query_is_out_of_scope(query, model):
        trace["scope"] = "outside_mitsubishi_catalog"
        return {**result, "coverage": coverage}

    original = motion_requirement(query)
    motion = motion_intent(original)
    goals = positioning_targets(query, plc_model=model, language=language)
    if not language and motion.roles:
        language = next((g["language"] for g in goals if "language" in g), "")
        trace["language"] = language
    wiring = any(item["target"] == "DIRECTION_OUTPUT_ASSIGNMENT" for item in goals)
    plan = getattr(query, "metadata", {}).get("structured_fact_targets") or {}
    query = normalize_text(positive_requirement_text(original))
    try:
        catalog_key = _catalog_key()
        catalog = _read_catalog(*catalog_key)
    except (OSError, EOFError, ZlibError, ValueError, TypeError, AttributeError):
        failed = {"references": [], "guidance": "官方手册目录不可用。", "catalog": catalog_status(),
                  **({"match_trace": {"catalog": "unavailable"}} if debug else {})}
        if goals:
            failed["motion_retrieval"] = motion_report(
                motion, goals, [], facets=motion_facets(motion, wiring=wiring, io=False),
                available=set(), missing="catalog_unavailable")
        return failed
    instruction_rows = _instruction_rows(catalog_key)
    books = {key: rows for key, rows in catalog['page_index'].items()
             if scope_matches(catalog['manuals'][key]['plc_models'], model)}
    sfc = language == 'sfc' or bool(re.search(r'(?<![A-Z0-9_])SFC(?![A-Z0-9_])|步进顺控', query, re.I))

    def resolve(token):
        name = token.upper()
        base = aliases.get(name, name)
        # Rising contacts have dedicated timing diagrams. Only strip a pulse
        # suffix when it denotes a variant such as MOVP, never LDP/ANDP/ORP.
        edge_contact = base in {'LDP', 'ANDP', 'ORP'}
        if not edge_contact and base.endswith("P") and base[:-1] in instruction_rows:
            base = base[:-1]
        if base in instruction_rows or name in aliases or any(name in book for book in books.values()):
            return SimpleNamespace(base_mnemonic=base)
        return None

    reference_query = _PLC_MODEL_REFERENCE.sub(" ", query)
    fx_comparisons = {}
    process_comparisons = []
    if not gx3 and model.startswith("Q") and language in {"", "ladder"}:
        # S.> and S.>= are literal process-control mnemonics. The ordinary
        # alphanumeric route would otherwise retain just the step-relay prefix.
        process_comparisons = ["S." + op for op in _Q_PROCESS_COMPARISON.findall(reference_query)]
        reference_query = _Q_PROCESS_COMPARISON.sub(" ", reference_query)
    if not gx3 and model.startswith("FX") and language in {"", "ladder"}:
        # FX places each contact family in a chapter, not in the individual
        # opcode table. Splitting AND>= into AND and >= selects logical AND.
        fx_comparisons = {match[0].upper(): match[1].upper() for match in _FX_COMPARISON.finditer(reference_query)}
        reference_query = _FX_COMPARISON.sub(" ", reference_query)
    reference_query, symbolic = take_symbols(reference_query, books)
    route = route_analysis_request(reference_query, resolve_opcode=resolve)
    explicit = set()
    opcode_text = instruction_reference_text(route.query_text)
    non_opcode_spans = [match.span() for match in _NON_OPCODE_REFERENCE.finditer(opcode_text)]
    for match in instruction_reference_tokens(opcode_text, resolve_opcode=resolve):
        if any(first <= match.start() < end for first, end in non_opcode_spans):
            continue
        token = match[0]
        before, after = opcode_text[:match.start()], opcode_text[match.end():]
        quoted = before[-1:] in {"`", "'", '"'} and after[:1] == before[-1:]
        named = re.match(r"\s*(?:instruction\b|指令)", after, re.I)
        if token.casefold() not in _AMBIGUOUS_OPCODES or token.isupper() or quoted or named or query == token:
            explicit.add(token.upper())
    query_text = route.query_text.casefold()
    opcodes = {opcode: resolve(opcode).base_mnemonic.upper() for opcode in route.opcodes if opcode in explicit}
    if motion.active and plan:
        # Preserve confirmed implementation calls alongside the process.
        # Never fold supplied options into the user's literal wording.
        from knowledge.query_vocabulary import exact_instruction_targets
        for item in exact_instruction_targets(plan).get("instructions", ()):
            name = item["opcode"]
            if (plan.get("_instruction_origins", {}).get(name) == "selected"
                    and name not in motion.excluded_literals and (form := resolve(name))):
                opcodes.setdefault(name, form.base_mnemonic.upper())
    opcodes.update((name, name) for name in fx_comparisons)
    opcodes.update((name, name) for name in process_comparisons if name in instruction_rows)
    opcodes.update(symbolic)
    devices = {}
    legacy_devices = {}
    if gx3:
        # "OUT T0 K3" and "OUT C0 D1" have their own instruction tables.
        # Preserve a regular coil as well when a query contains both forms.
        if language in {'', 'ladder'}:
            forms = _GX3_OUT_OPERAND.findall(query_text)
            if forms and not re.search(r'\bout\b', _GX3_OUT_OPERAND.sub('', query_text), re.I):
                opcodes.pop('OUT', None)
            opcodes.update(('OUT_' + prefix.upper(), 'OUT') for prefix in forms)
        # Keep the operand intact: the base register page does not describe
        # how the index changes the addressed cell at execution time.
        for match in _GX3_INDEXED.finditer(query_text):
            devices[match[0].upper()] = 'INDEXED'
            if base := re.match(r'([TC])\d+', match[0], re.I):
                devices[base[0].upper()] = base[1].upper()
    new_special_devices = series in {SERIES_IQF, SERIES_IQR, SERIES_LH, SERIES_MX} or model.startswith(("Q", "L"))
    for token in reference_device_tokens(diagnostic_reference_text(query_text)):
        parts = reference_device_parts(token.split(".", 1)[0])
        if parts and token not in opcodes:
            target = canonical_reference_device(token)
            if new_special_devices and (bridge := _legacy_device(target.split(".", 1)[0], series)):
                legacy_devices[target] = bridge
            else:
                devices.setdefault(target, parts[0])
    codes = error_terms(query_text, plc_model=model)
    if not codes and not devices and ERROR_CODE_RE.fullmatch(query_text.strip()):
        codes = [canonical_error_code(query_text)]
    facets = motion_facets(motion, wiring=wiring, io=bool({"X", "Y"}.intersection(devices.values())))
    excluded = excluded_instruction_names(original) if facets else set()
    vocabulary, phrases = query_vocabulary(route.query_text, motion=motion)
    topics = list(route.topics)
    fnc_numbers = set(re.findall(r"(?<![a-z0-9])fnc\s*0*(\d+)", query_text, re.I))
    aspect_names = [str(value) for value in ([aspects] if isinstance(aspects, str) else aspects or ())]
    trace["route_tokens"] = {"opcodes": opcodes, "devices": devices,
                             "legacy_devices": {token: value[:2] for token, value in legacy_devices.items()},
                             "error_codes": codes,
                             "topics": topics, "fnc_numbers": sorted(fnc_numbers)}

    manuals = {}
    for manual_id, manual in catalog["manuals"].items():
        if not scope_matches(manual["plc_models"], model):
            trace["manual_filters"][manual_id] = {"cpu": "outside_document_scope"}
            continue
        score = _language_score(manual["manual_type"], language)
        manuals[manual_id] = manual, score
        trace["manual_filters"][manual_id] = {
            "cpu": "within_document_scope",
            "language": "preferred_for_query_language" if score else
                        "general_reference" if language else "no_language_requested",
        }
    coverage["manual_count"] = len(manuals)
    if not manuals:
        coverage["status"] = "model_not_covered"
        if facets:
            result["motion_retrieval"] = motion_report(
                motion, goals, [], facets=facets, available=set(), missing="model_not_covered")
        return {**result, "coverage": coverage, "guidance": f"官方手册目录暂未覆盖 {model}。"}

    # FX manuals group D/P variants under the base FNC. Keep the requested
    # spelling, and prefer an exact in-scope entry when one exists.
    if not gx3 and model.startswith("FX"):
        from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
        for target, opcode in opcodes.items():
            if not opcode.startswith("D") or any(
                    row["manual_id"] in manuals and scope_matches(row.get("plc_models"), model)
                    for row in instruction_rows.get(opcode, ())):
                continue
            form = DEFAULT_INSTRUCTION_REGISTRY.resolve_form(target, cpu=model)
            if form and form.base_mnemonic == opcode[1:] and form.spec.supports_cpu(model):
                opcodes[target] = form.base_mnemonic

    authority = {}
    for rule in _authority_rules():
        applicable = set(rule["opcodes"]).intersection(opcodes.values())
        if applicable and scope_matches(rule["plc_models"], model) and language in {"", "ladder"}:
            for opcode in applicable:
                authority[opcode] = rule["manual_id"]
            trace["authority_rules"].append({**rule, "matched_opcodes": sorted(applicable)})

    candidates = defaultdict(list)
    structured_books = any(book["manual_type"] == "structured_instruction" for book, _ in manuals.values())

    def add(row, kind, target, terms, *, preferred=False, detail=0, relevance=0, legacy=None):
        entry = manuals.get(row["manual_id"])
        if entry is not None and scope_matches(row.get("plc_models"), model):
            manual, language_score = entry
            if (facets or motion.active) and (not language_matches(
                    row, manual["manual_type"], language, structured_books=structured_books)
                    or not eligible_heading(row, motion, excluded)):
                return
            rank = (preferred, detail, relevance, language_score, manual.get("priority", 0), -row["pdf_pages"][0])
            candidates[kind, target].append((rank, row, terms, legacy))

    for row in catalog["instructions"]:
        base = row["opcode"]
        fnc = str(row["fnc_number"]).lstrip("0")
        for target, normalized in opcodes.items():
            if base in {target, normalized} and target not in _GX3_OUTPUT_SECTIONS:
                # Prefer the GX3 ladder instruction over overview and FB rows
                # that happen to share its mnemonic (e.g. OUT or SET).
                ladder_detail = bool(aliases and language in {"", "ladder"} and any(
                    _GX3_LADDER_CHAPTER.fullmatch(part) for part in row["outline_path"]
                ))
                add(row, "instruction", target, (target, normalized, row["title"]),
                    preferred=row["manual_id"] == authority.get(normalized),
                    detail=2 * ladder_detail + (base == normalized))
        if fnc and fnc in fnc_numbers:
            add(row, "instruction", f"FNC {fnc}", (f"FNC {fnc}", base, row["title"]))
    for target, base in opcodes.items():
        for row, weight, exact in page_candidates(books, target, base, language, sfc=sfc):
            key = row['manual_id']
            pages = row['pdf_pages']
            # Preserve richer matching chapters and their sibling references.
            # FX5 AB already covers many of the same instructions two pages
            # earlier. Prefer the revised AC table for C presets and any
            # overload where the AB record conflates two different mnemonics.
            detail = weight + int(exact)
            group = candidates['instruction', target]
            for i, (rank, other, terms, legacy) in enumerate(group):
                if (other.get('table_role') or other.get('opcode') != row['opcode']
                        or row['table_role'] in {'sfc', 'st', 'module'}):
                    continue
                same = other['manual_id'] == key
                earlier = (key == 'jy997d55801ac' and other['manual_id'] == 'fx5_programming_ab'
                           and not any(entry[1]['manual_id'] == key for entry in group)
                           and target != 'OUT_C' and other['pdf_pages'] == [n - 2 for n in pages])
                if earlier or (same and other['pdf_pages'] == pages):
                    if rank[1] < detail:
                        group[i] = (
                            (rank[0], detail, *rank[2:]), other, terms, legacy)
                    break
            else:
                add(row, 'instruction', target, (target, row['opcode'], row['section']),
                    preferred=key == authority.get(base), detail=detail)
    counter_pages = {}
    if "fx3_programming_r" in manuals:
        for target in devices:
            if re.fullmatch(r"C0*2(?:[0-2]\d|3[0-4])", target):
                counter_pages[target] = ("4.6", [105, 106, 107, 108, 109])
            elif re.fullmatch(r"C0*2(?:3[5-9]|4\d|5[0-5])", target):
                if set(model.split("/")) <= {"FX3U", "FX3UC"}:
                    counter_pages[target] = ("4.8", [119, 125])
                elif set(model.split("/")) <= {"FX3S", "FX3G", "FX3GC"}:
                    counter_pages[target] = ("4.7", [110, 113, 114])
        if not counter_pages and re.search(UP_DOWN_COUNTER, query_text, re.I):
            counter_pages["C"] = ("4.6", [105, 106, 107, 108, 109])
    for row in catalog["devices"]:
        if row["manual_id"] == "fx3_programming_r" and row["family"] == "C":
            for target, (section, pages) in counter_pages.items():
                if row["section_number"] == section and row["pdf_pages"][0] in pages:
                    add({**row, "pdf_pages": pages}, "device", target, (query, row["section"]), preferred=True)
        for target, family in devices.items():
            if row["family"] == family:
                if row.get('control_device'):
                    add(row, "device", target, (target, family, row["section"]), detail=3)
                    continue
                if device := row.get("device"):
                    if device == target:
                        add(row, "device", target, (target, family, row["section"]), detail=5)
                    continue
                heading = row["section"].casefold()
                exact = alias_occurs(heading, target.casefold())
                family_heading = len(row["section_number"].split(".")) == 2
                add(row, "device", target, (target, family, row["section"]), detail=2 * exact + family_heading)
        for target, (family, equivalent, hint) in legacy_devices.items():
            if row["family"] != family or (row.get("device") and row["device"] != equivalent):
                continue
            heading = row["section"].casefold()
            exact = equivalent is not None and (
                row.get("device") == equivalent or alias_occurs(heading, equivalent.casefold()))
            family_heading = re.sub(r"^[\d.]+\s+", "", heading).startswith(("special relay", "special register"))
            if exact or family_heading:
                terms = [target, family, *([hint] if hint else []), row["section"]]
                if equivalent:
                    terms.append(equivalent)
                add(row, "device", target, terms, detail=3 * exact + family_heading, legacy=target)
    for row in catalog["error_index"]:
        if row["error_code"] in codes:
            add(row, "error", row["error_code"], (row["error_code"], row["section"]))
    native_opcodes = {target for target in opcodes if ("instruction", target) in candidates}
    fallback_opcodes = {target: base for target, base in opcodes.items()
                        if ("instruction", target) not in candidates and target not in _GX3_OUTPUT_SECTIONS}
    output_sections = {target: _GX3_OUTPUT_SECTIONS[target]
                       for target in opcodes if target in _GX3_OUTPUT_SECTIONS}
    for row in catalog["chapters"]:
        if row["manual_id"] not in manuals:
            continue
        if counter_pages and row["manual_id"] == "fx3_programming_r" and row["section_number"] == "28.1":
            add(row, "search", query_text, (query, row["section"]), preferred=True)
        heading = row["section"].casefold()
        if fx_comparisons and (match := _FX_COMPARISON_HEADING.search(heading)):
            for target, family in fx_comparisons.items():
                if match[1].upper() == family:
                    add(row, "instruction", target, (target, row["section"]))
        for target in devices:
            if not alias_occurs(heading, target.casefold()):
                continue
            # An example module's local X/Y signal can have the same address
            # as an axis terminal. Prefer the scoped device definition.
            if facets and devices[target] in {"X", "Y"} and not motion_detail(row, motion):
                continue
            add(row, "device", target, (target, devices[target], row["section"]), detail=4)
        for target, section in output_sections.items():
            if row["section"] == section and any(
                _GX3_OUTPUT_CHAPTER.fullmatch(part) for part in row["outline_path"]
            ):
                add(row, "instruction", target, (target, opcodes[target], row["section"]))

    index = _metadata_index(catalog_key, tuple(manuals), model)
    for role, row, detail, score in motion_matches(index, manuals, facets, motion, io_families=devices.values()):
        add(row, "motion", role, (role, row["section"]), detail=detail, relevance=score)
    for target, base in fallback_opcodes.items():
        if ("instruction", target) in candidates:
            continue
        sources = [row for opcode in dict.fromkeys((target, base)) for row in instruction_rows.get(opcode, ())
                   if row["manual_id"] not in manuals]
        for hit in _bridge_matches(index, sources, base):
            add(hit.row, "legacy", target, (target, hit.row["section"]),
                relevance=hit.score, legacy=target)

    for target, (family, equivalent, hint) in legacy_devices.items():
        if equivalent or not hint:
            continue
        feature_terms = words(hint)
        for hit in index.rank(dict.fromkeys(feature_terms, 1.0), minimum_matches=2):
            if hit.kind not in {"topic", "device"} or len(hit.leaf.intersection(feature_terms)) < 2:
                continue
            if hit.kind == "device" and hit.row["family"] != family:
                continue
            wanted, other = ("specialrelay", "specialregister") if family == "SM" else ("specialregister", "specialrelay")
            if other in hit.local and wanted not in hit.local:
                continue
            add(hit.row, "device", target, (target, family, hint, hit.row["section"]),
                detail=2 + (wanted in hit.local), relevance=hit.score, legacy=target)

    identifier_terms = set(words(" ".join([*opcodes, *devices, *legacy_devices, *codes])))
    if vocabulary.keys() - identifier_terms or phrases:
        matches = []
        avoid_motion = not motion.active and (
            excludes_motion(original) or any(set(words(phrase)) <= vocabulary.keys()
                                             for phrase in ("step sequence", "state machine")))
        wanted_direction = _ANALOG_DIRECTIONS & vocabulary.keys()
        # Explicit feature names prevent a generic synonym from deciding
        # between different interfaces, converter directions, and languages.
        required_features = vocabulary.keys() & _FEATURE_NAMES
        # Prefer publications named for the requested protocol or language
        # when their headings also give local evidence of that feature.
        specialists = vocabulary.keys() & {"modbus", "modbusrtu", "modbustcp", "sfc", "sfcprogram"}
        if "socket" in vocabulary:
            if "socket" in index.idf:
                required_features.add("socket")
            else:
                required_features.update(words("fixedbuffer openconnection"))
        if "interrupt" in vocabulary and "fixedscan" not in vocabulary:
            required_features.add("interrupt")
        for hit in index.rank(vocabulary, phrases):
            if avoid_motion and action_heading(hit.row):
                continue
            if facets and not motion_detail(hit.row, motion) and not required_features:
                continue
            if hit.kind == "error" and not (codes or "error" in vocabulary):
                continue
            evidence = hit.local | hit.publication
            if required_features and not required_features.intersection(evidence):
                continue
            if "modbusrtu" in vocabulary and "modbustcp" in evidence and "modbusrtu" not in evidence:
                continue
            if wanted_direction and not wanted_direction.intersection(evidence):
                continue
            score = hit.score
            if len(wanted_direction) == 1 and (hit.local & _ANALOG_DIRECTIONS) - wanted_direction:
                if not wanted_direction.intersection(hit.leaf):
                    continue
            if hit.kind == "device" and (_DEVICE_FEATURES & vocabulary.keys() & hit.leaf):
                score *= 1.42
            if hit.kind == "instruction" and hit.leaf.intersection(vocabulary):
                score *= 1.10
            manual_type = manuals[hit.row["manual_id"]][0]["manual_type"]
            if specialists & hit.publication & hit.local:
                score *= 1.8
            if (_MOTION_FEATURES & vocabulary.keys()
                    and (_TEMPERATURE in hit.publication or manual_type == "temperature_module")
                    and _TEMPERATURE not in vocabulary):
                score *= 0.60
            if manual_type == "high_speed_counter" and "highspeed" in vocabulary:
                score *= 1.30
            if not hit.leaf.intersection(vocabulary):
                score *= 0.75
            if re.search(r"\b(?:appendix|precautions|troubleshooting)\b", hit.row["section"], re.I):
                score *= 0.85
            matches.append((score, hit))
        best = max((score for score, _ in matches), default=0)
        for score, hit in matches:
            if score < 0.56 * best:
                continue
            target = "hsc" if set(words("high speed counter")) <= vocabulary.keys() else query_text
            # The manuals use the transferred-block heading for this older name.
            legacy = "BMOV" if series == SERIES_IQR and alias_occurs(query_text, "block move") else None
            add(hit.row, "search", target, (query, hit.row["section"]),
                relevance=score, legacy=legacy)

    from knowledge.gx2_instruction_sections import select_transfer_pages
    transfers = select_transfer_pages(candidates, opcodes, route.query_text, model, language)
    # The only sibling in section 7.8 transfers data in the opposite direction.
    for target in sorted(native_opcodes - transfers):
        _, row, _, _ = max(candidates["instruction", target], key=lambda match: match[0])
        parent = row["outline_path"][:-1]
        if not parent:
            continue
        related = {i for i, (kind, candidate, _, _, _) in enumerate(index.rows)
                   if kind in {"instruction", "topic"} and candidate["manual_id"] == row["manual_id"]
                   and candidate["outline_path"][:-1] == parent and candidate["outline_path"] != row["outline_path"]}
        leaf_terms = [term for term in words(row["title"].rsplit(" > ", 1)[-1])
                      if not term.startswith("fnc") and term not in _BRIDGE_NOISE]
        # Siblings using the same operand type can differ in operation count.
        weights = {term: 0.25 if term == "multistep" else 1.0 for term in leaf_terms}
        for hit in index.rank(weights, rows=related):
            if hit.leaf.intersection(weights):
                add(hit.row, "related", target, (*weights, hit.row["section"]), relevance=hit.score)

    order = {"instruction": 0, "error": 1, "motion": 2, "device": 3, "legacy": 4, "search": 5, "related": 6}
    if facets:
        order["legacy"] = 1
    check_kind = {"legacy": "instruction", "search": "topic", "related": "instruction", "motion": "topic"}
    ranked_groups = sorted(candidates.items(), key=lambda item: order[item[0][0]])
    ranked = [(key, sorted(rows, key=lambda match: match[0], reverse=True)) for key, rows in ranked_groups]
    references = {}
    chapters = {}
    topics_seen = set()
    limit = max(0, int(top_k))
    for offset in range(max((len(rows) for _, rows in ranked), default=0)):
        if len(references) >= limit:
            break
        for (kind, target), rows in ranked:
            if offset >= len(rows):
                continue
            _, row, terms, legacy = rows[offset]
            ref = _reference(row, manuals[row["manual_id"]][0], check_kind.get(kind, kind), target, terms, aspect_names, legacy)
            if kind == "motion":
                ref["motion_topics"] = [target]
            chapter = (ref["manual_id"], tuple(ref["outline_path"]))
            previous = references.get(ref["source_ref"])
            if facets and previous is None:
                previous = chapters.get(chapter)
                # Pick one publication for duplicate overview chapters.
                # Never attribute another book's pages to the chosen source.
                if previous is None and kind in {"motion", "search", "device"} and chapter_topic(row) in topics_seen:
                    continue
            if previous is not None:
                for key in ("matched_targets", "search_terms", "check_items"):
                    previous[key] = list(dict.fromkeys([*previous[key], *ref[key]]))
                if kind == "motion":
                    previous["motion_topics"] = list(dict.fromkeys([*previous.get("motion_topics", ()), target]))
                if legacy:
                    previous["legacy_fallback_from"] = list(dict.fromkeys([*previous.get("legacy_fallback_from", []), legacy]))
                    if previous["matched_targets"] == ref["matched_targets"]:
                        previous["lookup_state"] = ref["lookup_state"]
            elif len(references) < limit:
                references[ref["source_ref"]] = ref
                chapters[chapter] = ref
                if facets:
                    topics_seen.add(chapter_topic(row))
    result["references"] = list(references.values())
    if facets:
        result["motion_retrieval"] = motion_report(
            motion, goals, result["references"], facets=facets,
            available={role for kind, role in candidates if kind == "motion"})
    if series == SERIES_IQF:
        from plc.fx5_modules import module_guidance, module_requirements
        for ref in result['references']:
            if ref['reference_kind'] != 'instruction':
                continue
            for target in ref['matched_targets']:
                if req := module_requirements(target, model):
                    ref.setdefault('module_requirements', {})[target] = req
                    ref['check_items'].append(module_guidance(req))
    if references:
        result["guidance"] = GUIDANCE
        if any(row.get('cache_only') for row in result['references']):
            result['guidance'] = ('中国官网资料页不自动下载。请读取已缓存的指定修订版 PDF，'
                                  '缺少原文时保留待核实项。')
    else:
        result["coverage"] = {**coverage, "status": "no_matching_locations"}
        result["guidance"] = f"目录有适用于 {model} 的官方手册，本次查询没有定位到对应章节。"
    return result


def manual_read_workflow(references):
    """Suggest the first read of relevant sections, without retrieving PDF contents."""
    from knowledge.official_manual_pages import MAX_PAGES

    # Secondary manuals and sibling chapters remain available in references.
    # Start with the highest-ranked location per requested instruction.
    instructions = {}
    counter_sections = {}
    for row in references:
        if row.get("reference_kind") == "instruction":
            instructions.setdefault(row["matched_targets"][0], row)
        if row.get("manual_id") == "fx3_programming_r" and row.get("section_number") in {"4.6", "4.7", "4.8", "28.1"}:
            counter_sections.setdefault(row["section_number"], row)
    # Direction and operand width live in different chapters. Keep the pair
    # together in the read plan even when no mnemonic was supplied.
    paired = "28.1" in counter_sections and len(counter_sections) > 1
    if paired:
        instructions.update(counter_sections)
    pages = {}
    selected = list(instructions.values()) if instructions else references[:1]
    selected.extend(row for row in references if row.get("motion_topics") and row not in selected)
    control_query = bool({'OUT_T', 'OUT_C', 'OUTH', 'OUTHS'}.intersection(instructions))
    selected.extend(r for r in references if r not in selected and (
        r.get('control_device') == 'INDEXED' or control_query and r.get('control_device') in {'T', 'C'}))
    for row in selected:
        key = (row["manual_id"], row.get("section_number") if paired else None)
        batch = pages.setdefault(key, [])
        for number in row["pdf_pages"][:MAX_PAGES]:
            if number not in batch:
                batch.append(number)
        for req in row.get('module_requirements', {}).values():
            # A single lookup for UINI covers both TSN and Field. Include
            # both bodies even when the caller takes just one search result.
            body = [req['module_table'], *(b['pdf_page'] for b in req['branches'])]
            for key, extra in ((req['instruction_manual'], body),
                               (req['hardware_manual'], req['hardware_pages'])):
                collected = pages.setdefault((key, None), [])
                collected.extend(page for page in extra if page not in collected)
    return {
        "mode": "references_only",
        "instructions": "按需选取 page_requests 中的参数调用 read_official_manual_pages。先读适用章节，核对 CPU、"
                        "参数顺序、宽度、地址和执行条件。长章节按 pdf_pages 续读。缺少定位时用 search_plc_manual "
                        "补查具体指令。定位结果不能代替原文，读不到时保留待核实项。",
        "page_requests": [{"manual_id": manual, "pdf_pages": numbers[i:i + MAX_PAGES]}
                          for (manual, _), numbers in pages.items() for i in range(0, len(numbers), MAX_PAGES)],
    }


def manual_reference_context(query, *, plc_model, language=None, top_k=5, aspects=None):
    from knowledge.evidence import KnowledgeContext
    from knowledge.mode import manual_fact_gap

    located = locate_manuals(query, plc_model=plc_model, language=language, top_k=top_k, aspects=aspects)
    references = located["references"]
    text = "# Official manual lookup scope\n" + located["guidance"]
    gap = manual_fact_gap(plc_model)
    if gap:
        text += f"\n{plc_model} 没有对应的完整库指令事实。仅提供手册定位，需按原页核对。"
    if references:
        text += "\n" + json.dumps({"manual_references": references}, ensure_ascii=False)
    motion = located.get("motion_retrieval")
    if motion and (absent := [item["target"] for item in motion["unresolved"] if item["reason"] == "no_matching_chapter"]):
        text += "\n当前型号和语言的目录未定位到对应章节 " + ", ".join(absent)
    return KnowledgeContext(text, {"status": "located" if references else "no_locations",
                                   "mode": "references_only", "plc_model": plc_model,
                                   "records": [], "manual_references": references,
                                   **({"motion_retrieval": motion} if motion else {}),
                                   **({"fact_corpus": gap} if gap else {})})
