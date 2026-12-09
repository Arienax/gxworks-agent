# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Decode ST bodies using the shared tree-sitter frontend."""
import re

from plc.st_frontend import BACKEND, GX3_TYPED_DEVICE, Node, STParseError, parse_source
from plc.st_semantics import literal_value

from .container import read_database
from .metadata import normalize_guid, pou_names
from .models import AnalysisState, GX3FormatError, project_coverage

_SYMBOL = re.compile(r"(?:%[A-Z]+)?[A-Z_][A-Z0-9_]*(?:\.[A-Z0-9_][A-Z0-9_]*)*")


def st_interfaces(labels):
    groups = labels.get("groups", {})
    interfaces = {}
    for group in groups.values():
        if group["scope"] not in {"function", "function_block"}:
            continue
        params = {row["name"].upper(): row["class"] for row in group["rows"] if row["class"]}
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


class _References:
    def __init__(self, interfaces):
        self.interfaces = interfaces
        self.references = []
        self.reasons = []
        self.guards = ()

    def add(self, node, symbol, access):
        self.references.append(dict(
            symbol=symbol, access=access, line=node.span.line, column=node.span.column,
            guards=self.guards,
        ))

    def visit(self, node, access="read"):
        if node is None:
            return
        if not isinstance(node, Node):
            if isinstance(node, (tuple, list)):
                for part in node:
                    self.visit(part, access)
            return
        kind, *fields = node
        if fields and isinstance(fields[-1], int):
            fields.pop()  # Expression tuples include their source offset.
        if kind == "atom":
            symbol = fields[0]
            device = GX3_TYPED_DEVICE.fullmatch(symbol)
            if device:
                self.add(node, device[1], access)
            elif _SYMBOL.fullmatch(symbol) and literal_value(symbol) is None:
                self.add(node, symbol, access)
        elif kind == "index":
            base, indices = fields
            self.visit(base, access)
            self.visit(indices)
        elif kind == "member":
            base, _ = fields
            self.visit(base, access)
            self.reasons.append("ST access to an indexed structure member is only resolved to its base")
        elif kind == "assign":
            start = len(self.references)
            self.visit(fields[1])
            inputs = tuple(dict.fromkeys(ref["symbol"] for ref in self.references[start:]
                                       if ref["access"] in {"read", "read_write"}))
            start = len(self.references)
            self.visit(fields[0], "write")
            for ref in self.references[start:]:
                if ref["access"] == "write":
                    ref["inputs"] = inputs
        elif kind in {"binary", "unary"}:
            self.visit(fields[1:])
        elif kind == "call":
            self.call(node, *fields)
        elif kind == "if":
            self.if_statement(*fields)
        elif kind == "for":
            self.visit(fields[0], "read_write")
            self.visit(fields[1:])
        elif kind in {"while", "repeat", "case"}:
            self.visit(fields)
            self.reasons.append(f"ST {kind.upper()} execution conditions are not resolved")
        else:
            self.visit(fields, access)

    def if_statement(self, arms, otherwise):
        outer = self.guards
        rejected = ()
        for condition, body in arms:
            self.guards = outer + rejected
            self.visit(condition)
            self.guards += ((True, condition),)
            self.visit(body)
            rejected += ((False, condition),)
        self.guards = outer + rejected
        self.visit(otherwise)
        self.guards = outer

    def call(self, node, name, args):
        parameters = self.interfaces.get(name)
        self.add(node, name, "call")
        outputs = {"VAR_OUTPUT": "write", "VAR_IN_OUT": "read_write", "VAR_INPUT": "read"}
        for index, arg in enumerate(args):
            if arg.kind == "named":
                _, formal, operator, value, _ = arg
                role = outputs.get((parameters or {}).get(formal))
                if operator == "=>":
                    role = "write"
                elif formal == "EN":
                    role = "read"
            else:
                value = arg
                if name == "OUT_T":  # FX5U sample includes explicit TC coil destination.
                    role = "write" if index == len(args) - 2 else "read"
                elif parameters is not None and all(cls == "VAR_INPUT" for cls in parameters.values()):
                    role = "read"
                else:
                    role = None
            if role is None:
                self.reasons.append(f"ST call parameter direction is unresolved for {name}")
            self.visit(value, role or "unknown")


def parse_st(source, interfaces=None):
    refs = _References(interfaces or {})
    units = []
    try:
        if not isinstance(source, str):
            raise STParseError("ST block source is not SQLite text")
        parsed = parse_source(source)
        units = [] if parsed.body_only else parsed.units
        ast = [node for unit in parsed.units for node in unit.body]
        refs.visit(ast)
    except (STParseError, ImportError) as error:
        refs.reasons.append(f"ST frontend: {error}")
        ast = []
    state = (AnalysisState("partial", tuple(dict.fromkeys(refs.reasons)))
             if refs.reasons else AnalysisState())
    return dict(ast=ast, units=units, references=refs.references, analysis_state=state, backend=BACKEND)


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
            blocks.append(dict(id=guid, row_id=key, pos=pos, source=source, **parse_st(source, interfaces)))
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
