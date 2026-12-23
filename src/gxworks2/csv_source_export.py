# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-bound, order-preserving re-serialization of an ordered CSV export.

:mod:`gxworks2.csv_export` refuses ordered instruction sources on purpose: the
graphical exporter would have to guess rung structure, and a guessed export is
worse than a clear refusal.  A CSV export whose drawing preview is incomplete is
still an unambiguous statement list, so this module writes the same two native
documents back from the ordered snapshot instead of from the drawing model:

* instruction order, opcode spelling and operand text come from the snapshot;
* step labels follow the source export's own steps by default, and the shared
  width catalogue is recomputed only to compare — a disagreement is reported as
  ``width_mismatch``/``width_unknown`` and never substituted silently;
* an edited snapshot is renumbered from the same shared catalogue, with the
  original step kept as row provenance instead of the current address;
* per-network leading statement rows, per-instruction statements and labels are
  written back verbatim;
* every written instruction row keeps its binding to the original CSV row.

:func:`verify_gxworks2_csv_source` compares the rewritten documents with the
snapshot and, when the original export is supplied, with the original export.
Identical instruction semantic hashes are the weakest useful statement here, so
statements, labels, step labels, network notes and the row binding are checked
separately.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

from gxworks2.csv_manager import (
    GXWORKS2_COMMENT_HEADER,
    GXWORKS2_HEADER,
    GXWORKS2_STATEMENT_MAX_BYTES,
    CSVManager,
)
from plc.instruction_steps import StepCursor, instruction_step_width


#: ``source`` keeps the export's own step labels; ``catalogue`` renumbers an
#: edited instruction sequence from the shared Core width rules.
STEP_SOURCES = ("source", "catalogue")


def st_global_labels_csv(declarations):
    """Export checked Program labels through the existing native CSV transport."""
    import io
    from gxworks2.engineering_files import _merge_label_csv
    from gxw.declarations import CLASS_CODES
    header = ['类', '标签名', '数据类型', '常量', '软元件', '地址', '注释']
    buffer = io.StringIO(newline='')
    csv.writer(buffer, delimiter='\t', quoting=csv.QUOTE_ALL, lineterminator='\r\n').writerows([['Global1'], header])
    rows, issues = [], []
    for original in declarations:
        row = dict(original)
        category = row.get('class_name', 'VAR')
        constant = category in {'VAR_CONSTANT', 'VAR_GLOBAL_CONSTANT'}
        if category not in {'VAR', 'VAR_CONSTANT', 'VAR_GLOBAL', 'VAR_GLOBAL_CONSTANT'}:
            issues.append({'code': 'ST_LABEL_EXPORT_SCOPE', 'name': row['name'],
                           'message': 'Global label CSV cannot preserve declaration class ' + category})
            continue
        if row.get('initial_value') and not constant:
            issues.append({'code': 'ST_LABEL_EXPORT_INITIALIZER', 'name': row['name'],
                           'initial_value': row['initial_value'],
                           'message': 'GX Works2 label CSV has no variable initializer column; configure this initial value in the project.'})
        row.update(class_code=CLASS_CODES['VAR_GLOBAL_CONSTANT' if constant else 'VAR_GLOBAL'])
        row.setdefault('comment', '')
        row.setdefault('initial_value', '')
        if row.get('member_devices'):
            issues.append({'code': 'ST_LABEL_EXPORT_MEMBERS', 'name': row['name'],
                           'message': 'Structure member addresses require project declaration editing.'})
        rows.append(row)
    return _merge_label_csv(buffer.getvalue().encode('utf-16'), rows), issues


def _bytes(value: str) -> int:
    return len(str(value or "").encode("gb18030"))


def _write_rows(path: Path, rows: Sequence[Sequence[str]], newline: str = "\r\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-16") as handle:
        csv.writer(handle, delimiter="\t", quoting=csv.QUOTE_ALL,
                   lineterminator=newline).writerows(rows)


