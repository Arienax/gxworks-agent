# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Build the PLCopen document for a narrowly scoped GX Works3 import."""
from copy import deepcopy
from dataclasses import dataclass, replace
import re
from xml.etree import ElementTree as ET

from gx3.labels import (DECLARATION_PRIMITIVES as _PRIMITIVES, ST_LIBRARY_FB_TYPES, ST_LOCAL_NAME_CONFLICTS,
                        declaration_type, validate_declaration_name as _identifier, validate_initial_value)
from gx3.fbd_catalog import instance_types
from gx3.ld_mld import LadderFbCall, LadderFunCall, LadderMld, instruction_roots, structure_reference
from gx3.models import GX3ProtectionError
from gx3.native_support import DECLARATION_CPUS
from gxw.declarations import _type_parts
from plc.identifiers import gx3_name
from plc.st_frontend import STParseError, parse_body
from plc.st_source_edits import nodes as st_nodes
from plc.target_identity import gx3_native_menu_alias
from plc.validation import parse_device_reference

_PLCOPEN = "http://www.plcopen.org/xml/tc6_0201"
_MITSUBISHI = "http://www.mitsubishielectric.com/xml/"
_XHTML = "http://www.w3.org/1999/xhtml"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_CLASSES = {"VAR": "localVars", "VAR_INPUT": "inputVars", "VAR_OUTPUT": "outputVars", "VAR_IN_OUT": "inOutVars"}
_POU_TYPES = {"program": "program", "function_block": "functionBlock", "function": "function"}
_LOCAL_CLASSES = {"program": {"VAR"}, "function": {"VAR", "VAR_INPUT"},
                  "function_block": {"VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT"}}
_LD_FB_CLASSES = {"VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT"}
_LD_FB_SCALARS = {"BOOL", "INT", "DINT", "REAL"}
_LD_TYPED_CPUS = {"R04ENCPU", "FX5U"}
_PIN_MOVE = {"INT": "MOV", "WORD": "MOV", "DINT": "DMOV", "DWORD": "DMOV", "REAL": "EMOV"}
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

ET.register_namespace("", _PLCOPEN)


def _tag(name):
    return f"{{{_PLCOPEN}}}{name}"


def _add(parent, tag, **attributes):
    return ET.SubElement(parent, _tag(tag), attributes)


def _data(parent, tag, **attributes):
    metadata = parent.find(_tag("addData"))
    if metadata is None:
        metadata = _add(parent, "addData")
    wrapper = _add(metadata, "data", name=_MITSUBISHI + tag, handleUnknown="implementation")
    return _add(wrapper, tag, **attributes)


def _append_variable(parent, row):
    children = list(parent)
    before = next((i for i, child in enumerate(children) if child.tag in
                   {_tag("addData"), _tag("documentation")}), len(children))
    parent.insert(before, row)


def _by_name(parent, tag):
    return {node.get("name", "").casefold(): node for node in parent.findall(_tag(tag))}


def _require_function_input(spec):
    if not any(row.get("class") == "VAR_INPUT" for row in spec.get("local_labels") or ()):
        raise ValueError(f"GX Works3 Function {spec['name']!r} requires at least one VAR_INPUT. "
                         "Declare an input in local_labels before calling the function.")


def _check_st_fb_input_names(cpu, spec):
    if cpu != "FX5U" or spec["pou_type"] != "function_block":
        return
    for row in spec.get("local_labels") or ():
        if row.get("class") == "VAR_INPUT" and str(row.get("name", "")).upper() == "STOP":
            language = "LD" if spec.get("language") == "ladder" else "ST"
            raise ValueError(f"FX5U {language} function block input 'Stop' conflicts with native mnemonic STOP. "
                             "Use a descriptive name such as 'bStopRequest'.")


def preflight_declarations(cpu, *, structs=(), global_labels=(), local_labels=(), new_pous=()):
    """Check submitted names and required FUN inputs before native editing."""
    for spec in (*structs, *new_pous):
        _identifier(spec["name"], cpu)
    for rows in (global_labels, *(spec["fields"] for spec in structs),
                 *(group["declarations"] for group in local_labels),
                 *(pou.get("local_labels") or () for pou in new_pous)):
        for spec in rows:
            _identifier(spec.get("name"), cpu)
    for spec in new_pous:
        _check_st_fb_input_names(cpu, spec)
        if spec.get("language") == "ladder":
            ladder_fb_body(spec, cpu)
        elif spec.get("language", "st") != "st" or "rungs" in spec or "st_text" not in spec:
            raise ValueError("The POU body must match its declared language. LD FBs require rungs and local_labels.")
        if spec["pou_type"] == "function":
            _require_function_input(spec)


def preflight_st_declarations(cpu, context, *, structs=(), global_labels=(), local_labels=(), new_pous=()):
    """Use the import writer's type, initializer, class and address rules for draft labels."""
    preflight_declarations(cpu, structs=structs, global_labels=global_labels, local_labels=local_labels, new_pous=new_pous)
    if cpu not in DECLARATION_CPUS:
        raise ValueError(f"Declaration import is unavailable for {cpu}.")
    owners = {p["name"].casefold(): p["kind"] for p in context.get("pous", ())}
    structures = {p["name"].casefold(): p["name"] for p in context.get("structures", ())}
    known = {**ST_LIBRARY_FB_TYPES, **structures}
    known.update({key: key for key, kind in owners.items() if kind == "function_block"})
    fresh = "pous" not in context
    if fresh:
        owners["progpou"] = "program"
    for spec in (*structs, *new_pous):
        key = spec["name"].casefold()
        if key in known or key in owners:
            raise ValueError(f"Structure or POU already exists: {spec['name']}.")
        if "fields" in spec:
            _rows(ET.Element(_tag("struct")), spec["fields"], cpu=cpu, type_names=known)
            structures[key] = known[key] = spec["name"]
        else:
            owners[key] = spec["pou_type"]
            if spec["pou_type"] == "function_block":
                known[key] = spec["name"]
    _rows(ET.Element(_tag("globalVars")), global_labels, cpu=cpu, type_names=known, allow_device=True)
    targets = set()
    for index, group in enumerate(local_labels):
        name = group["pou"]
        key = name.casefold()
        field = f"local_labels[{index}].pou"
        if key in targets:
            raise ValueError(f"{field} 重复。请将同一 POU 的声明合并至一组 declarations。")
        if any(p["name"].casefold() == key for p in new_pous):
            raise ValueError(f"{field} 指向新增 POU。请将该组声明放入对应的 new_pous[].local_labels。")
        if fresh and key != "progpou":
            raise ValueError(f"{field} 应填 ProgPou。新工程主程序名固定，额外 POU 在 new_pous 内声明。")
        targets.add(key)
        kind = owners.get(key)
        if kind:
            _check_st_fb_input_names(cpu, dict(pou_type=kind, local_labels=group["declarations"]))
        _local_rows(ET.Element(_tag("pou"), name=name), group["declarations"], cpu, known,
                    _LOCAL_CLASSES[kind] if kind else set(_CLASSES))
    for spec in new_pous:
        kind = spec["pou_type"]
        if kind == "function" and str(spec.get("return_type")).upper() not in _PRIMITIVES:
            raise ValueError(f"{spec['name']} needs a primitive return_type.")
        if kind != "function" and "return_type" in spec:
            raise ValueError("Only a function has a return_type.")
        pou = ET.Element(_tag("pou"), name=spec["name"])
        if spec.get("language") == "ladder":
            _ld_fb_locals(pou, spec, cpu, structures)
        else:
            _local_rows(pou, spec.get("local_labels", ()), cpu, known, _LOCAL_CLASSES[kind])


def _text(value, label, limit):
    if not isinstance(value, str) or len(value) > limit or _XML_INVALID.search(value):
        raise ValueError(f"Invalid {label} text.")
    return value


def _check_bounds(bounds):
    if not 1 <= len(bounds) <= 3 or any(not -32768 <= low <= high <= 32767 for low, high in bounds):
        raise ValueError("Use one to three dimensions with ordered signed 16-bit array bounds.")


def _data_type(text, type_names):
    raw = _text(text, "data type", 180).strip()
    text, bounds = _type_parts(raw)
    node = ET.Element(_tag("type"))
    parent = node
    if bounds:
        _check_bounds(bounds)
        group = _add(node, "array")
        for lower, upper in bounds:
            _add(group, "dimension", lower=str(lower), upper=str(upper))
        parent = _add(group, "baseType")
    if text.upper() == "STRING":
        size = re.search(r"STRING\s*\[\s*(\d+)\s*\]$", raw)
        if not size:
            raise ValueError("Declare the string length explicitly, e.g. STRING[16].")
        _add(parent, "string", length=str(int(size[1])))
    elif text.upper() in _PRIMITIVES:
        _add(parent, text.upper())
    elif text.casefold() in type_names:
        _add(parent, "derived", name=type_names[text.casefold()])
    else:
        raise ValueError(f"Unknown or unsupported GX Works3 XML declaration type {text!r}. "
                         f"Use {', '.join(sorted(_PRIMITIVES))}, STRING[n], TON, a declared structure or FB type.")
    return node


def _set_initial(row, value, data_type):
    old = row.find(_tag("initialValue"))
    if old is not None:
        row.remove(old)
    if value is None:
        return
    if type(value) is bool:
        value = "TRUE" if value else "FALSE"
    elif type(value) in (int, float):
        value = str(value)
    value = _text(value, "initial value", 128).strip()
    if not value or ";" in value or data_type.upper() not in _PRIMITIVES:
        raise ValueError("Provide a scalar initial value for a supported primitive type.")
    validate_initial_value(row.get("name"), data_type, value)
    index = list(row).index(row.find(_tag("type"))) + 1
    initial = ET.Element(_tag("initialValue"))
    _add(initial, "simpleValue", value=value)
    row.insert(index, initial)


def _set_comment(row, text):
    if text is not None:
        text = _text(text, "label comment", 1024)
    extension = row.find(f"./{{*}}addData/{{*}}data[@name='{_MITSUBISHI}variableComments']/{{*}}variableComments")
    if extension is None:
        if text is None:
            return
        extension = _data(row, "variableComments")
    index = "7"
    existing = extension.find(f"./{{*}}comment[@number='{index}']")
    if existing is not None:
        extension.remove(existing)
    if text:
        comment = _add(extension, "comment", number=index)
        ET.SubElement(comment, f"{{{_XHTML}}}html", {_SPACE: "preserve"}).text = text


