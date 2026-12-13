# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""ST scopes belong to one decoded GX3 snapshot, including LD inline blocks."""
from collections import defaultdict

from plc.st_references import STAnalysis
from plc.target_identity import gx3_target_identity
from .labels import label_group_names
from .stdb import st_interfaces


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
        for group in groups.values():
            scope, table = group["scope"], group["LabelID"]
            owner = names.get(table)
            rows = [dict(name=row["name"], data_type=row["type"], device=row["device"],
                         class_name=row["class"], row_id=row["RowID"])
                    for row in group["rows"] if row["RowID"] != -1 and row["name"]]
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
                self.declarations["pous"].append(dict(program=source["member"], name=source["name"],
                    language=source["language"].lower(), labels=table,
                    kind="program" if scope == "local" else scope, declarations=rows))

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
