# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Decode GX Works3 worksheet geometry, retaining the original SQLite image."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re
from xml.etree import ElementTree as ET

from .container import read_database
from .models import AnalysisState, GX3FormatError


_VARIABLES = {"inVariable", "outVariable", "inOutVariable", "contact", "coil"}
_CANVASES = {"LD", "FBD"}
_NODE_KINDS = _VARIABLES | {"leftPowerRail", "block", "comment"}
_IMPLICIT_PORTS = {
    "inVariable": ("output",), "outVariable": ("input",),
    "inOutVariable": ("input", "output"), "contact": ("input", "output"), "coil": ("input",),
}
_NODE_FIELDS = {"localId", "width", "height", "executionOrderId"}
_XML_FIELDS = {
    **dict.fromkeys(("body", "LD", "FBD", "addData", "inputVariables", "outputVariables",
                     "inOutVariables", "parameterInformations", "expression", "content", "version"), set()),
    **dict.fromkeys(_NODE_KINDS, _NODE_FIELDS),
    "block": _NODE_FIELDS | {"typeName", "instanceName"},
    "contact": _NODE_FIELDS | {"negated", "edge"},
    "coil": _NODE_FIELDS | {"negated", "edge", "storage"},
    "position": {"x", "y"},
    "relPosition": {"x", "y"},
    "variable": {"formalParameter", "hidden"},
    "connectionPointIn": set(),
    "connectionPointOut": {"formalParameter"},
    "connection": {"refLocalId", "formalParameter"},
    "data": {"name", "handleUnknown"},
    "linkInformation": {"executionOrder", "localId"},
    "parameterInformation": {"executionOrder", "localId", "formalParameter", "negatable"},
    "connectionInformation": {"useAutoConnector", "useUserConnector", "invisible", "wasExplicitFeedback"},
    "docInformation": {"gridActive", "showExecNumber"},
    "multilineOptions": {"maximumContactWidth", "minimumContactWidth", "maximumContactLines", "contactEllipse",
                         "maximumInstanceNameWidth", "maximumInstanceNameLines", "instanceNameEllipse",
                         "maximumVariableWidth", "variableEllipse"},
    "generalInformation": {"groupId"},
    "blockInformation": {"canEditLabel", "extensible"},
    "commentInformation": {"autoSize", "zindex"},
}
_EXTENSIONS = {"linkInformation", "parameterInformations", "connectionInformation", "docInformation",
               "generalInformation", "blockInformation", "commentInformation"}
_LABEL_REFERENCE = re.compile(r"(?:^|:)_lid/([0-9]+)/(-?[0-9]+)(?=[:/!]|$)")


@dataclass(frozen=True)
class FBDDatabase:
    """The storage image backs a read-only projection of the worksheet records."""
    image: bytes
    schema: tuple[dict, ...]
    worksheets: tuple[dict, ...]
    extra_columns: tuple[str, ...]


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _children(element, name):
    return (child for child in element if _tag(child) == name)


def _child(element, name):
    return next(_children(element, name), None)