def _set_device(row, value, cpu, data_type):
    if value is None:
        row.attrib.pop("address", None)
        return
    parsed = parse_device_reference(value, cpu)
    prefixes = {"M"} if data_type.upper() == "BOOL" else {"D"}
    if (parsed is None or parsed["bit"] is not None or parsed["prefix"] not in prefixes
            or data_type.upper() not in {"BOOL", "INT", "WORD", "DINT", "DWORD", "REAL"}):
        raise ValueError(f"Unsupported device assignment for {data_type}: {value!r}. "
                         "global_labels[].device 的 BOOL 绑定 M，数值标量 INT/WORD/DINT/DWORD/REAL 绑定 D。"
                         "X/Y 地址请在程序中直接引用。")
    row.set("address", parsed["text"])


def _variable(spec, *, parent, cpu, type_names, position, existing=None, allow_device=False):
    name = spec["name"]
    dtype = spec.get("data_type")
    node = _data_type(dtype, type_names)
    row = deepcopy(existing) if existing is not None else ET.Element(_tag("variable"), name=name)
    prior = row.find(_tag("type"))
    if prior is not None:
        if ET.tostring(prior) != ET.tostring(node) and "initial" not in spec:
            _set_initial(row, None, dtype)
        row.remove(prior)
    row.insert(0, node)
    if existing is None:
        _data(row, "variableLineNumber", number=str(position))
    if "initial" in spec:
        _set_initial(row, spec["initial"], dtype)
    if "device" in spec:
        if not allow_device:
            raise ValueError("Device assignment is only supported for global labels.")
        _set_device(row, spec["device"], cpu, dtype)
    if "comment" in spec:
        _set_comment(row, spec["comment"])
    if existing is not None:
        index = list(parent).index(existing)
        parent.remove(existing)
        parent.insert(index, row)
    else:
        _append_variable(parent, row)


def _rows(parent, specs, *, cpu, type_names, allow_device=False):
    existing = _by_name(parent, "variable")
    seen = set()
    positions = [int(item.get("number")) for item in parent.findall(".//{*}variableLineNumber")]
    position = max(positions, default=0)
    for spec in specs:
        name = _identifier(spec.get("name"), cpu).casefold()
        if name in seen:
            raise ValueError(f"Duplicate label: {spec['name']}.")
        seen.add(name)
        position += name not in existing
        _variable(spec, parent=parent, cpu=cpu, type_names=type_names, position=position,
                  existing=existing.get(name), allow_device=allow_device)


def _local_rows(pou, specs, cpu, type_names, allowed):
    interface = pou.find(_tag("interface"))
    if interface is None:
        interface = ET.Element(_tag("interface"))
        pou.insert(0, interface)
    line = max((int(item.get("number")) for item in interface.findall(".//{*}variableLineNumber")), default=0)
    names = {var.get("name").casefold(): (group.tag, var) for group in interface
             for var in group.findall(_tag("variable"))}
    section_order = {name: i for i, name in enumerate(("returnType", "localVars", "tempVars",
                                                       "inputVars", "outputVars", "inOutVars"))}
    seen = set()
    for spec in specs:
        class_name = spec.get("class", "VAR")
        if class_name not in allowed:
            raise ValueError(f"{pou.get('name')} does not support importing {class_name} in this operation.")
        name = _identifier(spec.get("name"), cpu).casefold()
        if name.upper() in ST_LOCAL_NAME_CONFLICTS:
            suggestion = ST_LOCAL_NAME_CONFLICTS[name.upper()]
            raise ValueError(f"{pou.get('name')} 的局部标签 {spec['name']!r} 与 GX Works3 名称冲突。"
                             f"请改为 {suggestion} 等带前缀的名称，并同步修改正文中的引用。")
        if name in seen:
            raise ValueError(f"Duplicate local label: {spec['name']}.")
        seen.add(name)
        section = _CLASSES[class_name]
        parent = interface.find(_tag(section))
        if parent is None:
            parent = ET.Element(_tag(section))
            position = next((i for i, child in enumerate(interface)
                             if section_order.get(child.tag.rsplit("}", 1)[-1], len(section_order))
                             > section_order[section]), len(interface))
            interface.insert(position, parent)
        previous_tag, previous = names.get(name, (parent.tag, None))
        if previous_tag != parent.tag:
            raise ValueError(f"Cannot change the declaration class of {spec['name']}.")
        line += previous is None
        _variable(spec, parent=parent, cpu=cpu, type_names=type_names, position=line, existing=previous)


def _ld_fb_label_error(spec, row, reason):
    return ValueError(f"LD FB {spec['name']}.{row['name']} ({row.get('class', 'VAR')} {row.get('data_type')}) "
                      f"{reason}")


def _ld_fb_locals(pou, spec, cpu, structures):
    # A derived XML type can also name a project or library FB. LD FB declarations
    # resolve against the structure table, never the combined ST type namespace.
    for row in spec["local_labels"]:
        dtype, _ = _type_parts(row["data_type"])
        if dtype.upper() not in _LD_FB_SCALARS and dtype.casefold() not in structures:
            raise _ld_fb_label_error(spec, row, "requires a declared structure type.")
    _local_rows(pou, spec["local_labels"], cpu, structures, _LD_FB_CLASSES)


def ladder_fb_body(spec, cpu):
    from gx3.ld_mld import plan_ladder_rungs

    if spec.get("pou_type") != "function_block":
        raise ValueError("LD new_pous requires function_block. Use ld_rungs to edit an existing LD Program. "
                         "Adding an LD Program or Function here is unavailable. Confirm any language change with the user.")
    if (set(spec) != {"name", "pou_type", "language", "local_labels", "rungs"}
            or spec["language"] != "ladder" or not isinstance(spec["local_labels"], list)
            or not spec["local_labels"] or not isinstance(spec["rungs"], list) or not spec["rungs"]):
        raise ValueError("A Ladder FB requires local_labels and nonempty rungs without st_text.")
    for row in spec["local_labels"]:
        try:
            dtype, bounds = _type_parts(row.get("data_type"))
            if bounds:
                _check_bounds(bounds)
        except ValueError as error:
            raise _ld_fb_label_error(spec, row, str(error)) from error
        # This pass precedes construction of the declaration namespace.
        structure = (cpu in _LD_TYPED_CPUS and gx3_name(dtype) and dtype.upper() not in _PRIMITIVES
                     and dtype.upper() != "STRING" and dtype.casefold() not in ST_LIBRARY_FB_TYPES)
        if (not structure and dtype.upper() not in _LD_FB_SCALARS
                or (bounds or row.get("class") == "VAR_IN_OUT") and cpu not in _LD_TYPED_CPUS
                or row.get("class", "VAR") not in _LD_FB_CLASSES
                or row["name"].upper() in {"EN", "ENO"}):
            raise _ld_fb_label_error(spec, row, "is invalid. Use BOOL, INT, DINT, REAL or a declared structure "
                                     "and arrays of these types with VAR_INPUT, VAR_OUTPUT, VAR or VAR_IN_OUT. "
                                     "Structures, arrays and VAR_IN_OUT require R04ENCPU/FX5U. EN/ENO are implicit.")
    report, lowered = plan_ladder_rungs(spec["rungs"], plc_model=cpu, force_mld=True)
    if report["error_count"]:
        raise ValueError(report["diagnostics"][0]["message"])
    if (not lowered or lowered.inline_blocks or not lowered.instructions or
            any(not isinstance(line, str) or line in {"END", "FEND"} for line in lowered.instructions)):
        raise ValueError("Expected ordinary LD FB rungs without Program terminators, calls or Inline ST.")
    return lowered.instructions


def _new_pou(target, spec, *, cpu, type_names, folders, structures):
    name = _identifier(spec["name"], cpu)
    kind = spec["pou_type"]
    if spec.get("language") == "ladder":
        lines = ladder_fb_body(spec, cpu)
        pou = _add(target, "pou", name=name, pouType="functionBlock")
        _ld_fb_locals(pou, spec, cpu, structures)
        body = _add(pou, "body")
        _add(body, "LD")
        mld = _data(body, "bodyMLD")
        for line in lines:
            _add(mld, "instruction", step="0", content=line)
        folder = folders.get("functionBlock", "FBFILE")
        _data(pou, "pouProperties", isEnEno="true", isMcMcr="false")
        _data(pou, "pouFolder", name=folder)
        return "functionBlock", folder
    if spec.get("language", "st") != "st" or kind not in _POU_TYPES or "rungs" in spec:
        raise ValueError("POU type, language and body do not match the new_pous contract.")
    text = _text(spec.get("st_text"), "ST body", 512000)
    if not text.strip():
        raise ValueError("A new ST POU requires an executable body.")
    try:
        parsed = parse_body(text, gx3=True)
    except (STParseError, RecursionError) as error:
        raise ValueError(f"{name} includes invalid ST: {error}") from error
    if parsed.declarations or parsed.types:
        raise ValueError("Use local_labels for declarations in a new POU.")
    if not parsed.body:
        raise ValueError("A new ST POU requires an executable body.")
    pou = _add(target, "pou", name=name, pouType=_POU_TYPES[kind])
    if kind == "function":
        _require_function_input(spec)
        dtype = spec.get("return_type")
        if not isinstance(dtype, str) or dtype.upper() not in _PRIMITIVES:
            raise ValueError(f"{name} needs a primitive return_type.")
        interface = _add(pou, "interface")
        _add(_add(interface, "returnType"), dtype.upper())
    elif "return_type" in spec:
        raise ValueError("Only a function has a return_type.")
    if spec.get("local_labels"):
        _check_st_fb_input_names(cpu, spec)
        _local_rows(pou, spec["local_labels"], cpu, type_names, _LOCAL_CLASSES[kind])
    body = _add(pou, "body")
    ET.SubElement(_add(body, "ST"), f"{{{_XHTML}}}html", {_SPACE: "preserve"}).text = text
    if kind != "program":
        folder_type = _POU_TYPES[kind]
        folder = folders.get(folder_type, "FBFILE" if kind == "function_block" else "FUNFILE")
        properties = {"isEnEno": "true", "isMcMcr": "false"} if kind == "function_block" else {"isEnEno": "false"}
        _data(pou, "pouProperties", **properties)
        _data(pou, "pouFolder", name=folder)
        return folder_type, folder
    return None


