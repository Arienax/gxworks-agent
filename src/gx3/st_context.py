# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""ST scopes belong to one decoded GX3 snapshot, including LD inline blocks."""
from collections import defaultdict
from copy import deepcopy

from plc.st_references import STAnalysis
from plc.target_identity import gx3_target_identity
from gxw.declarations import _type_parts
from .labels import DECLARATION_PRIMITIVES, declaration_type, label_group_names, label_type
from .stdb import st_interfaces


def _enable_pins():
    return [dict(name="EN", data_type="BOOL", class_name="VAR_INPUT"),
            dict(name="ENO", data_type="BOOL", class_name="VAR_OUTPUT")]


def draft_context(context, *, structs=(), global_labels=(), local_labels=(), new_pous=()):
    """Project the same upserts as the XML import, leaving the saved snapshot intact."""
    draft = dict(context)
    for key in ("globals", "structures", "pous"):
        draft[key] = deepcopy(context.get(key, []))
    draft.setdefault("configuration", {"compile_options": {"global_variable_hiding": True}})
    structures = {s["name"].casefold(): s["name"] for s in (*draft["structures"], *structs)}

    def merge(rows, specs, default_class="VAR"):
        by_name = {row["name"].casefold(): row for row in rows}
        seen = set()
        for spec in specs:
            key = spec["name"].casefold()
            if key in seen:
                raise ValueError(f"Duplicate label: {spec['name']}.")
            seen.add(key)
            row = by_name.get(key)
            category = spec.get("class", default_class)
            if row is None:
                row = dict(name=spec["name"], class_name=category)
                rows.append(row)
            elif row["class_name"] != category:
                raise ValueError(f"Cannot change the declaration class of {spec['name']}.")
            dtype = spec["data_type"]
            if dtype.lstrip().upper().startswith("ARRAY"):
                base, bounds = _type_parts(dtype)
                if bounds and (base.upper() in DECLARATION_PRIMITIVES or base.casefold() in structures):
                    dtype = declaration_type(structures.get(base.casefold(), base.upper()), bounds)
            row["data_type"] = dtype
            if "device" in spec:
                row["device"] = spec["device"]
            if "initial" in spec:
                value = spec["initial"]
                row["initial_value"] = "" if value is None else str(value)

    for spec in structs:
        members = []
        merge(members, spec["fields"])
        draft["structures"].append(dict(name=spec["name"], status="available", members=members))
    if global_labels:
        tables = draft["globals"]
        if len(tables) == 1:
            merge(tables[0]["declarations"], global_labels, "VAR_GLOBAL")
        else:
            # Unidentified global groups must not silently inherit another table's addresses.
            rows = []
            merge(rows, global_labels, "VAR_GLOBAL")
            tables.append(dict(source="Global", declarations=rows))
    if "pous" not in context:
        draft["selected_source"] = dict(program="ProgPou", name="ProgPou")
    selected = draft.get("selected_source")
    owners = {p["name"].casefold(): p for p in draft["pous"]}
    for group in local_labels:
        name = group["pou"]
        owner = owners.get(name.casefold())
        if owner is None:
            if not selected or selected["name"].casefold() != name.casefold():
                continue
            owner = dict(program=selected["program"], name=name, language="st", kind="program", declarations=[])
            draft["pous"].append(owner)
        merge(owner["declarations"], group["declarations"])
    for spec in new_pous:
        rows = _enable_pins() if spec["pou_type"] == "function_block" else []
        merge(rows, spec.get("local_labels", ()))
        draft["pous"].append(dict(program=spec["name"], name=spec["name"], language=spec.get("language", "st"),
                                  kind=spec["pou_type"], declarations=rows, return_type=spec.get("return_type")))
    return draft


