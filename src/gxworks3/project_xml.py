# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Build the PLCopen document for a narrowly scoped GX Works3 import."""
from copy import deepcopy
import re
from xml.etree import ElementTree as ET

from gx3.labels import (DECLARATION_PRIMITIVES as _PRIMITIVES, ST_LIBRARY_FB_TYPES, ST_LOCAL_NAME_CONFLICTS,
                        validate_declaration_name as _identifier, validate_initial_value)
from gx3.fbd_catalog import instance_types
from gx3.ld_mld import LadderFbCall, LadderFunCall
from gx3.native_support import DECLARATION_CPUS
from gxw.declarations import _type_parts
from plc.st_frontend import STParseError, parse_body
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
            raise ValueError("FX5U ST function block input 'Stop' conflicts with native mnemonic STOP. "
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
        if spec["pou_type"] == "function":
            _require_function_input(spec)


def preflight_st_declarations(cpu, context, *, structs=(), global_labels=(), local_labels=(), new_pous=()):
    """Use the import writer's type, initializer, class and address rules for draft labels."""
    preflight_declarations(cpu, structs=structs, global_labels=global_labels, local_labels=local_labels, new_pous=new_pous)
    if cpu not in DECLARATION_CPUS:
        raise ValueError(f"ST declaration import is unavailable for {cpu}.")
    owners = {p["name"].casefold(): p["kind"] for p in context.get("pous", ())}
    known = {**ST_LIBRARY_FB_TYPES, **{p["name"].casefold(): p["name"] for p in context.get("structures", ())}}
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
            known[key] = spec["name"]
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
        _local_rows(ET.Element(_tag("pou"), name=spec["name"]), spec.get("local_labels", ()),
                    cpu, known, _LOCAL_CLASSES[kind])


def _text(value, label, limit):
    if not isinstance(value, str) or len(value) > limit or _XML_INVALID.search(value):
        raise ValueError(f"Invalid {label} text.")
    return value


def _data_type(text, type_names):
    raw = _text(text, "data type", 180).strip()
    text, bounds = _type_parts(raw)
    node = ET.Element(_tag("type"))
    parent = node
    if bounds:
        if len(bounds) > 3 or any(not -32768 <= low <= high <= 32767 for low, high in bounds):
            raise ValueError("Use one to three dimensions with ordered signed 16-bit array bounds.")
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
                         "X/Y 地址请直接在 ST 正文引用。")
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