def _append_scan_pous(target, original, names):
    resources = [resource for resource in original.findall("./{*}instances/{*}configurations/{*}configuration/{*}resource")
                 if resource.get("name") == "MAIN"
                 and resource.find(".//{*}resourceExecutionType[@type='scan']") is not None]
    if len(resources) != 1:
        raise ValueError("Adding an ST Program requires the verified MAIN scan resource.")
    resource = deepcopy(resources[0])
    instances = resource.findall(_tag("pouInstance"))
    for name in names:
        if not instances:
            raise ValueError("Cannot infer the existing MAIN scan registration.")
        if name.casefold() in {row.get("name", "").casefold() for row in instances}:
            raise ValueError(f"Scan POU already exists: {name}.")
        try:
            position = max(int(row.find(".//{*}pouInstancePosition").get("order")) for row in instances)
            order = max(int(row.find(".//{*}pouInstanceExecuteOrder").get("order")) for row in instances)
        except (AttributeError, ValueError, TypeError) as error:
            raise ValueError("Cannot read the existing scan registration.") from error
        instance = ET.Element(_tag("pouInstance"), name=name, typeName="")
        _data(instance, "pouInstancePosition", order=str(position + 1))
        _data(instance, "pouInstanceExecuteOrder", order=str(order + 1))
        resource.insert(list(resource).index(instances[-1]) + 1, instance)
        instances.append(instance)
    target.insert(0, resource)


def _access_flags(row, group=None):
    """PLCopen attributes default to false. A group restriction applies to all its members."""
    return tuple(any(node is not None and node.get(attr, "").strip().casefold() in {"true", "1"}
                     for node in (row, group)) for attr in ("constant", "readOnly"))


def _declaration_fields(node, group=None):
    """Compare declarations and effective FB pin order, ignoring timestamps and absolute row numbers."""
    def shape(element):
        if element is None:
            return None
        return (element.tag, sorted(element.attrib.items()), (element.text or "").strip(),
                tuple(shape(child) for child in element if child.tag != _tag("addData")))

    def variable(row, parent):
        comment = row.find(".//{*}variableComments/{*}comment[@number='7']/{*}html")
        return (row.get("name"), row.get("address"), _access_flags(row, parent), shape(row.find(_tag("type"))),
                shape(row.find(_tag("initialValue"))), comment.text if comment is not None else None)

    def variables(parent):
        return tuple(variable(row, parent) for row in parent.findall(_tag("variable"))) if parent is not None else ()

    if node.tag == _tag("variable"):
        return variable(node, group)
    if node.tag == _tag("dataType"):
        return variables(node.find("./{*}baseType/{*}struct"))
    if node.tag == _tag("globalVars"):
        return variables(node)
    if node.tag == _tag("resource"):
        return tuple(row.get("name") for row in node.findall(_tag("pouInstance")))
    groups = tuple((group.tag, variables(group)) for group in node.findall("./{*}interface/*")
                   if group.find(_tag("variable")) is not None)
    st = node.find("./{*}body/{*}ST/{*}html")
    order = _effective_io_order(node) if node.get("pouType") == "functionBlock" else ()
    return (node.get("pouType"), groups, order, shape(node.find("./{*}interface/{*}returnType")),
            (st.text or "").rstrip("\r\n") if st is not None else None)


def check_declaration_readback(expected, actual):
    """Verify every object in the scoped import against one complete project export."""
    if expected.tag != _tag("project") or actual.tag != expected.tag:
        raise ValueError("Expected GX Works3 PLCopen declaration exports.")
    config = "./{*}instances/{*}configurations/{*}configuration/"
    checked = 0
    for path in ("./{*}types/{*}dataTypes/{*}dataType", "./{*}types/{*}pous/{*}pou",
                 config + "{*}globalVars", config + "{*}resource"):
        observed = {}
        for node in actual.findall(path):
            observed.setdefault(node.get("name"), []).append(node)
        for requested in expected.findall(path):
            name = requested.get("name")
            matches = observed.get(name, ())
            if not name or len(matches) != 1 or _declaration_fields(requested) != _declaration_fields(matches[0]):
                raise ValueError(f"GX Works3 declaration readback differs for {name!r}.")
            checked += 1
    if not checked:
        raise ValueError("No declarations found in the import document.")


def definition_only_fb_files(root, native_pous):
    """Find FB folders with definitions but no instance in a complete native export."""
    if (root.tag != _tag("project") or root.find("./{*}types/{*}dataTypes") is None
            or root.find("./{*}instances/{*}configurations/{*}configuration/{*}globalVars") is None):
        return set()
    pous = root.findall("./{*}types/{*}pous/{*}pou")
    names = {p.get("name", "").casefold() for p in pous}
    if (not names or "" in names or len(names) != len(pous) or len(names) != len(native_pous)
            or names != {n.casefold() for n in native_pous}):
        return set()
    folders = {}
    referenced = {node.get("name", "").casefold() for node in root.iter(_tag("derived"))}
    if "" in referenced:
        return set()
    referenced.update(node.get("typeName").casefold() for node in root.iter(_tag("pouInstance"))
                      if node.get("typeName"))
    for pou in pous:
        kind = pou.get("pouType")
        if kind not in _POU_TYPES.values() or pou.find(_tag("interface")) is None:
            return set()
        body = pou.find(_tag("body"))
        if body is None:
            return set()
        if body.find(_tag("LD")) is not None:
            try:
                lines = ladder_mld_contents(pou)
            except (KeyError, ValueError):
                return set()
            for line in lines:
                if line.strip().upper().startswith("FBCALL"):
                    fields = line.split()
                    if len(fields) < 2 or fields[1].casefold() not in names:
                        return set()
                    referenced.add(fields[1].casefold())
        elif body.find("./{*}ST/{*}html") is None:
            return set()
        if kind == "functionBlock":
            folder = pou.find("./{*}addData/{*}data/{*}pouFolder")
            if folder is None or not folder.get("name"):
                return set()
            folders.setdefault(folder.get("name").casefold(), set()).add(pou.get("name").casefold())

    # Include local, global, nested and array element types. Unknown declarations
    # cannot establish the absence of an instance.
    primitives = {_tag(t) for t in _PRIMITIVES}
    for var in root.iter(_tag("variable")):
        dtype = var.find(_tag("type"))
        if dtype is None or len(dtype) != 1:
            return set()
        leaf = dtype[0]
        if leaf.tag == _tag("array"):
            base = leaf.find(_tag("baseType"))
            if base is None or len(base) != 1:
                return set()
            leaf = base[0]
        if leaf.tag != _tag("derived") and leaf.tag not in primitives:
            return set()
    return {folder for folder, definitions in folders.items() if definitions.isdisjoint(referenced)}


def function_reimport_xml(original, file_names):
    """Copy the native FUN definitions for the registered files into an overwrite import."""
    if original.tag != _tag("project"):
        raise ValueError("Expected a GX Works3 PLCopen export.")
    requested = {name.casefold() for name in file_names}
    selected = []
    for pou in original.findall("./{*}types/{*}pous/{*}pou[@pouType='function']"):
        folder = pou.find("./{*}addData/{*}data/{*}pouFolder")
        if folder is not None and folder.get("name", "").casefold() in requested:
            if pou.find(_tag("body")) is None:
                raise ValueError("GX Works3 did not export a matching FUN body.")
            selected.append((pou, folder.get("name")))
    if not selected:
        return None

    result = ET.Element(original.tag)
    for name in ("fileHeader", "contentHeader"):
        header = original.find(_tag(name))
        if header is None:
            raise ValueError(f"Missing PLCopen {name}.")
        result.append(deepcopy(header))
    types = _add(result, "types")
    _add(types, "dataTypes")
    _add(types, "pous").extend(deepcopy(pou) for pou, _ in selected)
    _add(_add(result, "instances"), "configurations")
    folders = tuple(dict.fromkeys(folder for _, folder in selected))
    folder_keys = {name.casefold() for name in folders}
    _data(result, "projectFolders").extend(
        deepcopy(folder) for folder in original.findall(".//{*}projectFolders/{*}folder[@type='function']")
        if folder.get("name", "").casefold() in folder_keys
    )
    return ET.tostring(result, encoding="utf-16", xml_declaration=True), folders


def ladder_mld_contents(pou, *, replacing_program=False, allow_unconverted_fb=False):
    """Read Mitsubishi's ordered ladder and Inline ST records from one POU."""
    bodies = pou.findall(_tag("body"))
    mld = pou.findall("./{*}body/{*}addData/{*}data/{*}bodyMLD")
    if (len(bodies) != 1 or [x.tag for x in bodies[0] if x.tag != _tag("addData")] != [_tag("LD")]
            or len(mld) != 1 or any(x.tag != _tag("instruction") for x in mld[0])
            or any(x.tag.rsplit("}", 1)[-1].lower().startswith("bodyfbd") for x in bodies[0].iter())):
        raise ValueError("Expected an ordinary Ladder body with one native bodyMLD.")
    lines = tuple(row.attrib["content"] for row in mld[0])
    if pou.get("pouType") == "functionBlock":
        if (not lines and not allow_unconverted_fb) or "END" in lines or "FEND" in lines:
            raise ValueError("Expected a nonempty LD FB body without Program terminators.")
    elif pou.get("pouType") != "program" or (not replacing_program and lines.count("END") != 1):
        raise ValueError("The LD Program must contain a single END instruction.")
    return lines


def _native_pou(root, name, kind):
    matches = [p for p in root.findall("./{*}types/{*}pous/{*}pou")
               if p.get("name", "").casefold() == name.casefold()]
    if len(matches) != 1 or matches[0].get("pouType") != kind:
        raise ValueError(f"Missing or ambiguous native {kind} {name!r}.")
    return matches[0]


