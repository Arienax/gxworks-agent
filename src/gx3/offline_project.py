# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read GX3 projects and expose a JSON-compatible offline inspection receipt."""
from dataclasses import fields, is_dataclass
from pathlib import Path

from .comments import NON_NATIVE_COMMENT_WARNING, read_comments
from .container import read_container
from .fbddb import read_fbddb
from .labels import label_group_names, read_labels
from .lddb import read_lddb
from .memory import read_memory
from .metadata import read_metadata
from .models import AnalysisState, GX3FormatError, project_coverage
from .stdb import read_stdb, st_interfaces


def _capture(section, reader, states, fallback):
    try:
        return reader()
    except (GX3FormatError, TypeError, ValueError, KeyError) as error:
        states[section] = AnalysisState("unreadable", (f"{section}: {error}",))
        return fallback


def read_gx3_project(source: bytes | str | Path):
    container = read_container(source)
    metadata = read_metadata(container)
    cpu = metadata["cpu"]
    states = dict(metadata["section_states"])
    labels_data = container.members.get("LabelData.db")
    labels = (_capture("LabelData.db", lambda: read_labels(labels_data, "LabelData.db"), states, {})
              if labels_data is not None else {})
    interfaces = st_interfaces(labels)
    label_rows = {(group["LabelID"], row["RowID"]): row
                  for group in labels.get("groups", {}).values() for row in group["rows"]}
    comments, non_native_comment_members = [], []
    for name in container.with_suffix("_DC.db"):
        rows = _capture(name, lambda: read_comments(container.members[name], name, cpu,
                                                     non_native_members=non_native_comment_members), states, [])
        reasons = [NON_NATIVE_COMMENT_WARNING] if non_native_comment_members and non_native_comment_members[-1] == name else []
        if rows and any(not row["device"] or row["device"].startswith("unknown_devcode:") for row in rows):
            reasons.append(f"{name} includes unknown or scoped comment addresses")
        if reasons:
            prior = states.get(name, AnalysisState("partial"))
            states[name] = AnalysisState(prior.status, (*reasons, *prior.reasons))
        comments.extend(rows)
    memory = []
    for name in container.with_suffix("_DM.db"):
        ranges, state = _capture(name, lambda: read_memory(container.members[name], name),
                                 states, ([], None))
        if state and state.status != "checked":
            states[name] = state
        memory.extend(ranges)

    sources = []
    groups = labels.get("groups", {})
    group_names = label_group_names(groups)
    readers = {
        "LD": ("_LDDB.db", lambda data, name: read_lddb(data, name, cpu, metadata, interfaces, container,
                                                        labels=label_rows, groups=groups, group_names=group_names)),
        "ST": ("_STDB.db", lambda data, name: read_stdb(data, name, metadata, interfaces)),
        "FBD": ("_FBDDB.db", lambda data, name: read_fbddb(
            data, name, mil_data=container.members.get(name[:-len("_FBDDB.db")] + "_MilDB.db"),
            label_rows=label_rows, instance_rows=labels.get("instances", ()))),
    }
    for language, (suffix, reader) in readers.items():
        for name in container.with_suffix(suffix):
            item = _capture(name, lambda: reader(container.members[name], name), states, None)
            if item is not None:
                if "analysis_state" not in item:
                    item["analysis_state"] = project_coverage(
                        block["analysis_state"] for block in item.get("blocks", ()))
                states[name] = item["analysis_state"]
                sources.append(item)
            else:
                sources.append(dict(member=name, name=name, language=language, analysis_state=states[name]))
    for name in container.with_suffix("_SFCDB.db"):
        states[name] = AnalysisState("unsupported", ("SFC source decoding is unavailable",))
        sources.append(dict(member=name, name=name, language="SFC", analysis_state=states[name]))
    if not sources:
        states["sources"] = AnalysisState("unsupported", ("No supported GX3 source member was identified",))

    blocks = [block for item in sources if item["language"] == "LD" for block in item.get("blocks", ())]
    dirty = [block["id"] for block in blocks if block["compile_state"] == "stale"]
    if dirty or any(item.get("compile_state") == "stale" for item in sources if item["language"] == "FBD"):
        compile_state = "stale"
    elif blocks and all(item["language"] == "LD" and "blocks" in item for item in sources):
        compile_state = "translated"
    else:
        compile_state = "unconfirmed_offline"
    return dict(container=container, metadata=metadata, cpu=cpu, series=metadata["series"],
                sources=sources, labels=labels, comments=comments, memory=memory,
                non_native_comment_members=non_native_comment_members,
                dirty_rungs=dirty, compile_state=compile_state, section_states=states,
                analysis_state=project_coverage(states.values()))


def _select_sources(project, program):
    if program is None:
        return project["sources"]
    key = program.casefold()
    found = [item for item in project["sources"] if key in {item["name"].casefold(), item["member"].casefold()}]
    if not found and len(project["metadata"]["programs"]) == 1 and key == project["metadata"]["programs"][0].casefold():
        found = [item for item in project["sources"] if item.get("kind") == "PROGRAM" or item["language"] in {"LD", "FBD"}]
    if len(found) != 1:
        raise GX3FormatError(f"GX3 source selection {program!r} matched {len(found)} POUs")
    return found


def read_gx3_source(source, program=None):
    """Return source records with ASTs, raw device operands and coverage details."""
    return _select_sources(read_gx3_project(source), program)


def _public(value):
    if is_dataclass(value):
        return {field.name: _public(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        return {key: _public(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_public(item) for item in value]
    if isinstance(value, bytes):
        return value.hex()
    return value


def inspect_offline_project(raw, program=None):
    project = read_gx3_project(raw)
    container, metadata = project["container"], project["metadata"]
    groups = list(project["labels"].get("groups", {}).values())
    sources = _select_sources(project, program)
    return _public(dict(
        cpu=project["cpu"], series=project["series"], container=container.kind,
        fingerprint=container.fingerprint, programs=metadata["programs"], sources=sources,
        metadata=metadata,
        labels_summary=dict(groups=len(groups), labels=sum(len(group["rows"]) for group in groups),
                            structures=sum(group["scope"] == "struct" for group in groups)),
        comments_count=len(project["comments"]),
        dm_summary=dict(segments=len(project["memory"]), decoded=sum(row["values"] is not None for row in project["memory"])),
        compile_state=project["compile_state"], dirty_rungs=project["dirty_rungs"],
        analysis_state=project["analysis_state"], section_states=project["section_states"],
        capabilities=dict(offline_read=True, xref=True, trace_device=True, lint=True, diff=True,
                          tier1_write=container.kind == "zip" and project["series"] is not None,
                          native_compile_verified=False),
    ))