def _instruction_rows(snapshot: Mapping[str, Any]):
    """Yield (network, position, record) in source order."""
    for network in snapshot.get("raw_networks") or []:
        for position, instruction in enumerate(network.get("raw_instructions") or []):
            if str(instruction.get("op") or "").strip():
                yield network, position, instruction


def _step_source(value: Any) -> str:
    chosen = str(value or "source").strip().lower()
    if chosen not in STEP_SOURCES:
        raise ValueError("step_source must be 'source' or 'catalogue', not " + repr(value))
    return chosen


def _identity_members(identity: Any) -> frozenset:
    """The CPU menu option's own members; one identity is its own member."""
    from plc.instruction_steps import target_members
    return frozenset(target_members(identity)) if identity else frozenset()


def target_state(snapshot: Mapping[str, Any], model: Any, *, plc_info: Any = None,
                 step_source: str = "source") -> Dict[str, Any]:
    """The one decision about the exported CPU and the PLC信息 line.

    The plan, the writer and the verifier all read this entry, so none of them
    can decide a header the others did not plan. Two facts stay separate:
    whether the computed CPU is the CPU the export states (a menu option is
    compatible with each of its members, and the members share one header), and
    whether the export's own header is reproduced verbatim, rebuilt for another
    CPU, or refused. Every rebuild and every requested header is checked against
    the target profile here, instead of being reported as done and rejected later.
    """
    from gxworks2.project_profiles import native_plc_info, native_project_profile

    source_model = str(snapshot.get("plc_model") or "").strip().upper() or None
    source_info = str(snapshot.get("plc_info") or "").strip()
    output_model = str(model or "").strip().upper() or None
    requested = None if plc_info is None else str(plc_info).strip()
    stated = bool(source_model and output_model)
    same_identity = bool(stated and _identity_members(source_model) & _identity_members(output_model))
    converted = bool(stated and not same_identity)
    # A source-preserving write reproduces the export's own header, so it cannot
    # also change the identity that header names.
    conflict = bool(converted and step_source == "source")
    profile = native_project_profile(output_model) if output_model else None
    expected_info = ""
    if profile is not None:
        try:
            expected_info = native_plc_info(output_model)
        except ValueError:
            profile, expected_info = None, ""

    entry: Dict[str, Any] = {
        "source_model": source_model,
        "output_model": output_model,
        "source_plc_info": source_info or None,
        "output_plc_info": None,
        "converted": converted,
        "status": "same",
        "reason": None,
        "identity": {"status": ("unstated" if not output_model else
                                "same" if same_identity or not source_model else "converted"),
                     "compatible": bool(same_identity or not source_model),
                     "reason": None},
        "header": {"status": "unstated", "text": None, "reason": None},
    }
    if stated and not same_identity:
        entry["identity"]["reason"] = (f"The computed CPU {output_model} is not the CPU the "
                                       f"export states ({source_model})")

    header = entry["header"]
    if requested is not None:
        if profile is not None and not profile.accepts_plc_info(requested):
            header.update(status="rejected", text=requested, expected=expected_info,
                          reason=(f"The requested PLC信息 line {requested!r} does not describe "
                                  f"the target CPU {output_model!r} ({expected_info!r})"))
        else:
            header.update(status="preserved" if requested == source_info else "requested",
                          text=requested)
    elif source_info and (conflict or not converted):
        # Same identity, or a refused conversion: keep the export's own header.
        header.update(status="preserved", text=source_info)
    elif output_model and expected_info:
        header.update(status="rebuilt" if source_info else "derived", text=expected_info,
                      reason=(f"Rebuilt the PLC信息 header for {output_model}; "
                              f"{source_model} stays as provenance" if source_info else None))
    elif source_info:
        header.update(status="preserved", text=source_info)
    entry["output_plc_info"] = header["text"] or None

    if header["status"] == "rejected":
        entry.update(status="mismatch", expected=expected_info, reason=header["reason"])
        return entry
    if conflict:
        entry.update(status="conflict",
                     reason=("A source-preserving write keeps the export's own CPU: "
                             f"{source_model} cannot be written as {output_model}; the "
                             "written header still names the source CPU"))
        return entry
    if converted:
        entry.update(status="converted",
                     reason=(f"Rebuilt the PLC信息 header for {output_model}; "
                             f"{source_model} stays as provenance"))
        return entry
    if not output_model and not entry["output_plc_info"]:
        entry.update(status="unstated",
                     reason="Neither the export nor the caller states a target CPU")
        return entry
    if output_model and profile is None:
        entry.update(status="unknown_target",
                     reason=f"No native PLC信息 format for {output_model}")
        return entry
    if profile is not None and entry["output_plc_info"] and \
            not profile.accepts_plc_info(entry["output_plc_info"]):
        # A retained header that the target profile does not describe must not be
        # written and later accepted: say so in the plan.
        entry.update(status="mismatch", expected=expected_info,
                     reason=(f"The PLC信息 line {entry['output_plc_info']!r} does not describe "
                             f"the target CPU {output_model!r} ({expected_info!r})"))
        return entry
    if header["status"] == "derived":
        entry.update(status="derived",
                     reason=f"Stated the target CPU {output_model} in the PLC信息 header")
    return entry