def _fb_properties(pou):
    props, = pou.findall("./{*}addData/{*}data/{*}pouProperties")
    return props.get("isEnEno"), props.get("isMcMcr"), tuple(
        n.get("name") for n in pou.findall("./{*}addData/{*}data/{*}pouFolder"))


def _fb_labels(pou):
    rows = []
    for kind, section in _CLASSES.items():
        for var in pou.findall(f"./{{*}}interface/{{*}}{section}/{{*}}variable"):
            dtype, = var.findall("./{*}type/*")
            bounds = ()
            if dtype.tag == _tag("array"):
                bounds = _array_bounds(dtype)
                dtype, = dtype.findall("./{*}baseType/*")
            base = dtype.get("name") or dtype.tag.rsplit("}", 1)[-1]
            rows.append((kind, var.get("name"), declaration_type(base, bounds)))
    return tuple(sorted(rows))


def _array_bounds(node):
    try:
        bounds = tuple((int(d.attrib["lower"]), int(d.attrib["upper"])) for d in node.findall(_tag("dimension")))
    except (KeyError, ValueError) as error:
        raise ValueError("Missing or invalid native array bounds.") from error
    _check_bounds(bounds)
    return bounds


def _scan_order(root):
    def identity(node):
        return (node.tag, tuple(sorted((k, v) for k, v in node.attrib.items() if k != "modificationDateTime")),
                tuple(identity(child) for child in node))
    return tuple(identity(resource) for resource in root.findall(
        "./{*}instances/{*}configurations/{*}configuration/{*}resource"))


def check_ladder_fb(requested, actual, *, staging=False):
    fb = _native_pou(actual, requested.get("name"), "functionBlock")
    contents = ladder_mld_contents(fb, allow_unconverted_fb=staging)
    if (contents or not staging) and ladder_mld_contents(requested) != contents:
        raise ValueError("LD FB body changed during native readback.")
    if _declaration_fields(fb) != _declaration_fields(requested) or _fb_properties(fb) != _fb_properties(requested):
        raise ValueError("LD FB local labels, interface, folder or EN/ENO changed.")


def _peer_body(pou):
    """Compare the exported source, ignoring generated instruction step addresses."""
    def identity(node):
        attributes = tuple(sorted((k, v) for k, v in node.attrib.items()
                                  if k != "modificationDateTime" and not (node.tag == _tag("instruction") and k == "step")))
        text = node.text or ""
        return node.tag, attributes, text if text.strip() else "", tuple(identity(child) for child in node)

    body, = pou.findall(_tag("body"))
    return identity(body)


def check_peer_fbs(original, actual, edited=(), *, added=()):
    """A scoped overwrite must preserve every other FB, including definitions in the same file."""
    def metadata(pou):
        return tuple((child.tag, sorted((k, v) for k, v in child.attrib.items() if k != "modificationDateTime"))
                     for child in pou.findall("./{*}addData/{*}data/*")
                     if child.tag in {_tag("pouProperties"), _tag("pouFolder")})

    path = "./{*}types/{*}pous/{*}pou[@pouType='functionBlock']"
    before = original.findall(path)
    names = [p.get("name", "") for p in before] + list(added)
    if sorted(names) != sorted(p.get("name", "") for p in actual.findall(path)):
        raise ValueError("FB membership changed during Ladder import.")
    edited = set(edited)
    for old in before:
        name = old.get("name")
        if not name:
            raise ValueError("Unnamed native FB.")
        _native_pou(original, name, "functionBlock")
        current = _native_pou(actual, name, "functionBlock")
        if name in edited:
            continue
        if (_declaration_fields(old) != _declaration_fields(current) or metadata(old) != metadata(current)
                or _peer_body(old) != _peer_body(current)):
            raise ValueError(f"Unedited FB {name} changed during Ladder import.")


def check_ladder_registration(original, expected, actual, new_names):
    """Only an uncalled definition's instructions may be absent at this private stage."""
    check_peer_fbs(original, actual, added=new_names)
    for name in new_names:
        requested = _native_pou(expected, name, "functionBlock")
        if requested.find("./{*}body/{*}LD") is not None:
            check_ladder_fb(requested, actual, staging=True)
    if expected.find(".//{*}resource") is None and _scan_order(original) != _scan_order(actual):
        raise ValueError("Scan registration changed while registering a Ladder FB.")
    added = {name.casefold() for name in new_names}
    if any(node.get(field, "").casefold() in added for node in actual.findall(".//{*}resource//{*}pouInstance")
           for field in ("name", "typeName")):
        raise ValueError("A registered FB was added to the scan task.")


def check_new_ladder_fbs(original, actual, specs, cpu):
    """Check the saved definitions and schedule after connecting Program instances."""
    if _scan_order(original) != _scan_order(actual):
        raise ValueError("Scan registration changed during LD FB call import.")
    for spec in specs:
        prior = _native_pou(original, spec["name"], "functionBlock")
        definition = _native_pou(actual, spec["name"], "functionBlock")
        if (_declaration_fields(prior) != _declaration_fields(definition)
                or _fb_properties(prior) != _fb_properties(definition)
                or _fb_properties(definition)[0] != "true"
                or ladder_mld_contents(definition) != ladder_fb_body(spec, cpu)):
            raise ValueError(f"LD FB {spec['name']} source changed during call import.")


def _global_fb_instances(root, name):
    return tuple((group.get("name"), _declaration_fields(row, group))
                 for group in root.findall("./{*}instances/{*}configurations/{*}configuration/{*}globalVars")
                 for row in group.findall(_tag("variable")) if name.casefold() in _derived_names(row))


def check_ladder_context(original, requested, actual, *, staged_caller=None, detached=False):
    """Compare a scoped FB edit with the complete native export from one phase."""
    check_ladder_fb(requested, actual)
    name = requested.get("name")
    check_peer_fbs(original, actual, (name,))
    if _global_fb_instances(original, name) != _global_fb_instances(actual, name):
        raise ValueError(f"Global instances of {name} changed during LD FB editing.")
    if _scan_order(original) != _scan_order(actual):
        raise ValueError("Scan registration changed during LD FB editing.")
    program_path = "./{*}types/{*}pous/{*}pou[@pouType='program']"
    if sorted(p.get("name", "") for p in original.findall(program_path)) != sorted(
            p.get("name", "") for p in actual.findall(program_path)):
        raise ValueError("Program membership changed during LD FB editing.")
    for old in original.findall(program_path):
        current = _native_pou(actual, old.get("name"), "program")
        expected = old
        if staged_caller is not None and old.get("name") == staged_caller.get("name"):
            expected = staged_caller
        body = old if detached else expected
        if _declaration_fields(expected) != _declaration_fields(current) or _peer_body(body) != _peer_body(current):
            raise ValueError("A Program changed during LD FB editing.")


def _ld_variable(original, program, name, role, *, required=True):
    def find(groups):
        return [(group, row) for group in groups for row in group.findall(_tag("variable"))
                if row.get("name", "").casefold() == name.casefold()]

    matches = find(program.findall("./{*}interface/*"))
    if not matches:
        matches = find(original.findall("./{*}instances/{*}configurations/{*}configuration/{*}globalVars"))
    if not matches and not required:
        return None
    if len(matches) != 1:
        raise ValueError(f"Select a unique local or global {role}: {name}.")
    return matches[0]


def _ld_fb_instance(original, program, name):
    _, variable = _ld_variable(original, program, name, "FB instance")
    derived = variable.find("./{*}type/{*}derived")
    type_name = derived.get("name", "") if derived is not None else ""
    block = [pou for pou in original.findall("./{*}types/{*}pous/{*}pou[@pouType='functionBlock']")
             if pou.get("name", "").casefold() == type_name.casefold()]
    if len(block) != 1:
        raise ValueError(f"{name} must be declared as a project Function Block instance.")
    return variable.get("name"), block[0]


def _ld_structures(root):
    # A repeated name cannot identify a unique type, even if the last declaration matches.
    types = {}
    for node in root.findall("./{*}types/{*}dataTypes/{*}dataType"):
        key = node.get("name", "").casefold()
        if key:
            types[key] = node if key not in types else None
    return {key: node for key, node in types.items()
            if node is not None and node.find("./{*}baseType/{*}struct") is not None}


def _derived_names(node):
    return {ref.get("name", "").casefold() for ref in node.findall(".//{*}type//{*}derived")}


def _check_struct_definitions(structures, observed, used):
    """Compare the types reachable from FB declarations and caller operands, including arrays of structures."""
    checked, pending = set(), list(used)
    while pending:
        key = pending.pop()
        if key in checked:
            continue
        checked.add(key)
        before, after = structures.get(key), observed.get(key)
        if before is None or after is None or before.get("name") != after.get("name"):
            raise ValueError(f"Missing or ambiguous native structure type {key}.")
        if _declaration_fields(before) != _declaration_fields(after):
            raise ValueError(f"Native structure declaration differs for {before.get('name')}.")
        pending.extend(_derived_names(before))


def _ld_fb_enabled(pou):
    return pou.find("./{*}addData/{*}data/{*}pouProperties[@isEnEno='true']") is not None


@dataclass(frozen=True)
class _LdPin:
    kind: str
    structure: str | None = None
    bounds: tuple[tuple[int, int], ...] = ()
    in_out: bool = False

    @property
    def composite(self):
        return bool(self.structure or self.bounds)

    @property
    def header_type(self):
        base = self.structure or ("UINT_WORD" if self.kind == "WORD" else self.kind)
        if self.bounds:
            return base + "(" + ",".join(f"{lo}..{hi}" for lo, hi in self.bounds) + ")"
        return base

    @property
    def data_type(self):
        return declaration_type(self.structure or self.kind, self.bounds)


def _ld_declared_type(row, owner):
    """Read the XML type before applying subscripts or any formal pin restrictions."""
    dtype = row.find(_tag("type"))
    if dtype is None or len(dtype) != 1:
        raise ValueError(f"Cannot read the type of {owner}.")
    leaf, bounds = dtype[0], ()
    if leaf.tag == _tag("array"):
        bounds = _array_bounds(leaf)
        leaf, = leaf.findall("./{*}baseType/*")
    kind = leaf.tag.rsplit("}", 1)[-1].upper()
    name = leaf.get("name") if kind == "DERIVED" else None
    if kind == "DERIVED" and not name:
        raise ValueError(f"Cannot read the derived type of {owner}.")
    return _LdPin(kind, name, bounds)


