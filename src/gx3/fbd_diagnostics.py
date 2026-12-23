# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Render native FBD/LD positions and paths in a diagnostic SVG."""
import argparse
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from .offline_project import _public, read_gx3_project


def _svg(parent, tag, **attributes):
    return ET.SubElement(parent, tag, {key.rstrip("_").replace("_", "-"): str(value)
                                       for key, value in attributes.items()})


def _symbol(group, node, x, y, width, height):
    kind = node["kind"]
    cx, cy = x + width / 2, y + height / 2
    if kind == "leftPowerRail":
        _svg(group, "path", d=f"M{x},{y} v{height} M{x},{cy} H{x+width}", class_="wire")
    elif kind in {"contact", "coil"}:
        left, right = cx - .65, cx + .65
        _svg(group, "path", d=f"M{x},{cy} H{left} M{right},{cy} H{x+width}", class_="wire")
        if kind == "contact":
            _svg(group, "path", d=f"M{left},{cy-1} v2 M{right},{cy-1} v2", class_="wire")
        else:
            _svg(group, "path", d=f"M{left},{cy-1} q-1,1 0,2 M{right},{cy-1} q1,1 0,2", class_="wire")
        marker = {"set": "S", "reset": "R"}.get(node.get("storage"), "")
        marker = {"rising": "↑", "falling": "↓"}.get(node.get("edge"), marker)
        if marker:
            _svg(group, "text", x=cx, y=cy+.32, text_anchor="middle", class_="marker").text = marker
        if node.get("negated"):
            _svg(group, "path", d=f"M{left-.25},{cy+1} L{right+.25},{cy-1}", class_="wire")
    else:
        _svg(group, "rect", x=x, y=y, width=width, height=height, class_="node")
    text = node.get("symbol") or node["type_name"] or node.get("content", {}).get("text") or ""
    if text:
        label_y = y + (.8 if kind in {"contact", "coil"} else 1.4)
        _svg(group, "text", x=cx, y=label_y, text_anchor="middle").text = text.splitlines()[0]
    if node["instance_name"]:
        _svg(group, "text", x=cx, y=y-.45, text_anchor="middle").text = node["instance_name"]


def render_fbd_svg(worksheet, *, canvas_index=0):
    """Draw stored paths in their original coordinates, including unresolved paths."""
    nodes = [node for node in worksheet["nodes"] if node["canvas_index"] == canvas_index and node["position"]]
    wires = [wire for wire in worksheet["wires"] if wire["canvas_index"] == canvas_index]
    bounds = [p for wire in wires for p in wire["positions"] if p is not None]
    for node in nodes:
        x, y = node["position"]
        bounds.extend(((x, y), (x + (node["width"] or 0), y + (node["height"] or 0))))
    x0, y0 = (min((p[i] for p in bounds), default=0) - 3 for i in (0, 1))
    width, height = (max((p[i] for p in bounds), default=0) - offset + 3
                     for i, offset in enumerate((x0, y0)))
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox=f"{x0} {y0} {width} {height}",
                      width=str(width*8), height=str(height*8), role="img")
    _svg(root, "title").text = f"GX Works3 FBD/LD · {worksheet['id']}"
    _svg(root, "style").text = (
        "text{font:1.35px Consolas,sans-serif;fill:#213349}.marker{font-size:.95px}"
        ".wire{fill:none;stroke:#58748e;stroke-width:.22}.unresolved{stroke:#a23022;stroke-dasharray:.6 .4}"
        ".node,.port{fill:#f4f8fc;stroke:#254a6e;stroke-width:.17}"
    )
    _svg(root, "rect", x=x0, y=y0, width=width, height=height, fill="white")
    for wire in wires:
        points = wire["positions"]
        if len(points) >= 2 and all(p is not None for p in points):
            _svg(root, "polyline", points=" ".join(f"{x},{y}" for x, y in points),
                 class_="wire" if wire["resolved"] else "wire unresolved",
                 data_source=wire["source"] or "", data_target=wire["target"])
    for node in nodes:
        x, y = node["position"]
        group = _svg(root, "g", data_local_id=node["local_id"], data_kind=node["kind"])
        _svg(group, "title").text = f'{node["kind"]} #{node["local_id"]}, order {node["execution_order"]}'
        _symbol(group, node, x, y, node["width"] or 0, node["height"] or 0)
        for port in node["ports"]:
            if port["anchor"] is not None:
                px, py = port["anchor"]
                _svg(group, "circle", cx=px, cy=py, r=.27, class_="port")
                if node["kind"] == "block" and port["formal_parameter"]:
                    inward = port["direction"] == "input"
                    _svg(group, "text", x=px+(.5 if inward else -.5), y=py+.45,
                         text_anchor="start" if inward else "end").text = port["formal_parameter"]
    return ET.tostring(root, encoding="unicode")


def export_fbd_diagnostics(source, output):
    project = read_gx3_project(source)
    sources = [item for item in project["sources"] if item["language"] == "FBD"]
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    receipt = dict(cpu=project["cpu"], sources=sources, svgs=[])
    for source_index, item in enumerate(sources, 1):
        for sheet_index, sheet in enumerate(item.get("worksheets", ()), 1):
            for canvas_index, _ in enumerate(sheet["canvases"]):
                name = f"fbd-{source_index}-{sheet_index}-{canvas_index + 1}.svg"
                (output / name).write_text(render_fbd_svg(sheet, canvas_index=canvas_index), encoding="utf-8")
                receipt["svgs"].append(dict(file=name, member=item["member"], worksheet=sheet["id"],
                                            canvas_index=canvas_index))
    (output / "fbddb.json").write_text(json.dumps(_public(receipt), indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export_fbd_diagnostics(args.project, args.output)


if __name__ == "__main__":
    main()