def step_width_plan(snapshot: Mapping[str, Any], *, plc_model: Any = None,
                    step_source: Any = "source", plc_info: Any = None,
                    storage_context: Any = None,
                    assume_default_allocation: bool = False,
                    text_encoding: str | None = None) -> Dict[str, Any]:
    """Expected step labels and width findings for one ordered snapshot.

    The plan is the single place that turns instructions into steps, so the
    writer and both verifiers cannot disagree.  A width the catalogue cannot
    resolve stays unknown: it is reported, never replaced by a one-step guess.

    ``storage_context`` is the saved Q/L device allocation. Without it a D/W
    form is reported as a context gap; ``assume_default_allocation`` is the
    caller's explicit statement that no extended allocation exists.
    ``text_encoding`` is the project code page, which a string operand needs
    before its stored length is known; the CSV file's own UTF-16 encoding is a
    different thing and never stands in for it.
    """
    model = str(plc_model or snapshot.get("plc_model") or "").strip().upper() or None
    chosen = _step_source(step_source)
    target = target_state(snapshot, model, plc_info=plc_info, step_source=chosen)
    cursor = StepCursor()
    entries: List[Dict[str, Any]] = []
    findings: List[Dict[str, Any]] = []
    if target["status"] in ("conflict", "mismatch"):
        findings.append({"kind": "target_conflict", "status": target["status"],
                         "plc_model": model, "rules": [],
                         "reason": target["reason"],
                         "source_model": target["source_model"],
                         "output_model": target["output_model"],
                         "source_plc_info": target["source_plc_info"],
                         "output_plc_info": target["output_plc_info"]})
    # The export's own per-instruction width is an observation, and steps are
    # sequential across the whole program: the next instruction may open the next
    # network, so the observation is taken from document order rather than from
    # the network that carries the instruction.
    observed_pairs = []
    for network in snapshot.get("raw_networks") or []:
        for instruction in network.get("raw_instructions") or []:
            if str(instruction.get("op") or "").strip():
                observed_pairs.append(str(instruction.get("step") or "").strip())
    observed_widths = []
    for position, source_step in enumerate(observed_pairs):
        following = observed_pairs[position + 1] if position + 1 < len(observed_pairs) else ""
        if source_step.isdigit() and following.isdigit():
            observed_widths.append(int(following) - int(source_step))
        else:
            observed_widths.append(None)
    cursor_index = 0
    for network in snapshot.get("raw_networks") or []:
        network_id = str(network.get("id") or "")
        instructions = [item for item in network.get("raw_instructions") or []
                        if str(item.get("op") or "").strip()]
        for position, instruction in enumerate(instructions):
            opcode = str(instruction.get("op") or "").strip().upper()
            operands = [str(item) for item in instruction.get("args") or []]
            width = instruction_step_width(opcode, operands, plc_model=model,
                                           context=storage_context,
                                           assume_default_allocation=assume_default_allocation,
                                           text_encoding=text_encoding)
            source_step = observed_pairs[cursor_index]
            native_width = observed_widths[cursor_index]
            cursor_index += 1
            step = (cursor.label if chosen == "catalogue"
                    else (source_step if source_step.isdigit() else cursor.label))
            entries.append({"network_id": network_id, "instruction_index": position,
                            "opcode": opcode, "operands": operands,
                            "statement": str(instruction.get("statement") or ""),
                            "label": str(instruction.get("label") or ""),
                            "source_row": instruction.get("source_row"),
                            "source_step": source_step, "step": step,
                            "catalogue_steps": width.steps,
                            "width_source": width.source,
                            "width_status": width.status,
                            "native_steps": native_width})
            rule = {"plc_model": model, "rules": list(width.evidence)}
            if width.steps is None:
                findings.append({"kind": "width_unknown", "network_id": network_id,
                                 "instruction_index": position, "opcode": opcode,
                                 "operands": operands, "source_row": instruction.get("source_row"),
                                 "source_step": source_step, "catalogue_steps": None,
                                 "native_steps": native_width, "status": width.status,
                                 "requirements": list(width.requirements), **rule,
                                 "reason": width.reason or "No expected width for this form"})
            elif native_width is not None and native_width != width.steps:
                findings.append({"kind": "width_mismatch", "network_id": network_id,
                                 "instruction_index": position, "opcode": opcode,
                                 "operands": operands, "source_row": instruction.get("source_row"),
                                 "source_step": source_step,
                                 "catalogue_steps": width.steps,
                                 "native_steps": native_width, "status": width.status, **rule,
                                 "reason": "Source export and the shared width catalogue disagree"})
            cursor.advance(width)
            if chosen == "source" and source_step.isdigit() and width.steps is not None:
                # Keep following instructions that have no source step (an
                # inserted or edited row) next to the export's own numbering.
                cursor.step = int(source_step) + width.steps
    summary = {
        "instruction_count": len(entries),
        "mismatch": sum(1 for item in findings if item["kind"] == "width_mismatch"),
        "unknown": sum(1 for item in findings if item["kind"] == "width_unknown"),
        "target_conflict": sum(1 for item in findings if item["kind"] == "target_conflict"),
        "steps_complete": all(entry["step"].isdigit() for entry in entries),
    }
    return {"plc_model": model, "step_source": chosen, "entries": entries,
            "findings": findings, "summary": summary, "target": target,
            "next_step_label": cursor.label}