def _ld_pin_type(row, structures, owner):
    pin = _ld_declared_type(row, owner)
    if structures is None and pin.composite:
        kind = "ARRAY" if pin.bounds else "DERIVED"
        raise ValueError(f"{owner} has an unsupported LD pin type: {kind}. Use an LD or ST FB (R04ENCPU/FX5U).")
    if pin.structure:
        if pin.structure.casefold() not in structures:
            raise ValueError(f"{owner} needs a declared structure on an LD or ST FB (R04ENCPU/FX5U), "
                             f"got {pin.structure!r}.")
    elif pin.kind not in _LD_FB_SCALARS and (pin.bounds or pin.kind not in _PIN_MOVE):
        raise ValueError(f"{owner} has an unsupported LD pin type: {pin.data_type}.")
    return pin


def _check_ld_operand(original, program, structures, operand, expected, pin, *, output, cpu, required=False):
    """Resolve a declared root and every subscript and member before comparing the full pin type."""
    path = structure_reference(operand)
    # A subscript expression can fail the constant-index grammar. Still identify
    # its root so that a scalar pin cannot silently skip a known array's bounds.
    name = path[0][0] if path else operand.split("[", 1)[0].split(".", 1)[0]
    root = _ld_variable(original, program, name, f"label for {pin}", required=False)
    if expected.in_out:
        pin = f"in_outs.{pin}"
        output = True
        if root is None and not required and not expected.composite:
            family = "M" if expected.kind == "BOOL" else "D"
            if re.fullmatch(f"{family}[0-9]+", operand, re.I):
                if cpu is not None:
                    device = parse_device_reference(operand, cpu)
                    if not device or (expected.kind in {"DINT", "REAL"} and
                                      not parse_device_reference(f"D{device['number'] + 1}", cpu)):
                        raise ValueError(f"{pin}: {operand} exceeds the {expected.kind} device range.")
                return None
        if root is None:
            raise ValueError(f"{pin} requires a writable {expected.data_type} operand, got {operand}.")
    elif not required and not expected.composite:
        # Keep device, literal and simple scalar bindings on the existing scalar path.
        if root is None or ("[" not in operand and root[1].find("./{*}type/{*}array") is None and
                            not _derived_names(root[1]) & structures.keys()):
            return None
    if not path:
        raise ValueError(f"{pin}: use a {expected.data_type} label or a constant-index element, got {operand}.")
    if root is None:
        raise ValueError(f"{pin}: select a unique local or global {expected.data_type} label, got {operand}.")
    container, row = root
    for depth, (name, indices) in enumerate(path):
        if depth:
            definition = structures.get(actual.structure.casefold()) if actual.structure and not actual.bounds else None
            container = definition.find("./{*}baseType/{*}struct") if definition is not None else None
            members = [v for v in container.findall(_tag("variable"))
                       if v.get("name", "").casefold() == name.casefold()] if container is not None else []
            if len(members) != 1:
                raise ValueError(f"{pin}: missing or ambiguous structure member in {operand}.")
            row = members[0]
        if output and (container.tag not in {_tag("localVars"), _tag("globalVars"), _tag("struct")} or
                       any(_access_flags(row, container))):
            raise ValueError(f"{pin}: output requires a writable label, got {operand}.")
        actual = _ld_declared_type(row, f"{pin}: {operand}")
        if indices:
            if len(indices) != len(actual.bounds) or any(
                    not lo <= index <= hi for index, (lo, hi) in zip(indices, actual.bounds)):
                raise ValueError(f"{pin}: use one in-range index per dimension of {actual.data_type}, got {operand}.")
            actual = replace(actual, bounds=())
    if actual.kind != expected.kind or actual.data_type.casefold() != expected.data_type.casefold():
        raise ValueError(f"{pin}: expected {expected.data_type}, got {actual.data_type} ({operand}).")
    return root


def _check_operand_root(before, after, operand):
    group, row = before
    current, observed = after
    flags, seen = _access_flags(row, group), _access_flags(observed, current)
    if flags != seen:
        raise ValueError(f"Native root declaration differs for {operand}: constant/readOnly {flags} -> {seen} "
                         f"(writable={not any(seen)}).")
    if ((group.tag, group.get("name")) != (current.tag, current.get("name"))
            or _declaration_fields(row, group) != _declaration_fields(observed, current)):
        raise ValueError(f"Native root declaration differs for {operand}.")
    return _derived_names(row)


def check_ladder_dependencies(original, requested, actual, name):
    """Follow the edited body's operands and existing calls even when no call was submitted."""
    structures = _ld_structures(original)
    definitions = _by_name(original.find("./{*}types/{*}pous"), "pou")
    selected = _by_name(requested.find("./{*}types/{*}pous"), "pou")[name.casefold()]
    used, visited, pending = set(), set(), [selected]
    globals_ = {row.get("name", "").casefold() for row in original.findall(
        "./{*}instances/{*}configurations/{*}configuration/{*}globalVars/{*}variable")}

    def check_roots(pou, roots):
        observed = _native_pou(actual, pou.get("name"), pou.get("pouType"))
        locals_ = {row.get("name", "").casefold() for row in pou.findall("./{*}interface/*/{*}variable")}
        instances = {}
        for root in sorted(roots & (locals_ | globals_)):
            before = _ld_variable(original, pou, root, "operand")
            current = _ld_variable(actual, observed, root, "operand")
            used.update(_check_operand_root(before, current, before[1].get("name")) & structures.keys())
            derived = before[1].find("./{*}type/{*}derived")
            if derived is not None:
                instances[root] = derived.get("name", "").casefold()
        return instances

    if selected.get("pouType") == "functionBlock":
        # Reverse edges contribute the target's actuals, not other statements in the caller.
        for caller, roots in _ladder_fb_calls(original, name) or ():
            check_roots(caller, roots)
    while pending:
        pou = pending.pop()
        key = pou.get("name").casefold()
        if key in visited:
            continue
        visited.add(key)
        if pou.get("pouType") == "functionBlock":
            observed = _native_pou(actual, pou.get("name"), "functionBlock")
            if _effective_io_order(pou) != _effective_io_order(observed):
                raise ValueError(f"VAR_IN_OUT pin order changed for {pou.get('name')}.")
            used.update(_derived_names(pou) & structures.keys())
        roots, calls = _pou_references(pou, allow_unconverted_fb=True)
        instances = check_roots(pou, roots)
        for instance, explicit, _ in calls:
            callee = definitions.get(explicit.casefold() if explicit else instances.get(instance.casefold()))
            if callee is not None and callee.get("pouType") == "functionBlock":
                pending.append(callee)
    _check_struct_definitions(structures, _ld_structures(actual), used)


def _ld_pou_pins(pou, section, structures=None):
    pins = {}
    seen = set()
    for group in pou.findall(f"./{{*}}interface/{{*}}{section}"):
        for row in group.findall(_tag("variable")):
            name = row.get("name")
            if not name or name.casefold() in seen:
                raise ValueError(f"Ambiguous {section} pin of {pou.get('name')}: {name}.")
            if section == "inOutVars" and any(_access_flags(row, group)):
                raise ValueError(f"VAR_IN_OUT pin {pou.get('name')}.{name} must be writable.")
            seen.add(name.casefold())
            pins[name] = _ld_pin_type(row, structures, f"{pou.get('name')}.{name}")
    return pins


def _ld_fb_pins(pou, structures, *, allow_unconverted_fb=False):
    inputs = _ld_pou_pins(pou, "inputVars", structures)
    outputs = _ld_pou_pins(pou, "outputVars", structures)
    shared = _ld_pou_pins(pou, "inOutVars", structures)
    if shared:
        if structures is None:
            raise ValueError(f"{pou.get('name')}: VAR_IN_OUT requires R04ENCPU/FX5U.")
        for name, pin in shared.items():
            if not pin.structure and pin.kind not in _LD_FB_SCALARS:
                raise ValueError(f"{pou.get('name')}.{name}: unsupported VAR_IN_OUT type {pin.data_type}.")
        in_order, out_order = _effective_io_order(pou)
        pins = {**inputs, **outputs, **{name: replace(pin, in_out=True) for name, pin in shared.items()}}
        for name in pins:
            if name.upper() in {"EN", "ENO"}:
                raise ValueError(f"Ambiguous FB pin {pou.get('name')}.{name}.")
        inputs = {name: pins[name] for name in in_order}
        outputs = {name: pins[name] for name in out_order}
    if shared or any(pin.composite for pin in (*inputs.values(), *outputs.values())):
        if pou.find("./{*}body/{*}LD") is not None:
            # A free-form canvas can also carry the LD marker.
            ladder_mld_contents(pou, allow_unconverted_fb=allow_unconverted_fb)
        else:
            bodies = pou.findall(_tag("body"))
            if (len(bodies) != 1 or [x.tag for x in bodies[0] if x.tag != _tag("addData")] != [_tag("ST")]
                    or bodies[0].find("./{*}ST/{*}html") is None):
                raise ValueError(f"{pou.get('name')} needs an ordinary LD or ST FB body for typed pins.")
    return inputs, outputs


def _effective_io_order(pou):
    """GX Works3 interleaves inOutVars with each direction by row, including ordered writeback."""
    shared = pou.findall("./{*}interface/{*}inOutVars/{*}variable")
    if not shared:
        return ()
    inputs = pou.findall("./{*}interface/{*}inputVars/{*}variable")
    outputs = pou.findall("./{*}interface/{*}outputVars/{*}variable")
    positions, seen = {}, set()
    for row in (*inputs, *outputs, *shared):
        name = row.get("name")
        if not name or name.casefold() in seen:
            raise ValueError(f"Ambiguous FB pin {pou.get('name')}.{name}.")
        seen.add(name.casefold())
        lines = row.findall("./{*}addData/{*}data/{*}variableLineNumber")
        if not lines and not inputs and not outputs:
            continue
        if len(lines) != 1 or not lines[0].get("number", "").isdecimal():
            raise ValueError(f"Cannot determine VAR_IN_OUT pin order for {pou.get('name')}.{name}.")
        positions[name] = int(lines[0].get("number"))
    if positions and (len(positions) != len(seen) or len(set(positions.values())) != len(positions)):
        raise ValueError(f"Ambiguous VAR_IN_OUT pin order for {pou.get('name')}.")

    def ordered(ordinary):
        names = [row.get("name") for row in ordinary + shared]
        return tuple(sorted(names, key=positions.__getitem__) if positions else names)

    return ordered(inputs), ordered(outputs)


