# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Relational label, structure, array and device allocation metadata."""
from collections import defaultdict

from .container import read_database

_COLUMNS = {1: "class", 2: "name", 3: "type", 6: "initial", 7: "device", 15: "comment"}
_TYPES = {5121: "local", 5122: "global", 5123: "struct", 5125: "function", 5126: "function_block"}
_DATA_TYPES = {1: "BOOL", 2: "WORD", 3: "DWORD", 4: "INT", 5: "DINT", 6: "REAL", 8: "TIME"}


def label_group_names(groups):
    names = defaultdict(set)
    for group in groups.values():
        for row in group["rows"]:
            if row["RowID"] == -1 and row["name"]:
                names[group["LabelID"]].add(row["name"])
            if row["type_code"] == 99 and row["type"]:
                for label in row["related_labels"]:
                    if groups.get(label, {}).get("scope") in {"struct", "function_block"}:
                        names[label].add(row["type"])
    return {key: next(iter(values)) for key, values in names.items() if len(values) == 1}


def read_labels(data, member):
    with read_database(data, member) as db:
        def rows(table):
            # These table names are part of the verified schema.
            return [dict(row) for row in db.execute(f'SELECT * FROM "{table}"')]

        columns = rows("ColumnDefineMst")
        mapping = rows("ColumnMappingMst")
        groups = {row["LabelID"]: dict(row, scope=_TYPES.get(row["LabelTypeID"], "unknown"), rows=[])
                  for row in rows("LabelTbl")}
        values = defaultdict(dict)
        for value in rows("ColumnDataTbl"):
            key = value["LabelID"], value["RowID"]
            values[key][value["ColumnID"]] = (value["ColumnStrValue"], value["ColumnIntValue"])

        dimensions = defaultdict(list)
        for dim in sorted(rows("ArrayInfoTbl"), key=lambda d: d["ArrayNo"]):
            dimensions[dim["LabelID"], dim["RowID"]].append(
                dict(index=dim["ArrayNo"], start=dim["StartNo"], count=dim["ArrayCount"]))
        relations = defaultdict(list)
        for relation in rows("RowRelationTbl"):
            relations[relation["LabelID"], relation["RowID"]].append(relation["RelatedLabelID"])
        allocations = rows("DeviceAssignTbl")
        instances = rows("InstanceLayerTbl")
        for row in sorted(rows("RowTbl"), key=lambda r: (r["LabelID"], r["RowNo"], r["RowID"])):
            key = row["LabelID"], row["RowID"]
            cells = values[key]
            fields = {field: cells.get(column, ("", None))[0] for column, field in _COLUMNS.items()}
            type_code = cells.get(3, ("", None))[1]
            if not fields["type"] and type_code is not None:
                fields["type"] = _DATA_TYPES.get(type_code, f"unknown_type:{type_code}")
            groups[row["LabelID"]]["rows"].append(
                dict(row, **fields, type_code=type_code, dimensions=dimensions[key],
                     related_labels=relations[key], cells=cells))
        return dict(columns=columns, column_mapping=mapping, groups=groups,
                    allocations=allocations, instances=instances, structure_layers=rows("StructureLayerTbl"))