def write_gxworks2_csv_from_source(
    snapshot: Mapping[str, Any],
    program_csv_path: Any,
    comment_csv_path: Any,
    *,
    plc_model: str | None = None,
    title: str | None = None,
    plc_info: str | None = None,
    comment_title: str | None = None,
    program_newline: str | None = None,
    comment_newline: str | None = None,
    step_source: str = "source",
    storage_context: Any = None,
    assume_default_allocation: bool = False,
    text_encoding: str | None = None,
) -> Dict[str, Any]:
    """Write one ordered snapshot back as native program and comment CSV files.

    ``snapshot`` is what :func:`gxworks2.csv_importer.inspect_gxworks2_csv`
    returns.  Nothing is drawn, lowered or reordered: the statement list is
    re-serialized, and the report records the row binding plus any step or
    statement finding that a real GX Works2 import would need to know about.

    ``step_source="source"`` (default) reproduces the export's own step labels,
    so an unedited round-trip stays byte-identical even where the catalogue
    disagrees.  ``step_source="catalogue"`` renumbers an edited sequence from the
    shared Core width rules and keeps ``source_row``/``source_step`` as
    provenance only.

    The ``PLC信息`` line is written exactly as planned: an explicit CPU
    conversion rebuilds it from the new CPU and keeps the source CPU as
    provenance, a source-preserving write that would change the identity is
    reported as ``target_conflict`` rather than silently retargeted, and a stated
    target CPU is written from that CPU instead of leaving the writer to decide a
    header the verifier did not plan.
    """
    plan = step_width_plan(snapshot, plc_model=plc_model, step_source=step_source,
                           plc_info=plc_info, storage_context=storage_context,
                           assume_default_allocation=assume_default_allocation,
                           text_encoding=text_encoding)
    model = plan["plc_model"]
    program_path = Path(program_csv_path).expanduser()
    comment_path = Path(comment_csv_path).expanduser()

    document_title = str(title or snapshot.get("export_title") or snapshot.get("program_name") or "MAIN")
    # The planned header, verbatim: the writer never fills in a line the plan left
    # unstated, because the verifier compares against this same plan.
    information = str(plan["target"].get("output_plc_info") or "")
    rows: List[List[str]] = [[document_title], ["PLC信息:", information], list(GXWORKS2_HEADER)]

    planned = {(entry["network_id"], entry["instruction_index"]): entry
               for entry in plan["entries"]}
    binding: List[Dict[str, Any]] = []
    statement_findings: List[Dict[str, Any]] = []
    statement_count = label_count = 0
    terminal_written = False

    for network in snapshot.get("raw_networks") or []:
        network_id = str(network.get("id") or "")
        for statement in network.get("statements") or []:
            text = str(statement)
            if not text:
                continue
            if _bytes(text) > GXWORKS2_STATEMENT_MAX_BYTES:
                statement_findings.append({"network_id": network_id, "statement": text,
                                           "reason": "interline statement exceeds the native byte limit"})
            # GX Works2 leaves the step column empty on an interline statement
            # row; the following instruction keeps its own step label.
            rows.append(["", text, "", "", "", "", ""])
        for position, instruction in enumerate(network.get("raw_instructions") or []):
            if not str(instruction.get("op") or "").strip():
                continue
            entry = planned[(network_id, position)]
            opcode = entry["opcode"]
            operands = entry["operands"]
            step = entry["step"]
            statement = entry["statement"]
            label = entry["label"]
            if _bytes(statement) > GXWORKS2_STATEMENT_MAX_BYTES:
                statement_findings.append({"network_id": network_id, "instruction_index": position,
                                           "statement": statement,
                                           "reason": "instruction statement exceeds the native byte limit"})
            statement_count += 1 if statement else 0
            label_count += 1 if label else 0
            binding.append({"network_id": network_id, "instruction_index": position,
                            "row": len(rows) + 1, "step": step,
                            "step_source": plan["step_source"],
                            "source_row": entry["source_row"],
                            "source_step": entry["source_step"]})
            # GX Works2 writes the first operand beside the opcode and each
            # further operand on its own continuation row.  Reproducing that
            # split keeps a pure re-serialization byte-identical.
            rows.append([step, statement, opcode,
                         operands[0] if operands else "", "", "", label])
            for operand in operands[1:]:
                rows.append(["", "", "", operand, "", "", ""])
            terminal_written = terminal_written or opcode == "END"

    if not terminal_written:
        # A native statement list needs exactly one terminal END.  Say so instead
        # of writing a file that GX Works2 would reject without an explanation.
        rows.append([plan["next_step_label"], "", "END", "", "", "", ""])

    _write_rows(program_path, rows, program_newline
                or (snapshot.get("newlines") or {}).get("program") or "\r\n")

    comment_rows: List[List[str]] = [
        [str(comment_title or snapshot.get("comment_title") or "COMMENT")],
        list(GXWORKS2_COMMENT_HEADER),
    ]
    for address, comment in (snapshot.get("device_comments") or {}).items():
        if address and comment and str(comment) != "null":
            comment_rows.append([str(address), str(comment)])
    chosen_comment_newline = (comment_newline
                              or (snapshot.get("newlines") or {}).get("comments")
                              or "\r\n")
    _write_rows(comment_path, comment_rows, chosen_comment_newline)

    manager = CSVManager()
    program_validation = manager.validate(program_path)
    comment_validation = manager.validate_comments(
        comment_path, require_crlf=chosen_comment_newline == "\r\n")
    return {
        "program_csv": str(program_path),
        "comment_csv": str(comment_path),
        "plc_model": model,
        "step_source": plan["step_source"],
        "instruction_count": len(binding),
        "statement_count": statement_count,
        "label_count": label_count,
        "terminal_end_written": terminal_written,
        "newlines": {"program": program_newline
                     or (snapshot.get("newlines") or {}).get("program") or "\r\n",
                     "comments": chosen_comment_newline},
        "binding": binding,
        # ``target`` states how the computed CPU relates to the written header,
        # so a converted or conflicting identity is visible in the report.
        "target": plan["target"],
        # ``width_mismatch`` is a source observation that disagrees with the
        # catalogue; ``width_unknown`` means the catalogue cannot answer yet.
        # Neither one blocks the write: the report states what is known.
        "width_findings": plan["findings"],
        "width_summary": plan["summary"],
        "statement_findings": statement_findings,
        "validation": {
            "program": {"valid": program_validation.valid,
                        "errors": list(program_validation.errors),
                        "instruction_count": program_validation.instruction_count},
            "comments": {"valid": comment_validation.valid,
                         "errors": list(comment_validation.errors),
                         "comment_count": comment_validation.comment_count},
        },
    }