def _ld_transfer(pin, source, target):
    if pin.kind == "BOOL" and not pin.bounds:
        return f"LD {source}", f"OUT {target}"
    move = "MOVE" if pin.composite else _PIN_MOVE[pin.kind]
    return "LD TRUE", f"{move} {source} {target}"


def check_ladder_calls(original, requested, actual, caller, calls, mode, normalize, *, cpu=None):
    """Read native scan calls in order and compare with the submitted bindings, independent of lowering."""
    if _scan_order(original) != _scan_order(actual):
        raise ValueError("Scan registration changed during FB call import.")
    planned = _native_pou(requested, caller, "program")
    program = _native_pou(actual, caller, "program")
    structures, observed_structures = _ld_structures(original), _ld_structures(actual)
    used_structures = set()
    lines = ladder_mld_contents(program)
    start = 0
    if mode == "append":
        prior = ladder_mld_contents(_native_pou(original, caller, "program"))
        start = next(i for i, line in enumerate(prior) if line in ("FEND", "END"))
    end = next(i for i, line in enumerate(lines) if line in ("FEND", "END"))
    sites = [i for i in range(start, end) if lines[i].upper().startswith("FBCALL ")]
    if len(sites) != len(calls):
        raise ValueError("Native scan FB call count differs from the submitted calls.")
    summary, total = [], 0
    for site, call in zip(sites, calls):
        instance, definition = _ld_fb_instance(original, planned, call.instance)
        name, observed = _ld_fb_instance(actual, program, call.instance)
        fb = definition.get("name")
        enabled = _ld_fb_enabled(definition)
        if (name != instance or observed.get("name") != fb or enabled != _ld_fb_enabled(observed) or
                lines[site].casefold() != f"FBCALL {fb} ({instance})".casefold()):
            raise ValueError(f"FB instance or definition differs at {caller}[{site}].")
        typed = cpu is None or cpu in _LD_TYPED_CPUS
        inputs, outputs = _ld_fb_pins(definition, structures if typed else None, allow_unconverted_fb=True)
        actual_inputs, actual_outputs = _ld_fb_pins(observed, observed_structures if typed else None)
        call.check_in_outs(key for key, pin in inputs.items() if pin.in_out)
        used_structures.update(_derived_names(definition) & structures.keys())
        pins = []
        for direction, declared, current, bindings in (("IN", inputs, actual_inputs, call.inputs),
                                                        ("OUT", outputs, actual_outputs, call.outputs)):
            bindings = (*bindings, *call.in_outs)
            given = {key.casefold(): value for key, value in bindings}
            if (len(given) != len(bindings) or given.keys() - {key.casefold() for key in declared}
                    or list(current.items()) != list(declared.items())):
                raise ValueError(f"Invalid or changed {direction} declarations on {instance}.")
            if enabled and direction == "IN":
                pins.append(("IN", "EN", _LdPin("BOOL"), call.enable or ("LD SM400",)))
            elif enabled:
                pins.append(("OUT", "ENO", _LdPin("BOOL"), call.eno))
            pins.extend((direction, key, pin, given.get(key.casefold())) for key, pin in declared.items())

        # Walk transfers from the two block boundaries. A matching FBCALL header
        # alone cannot distinguish two swapped output devices of the same type.
        first = site - 1
        while first >= start and lines[first] != ";*;FB BLK START":
            first -= 1
        if first < start or site + len(pins) >= end:
            raise ValueError(f"Incomplete FB block for {instance}.")
        left, right = first + 1, site + 1 + len(pins)
        connected = 0
        for header, (direction, formal, pin, value) in enumerate(pins, site + 1):
            if lines[header].casefold() != f"{formal} {direction}:{pin.header_type}".casefold():
                raise ValueError(f"Native {instance}.{formal} direction, order or type differs.")
            if value is None:
                continue
            connected += 1
            incoming = direction == "IN"
            alias = f"{instance}.{formal}"
            pos = left if incoming else right
            if isinstance(value, tuple):
                transfer = (*value, f"OUT {alias}")
            else:
                src, dst = (value, alias) if incoming else (alias, value)
                # The scoped import carries the requested locals. Globals stay in the original export.
                before = _check_ld_operand(original, planned, structures, value, pin, alias, output=not incoming, cpu=cpu)
                if before is not None:
                    try:
                        after = _check_ld_operand(actual, program, observed_structures, value, pin, alias,
                                                  output=not incoming, cpu=cpu, required=True)
                    except GX3ProtectionError:
                        raise
                    except ValueError as error:
                        raise ValueError(f"Native operand declaration differs for {value}: {error}") from error
                    used_structures.update(_check_operand_root(before, after, f"{alias}: {value}"))
                if pin.composite:
                    transfer = ("LD TRUE", f"MOVE {src} {dst}")
                elif pin.kind == "BOOL":
                    transfer = (f"LD {src}", f"OUT {dst}")
                else:
                    transfer = ("LD TRUE", f"{_PIN_MOVE[pin.kind]} {src} {dst}")
            if normalize(lines[pos:pos + len(transfer)]) != normalize(transfer):
                raise ValueError(f"Native {direction} transfer differs for {instance}.{formal} at {caller}[{site}].")
            if incoming:
                left += len(transfer)
            else:
                right += len(transfer)
        if left != site or right >= end or lines[right] != ";*;FB BLK END":
            raise ValueError(f"Unexpected transfer in {instance} at {caller}[{site}].")
        total += connected
        if len(summary) < 8:
            summary.append(dict(instruction_index=site, instance=instance, definition=fb, connected_pins=connected))
        start = right + 1
    _check_struct_definitions(structures, observed_structures, used_structures)
    return dict(caller=caller, call_count=len(sites), connected_pins=total, sites=summary,
                truncated=len(sites) > len(summary))


def _ld_pin_names(names):
    names = list(names)
    shown, remaining = [], 140
    for name in names[:6]:
        if remaining < 12:
            break
        display = name if len(name) <= remaining else name[:remaining - 1] + "…"
        shown.append(display)
        remaining -= len(display) + 4
    suffix = f" (+{len(names) - len(shown)} more)" if len(names) > len(shown) else ""
    return f"{shown}{suffix}"


def _ld_pin_moves(bindings, pins, owner, *, instance=None, reading=False, check_operand=None):
    known = {name.casefold() for name in pins}
    direction = "output" if reading else "input"
    actual, duplicates, unknown = {}, [], []
    for name, value in bindings:
        key = name.casefold()
        if key in actual:
            duplicates.append(name)
        actual[key] = value
        if key not in known:
            unknown.append(name)
    missing = [name for name in pins if name.casefold() not in actual] if instance is None else ()
    problems = ", ".join(f"{issue} {_ld_pin_names(names)}" for issue, names in (
        ("unknown", unknown), ("duplicate", duplicates), ("missing", missing)) if names)
    if problems:
        raise ValueError(f"{owner} {direction} pin bindings: {problems}. "
                         f"Declared {direction} pins: {_ld_pin_names(pins)}.")
    for name, pin in pins.items():
        if name.casefold() not in actual:
            continue
        left, right = actual[name.casefold()], f"{instance}.{name}" if instance else name
        if check_operand:
            check_operand(left, pin, right, output=reading)
        if reading:
            left, right = right, left
        yield from _ld_transfer(pin, left, right)


def _ld_fb_call(original, program, call, structures, cpu):
    instance, pou = _ld_fb_instance(original, program, call.instance)
    owner = f"{instance} ({pou.get('name')})"
    inputs, outputs = _ld_fb_pins(pou, structures if cpu in _LD_TYPED_CPUS else None, allow_unconverted_fb=True)
    call.check_in_outs(key for key, pin in inputs.items() if pin.in_out)
    enabled = _ld_fb_enabled(pou)
    if not enabled and (call.enable or call.eno is not None):
        raise ValueError(f"{instance}'s FB declaration does not use EN/ENO.")

    def check_operand(operand, expected, alias, *, output):
        _check_ld_operand(original, program, structures, operand, expected, alias, output=output, cpu=cpu)

    yield ";*;FB BLK START"
    if enabled:
        yield from call.enable or ("LD SM400",)
        yield f"OUT {instance}.EN"
    yield from _ld_pin_moves((*call.inputs, *call.in_outs), inputs, owner, instance=instance, check_operand=check_operand)
    yield f"FBCALL {pou.get('name')} ({instance})"
    if enabled:
        yield "EN IN:BOOL"
    yield from (f"{name} IN:{pin.header_type}" for name, pin in inputs.items())
    if enabled:
        yield "ENO OUT:BOOL"
    yield from (f"{name} OUT:{pin.header_type}" for name, pin in outputs.items())
    if call.eno is not None:
        yield f"LD {instance}.ENO"
        yield f"OUT {call.eno}"
    yield from _ld_pin_moves((*call.outputs, *call.in_outs), outputs, owner, instance=instance, reading=True,
                             check_operand=check_operand)
    yield ";*;FB BLK END"


def _ld_fun_call(original, call):
    functions = [pou for pou in original.findall("./{*}types/{*}pous/{*}pou[@pouType='function']")
                 if pou.get("name", "").casefold() == call.function.casefold()]
    if len(functions) != 1:
        raise ValueError(f"Declare a unique project Function named {call.function}.")
    pou = functions[0]
    name = pou.get("name")
    if pou.find("./{*}addData/{*}data/{*}pouProperties[@isEnEno='true']") is not None:
        raise ValueError(f"Declare {name} without EN/ENO for an LD Function call.")
    if any(pou.findall(f"./{{*}}interface/{{*}}{section}/{{*}}variable")
           for section in ("outputVars", "inOutVars")):
        raise ValueError("LD Function calls require input pins and a single return value.")
    result_type = pou.find("./{*}interface/{*}returnType")
    kind = result_type[0].tag.rsplit("}", 1)[-1].upper() if result_type is not None and len(result_type) == 1 else ""
    if kind != "BOOL" and kind not in _PIN_MOVE:
        raise ValueError(f"{name} has an unsupported LD return type.")
    inputs = _ld_pou_pins(pou, "inputVars")
    yield ";*;FUN BLK START"
    yield from _ld_pin_moves(call.inputs, inputs, name)
    yield f"FUNCALL {name}"
    yield from (f"{pin} IN:{meta.kind}" for pin, meta in inputs.items())
    yield f"{name} OUT:{kind}"
    yield from _ld_transfer(_LdPin(kind), name, call.result)
    yield ";*;FUN BLK END"