def _declaration_fields(node):
    """Compare declaration content without vendor timestamps or editor line numbers."""
    def shape(element):
        if element is None:
            return None
        return (element.tag, sorted(element.attrib.items()), (element.text or "").strip(),
                tuple(shape(child) for child in element if child.tag != _tag("addData")))

    def variables(parent):
        if parent is None:
            return ()
        rows = []
        for row in parent.findall(_tag("variable")):
            comment = row.find(".//{*}variableComments/{*}comment[@number='7']/{*}html")
            rows.append((row.get("name"), row.get("address"), shape(row.find(_tag("type"))),
                         shape(row.find(_tag("initialValue"))), comment.text if comment is not None else None))
        return tuple(rows)

    if node.tag == _tag("dataType"):
        return variables(node.find("./{*}baseType/{*}struct"))
    if node.tag == _tag("globalVars"):
        return variables(node)
    if node.tag == _tag("resource"):
        return tuple(row.get("name") for row in node.findall(_tag("pouInstance")))
    groups = tuple((group.tag, variables(group)) for group in node.findall("./{*}interface/*")
                   if group.find(_tag("variable")) is not None)
    st = node.find("./{*}body/{*}ST/{*}html")
    return (node.get("pouType"), groups, shape(node.find("./{*}interface/{*}returnType")),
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


def ladder_mld_contents(pou):
    """Read Mitsubishi's ordered ladder and Inline ST records from one POU."""
    body = pou.find("./{*}body/{*}addData/{*}data/{*}bodyMLD")
    if body is None:
        raise ValueError("GX Works3 did not export bodyMLD for the selected LD Program.")
    lines = tuple(row.attrib["content"] for row in body.findall(_tag("instruction")))
    if sum(line == "END" for line in lines) != 1:
        raise ValueError("The LD Program must contain a single END instruction.")
    return lines


def _ld_fb_instance(original, program, name):
    local = program.findall("./{*}interface/*/{*}variable")
    globals_ = original.findall("./{*}instances/{*}configurations/{*}configuration/{*}globalVars/{*}variable")
    matches = [row for row in local if row.get("name", "").casefold() == name.casefold()]
    if not matches:
        matches = [row for row in globals_ if row.get("name", "").casefold() == name.casefold()]
    if len(matches) != 1:
        raise ValueError(f"Select a unique local or global FB instance: {name}.")
    variable = matches[0]
    derived = variable.find("./{*}type/{*}derived")
    type_name = derived.get("name", "") if derived is not None else ""
    block = [pou for pou in original.findall("./{*}types/{*}pous/{*}pou[@pouType='functionBlock']")
             if pou.get("name", "").casefold() == type_name.casefold()]
    if len(block) != 1:
        raise ValueError(f"{name} must be declared as a project Function Block instance.")
    return variable.get("name"), block[0]


def _ld_pou_pins(pou, section):
    pins = {}
    for row in pou.findall(f"./{{*}}interface/{{*}}{section}/{{*}}variable"):
        name = row.get("name")
        dtype = row.find(_tag("type"))
        if not name or dtype is None or len(dtype) != 1:
            raise ValueError(f"Cannot read a pin of {pou.get('name')}.")
        kind = dtype[0].tag.rsplit("}", 1)[-1].upper()
        if kind != "BOOL" and kind not in _PIN_MOVE:
            raise ValueError(f"{pou.get('name')}.{name} has an unsupported LD pin type: {kind}.")
        pins[name] = kind
    return pins


def _ld_transfer(kind, source, target):
    if kind == "BOOL":
        return f"LD {source}", f"OUT {target}"
    return "LD TRUE", f"{_PIN_MOVE[kind]} {source} {target}"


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


def _ld_pin_moves(bindings, pins, owner, *, instance=None, reading=False):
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
    for name, kind in pins.items():
        if name.casefold() not in actual:
            continue
        left, right = actual[name.casefold()], f"{instance}.{name}" if instance else name
        if reading:
            left, right = right, left
        yield from _ld_transfer(kind, left, right)


def _ld_fb_call(original, program, call):
    instance, pou = _ld_fb_instance(original, program, call.instance)
    owner = f"{instance} ({pou.get('name')})"
    if pou.findall("./{*}interface/{*}inOutVars/{*}variable"):
        raise ValueError("LD calls with VAR_IN_OUT pins are unavailable.")
    enabled = pou.find("./{*}addData/{*}data/{*}pouProperties[@isEnEno='true']") is not None
    if not enabled and (call.enable or call.eno is not None):
        raise ValueError(f"{instance}'s FB declaration does not use EN/ENO.")
    inputs = _ld_pou_pins(pou, "inputVars")
    outputs = _ld_pou_pins(pou, "outputVars")
    yield ";*;FB BLK START"
    if enabled:
        yield from call.enable or ("LD SM400",)
        yield f"OUT {instance}.EN"
    yield from _ld_pin_moves(call.inputs, inputs, owner, instance=instance)
    yield f"FBCALL {pou.get('name')} ({instance})"
    if enabled:
        yield "EN IN:BOOL"
    yield from (f"{name} IN:{kind}" for name, kind in inputs.items())
    if enabled:
        yield "ENO OUT:BOOL"
    yield from (f"{name} OUT:{kind}" for name, kind in outputs.items())
    if call.eno is not None:
        yield f"LD {instance}.ENO"
        yield f"OUT {call.eno}"
    yield from _ld_pin_moves(call.outputs, outputs, owner, instance=instance, reading=True)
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
    yield from (f"{pin} IN:{kind}" for pin, kind in inputs.items())
    yield f"{name} OUT:{kind}"
    yield from _ld_transfer(kind, name, call.result)
    yield ";*;FUN BLK END"


def ladder_mld_import_xml(original, ladder, *, pou_name=None, mode="replace", cpu, local_labels=(),
                          function_files=()):
    """Build a scoped overwrite import from a native LD Program export."""
    if original.tag != _tag("project") or mode not in ("replace", "append"):
        raise ValueError("Expected a GX Works3 PLCopen export and replace or append mode.")
    programs = [pou for pou in original.findall("./{*}types/{*}pous/{*}pou[@pouType='program']")
                if pou.find("./{*}body/{*}LD") is not None
                and (pou_name is None or pou.get("name", "").casefold() == pou_name.casefold())]
    if len(programs) != 1:
        raise ValueError("Select a unique native LD Program for bodyMLD import.")
    selected = deepcopy(programs[0])
    if mode == "append":
        old = ladder_mld_contents(selected)
        end_index = old.index("END")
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
    new = []
    for line in ladder.instructions:
        if isinstance(line, LadderFbCall):
            new.extend(_ld_fb_call(original, selected, line))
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
    contents = (*main, "END", *inline)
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
    return ET.tostring(result, encoding="utf-16", xml_declaration=True), selected.get("name"), contents, refreshed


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