def _integer(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _point(element):
    if element is not None:
        x, y = _integer(element.get("x")), _integer(element.get("y"))
        if x is not None and y is not None:
            return x, y
    return None


def _record(element):
    return dict(tag=_tag(element), attributes=dict(element.attrib), text=element.text,
                children=[_record(child) for child in element])


def _extensions(element):
    return [dict(attributes=dict(wrapper.attrib), records=[_record(child) for child in wrapper])
            for added in _children(element, "addData") for wrapper in _children(added, "data")]


def _unknown_records(element, path=()):
    tag = _tag(element)
    fields = _XML_FIELDS.get(tag)
    if fields is None or (tag == "data" and element.get("name") not in _EXTENSIONS):
        yield dict(path=path, tag=tag, xml=ET.tostring(element, encoding="unicode"))
        return
    unknown_attributes = element.attrib.keys() - fields
    if unknown_attributes:
        yield dict(path=path, tag=tag, attributes={key: element.attrib[key] for key in sorted(unknown_attributes)})
    # Native comment contents are an XHTML fragment. Keep the fragment intact.
    if tag != "content":
        for index, child in enumerate(element):
            yield from _unknown_records(child, (*path, index))


def _port(element, direction, formal, node, variable=None, group=None):
    relative = _point(_child(element, "relPosition"))
    origin = node["position"]
    anchor = tuple(a + b for a, b in zip(origin, relative)) if origin and relative else None
    return dict(direction=direction, formal_parameter=element.get("formalParameter", formal),
                relative_position=relative, anchor=anchor, anchor_source="relPosition" if anchor else None,
                attributes=dict(element.attrib), declaration_group=group,
                declaration_attributes=dict(variable.attrib) if variable is not None else {},
                extensions=_extensions(element))


def _node(element, canvas_index):
    key, kind = element.get("localId"), _tag(element)
    position, content = _child(element, "position"), _child(element, "content")
    node = dict(local_id=key, kind=kind, canvas_index=canvas_index, attributes=dict(element.attrib),
                position=_point(position), width=_integer(element.get("width")), height=_integer(element.get("height")),
                execution_order=_integer(element.get("executionOrderId")), type_name=element.get("typeName"),
                instance_name=element.get("instanceName"), extensions=_extensions(element), ports=[])
    if kind in _VARIABLES:
        symbol = next((child.text.strip() for child in element
                       if _tag(child) in {"expression", "variable"} and child.text and child.text.strip()), None)
        if symbol:
            node["symbol"] = symbol
    if kind in {"contact", "coil"}:
        node["negated"] = element.get("negated") in {"true", "1"}
        node["edge"] = element.get("edge")
    if kind == "coil":
        node["storage"] = element.get("storage")
    if kind == "block":
        node["parameters"] = [
            dict(id=record["attributes"].get("localId"),
                 name=record["attributes"].get("formalParameter"),
                 execution_order=_integer(record["attributes"].get("executionOrder")),
                 attributes=record["attributes"])
            for extension in node["extensions"] for group in extension["records"]
            if group["tag"] == "parameterInformations"
            for record in group["children"] if record["tag"] == "parameterInformation"
        ]
    if content is not None:
        node["content"] = dict(text="".join(content.itertext()), xml=ET.tostring(content, encoding="unicode"))

    candidates = [(element, None, None)]
    for group in ("inputVariables", "inOutVariables", "outputVariables"):
        declarations = _child(element, group)
        if declarations is not None:
            candidates.extend((variable, variable, group) for variable in _children(declarations, "variable"))
    connections = []
    for parent, variable, group in candidates:
        formal = variable.get("formalParameter") if variable is not None else None
        for point in parent:
            direction = {"connectionPointIn": "input", "connectionPointOut": "output"}.get(_tag(point))
            if direction:
                index = len(node["ports"])
                node["ports"].append(_port(point, direction, formal, node, variable, group))
                connections.extend((index, link) for link in _children(point, "connection"))

    for direction in _IMPLICIT_PORTS.get(kind, ()):
        port = next((port for port in node["ports"] if port["direction"] == direction), None)
        if port is None:
            port = dict(direction=direction, formal_parameter=None, relative_position=None, anchor=None,
                        anchor_source=None, attributes={}, declaration_group=None, declaration_attributes={},
                        extensions=[], implicit=True)
            node["ports"].append(port)
        # Native contact/coil/operand boxes 4 units tall use their side midpoint.
        if port["anchor"] is None and node["position"] and node["height"] == 4 and node["width"] is not None:
            x, y = node["position"]
            port["anchor"] = (x + (node["width"] if direction == "output" else 0), y + 2)
            port["anchor_source"] = "box_side_midpoint"
    return node, connections


def _source_index(node, formal):
    outputs = [(i, p["formal_parameter"]) for i, p in enumerate(node["ports"]) if p["direction"] == "output"]
    matches = [i for i, name in outputs if name == formal]
    return matches[0] if len(matches) == 1 else None


def _canvas_graph(canvas, index):
    elements = [element for element in canvas if element.get("localId")]
    counts = Counter(element.get("localId") for element in elements)
    decoded = [_node(element, index) for element in elements]
    unique = {node["local_id"]: node for node, _ in decoded if counts[node["local_id"]] == 1}
    edges, unresolved, wires = [], [], []
    for node, connections in decoded:
        target = node["local_id"]
        for port_index, connection in connections:
            port = node["ports"][port_index]
            source, formal = connection.get("refLocalId"), connection.get("formalParameter")
            edge = dict(source=source, target=target, source_port=formal, target_port=port["formal_parameter"])
            resolved_ids = port["direction"] == "input" and source in unique and target in unique
            (edges if resolved_ids else unresolved).append(edge)
            source_index = _source_index(unique[source], formal) if resolved_ids else None
            positions = [_point(child) for child in _children(connection, "position")]
            source_anchor = unique[source]["ports"][source_index]["anchor"] if source_index is not None else None
            wires.append(dict(edge, canvas_index=index, target_port_index=port_index, source_port_index=source_index,
                              target_anchor=port["anchor"], source_anchor=source_anchor, positions=positions,
                              attributes=dict(connection.attrib), extensions=_extensions(connection),
                              resolved=resolved_ids and source_index is not None))
    return dict(nodes=[node for node, _ in decoded], edges=edges, unresolved_edges=unresolved, wires=wires,
                duplicate_ids=sorted(key for key, count in counts.items() if count > 1))


def _worksheet(root, xml, key, storage):
    canvases = [root] if _tag(root) in _CANVASES else [child for child in root if _tag(child) in _CANVASES]
    graphs = [_canvas_graph(canvas, i) for i, canvas in enumerate(canvases)]
    graph = {key: [item for section in graphs for item in section[key]]
             for key in ("nodes", "edges", "unresolved_edges", "wires", "duplicate_ids")}
    objects = []
    for canvas in canvases:
        for element in canvas:
            kind = _tag(element)
            if kind in {"inOutVariable", "contact", "coil", "block"}:
                position = _child(element, "position")
                objects.append(dict(kind=kind, attributes=dict(element.attrib),
                                    position=dict(position.attrib) if position is not None else None,
                                    fields={_tag(child): child.text for child in element
                                            if _tag(child) in {"expression", "variable"}}))
    unknown = list(_unknown_records(root))
    for index, canvas in enumerate(canvases):
        for ordinal, node in enumerate(canvas):
            if _tag(node) in _NODE_KINDS and not node.get("localId"):
                unknown.append(dict(canvas_index=index, ordinal=ordinal, reason="missing localId",
                                    xml=ET.tostring(node, encoding="unicode")))
    return dict(id=key, xml=xml, storage=storage, objects=objects, canvases=[_tag(c) for c in canvases],
                document_extensions=_extensions(root), unknown_records=unknown, **graph)


def deserialize_fbddb(data, member):
    """Read rows and schema without SQLite or XML normalization of the carrier."""
    worksheets = []
    with read_database(data, member) as db:
        schema = tuple(dict(row) for row in db.execute(
            "SELECT type, name, tbl_name, rootpage, sql FROM sqlite_schema ORDER BY type, name"))
        extra = tuple(row["name"] for row in db.execute("PRAGMA table_xinfo(worksheet)")
                      if row["name"] not in {"id", "data"})
        for key, payload, storage in db.execute("SELECT id, data, typeof(data) FROM worksheet ORDER BY id"):
            try:
                xml = payload.decode("utf-16-le").removeprefix("\ufeff") if isinstance(payload, bytes) else payload
                worksheets.append(_worksheet(ET.fromstring(xml), xml, key, storage))
            except (ET.ParseError, UnicodeError, TypeError, RecursionError) as error:
                raise GX3FormatError(f"{member}: unreadable worksheet {key}: {error}") from error
    return FBDDatabase(data, schema, tuple(worksheets), extra)


def serialize_fbddb_unchanged(database: FBDDatabase) -> bytes:
    """Serialize the original image at the same byte offsets, including opaque pages."""
    return database.image


def _mil_label_refs(data, member):
    refs = defaultdict(set)
    with read_database(data, member) as db:
        for key, text in db.execute("SELECT id, data FROM MIL WHERE ConvTarget=1 AND typeof(data)='text'"):
            refs[key].update((group, int(row)) for group, row in _LABEL_REFERENCE.findall(text))
    return refs


def _bind_labels(worksheet, references, labels, instances):
    for node in worksheet["nodes"]:
        symbol = node.get("instance_name") or node.get("symbol")
        if not symbol:
            continue
        matches = [labels[key] for key in references if key in labels
                   and (labels[key]["name"] or "").casefold() == symbol.casefold()]
        if len(matches) != 1:
            continue
        row = matches[0]
        key = row["LabelID"], row["RowID"]
        node["label"] = dict(id=key[0], row=key[1], name=row["name"], type=row["type"],
                             declaration_class=row["class"], related_labels=row["related_labels"],
                             source="worksheet_mil")
        if node["instance_name"] and (row["type"] or "").casefold() == (node["type_name"] or "").casefold():
            members = instances.get(key, [])
            node["fb_instance"] = dict(name=row["name"], type=row["type"], label_id=key[0], row=key[1],
                                       members=members)
            for port in node["ports"]:
                formal = port["formal_parameter"]
                pin_rows = [labels[label_key] for label_key in {(r["LabelID"], r["RowID"]) for r in members}
                            if label_key[0] in row["related_labels"] and label_key in labels
                            and labels[label_key]["name"] == formal]
                if len(pin_rows) == 1:
                    pin = pin_rows[0]
                    port["label"] = dict(id=pin["LabelID"], row=pin["RowID"], type=pin["type"])


def read_fbddb(data, member, *, mil_data=None, label_rows=None, instance_rows=()):
    database = deserialize_fbddb(data, member)
    worksheets = list(database.worksheets)
    reasons = ["FBD variable effects are not decoded"]
    if mil_data is not None and label_rows:
        mil_member = member[:-len("_FBDDB.db")] + "_MilDB.db"
        try:
            refs = _mil_label_refs(mil_data, mil_member)
        except GX3FormatError as error:
            reasons.append(str(error))
        else:
            instances = defaultdict(list)
            for row in instance_rows:
                instances[(row["RootLabelID"], row["RootRowID"])].append(row)
            for sheet in worksheets:
                _bind_labels(sheet, refs[sheet["id"]], label_rows, instances)
    if any(sheet["unresolved_edges"] or sheet["duplicate_ids"] or
           any(not wire["resolved"] for wire in sheet["wires"]) for sheet in worksheets):
        reasons.append("FBD worksheet includes unresolved connection references")
    opaque_schema = [item for item in database.schema if item["name"] not in {"worksheet", "sqlite_autoindex_worksheet_1"}]
    if opaque_schema or database.extra_columns or any(s["unknown_records"] for s in worksheets):
        reasons.append("FBD has opaque records preserved in the source image")
    return dict(member=member, name=member, language="FBD", worksheets=worksheets,
                database_schema=list(database.schema), opaque_schema=opaque_schema,
                extra_worksheet_columns=list(database.extra_columns),
                analysis_state=AnalysisState("partial", tuple(reasons)), compile_state="unconfirmed_offline")
