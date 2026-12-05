# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Expose FBD worksheet XML and witnessed object metadata."""
from collections import Counter
from xml.etree import ElementTree as ET

from .container import read_database
from .models import AnalysisState, GX3FormatError


_VARIABLES = {"inVariable", "outVariable", "inOutVariable", "contact", "coil"}


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _worksheet_graph(root):
    elements = [element for element in root.iter() if element.get("localId")]
    counts = Counter(element.get("localId") for element in elements)
    unique = {key for key, count in counts.items() if count == 1}
    nodes, edges, unresolved = [], [], []
    for element in elements:
        key = element.get("localId")
        kind = _tag(element)
        symbol = next((child.text.strip() for child in element
                       if _tag(child) in {"expression", "variable"} and child.text and child.text.strip()), None)
        node = dict(local_id=key, kind=kind, attributes=dict(element.attrib), ports=[])
        if kind in _VARIABLES and symbol:
            node["symbol"] = symbol
        nodes.append(node)
        pending = [(child, None) for child in reversed(list(element))]
        while pending:
            child, formal = pending.pop()
            if child.get("localId"):
                continue
            formal = child.get("formalParameter", formal)
            tag = _tag(child)
            if tag not in {"connectionPointIn", "connectionPointOut"}:
                pending.extend((item, formal) for item in reversed(list(child)))
                continue
            direction = "input" if tag == "connectionPointIn" else "output"
            node["ports"].append(dict(direction=direction, formal_parameter=formal))
            for connection in child:
                if _tag(connection) != "connection":
                    continue
                source = connection.get("refLocalId")
                edge = dict(source=source, target=key, source_port=connection.get("formalParameter"),
                            target_port=formal)
                if direction == "input" and source in unique and key in unique:
                    edges.append(edge)
                else:
                    unresolved.append(edge)
    return dict(nodes=nodes, edges=edges, unresolved_edges=unresolved,
                duplicate_ids=sorted(key for key, count in counts.items() if count > 1))


def read_fbddb(data, member):
    worksheets = []
    with read_database(data, member) as db:
        for key, payload in db.execute("SELECT id, data FROM worksheet ORDER BY id"):
            try:
                xml = payload.decode("utf-16le").lstrip("\ufeff") if isinstance(payload, bytes) else payload
                root = ET.fromstring(xml)
            except (ET.ParseError, UnicodeError, TypeError) as error:
                raise GX3FormatError(f"{member}: unreadable worksheet {key}: {error}") from error
            objects = []
            for element in root.iter():
                kind = element.tag.rsplit("}", 1)[-1]
                if kind in {"inOutVariable", "contact", "coil", "block"}:
                    position = next((dict(child.attrib) for child in element
                                     if child.tag.rsplit("}", 1)[-1] == "position"), None)
                    objects.append(dict(kind=kind, attributes=dict(element.attrib), position=position, fields={
                        child.tag.rsplit("}", 1)[-1]: child.text for child in element
                        if child.tag.rsplit("}", 1)[-1] in {"expression", "variable"}
                    }))
            worksheets.append(dict(id=key, xml=xml, objects=objects, **_worksheet_graph(root)))
    reasons = ["FBD execution order and variable effects are not decoded"]
    if any(sheet["unresolved_edges"] or sheet["duplicate_ids"] for sheet in worksheets):
        reasons.append("FBD worksheet includes unresolved connection references")
    return dict(member=member, name=member, language="FBD", worksheets=worksheets,
                analysis_state=AnalysisState("partial", tuple(reasons)),
                compile_state="unconfirmed_offline")