def ladder_mld_import_xml(original, ladder, *, pou_name=None, mode="replace", cpu, local_labels=(),
                          function_files=(), target=None):
    """Build a scoped overwrite import from a native LD Program export."""
    if original.tag != _tag("project") or mode not in ("replace", "append"):
        raise ValueError("Expected a GX Works3 PLCopen export and replace or append mode.")
    if target is not None:
        if not target.name or pou_name and pou_name.casefold() != target.name.casefold():
            raise ValueError("Selected Ladder member differs from native POU.")
        pou_name = target.name
    fb = target is not None and target.pou_type == "functionBlock"
    if pou_name is None:
        programs = [p for p in original.findall("./{*}types/{*}pous/{*}pou")
                    if p.find("./{*}body/{*}ST") is None or p.find("./{*}body/{*}LD") is not None]
        if (len(programs) != 1 or programs[0].get("pouType") != "program"
                or programs[0].find("./{*}body/{*}LD") is None):
            raise ValueError("Select a unique native LD Program for bodyMLD import.")
        pou_name = programs[0].get("name")
    selected = deepcopy(_native_pou(original, pou_name, "functionBlock" if fb else "program"))
    old = ladder_mld_contents(selected, replacing_program=mode == "replace" and not fb)
    if fb:
        if (not target.label_id or _fb_labels(selected) != target.declarations or local_labels
                or ladder.inline_blocks or any(not isinstance(line, str) or line in {"END", "FEND"}
                                               for line in ladder.instructions)):
            raise ValueError("LD FB body or local label table does not match its source.")
        _fb_properties(selected)
    if mode == "append":
        end_index = len(old) if fb else old.index("END")
        main, inline = list(old[:end_index]), list(old[end_index + 1:])
        ids = [int(match[1]) for line in old if (match := re.fullmatch(r"(?:<\/?)?STB(\d+)>?", line))]
        first_id = max(ids, default=0)
    else:
        main, inline, first_id = [], [], 0
    if local_labels:
        names = {node.get("name").casefold(): node.get("name")
                 for node in (*original.findall("./{*}types/{*}dataTypes/{*}dataType"),
                              *original.findall("./{*}types/{*}pous/{*}pou[@pouType='functionBlock']"))}
        _local_rows(selected, local_labels, cpu, names, {"VAR"})
    structures = _ld_structures(original)
    new = []
    for line in ladder.instructions:
        if isinstance(line, LadderFbCall):
            new.extend(_ld_fb_call(original, selected, line, structures, cpu))
        elif isinstance(line, LadderFunCall):
            new.extend(_ld_fun_call(original, line))
        elif match := re.fullmatch(r"STB(\d+)", line):
            new.append(f"STB{first_id + int(match[1])}")
        else:
            new.append(line)
    # FEND separates the scan from subroutine bodies. Appended rungs belong to the scan.
    position = main.index("FEND") if "FEND" in main else len(main)
    main[position:position] = new
    for index, source in enumerate(ladder.inline_blocks, first_id + 1):
        inline.extend((f"<STB{index}>", *source, f"</STB{index}>"))
    if ladder.contact:
        before, after = ladder.contact
        if not fb or mode != "replace" or new or old.count(before) != 1:
            raise ValueError("Cannot identify a unique native load for the selected FB contact.")
        main = list(old)
        main[main.index(before)] = after
    contents = tuple(main) if fb else (*main, "END", *inline)
    if not contents:
        raise ValueError("Empty LD FB body.")
    mld = selected.find("./{*}body/{*}addData/{*}data/{*}bodyMLD")
    mld.clear()
    for line in contents:
        _add(mld, "instruction", step="0", content=line)

    fun_import = function_reimport_xml(original, function_files) if function_files else None
    if fun_import:
        payload, refreshed = fun_import
        result = ET.fromstring(payload)
        result.find("./{*}types/{*}pous").append(selected)
    else:
        refreshed = ()
        result = ET.Element(original.tag)
        for name in ("fileHeader", "contentHeader"):
            header = original.find(_tag(name))
            if header is None:
                raise ValueError(f"Missing PLCopen {name}.")
            result.append(deepcopy(header))
        types = _add(result, "types")
        _add(types, "dataTypes")
        _add(types, "pous").append(selected)
        _add(_add(result, "instances"), "configurations")
    plc_type = original.find("./{*}addData/{*}data/{*}projectPlcType")
    if plc_type is not None:
        _data(result, "projectPlcType", **plc_type.attrib)
    if fb and (folder := selected.find(".//{*}pouFolder")) is not None:
        matches = [row for row in original.findall(".//{*}projectFolders/{*}folder")
                   if row.get("type") == "functionBlock" and row.get("name") == folder.get("name")]
        if len(matches) != 1:
            raise ValueError("Missing or ambiguous FB folder.")
        folders = result.find(".//{*}projectFolders")
        if folders is None:
            folders = _data(result, "projectFolders")
        folders.append(deepcopy(matches[0]))
    return ET.tostring(result, encoding="utf-16", xml_declaration=True), selected.get("name"), contents, refreshed


def fb_file_names(original, names):
    """Only a subroutine FB file requires the corresponding type-9 program setting."""
    result = {}
    for name in names:
        pou = _native_pou(original, name, "functionBlock")
        folder = pou.find("./{*}addData/{*}data/{*}pouFolder")
        if folder is None:
            continue
        matches = [f for f in original.findall(".//{*}projectFolders/{*}folder")
                   if f.get("type") == "functionBlock" and f.get("name") == folder.get("name")]
        if len(matches) != 1 or not folder.get("name"):
            raise ValueError("Missing or ambiguous FB file.")
        if matches[0].get("functionBlockType") == "subroutine":
            result[folder.get("name").casefold()] = folder.get("name")
    return tuple(result.values())


def _st_roots(body):
    # Members of a simple path share an atom. Index expressions have their own child nodes.
    return {node[1].partition(".")[0].casefold() for node in st_nodes(body) if node.kind in {"atom", "call"}}


def _st_references(source):
    unit = parse_body(source, gx3=True)
    if unit.declarations or unit.types or not unit.body:
        raise ValueError("Expected a complete executable ST body.")
    calls = []
    for node in st_nodes(unit.body):
        if node.kind == "call":
            if not gx3_name(node[1]):
                raise ValueError("Cannot resolve an indirect ST call.")
            calls.append((node[1], None, _st_roots(node[2])))
    return _st_roots(unit.body), calls


def _pou_references(pou, *, allow_unconverted_fb=False):
    """Collect body roots and each call's instance, explicit LD type and argument roots."""
    body, = pou.findall(_tag("body"))
    formats = {child.tag.rsplit("}", 1)[-1].lower() for child in body.findall("./{*}addData/{*}data/*")}
    sources = {tag for tag in formats if tag.startswith("body") and tag != "bodyproperties"}
    if body.find(_tag("ST")) is not None:
        st, = [child for child in body if child.tag != _tag("addData")]
        html, = st
        if (sources or html.tag.rsplit("}", 1)[-1] != "html" or len(html)
                or (st.text or "").strip() or (html.tail or "").strip()):
            raise ValueError("Incomplete ST export.")
        return _st_references(html.text or "")

    lines = ladder_mld_contents(pou, allow_unconverted_fb=allow_unconverted_fb)
    ld = body.find(_tag("LD"))
    if sources != {"bodymld"} or len(ld) or (ld.text or "").strip():
        raise ValueError("Cannot resolve additional LD source records.")
    end = lines.index("END") if "END" in lines else len(lines)
    inline, roots, calls = set(), set(), []
    block = None
    for line in lines[:end]:
        line = line.strip()
        if line == ";*;FB BLK START":
            block = set()
        elif line == ";*;FB BLK END":
            block = None
        elif re.match(r"FBCALL\b", line, re.I):
            match = re.fullmatch(r"FBCALL\s+(\S+)\s+\(([^()\s]+)\)", line, re.I)
            if not match:
                raise ValueError("Malformed LD FB call.")
            roots.add(match[2].casefold())
            # The same block gathers transfers both before and after the FBCALL header.
            calls.append((match[2], match[1], block if block is not None else set()))
        elif re.match(r"(?:</?)?STB(?:\d|\b)", line, re.I):
            if not re.fullmatch(r"STB\d+", line) or line in inline:
                raise ValueError("Invalid Inline ST reference.")
            inline.add(line)
        else:
            operands = instruction_roots(line)
            roots.update(operands)
            if block is not None:
                block.update(operands)
    pos = end + 1
    while pos < len(lines):
        match = re.fullmatch(r"<(STB\d+)>", lines[pos])
        if not match or match[1] not in inline:
            raise ValueError("Unmatched Inline ST body.")
        inline.remove(match[1])
        stop = lines.index(f"</{match[1]}>", pos + 1)
        st_roots, st_calls = _st_references("\n".join(lines[pos + 1:stop]))
        roots.update(st_roots)
        calls.extend(st_calls)
        pos = stop + 1
    if inline:
        raise ValueError("Missing Inline ST body.")
    return roots, calls


