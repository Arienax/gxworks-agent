# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Decode ST bodies using the shared tree-sitter frontend."""
from plc.gx3_st_devices import bit_function_pins
from plc.st_frontend import BACKEND, STParseError, parse_source
from plc.st_references import STReferences

from .container import read_database
from .metadata import normalize_guid, pou_names
from .models import AnalysisState, GX3FormatError, project_coverage


def st_interfaces(labels):
    groups = labels.get("groups", {})
    interfaces = {}
    for group in groups.values():
        if group["scope"] not in {"function", "function_block"}:
            continue
        params = {row["name"].upper(): row["class"] for row in group["rows"] if row["class"]}
        # GX Works3 stores EN and ENO in the two negative rows, with no
        # class. A non-enabled function may contain the same hidden rows.
        pins = {row["RowID"]: row["name"].upper() for row in group["rows"]
                if row["RowID"] in {-1, -2, -3} and row.get("name")}
        function = pins.get(-1, "")
        if (group["scope"] == "function" and function.endswith("_E")
                and pins.get(-2) == "EN" and pins.get(-3) == "ENO"
                and (inputs := bit_function_pins(function)) and tuple(params) == inputs
                and all(cls == "VAR_INPUT" for cls in params.values())):
            params = {"EN": "VAR_INPUT", "ENO": "VAR_OUTPUT", **params}
        for row in group["rows"]:
            if row["RowID"] == -1 and row["name"]:
                interfaces[row["name"].upper()] = params
        for other in groups.values():
            for row in other["rows"]:
                if group["LabelID"] in row["related_labels"] and row["name"]:
                    interfaces[row["name"].upper()] = params
                    if row["type"]:
                        interfaces[row["type"].upper()] = params
    return interfaces


def parse_st(source, interfaces=None, *, cpu=None):
    refs = STReferences(interfaces, gx3=True, cpu=cpu)
    parsed = None
    units = []
    try:
        if not isinstance(source, str):
            raise STParseError("ST block source is not SQLite text")
        parsed = parse_source(source)
        units = [] if parsed.body_only else parsed.units
        ast = [node for unit in parsed.units for node in unit.body]
        refs.collect(parsed)
    except (STParseError, ImportError) as error:
        refs.reasons.append(f"ST frontend: {error}")
        ast = []
    state = (AnalysisState("partial", tuple(dict.fromkeys(refs.reasons)))
             if refs.reasons else AnalysisState())
    return dict(ast=ast, units=units, parsed=parsed, references=refs.references, analysis_state=state, backend=BACKEND)


def matches_st_fb_bodies(sources, declarations):
    """Compare the explicit ST bodies recovered from the selected project."""
    def normalize(text):
        return text.replace("\r\n", "\n").strip()

    bodies = {source["name"]: normalize("\n".join(block["source"] for block in source["blocks"]))
              for source in sources if source["language"] == "ST" and source.get("kind") == "FUNCTION_BLOCK"}
    return all(bodies.get(row["name"]) == normalize(row["st_text"]) for row in declarations)


def read_stdb(data, member, metadata, interfaces):
    with read_database(data, member) as db:
        blocks = []
        for key, pos, source in db.execute("SELECT id, pos, data FROM StBlocks ORDER BY pos, id"):
            if not isinstance(source, str):
                raise GX3FormatError(f"{member}: ST block {key} source is not SQLite text")
            guid = normalize_guid(key)
            blocks.append(dict(id=guid, row_id=key, pos=pos, source=source,
                               **parse_st(source, interfaces, cpu=metadata.get('cpu'))))
    names = pou_names(metadata, [block["id"] for block in blocks])
    name = names[0] if len(names) == 1 else member
    units = [unit for block in blocks for unit in block["units"]]
    if len(units) == 1:
        name, kind = units[0].name, units[0].kind.upper()
    elif name.upper() in interfaces:
        writes_name = any(ref["symbol"] == name.upper() and ref["access"] == "write"
                          for block in blocks for ref in block["references"])
        kind = "FUNCTION" if writes_name else "FUNCTION_BLOCK"
    elif names:
        kind = "PROGRAM"
    else:
        kind = "unknown"
    states = [block["analysis_state"] for block in blocks]
    if kind == "unknown":
        states.append(AnalysisState("partial", ("ST POU kind is not established by source or link metadata",)))
    return dict(member=member, language="ST", name=name, kind=kind, blocks=blocks,
                analysis_state=project_coverage(states), compile_state="unconfirmed_offline")
