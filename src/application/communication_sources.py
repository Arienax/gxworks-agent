# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Project-language references for the offline communication audit."""
from gx3.analysis import build_gx3_xref
from gx3.devices import canonical_device as gx3_device
from gx3.stdb import parse_st
from gxw.models import COIL_NODE_KINDS, GRAPH_CONTACT_NODE_KINDS, NodeKind
from gxw.structured_pou import parse_structured_pou
from gxw.text_pou import parse_st_pou
from gxw.token_listing import TokenInstruction, decode_token_listing
from gxw.token_profiles import source_token_profile
from plc.communication import Location, Reference
from plc.ir import analyze_instruction_access, analyze_instruction_access_regions
from plc.validation import parse_device_reference

_FBD_ACCESS = {
    **dict.fromkeys((*GRAPH_CONTACT_NODE_KINDS, NodeKind.INPUT), "read"),
    **dict.fromkeys((*COIL_NODE_KINDS, NodeKind.OUTPUT), "write"),
    NodeKind.INOUT: "read_write",
}
_XML_ACCESS = {"inVariable": "read", "outVariable": "write", "inOutVariable": "read_write",
               "contact": "read", "coil": "write"}
_ACCESS = {"read", "write", "read_write"}


def _gxw_declarations(project, notes):
    globals_ = {}
    locals_ = {}
    ambiguous = set()
    for table in project.declaration_tables():
        name = table["source_name"]
        if "rows" not in table:
            notes.append(f"{name}: declaration table is unreadable")
            continue
        scope = table.get("scope")
        if scope == "local":
            target = locals_.setdefault(table.get("program"), {})
        elif scope == "global":
            target = globals_
        else:
            continue
        for row in table["rows"]:
            symbol, device = row["name"].upper(), row["device"]
            if symbol in target and target[symbol] != device:
                ambiguous.add(symbol)
                notes.append(f"{name}: ambiguous label address for {symbol}")
            target[symbol] = device
    for symbol in ambiguous:
        globals_.pop(symbol, None)
        for target in locals_.values():
            if symbol in target:
                target[symbol] = None
    return globals_, locals_


def _gxw_refs(language, payload, cpu, encoding, alias):
    refs, notes = [], []
    if language == "ladder":
        listing = decode_token_listing(payload, profile=source_token_profile(cpu), text_encoding=encoding)
        notes.extend(f"opaque LD instruction at 0x{gap.tokens[0].offset:x}" for gap in listing.gaps)
        for instruction in listing.records:
            if not isinstance(instruction, TokenInstruction):
                continue
            offset = instruction.tokens[0].offset
            operands = [alias.get(item.upper()) or item for item in instruction.args]
            reads, writes = analyze_instruction_access(instruction.mnemonic, operands, plc_model=cpu)
            if analyze_instruction_access_regions(instruction.mnemonic, operands, plc_model=cpu):
                notes.append(f"unresolved LD operand region at 0x{offset:x}")
            refs.extend((address, "read", offset, instruction.mnemonic) for address in reads)
            refs.extend((address, "write", offset, instruction.mnemonic) for address in writes)
    elif language == "st":
        source = parse_st_pou(payload)
        parsed = parse_st(source.text)
        notes.extend(parsed["analysis_state"].reasons)
        locals_ = {declaration.name.upper() for unit in parsed["units"] for declaration in unit.declarations}
        for row in parsed["references"]:
            symbol = row["symbol"]
            if row["access"] in _ACCESS and symbol not in locals_:
                refs.append((alias.get(symbol, symbol), row["access"], None,
                             f"line {row['line']}, column {row['column']}"))
    elif language == "fbd":
        graph = parse_structured_pou(payload, preserve_unsupported_records=True)
        notes.extend(f"opaque FBD record at 0x{row.offset:x}" for row in graph.unknown_records)
        for node in graph.nodes:
            if node.kind in _FBD_ACCESS:
                refs.append((alias.get(node.symbol.upper(), node.symbol), _FBD_ACCESS[node.kind],
                             node.offset, node.kind.value))
    return refs, notes


def gxw_references(project):
    notes, refs = [], []
    global_labels, local_labels = _gxw_declarations(project, notes)
    cpu = project.context["cpu"]
    for source in project.sources():
        name, language = source["source_name"], source["language"]
        if not source["readable"] or language not in {"ladder", "st", "fbd"}:
            notes.append(f"{name}: {source.get('reason') or 'language outside communication reference analysis'}")
            continue
        try:
            rows, detail = _gxw_refs(language, project.streams[name], cpu, project.context["text_encoding"],
                                     {**global_labels, **local_labels.get(name, {})})
        except ValueError as error:
            notes.append(f"{name}: {error}")
            continue
        notes.extend(f"{name}: {reason}" for reason in detail)
        for address, access, offset, field in rows:
            if address and parse_device_reference(address, cpu):
                refs.append(Reference(address.upper(), access, Location(
                    name, offset, field, f"_hdb/{project.mapping[name]}"), language))
    return tuple(refs), tuple(dict.fromkeys(notes))


def gx3_references(project):
    refs, notes = [], []
    fbd_directions = {}
    for source in project["sources"]:
        notes.extend(source["analysis_state"].reasons)
        if source["language"] == "FBD":
            for sheet in source.get("worksheets", ()):
                for node in sheet["nodes"]:
                    fbd_directions[source["member"], sheet["id"], node["local_id"]] = _XML_ACCESS.get(node["kind"])
    for row in build_gx3_xref(project)["references"]:
        language, device = row["language"], row["device"]
        if device is None or row.get("address_uncertain"):
            continue
        field = f"block {row.get('block')}"
        access = row["access"]
        if language == "FBD":
            key = row["member"], row["block"], row["local_id"]
            access = fbd_directions.get(key)
            field += f", localId {key[-1]}"
        elif language in {"ST", "Inline ST"}:
            field += f", line {row['line']}, column {row['column']}"
        elif language == "LD":
            field += f", cell {row['pos']}"
        if access in _ACCESS and gx3_device(project["cpu"], device):
            refs.append(Reference(device, access, Location(row["member"], field=field), language))
    return tuple(refs), tuple(dict.fromkeys(notes))