def check_draft_in_outs(context, caller, calls, new_blocks):
    """Check unambiguous draft instances before saving new definitions on the private copy."""
    blocks = {p["name"].casefold(): p for p in context["pous"]
              if p["kind"] == "function_block" and p["name"].casefold() in new_blocks}
    locals_ = [r for p in context["pous"] if p["name"].casefold() == caller.casefold() for r in p["declarations"]]
    globals_ = [r for group in context["globals"] for r in group["declarations"]]
    for call in calls:
        for scope in (locals_, globals_):
            matches = [r for r in scope if r["name"].casefold() == call.instance.casefold()]
            if matches:
                if len(matches) == 1 and (block := blocks.get(matches[0]["data_type"].casefold())):
                    call.check_in_outs(r["name"] for r in block["declarations"] if r["class_name"] == "VAR_IN_OUT")
                break


class GX3STContext:
    def __init__(self, project):
        self.cpu = project["cpu"]
        self.interfaces = st_interfaces(project["labels"])
        self._blocks = {}
        self._unresolved = defaultdict(set)
        self.declarations = dict(globals=[], structures=[], pous=[],
                                 configuration={"compile_options": {"global_variable_hiding": True}})
        groups = project["labels"].get("groups", {})
        names = label_group_names(groups)
        for source in project["sources"]:
            if source.get("label_id") and source.get("kind") in {"FUNCTION_BLOCK", "PROGRAM"}:
                names.setdefault(source["label_id"], source["name"])
        # Native Program local tables can lack the -1 owner row. Do not guess
        # the correspondence when more than one Program or table is possible.
        programs = [s for s in project["sources"] if s.get("kind") == "PROGRAM"]
        locals_ = [g["LabelID"] for g in groups.values() if g["scope"] == "local"]
        if (len(locals_) == len(programs) == 1 and
                all(s.get("kind") in {"PROGRAM", "FUNCTION", "FUNCTION_BLOCK"} for s in project["sources"])):
            names.setdefault(locals_[0], programs[0]["name"])
        for group in groups.values():
            scope, table = group["scope"], group["LabelID"]
            owner = names.get(table)
            rows = [dict(name=row["name"], data_type=label_type(row), device=row["device"],
                         class_name=row["class"], row_id=row["RowID"])
                    for row in group["rows"] if row["RowID"] >= 0 and row["name"]]
            if scope == "global":
                self.declarations["globals"].append(dict(source=table, declarations=rows))
            elif scope == "struct" and owner:
                self.declarations["structures"].append(dict(name=owner, members=rows, status="available"))
            elif scope in {"local", "function", "function_block"}:
                matches = [p for p in project["sources"] if owner and p["name"].casefold() == owner.casefold()]
                if len(matches) != 1:
                    if not owner or matches:
                        self._unresolved[owner.casefold() if owner else None].update(r["name"].upper() for r in rows)
                    continue
                source = matches[0]
                if scope == "function_block" and {"EN", "ENO"} <= {
                        r["name"] for r in group["rows"] if r["RowID"] < 0}:
                    rows.extend(_enable_pins())
                return_type = next((r["type"] for r in group["rows"] if r["RowID"] == -1), "")
                self.declarations["pous"].append(dict(program=source["member"], name=source["name"],
                    language=source["language"].lower(), labels=table,
                    kind="program" if scope == "local" else scope, declarations=rows,
                    **({"return_type": return_type} if scope == "function" else {})))
        # A program without a label table still owns the first local labels
        # submitted with its body. Retain the source identity for draft binding.
        mapped = {p["program"] for p in self.declarations["pous"]}
        for source in programs:
            if source["member"] not in mapped:
                self.declarations["pous"].append(dict(program=source["member"], name=source["name"],
                    language=source["language"].lower(), kind="program", declarations=[]))

    def for_source(self, source):
        if source is None:
            return dict(self.declarations)
        unresolved = self._unresolved.get(None, set()) | self._unresolved.get(source["name"].casefold(), set())
        return dict(self.declarations, selected_source=dict(program=source["member"], name=source["name"]),
                    unresolved_locals=unresolved)

    def block(self, source, block, kind):
        if not gx3_target_identity(self.cpu):
            return None
        key = source["member"], kind, block["id"]
        if key not in self._blocks:
            self._blocks[key] = STAnalysis(block["source"], self.cpu, language=kind, parsed=block.get("parsed"),
                                           references=block["references"], project_context=self.for_source(source),
                                           interfaces=self.interfaces)
        return self._blocks[key]