def verify_gxworks2_csv_source(
    snapshot: Mapping[str, Any],
    *,
    program_csv_path: Any,
    comment_csv_path: Any,
    source_program_csv_path: Any = None,
    source_comment_csv_path: Any = None,
    plc_model: Any = None,
    plc_info: Any = None,
    step_source: str = "source",
    expect_source_unchanged: bool = True,
    storage_context: Any = None,
    assume_default_allocation: bool = False,
    text_encoding: str | None = None,
) -> Dict[str, Any]:
    """Check that a rewritten export still carries this snapshot.

    Every check is reported separately: format, program semantics, comment
    semantics, instruction order, operands, step labels, statements, labels,
    network notes, comment rows and the original-row binding.  Supplying the
    original export adds the two semantic-hash checks and row provenance.

    An edited snapshot legitimately changes those hashes, so pass
    ``expect_source_unchanged=False`` (with ``step_source="catalogue"``): the
    hash checks report ``skipped``, the written program is compared with the
    edited snapshot field by field, and provenance still confirms that rows which
    came from the export point at the original instruction.
    """
    from gxworks2.csv_importer import _read_program_rows, _split_networks, read_device_comments

    manager = CSVManager()
    plan = step_width_plan(snapshot, plc_model=plc_model or snapshot.get("plc_model"),
                           step_source=step_source, plc_info=plc_info,
                           storage_context=storage_context,
                           assume_default_allocation=assume_default_allocation,
                           text_encoding=text_encoding)
    checks: Dict[str, Dict[str, Any]] = {}
    mismatches: List[Dict[str, Any]] = []

    def record(name, passed, **details):
        checks[name] = {"status": "passed" if passed else "failed", **details}
        if not passed:
            mismatches.append({"check": name, **details})

    def skip(name, reason):
        checks[name] = {"status": "skipped", "reason": reason}

    program_path = Path(program_csv_path).expanduser()
    comment_path = Path(comment_csv_path).expanduser()
    source_program = (Path(source_program_csv_path).expanduser()
                      if source_program_csv_path else None)
    source_comment = (Path(source_comment_csv_path).expanduser()
                      if source_comment_csv_path else None)

    program_validation = manager.validate(program_path)
    # The native comment export uses LF in the field; the row/column format is
    # still the stable discriminator, so CRLF is not a source requirement here.
    comment_validation = manager.validate_comments(comment_path, require_crlf=False)
    record("format", program_validation.valid and comment_validation.valid,
           program_errors=list(program_validation.errors),
           comment_errors=list(comment_validation.errors))

    # The written header must describe the CPU the steps were computed for. An
    # export whose header names another CPU is not a passing verification, even
    # when every instruction and step below it matches.
    written_info = str(program_validation.plc_info or "").strip()
    target = plan["target"]
    expected_info = str(target.get("output_plc_info") or "").strip()
    target_ok = written_info == expected_info
    model_ok = None
    if target.get("output_model"):
        from gxworks2.project_profiles import native_project_profile
        profile = native_project_profile(target["output_model"])
        model_ok = bool(profile is not None and written_info
                        and profile.accepts_plc_info(written_info))
        target_ok = target_ok and model_ok
    record("target_identity", target_ok,
           model=target.get("output_model"),
           source_model=target.get("source_model"),
           expected=expected_info or None,
           actual=written_info or None,
           accepts_header=model_ok,
           target_status=target.get("status"),
           identity_status=(target.get("identity") or {}).get("status"),
           header_status=(target.get("header") or {}).get("status"),
           reason=target.get("reason"))
    # Whether the export's own header survived verbatim is a separate fact from
    # whether the written header describes the computed CPU.
    source_info = str(target.get("source_plc_info") or "").strip()
    header_status = str((target.get("header") or {}).get("status") or "")
    if not source_info:
        skip("source_header", "The export states no PLC信息 line to preserve")
    elif header_status in ("preserved", "unstated"):
        record("source_header", written_info == source_info,
               source=source_info, actual=written_info or None)
    else:
        skip("source_header",
             f"The planned header was {header_status or 'rebuilt'} for "
             f"{target.get('output_model') or '(no target)'}")

    if source_program is not None and expect_source_unchanged:
        source_program_hash = manager.program_semantic_sha256(source_program)
        rendered_program_hash = manager.program_semantic_sha256(program_path)
        record("program_semantics", source_program_hash == rendered_program_hash,
               source=source_program_hash, rendered=rendered_program_hash)
    else:
        skip("program_semantics", "Edited export: the written program is compared per field below"
             if source_program is not None else "No original program CSV was supplied")
    if source_comment is not None and expect_source_unchanged:
        source_comment_hash = manager.comments_semantic_sha256(source_comment)
        rendered_comment_hash = manager.comments_semantic_sha256(comment_path)
        record("comment_semantics", source_comment_hash == rendered_comment_hash,
               source=source_comment_hash, rendered=rendered_comment_hash)
    else:
        skip("comment_semantics", "Edited export: comments are compared row by row below"
             if source_comment is not None else "No original comment CSV was supplied")

    _rows, records = _read_program_rows(program_path)
    written = [record for record in records if record.op]
    expected = plan["entries"]

    def compare(name, extract_expected, extract_written):
        differences = []
        for index in range(max(len(expected), len(written))):
            before = extract_expected(expected[index]) if index < len(expected) else None
            after = extract_written(written[index]) if index < len(written) else None
            if before != after:
                differences.append({"index": index, "expected": before, "actual": after})
        record(name, not differences and len(expected) == len(written),
               checked=min(len(expected), len(written)), mismatches=differences[:20])
        return differences

    compare("instruction_order", lambda row: row["opcode"], lambda row: row.op)
    compare("operands", lambda row: row["operands"], lambda row: list(row.args))
    # Step labels follow the same plan the writer used, so a renumbered export is
    # verified against Core's own numbering rather than against stale source steps.
    compare("step_labels", lambda row: row["step"], lambda row: row.step)
    compare("statements", lambda row: row["statement"], lambda row: row.statement)
    compare("labels", lambda row: row["label"], lambda row: row.label)

    expected_notes = [str(network.get("comment") or "").strip()
                      for network in snapshot.get("raw_networks") or []]
    written_notes = [note for note, _instructions, _leading in _split_networks(records)]
    if expect_source_unchanged:
        record("network_notes", expected_notes == written_notes,
               expected=expected_notes, actual=written_notes)
    else:
        # A statement row inside a network is part of that network's note, so an
        # edited sequence can move statement text between the note and a
        # per-instruction statement. Compare the retained text, not the partition.
        expected_text: List[str] = []
        for network in snapshot.get("raw_networks") or []:
            note_lines = [line for line in str(network.get("comment") or "").split("\n")
                          if line.strip()]
            expected_text.extend(note_lines)
            for instruction in network.get("raw_instructions") or []:
                statement = str(instruction.get("statement") or "").strip()
                # A leading statement is also carried by the first instruction.
                if statement and statement not in note_lines:
                    expected_text.append(statement)
        written_text = [line for note in written_notes for line in note.split("\n") if line.strip()]
        record("network_notes", sorted(expected_text) == sorted(written_text),
               expected=sorted(expected_text)[:20], actual=sorted(written_text)[:20])

    expected_comments = [[str(address), str(comment)]
                         for address, comment in (snapshot.get("device_comments") or {}).items()
                         if address and comment and str(comment) != "null"]
    written_comments = [[str(address), str(comment)]
                        for address, comment in read_device_comments(comment_path).items()]
    record("comment_rows", expected_comments == written_comments,
           expected=expected_comments[:20], actual=written_comments[:20])

    if source_program is None:
        skip("source_rows", "Edited export: original rows were not supplied for provenance")
        unbound = 0
    else:
        # The row binding must point at rows that really carry the instruction.
        # A renumbered export keeps the original step as provenance, so only a
        # source-preserving write compares steps here.
        source_records = {row.source_row: row for row in _read_program_rows(source_program)[1]}
        binding_problems: List[Dict[str, Any]] = []
        unbound = 0
        for position, entry in enumerate(expected):
            source_row = entry["source_row"]
            if source_row is None:
                # An inserted instruction has no original row; that is a fact to
                # report, not a broken binding.
                unbound += 1
                continue
            original = source_records.get(source_row)
            if original is None:
                binding_problems.append({"index": position, "source_row": source_row,
                                         "reason": "original row does not exist"})
                continue
            if original.op != entry["opcode"]:
                binding_problems.append({"index": position, "source_row": source_row,
                                         "reason": "original row carries another opcode",
                                         "expected": entry["opcode"], "actual": original.op})
            elif plan["step_source"] == "source" and original.step != entry["step"]:
                binding_problems.append({"index": position, "source_row": source_row,
                                         "reason": "original row carries another step",
                                         "expected": entry["step"], "actual": original.step})
        record("source_rows", not binding_problems, checked=len(expected),
               unbound=unbound, mismatches=binding_problems[:20])

    result = {
        "status": "passed" if not mismatches else "failed",
        "checks": checks,
        "mismatches": mismatches,
        "instruction_count": len(expected),
        "comment_count": len(expected_comments),
        "step_source": plan["step_source"],
        "target": plan["target"],
        "unbound_instructions": unbound,
        "width_findings": plan["findings"],
        "width_summary": plan["summary"],
    }
    if source_program is not None and source_comment is not None:
        # Informational: an unedited re-serialization is byte-identical, while an
        # edited one legitimately is not.  The checks above are what the caller
        # may rely on.
        result["byte_identical"] = {
            "program": program_path.read_bytes() == source_program.read_bytes(),
            "comments": comment_path.read_bytes() == source_comment.read_bytes(),
        }
    return result


__all__ = ["step_width_plan", "target_state", "verify_gxworks2_csv_source",
           "write_gxworks2_csv_from_source", "STEP_SOURCES"]