def _ladder_fb_calls(original, name, *, native_pous=None):
    """Return known sites, an empty list for proven absence, or None for an unreadable call graph."""
    target = name.casefold()
    sites = []
    pous = original.findall("./{*}types/{*}pous/{*}pou")
    names = {p.get("name", "").casefold() for p in pous}
    scheduled = {node.get("name", "").casefold() for node in original.findall(".//{*}resource/{*}pouInstance")}
    unknown = "" in names or len(names) != len(pous) or not scheduled.issubset(names)
    if native_pous is not None and (len(names) != len(native_pous) or names != {n.casefold() for n in native_pous}):
        unknown = True
    for pou in pous:
        if pou.get("pouType") not in _POU_TYPES.values():
            unknown = True
            continue
        try:
            _, calls = _pou_references(pou)
            for instance, explicit, arguments in calls:
                binding = _ld_variable(original, pou, instance, "FB instance", required=False)
                if binding is None:
                    if explicit or instance.casefold() == target:
                        unknown = True
                    continue
                types = binding[1].findall("./{*}type/*")
                if len(types) != 1 or types[0].tag != _tag("derived") or not types[0].get("name"):
                    unknown = True
                    continue
                kind = types[0].get("name").casefold()
                if explicit and explicit.casefold() != kind:
                    unknown = True
                elif kind == target:
                    sites.append((pou, arguments | {instance.casefold()}))
        except GX3ProtectionError:
            raise
        except (KeyError, ValueError, RecursionError):
            # This includes STParseError, indirect calls, free-form FBD and incomplete exports.
            unknown = True
    return None if unknown and not sites else sites


def _temporary_tokens(root):
    for element in root.iter():
        for text in (*element.attrib.values(), element.text or ""):
            if "temp" in text.casefold():
                for match in re.finditer(r"\bTemp(?:Convert|Arg)\d+\b", text, re.I):
                    yield match[0].casefold()


@dataclass(frozen=True)
class LadderFbStage:
    temporary: bytes
    restore: bytes
    caller: str
    call: LadderFbCall
    instantiated: bool
    detach: bytes | None

    @property
    def symbols(self):
        return (self.call.instance, *(value for _, value in self.call.in_outs))

    def check_removed(self, root):
        remaining = set(_temporary_tokens(root)).intersection(s.casefold() for s in self.symbols)
        if remaining:
            raise ValueError(f"Temporary LD FB symbols remain in XML: {sorted(remaining)}.")

    def check_private(self, original, requested, staged, actual, name, phase, cpu, normalize):
        """Check the referenced call before any cleanup can hide a bad binding."""
        caller = None if phase == "retained" else _native_pou(staged, self.caller, "program")
        check_declaration_readback(requested if caller is None else staged, actual)
        definition = _native_pou(requested, name, "functionBlock")
        check_ladder_dependencies(original, requested, actual, name)
        if phase == "referenced":
            check_ladder_calls(original, staged, actual, self.caller, (self.call,), "append", normalize, cpu=cpu)
        elif phase == "retained":
            self.check_removed(actual)
        check_ladder_context(original, definition, actual, staged_caller=caller, detached=phase == "detached")


def stage_unused_ladder_fb(original, payload, name, cpu, *, native_pous=None, reserved=()):
    """Prepare a private reference only when all potential calls have been accounted for."""
    sites = _ladder_fb_calls(original, name, native_pous=native_pous)
    if sites is None:
        raise ValueError(f"Cannot determine whether {name} is called. Check FBD, ST and LD caller sources.")
    if sites:
        return None
    instantiated = name.casefold() in _derived_names(original)
    scheduled = {node.get("name") for node in original.findall(".//{*}resource/{*}pouInstance")}
    programs = [p for p in original.findall("./{*}types/{*}pous/{*}pou[@pouType='program']")
                if p.get("name") in scheduled and p.find("./{*}body/{*}LD") is not None]
    if len(programs) != 1:
        raise ValueError("An unused LD FB needs one unambiguous scheduled LD Program for private conversion.")
    program, = programs
    caller = program.get("name")
    staged = ET.fromstring(payload)
    existing = set(_temporary_tokens(original)) | set(_temporary_tokens(staged))
    existing.update(label.casefold() for label in reserved if label)

    def fresh(prefix):
        for index in range(len(existing) + 1):
            candidate = f"{prefix}{index}"
            if candidate.casefold() not in existing:
                existing.add(candidate.casefold())
                return candidate

    instance = fresh("TempConvert")
    labels = [dict(name=instance, data_type=name)]
    structures = _ld_structures(original) if cpu in _LD_TYPED_CPUS else None
    inputs, _ = _ld_fb_pins(_native_pou(original, name, "functionBlock"), structures)
    bindings = []
    for formal, pin in inputs.items():
        if pin.in_out:
            argument = fresh("TempArg")
            labels.append(dict(name=argument, data_type=pin.data_type))
            bindings.append((formal, argument))
    call = LadderFbCall(instance, (), (), (), None, tuple(bindings))
    temporary, _, _, _ = ladder_mld_import_xml(
        original, LadderMld((call,), ()), pou_name=caller, mode="append", cpu=cpu, local_labels=labels)
    caller_import = ET.fromstring(temporary)
    callers = caller_import.find("./{*}types/{*}pous")
    staged.find("./{*}types/{*}pous").append(callers[0])
    callers[0] = deepcopy(program)

    def serialize(root):
        return ET.tostring(root, encoding="utf-16", xml_declaration=True)

    restore = serialize(caller_import)
    detach = None
    interface = callers[0].find(_tag("interface"))
    if interface is not None:
        # Omitting the interface retains the current label table. Never replace a
        # nonempty table while the native caller still refers to temporary labels.
        callers[0].remove(interface)
        if instantiated:
            restore = serialize(caller_import)
        elif interface.find("./*/{*}variable") is not None:
            detach = serialize(caller_import)
    return LadderFbStage(serialize(staged), restore, caller, call, instantiated, detach)


def declaration_import_xml(original, cpu, *, structs=(), global_labels=(), local_labels=(), new_pous=(),
                           fbd_library_types=(), fbd_version=None):
    """Use native exported objects for overwrite imports so untouched declarations survive."""
    if cpu not in DECLARATION_CPUS or original.tag != _tag("project"):
        raise ValueError(f"Declarations require a supported GX Works3 PLCopen export for {cpu}.")
    result = ET.Element(_tag("project"))
    for name in ("fileHeader", "contentHeader"):
        header = original.find(_tag(name))
        if header is None:
            raise ValueError(f"Missing PLCopen {name}.")
        result.append(deepcopy(header))
    types = _add(result, "types")
    data_types, pous = _add(types, "dataTypes"), _add(types, "pous")
    configurations = _add(_add(result, "instances"), "configurations")
    config = _add(configurations, "configuration", name="")
    alias = gx3_native_menu_alias(cpu)
    _data(result, "projectPlcType", name=alias.name if alias else cpu)
    names = {node.get("name").casefold(): node.get("name") for node in original.findall("./{*}types/{*}dataTypes/{*}dataType")}
    structures = {key: names[key] for key in _ld_structures(original)}
    old_pous = {node.get("name").casefold(): node for node in original.findall("./{*}types/{*}pous/{*}pou")}
    available_types = {**ST_LIBRARY_FB_TYPES, **names, **{key: value.get("name") for key, value in old_pous.items()
                                  if value.get("pouType") == "functionBlock"}}
    if fbd_library_types and set(fbd_library_types) - instance_types(cpu, fbd_version):
        raise ValueError("FBD library types must be instance types in this CPU's FBD catalog")
    available_types.update({name.casefold(): name for name in fbd_library_types})
    for spec in structs:
        name = _identifier(spec["name"], cpu)
        if name.casefold() in available_types or name.casefold() in old_pous:
            raise ValueError(f"Structure or POU already exists: {name}.")
        node = _add(data_types, "dataType", name=name)
        struct = _add(_add(node, "baseType"), "struct")
        _rows(struct, spec["fields"], cpu=cpu, type_names=available_types)
        structures[name.casefold()] = available_types[name.casefold()] = name
    for spec in new_pous:
        name = _identifier(spec["name"], cpu)
        key = name.casefold()
        if key in old_pous or key in available_types:
            raise ValueError(f"Structure or POU already exists: {name}.")
        old_pous[key] = None
        if spec["pou_type"] == "function_block":
            available_types[key] = name
    if global_labels:
        source = original.find(".//{*}globalVars[@name='Global']")
        globals_ = deepcopy(source) if source is not None else ET.Element(_tag("globalVars"), name="Global")
        if any(spec.get("class", "VAR_GLOBAL") != "VAR_GLOBAL" for spec in global_labels):
            raise ValueError("Only VAR_GLOBAL is supported in global_labels.")
        _rows(globals_, global_labels, cpu=cpu, type_names=available_types, allow_device=True)
        config.append(globals_)
    local_owners = set()
    local_edits = []
    for record in local_labels:
        owner_name = record["pou"]
        name = owner_name.casefold() if isinstance(owner_name, str) else ""
        owner = old_pous.get(name)
        kind = next((key for key, value in _POU_TYPES.items()
                     if owner is not None and owner.get("pouType") == value), None)
        if (kind is None or name in local_owners or
                (owner.find("./{*}body/{*}ST/{*}html") is None and
                 (kind != "program" or owner.find("./{*}body/{*}LD") is None))):
            raise ValueError(f"local_labels requires a unique existing ST POU or LD Program: {record['pou']}.")
        local_owners.add(name)
        candidate = deepcopy(owner)
        _check_st_fb_input_names(cpu, dict(pou_type=kind, local_labels=record["declarations"]))
        _local_rows(candidate, record["declarations"], cpu, available_types, _LOCAL_CLASSES[kind])
        local_edits.append(candidate)
    folders = {item.get("type"): item.get("name") for item in original.findall(".//{*}projectFolders/{*}folder")}
    used_folders, programs = {}, []
    for spec in new_pous:
        folder = _new_pou(pous, spec, cpu=cpu, type_names=available_types, folders=folders, structures=structures)
        if folder:
            used_folders[folder[0]] = folder[1]
        else:
            programs.append(spec["name"])
    pous.extend(local_edits)
    if used_folders:
        metadata = _data(result, "projectFolders")
        for folder_type, name in used_folders.items():
            options = {"functionBlockType": "subroutine"} if folder_type == "functionBlock" else {}
            _add(metadata, "folder", name=name, type=folder_type, **options)
    if programs:
        _append_scan_pous(config, original, programs)
    return ET.tostring(result, encoding="utf-16", xml_declaration=True)
