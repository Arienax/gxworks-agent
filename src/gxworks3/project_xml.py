# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Build the PLCopen document for a narrowly scoped GX Works3 import."""
from copy import deepcopy
import re
from xml.etree import ElementTree as ET

from plc.st_frontend import STParseError, parse_body, parse_initializer
from plc.validation import parse_device_reference

_PLCOPEN = "http://www.plcopen.org/xml/tc6_0201"
_MITSUBISHI = "http://www.mitsubishielectric.com/xml/"
_XHTML = "http://www.w3.org/1999/xhtml"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}", re.ASCII)
_ARRAY = re.compile(r"ARRAY\s*\[\s*(-?\d{1,6})\s*\.\.\s*(-?\d{1,6})\s*\]\s+OF\s+([A-Za-z_][A-Za-z0-9_]*)", re.I | re.ASCII)
_PRIMITIVES = frozenset({"BOOL", "INT", "DINT", "WORD", "DWORD", "REAL", "TIME"})
_RESERVED = _PRIMITIVES | frozenset(
    ("ARRAY OF STRUCT END_STRUCT TYPE END_TYPE TRUE FALSE VAR VAR_INPUT VAR_OUTPUT VAR_IN_OUT VAR_GLOBAL END_VAR "
     "PROGRAM END_PROGRAM FUNCTION END_FUNCTION FUNCTION_BLOCK END_FUNCTION_BLOCK "
     "IF THEN ELSE ELSIF END_IF CASE END_CASE FOR TO BY DO END_FOR WHILE END_WHILE REPEAT UNTIL END_REPEAT "
     "RETURN EXIT CONTINUE AND OR XOR NOT MOD").split()
)
_CLASSES = {"VAR": "localVars", "VAR_INPUT": "inputVars", "VAR_OUTPUT": "outputVars", "VAR_IN_OUT": "inOutVars"}
_POU_TYPES = {"program": "program", "function_block": "functionBlock", "function": "function"}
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


def _identifier(value, cpu):
    if (not isinstance(value, str) or not _IDENTIFIER.fullmatch(value) or value == "_"
            or value.upper() in _RESERVED or parse_device_reference(value, cpu) is not None):
        raise ValueError(f"Invalid GX Works3 identifier: {value!r}.")
    return value


def _text(value, label, limit):
    if not isinstance(value, str) or len(value) > limit or _XML_INVALID.search(value):
        raise ValueError(f"Invalid {label} text.")
    return value


def _data_type(text, type_names):
    text = _text(text, "data type", 180).strip()
    array = _ARRAY.fullmatch(text)
    node = ET.Element(_tag("type"))
    parent = node
    if array:
        lower, upper = map(int, array.group(1, 2))
        if not -32768 <= lower <= upper <= 32767:
            raise ValueError("Array bounds must be ordered signed 16-bit integers.")
        group = _add(node, "array")
        _add(group, "dimension", lower=str(lower), upper=str(upper))
        parent = _add(group, "baseType")
        text = array[3]
    if text.upper() in _PRIMITIVES:
        _add(parent, text.upper())
    elif text.casefold() in type_names:
        _add(parent, "derived", name=type_names[text.casefold()])
    else:
        raise ValueError(f"Unknown or unsupported GX Works3 data type: {text!r}.")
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
    if not value or ";" in value or _ARRAY.fullmatch(data_type) or data_type.upper() not in _PRIMITIVES:
        raise ValueError("Provide a scalar initial value for a supported primitive type.")
    try:
        parse_initializer(value, data_type.upper(), gx3=True)
    except (STParseError, ValueError, IndexError) as error:
        raise ValueError(f"Invalid {data_type} initial value.") from error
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
        raise ValueError(f"Unsupported device assignment for {data_type}: {value!r}.")
    row.set("address", parsed["text"])


def _variable(spec, *, parent, cpu, type_names, position, existing=None, allow_device=False):
    name = _identifier(spec.get("name"), cpu)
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


def _new_pou(target, spec, *, cpu, type_names, folders):
    name = _identifier(spec["name"], cpu)
    kind = spec["pou_type"]
    if spec.get("language", "st") != "st" or kind not in _POU_TYPES or "rungs" in spec:
        raise ValueError("Only verified Structured Text POU types can be added.")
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
    allowed = {"VAR"}
    if kind == "function":
        dtype = spec.get("return_type")
        if not isinstance(dtype, str) or dtype.upper() not in _PRIMITIVES:
            raise ValueError(f"{name} needs a primitive return_type.")
        interface = _add(pou, "interface")
        _add(_add(interface, "returnType"), dtype.upper())
        allowed.add("VAR_INPUT")
    elif "return_type" in spec:
        raise ValueError("Only a function has a return_type.")
    if kind == "function_block":
        allowed.update(("VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT"))
    if spec.get("local_labels"):
        _local_rows(pou, spec["local_labels"], cpu, type_names, allowed)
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


def declaration_import_xml(original, cpu, *, structs=(), global_labels=(), local_labels=(), new_pous=()):
    """Use native exported objects for overwrite imports so untouched declarations survive."""
    if cpu not in {"FX5U", "R04CPU"} or original.tag != _tag("project"):
        raise ValueError("Declarations require a verified FX5U or R04CPU PLCopen export.")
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
    _data(result, "projectPlcType", name=cpu)
    names = {node.get("name").casefold(): node.get("name") for node in original.findall("./{*}types/{*}dataTypes/{*}dataType")}
    old_pous = {node.get("name").casefold(): node for node in original.findall("./{*}types/{*}pous/{*}pou")}
    available_types = {**names, **{key: value.get("name") for key, value in old_pous.items()
                                  if value.get("pouType") == "functionBlock"}}
    for spec in structs:
        name = _identifier(spec["name"], cpu)
        if name.casefold() in available_types or name.casefold() in old_pous:
            raise ValueError(f"Structure or POU already exists: {name}.")
        node = _add(data_types, "dataType", name=name)
        struct = _add(_add(node, "baseType"), "struct")
        _rows(struct, spec["fields"], cpu=cpu, type_names=available_types)
        available_types[name.casefold()] = name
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
        name = _identifier(record["pou"], cpu).casefold()
        owner = old_pous.get(name)
        if (owner is None or owner.get("pouType") != "program" or
                owner.find("./{*}body/{*}ST/{*}html") is None or name in local_owners):
            raise ValueError(f"local_labels requires a unique existing ST Program: {record['pou']}.")
        local_owners.add(name)
        candidate = deepcopy(owner)
        _local_rows(candidate, record["declarations"], cpu, available_types, {"VAR"})
        local_edits.append(candidate)
    folders = {item.get("type"): item.get("name") for item in original.findall(".//{*}projectFolders/{*}folder")}
    used_folders, programs = {}, []
    for spec in new_pous:
        folder = _new_pou(pous, spec, cpu=cpu, type_names=available_types, folders=folders)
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
