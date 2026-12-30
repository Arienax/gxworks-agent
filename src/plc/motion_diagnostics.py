# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Static, single-instruction pulse checks for normalized ladder sources."""
from __future__ import annotations

from collections.abc import Mapping

from plc.hardware_profiles import pulse_adapter_configuration
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY


# JY997D16801-K pp. 124, 143, 154, 166–167, 171, 187. Only FX3U
# accepts the adapter. Each entry binds a minimum unit count, maximum
# frequency and physical direction output on that adapter (pp. 167, 188).
_FX3_MAIN_OUTPUTS = {0: 100_000, 1: 100_000, 2: 100_000}
_FX3U_ADAPTER_OUTPUTS = {
    0: (1, 200_000, "Y4"), 1: (1, 200_000, "Y5"),
    2: (2, 200_000, "Y6"), 3: (2, 200_000, "Y7"),
}
_FX3_ADAPTER_PATHS = {"FX3U": _FX3U_ADAPTER_OUTPUTS, "FX3UC": {}}
# JY997D16601-R pp. 377–378, 385–386. FNC 57/59 have their own
# destination set, even if the CPU has additional positioning outputs.
_FX3_TRAIN_OUTPUTS = dict.fromkeys(("PLSY", "DPLSY", "PLSR", "DPLSR"), (0, 1))
# K pp. 154, 166, 171, 187 and R pp. 377, 385. Limits are for the
# frequency operands, not the travel distance or pulse count. Zero frequency
# is excluded even where the instruction accepts a signed speed.
_FX3_FREQUENCIES = {
    "PLSY": (1, 32_767), "DPLSY": (1, None),
    "PLSV": (-32_768, 32_767), "DPLSV": (None, None),
    **dict.fromkeys(("PLSR", "DRVI", "DRVA", "ZRN"), (10, 32_767)),
    **dict.fromkeys(("DPLSR", "DDRVI", "DDRVA"), (10, None)),
}
FX3_DIRECTION_DEVICES = ("Y", "M", "S", "D_word_bit")


def adapter_direction_output(model, terminal):
    route = _FX3_ADAPTER_PATHS.get(model, {}).get(terminal)
    return route[2] if route else None


def direction_destination(token, model):
    """Keep Dn.b distinct from the whole word and normalize octal Y addresses."""
    from plc.validation import parse_device_reference

    ref = parse_device_reference(token, model)
    if not ref:
        return None, None
    prefix = ref["prefix"]
    if prefix == "Y":
        return prefix, f"Y{ref['number']:o}"
    if ref["bit"] is not None:
        prefix += "_word_bit"
    return prefix, ref["text"]


def motion_validation_status(findings):
    """Warnings are advisory and leave the caller's normal status intact."""
    severities = {item["severity"] for item in findings}
    if "error" in severities:
        return "failed"
    if "unverified" in severities:
        return "unverified"
    return None


def output_kind(profile):
    value = str(profile.get("output_type") or "").casefold()
    if "继电器" in value or "relay" in value:
        return "relay"
    if "triac" in value:
        return "triac"
    if "晶体管" in value or "transistor" in value:
        return "transistor"
    return "unknown"


def _pulse_sites(rung):
    if "ordered_instructions" in rung:
        for index, row in enumerate(rung["ordered_instructions"]):
            if not row["op"]:
                continue
            yield (row["op"], row["args"], f"ordered_instructions[{index}]", "args",
                   {"record_index": row.get("record_index", index)})
        return
    for b, branch in enumerate(rung.get("branches", [])):
        for i, output in enumerate(branch.get("outputs", [])):
            if output.get("type") == "APP_INSTR":
                yield (output["opcode"], output.get("operands", []), f"branches[{b}].outputs[{i}]", "operands",
                       {"branch_id": branch.get("branch_id"), "output_index": i})


def fx3_validation_target(plc_model, confirmed_spec):
    """Refine the saved GXW menu for checks without changing the source CPU."""
    from plc.target_identity import execution_target_member

    if str(plc_model).strip().upper() != "FX3U/FX3UC" or not isinstance(confirmed_spec, Mapping):
        return plc_model
    profile = confirmed_spec.get("hardware_profile") or confirmed_spec.get("hardware") or confirmed_spec
    declared = profile.get("plc_family") if isinstance(profile, Mapping) else None
    if str(declared).strip().upper() == "FX3U/FX3UC":
        declared = None
    return execution_target_member(plc_model, declared or confirmed_spec.get("plc_model"))


def verified_pulse_definitions(registry, members, opcode, operand_count):
    definitions = [registry.resolve(opcode, cpu=cpu, operand_count=operand_count) for cpu in members]
    if any(not d or not d.pulse_output or d.pulse_output != definitions[0].pulse_output or
           d.contract_coverage().get("hardware_applicability") != "source_verified" for d in definitions):
        return []
    return definitions


def analyze_motion(rungs, plc_model, confirmed_spec):
    """Return all located findings. Never edit a rung, profile or instruction."""
    from plc.target_identity import target_members
    from plc.target_support import normalize_target_cpu

    spec = confirmed_spec if isinstance(confirmed_spec, Mapping) else {}
    profile = spec.get("hardware_profile", spec)
    if not isinstance(profile, Mapping):
        profile = {}
    target = normalize_target_cpu(plc_model)
    if target not in _FX3_ADAPTER_PATHS and target != "FX3U/FX3UC":
        return []
    members = target_members(fx3_validation_target(target, spec))
    findings = []
    for index, rung in enumerate(rungs):
        for op, args, location, field, ids in _pulse_sites(rung):
            opcode = op.strip().upper()
            definitions = verified_pulse_definitions(DEFAULT_INSTRUCTION_REGISTRY, members, opcode, len(args))
            if not definitions:
                continue
            results = [fx3_pulse_findings(d, opcode, args, profile, cpu) for d, cpu in zip(definitions, members)]
            rows = results[0] if len(members) == 1 else _shared_menu_findings(
                results, target, opcode, args, definitions[0].pulse_output)
            for finding in rows:
                operand = finding.get("operand_index")
                key = ("op" if field == "args" else "opcode") if operand is None else f"{field}[{operand}]"
                findings.append({**finding, **ids, "rung_id": rung["rung_id"],
                                 "path": f"$.rungs[{index}].{location}.{key}"})
    return findings


def _shared_menu_findings(results, menu, opcode, args, roles):
    """A GXW menu may prove a common error without identifying the installed CPU."""
    if not any(results):
        return []
    # Do not pick a member's routing assumptions. Keep just the facts that
    # agree across the concrete definitions, including operand coordinates.
    first = results[0]

    def signature(rows):
        return [(r["severity"], r["reason"], r["operand_index"], r["missing_fields"]) for r in rows]

    if all(signature(rows) == signature(first) for rows in results[1:]):
        merged = []
        for index, row in enumerate(first):
            common = {key: value for key, value in row["conditions"].items()
                      if all(other[index]["conditions"].get(key) == value for other in results[1:])}
            message = row["message"]
            if any(other[index]["message"] != message for other in results[1:]):
                message = message.replace(row["conditions"]["plc_model"], menu)
            merged.append({**row, "conditions": {**common, "plc_model": menu}, "message": message})
        return merged
    errors = [next((row for row in rows if row["severity"] == "error"), None) for rows in results]
    if all(errors):
        # The two members can reject different aspects of the same command.
        # Selecting either member would still leave a confirmed violation.
        reasons = {row["conditions"]["plc_model"]: row["reason"] for row in errors}
        return [{"category": "motion", "code": "PULSE_NO_COMPATIBLE_OUTPUT_PATH",
                 "reason": "pulse_no_compatible_output_path", "severity": "error",
                 "opcode": opcode, "operands": list(args), "operand_index": roles.pulse_output_operand_index,
                 "conditions": {"plc_model": menu, "member_reasons": reasons},
                 "message": f"{opcode} has no compatible output path on {menu}", "missing_fields": []}]
    return [{"category": "motion", "code": "PULSE_CPU_REQUIRED", "reason": "pulse_cpu_required",
             "severity": "unverified", "opcode": opcode, "operands": list(args),
             "operand_index": roles.pulse_output_operand_index, "conditions": {"plc_model": menu},
             "message": f"{opcode} requires confirmation of plc_family", "missing_fields": ["plc_family"]}]


def fx3_pulse_findings(definition, opcode, operands, profile, model):
    """Evaluate a verified pulse contract independently of source coordinates."""
    from plc.instruction_constraints import literal_operand_values
    from plc.validation import parse_device_address

    roles = definition.pulse_output
    pulse = roles.pulse_output_operand_index
    direction = roles.direction_output_operand_index
    frequencies = roles.frequency_operand_indexes
    adapter = pulse_adapter_configuration(profile)
    kind = output_kind(profile)
    method = str(profile.get("motion_control_method") or profile.get("control_method") or "").strip()
    conditions = {"plc_model": model, "hardware_applicability": "source_verified",
                  "pulse_output_operand_index": pulse, "frequency_operand_indexes": list(frequencies)}
    if direction is not None:
        conditions["direction_output_operand_index"] = direction
    if kind != "unknown":
        conditions["output_type"] = kind
    if profile.get("modules_state") in ("configured", "none"):
        conditions["modules_state"] = profile["modules_state"]
    if adapter.quantity is not None:
        conditions["adapter_quantity"] = adapter.quantity
    if adapter.state in ("configured", "quantity_unknown"):
        conditions["adapter_present"] = True

    def issue(reason, message, index=None, *, severity="error", missing=(), **facts):
        return {"category": "motion", "code": reason.upper(), "severity": severity,
                "reason": reason, "message": f"{opcode} {message}", "opcode": opcode,
                "operands": list(operands), "operand_index": index,
                "conditions": {**conditions, **facts}, "missing_fields": list(missing)}

    if max(pulse, direction or 0, *frequencies) >= len(operands):
        return [issue("pulse_output_operand_binding_required",
                      f"does not contain the operands required to validate its {model} pulse output")]
    family = str(profile.get("plc_family") or "").strip().upper()
    if family and family not in (model, "FX3U/FX3UC"):
        return [issue("pulse_hardware_model_mismatch",
                      f"hardware profile {family!r} does not match selected PLC model {model}", plc_family=family)]
    if method and method != "pulse":
        return [issue("pulse_control_method_conflict", f"conflicts with confirmed control_method {method!r}",
                      control_method=method)]
    device = parse_device_address(operands[pulse], model)
    if not device or device[0] != "Y":
        return [issue("pulse_output_device_invalid", f"pulse output must be a valid {model} Y device", pulse)]
    terminal = device[1]
    name = f"Y{terminal:o}"
    destination = signal = None
    if direction is not None:
        # K pp. 143, 166–167, 171, 187–188: D2 permits software bits.
        # Physical transistor wiring is a separate question on the main unit.
        destination, signal = direction_destination(operands[direction], model)
        if destination not in FX3_DIRECTION_DEVICES:
            return [issue("pulse_direction_device_invalid",
                          f"{model} direction must be a Y, M, S or D word bit", direction)]
        if signal == name:
            return [issue("pulse_direction_output_conflict",
                          f"direction output must not reuse pulse output {name}", direction)]

    allowed = _FX3_TRAIN_OUTPUTS.get(opcode)
    if allowed and terminal not in allowed:
        names = [f"Y{point:o}" for point in allowed]
        return [issue("pulse_output_not_supported", f"{model} pulse output must be " + " or ".join(names),
                      pulse, allowed_outputs=names)]
    builtin = _FX3_MAIN_OUTPUTS.get(terminal)
    adapter_paths = _FX3_ADAPTER_PATHS[model]
    route = adapter_paths.get(terminal)
    if not route and not builtin:
        return [issue("pulse_output_not_supported", f"{name} is outside the {model} pulse output paths", pulse)]
    required, adapter_hz, expected = route or (None, None, None)
    if required:
        conditions["required_adapter_quantity"] = required
    values = literal_operand_values(definition, operands, plc_model=model, opcode=opcode)

    def frequency_errors(limit):
        lower, upper = _FX3_FREQUENCIES.get(opcode, (None, None))
        minimum = max(-limit, lower) if lower is not None else -limit
        maximum = min(limit, upper) if upper is not None else limit
        findings = []
        for index in frequencies:
            hz = values.get("$" + str(index))
            if hz is not None and (hz == 0 or not minimum <= hz <= maximum):
                bounds = f"{minimum}..{maximum} Hz" if minimum > 0 else f"{minimum}..-1 or 1..{maximum} Hz"
                relation = "exceeds" if hz > maximum else "is outside"
                findings.append(issue("pulse_frequency_outside_selected_output_path_range",
                    f"constant frequency {hz} Hz {relation} the confirmed {name} range ({bounds})",
                    index, minimum_hz=minimum, maximum_hz=maximum, zero_allowed=False))
        return findings

    # Even a CPU without an adapter path may have contradictory declarations.
    # An independently impossible frequency still blocks this instruction.
    if adapter.state == "conflict":
        declared = {key: profile[key] for key in ("modules", "pulse_adapter_absent", "positioning_module_model",
                                                   "positioning_module_quantity") if profile.get(key) not in (None, "", [])}
        return [*frequency_errors(max(builtin or 0, adapter_hz or 0)),
                issue("pulse_adapter_configuration_conflict",
                      "has conflicting module and adapter declarations", pulse, severity="warning", **declared)]
    if not adapter_paths and adapter.state in ("configured", "quantity_unknown"):
        return [issue("pulse_output_adapter_not_supported_by_model",
                      f"{model} cannot use the FX3U-2HSY-ADP high-speed output adapter", pulse)]
    selected = adapter.covers(required) if required else False
    pair_mismatch = direction is not None and expected is not None and signal != expected
    if selected is None:
        # The instruction can exceed every possible route even with incomplete
        # installation data. In that case an adapter count would not help.
        if errors := frequency_errors(max(builtin or 0, adapter_hz)):
            return errors
        if adapter.state == "quantity_unknown":
            if (builtin and kind == "transistor" and all("$" + str(i) in values for i in frequencies)
                    and not frequency_errors(builtin) and not pair_mismatch):
                return []
            missing = ["positioning_module_quantity"]
        else:
            missing = ["positioning_module_model" if profile.get("positioning_module_quantity") else "modules"]
            if kind == "unknown" and builtin:
                missing.append("output_type")
        return [issue("pulse_output_configuration_required",
                      f"{name} requires confirmation of " + ", ".join(missing),
                      pulse, severity="unverified", missing=missing)]
    if selected:
        conditions["output_path"] = "high_speed_output_adapter"
        errors = frequency_errors(adapter_hz)
        if pair_mismatch:
            errors.append(issue("pulse_adapter_direction_output_pair_mismatch",
                                f"FX3U-2HSY-ADP pulse output {name} requires direction output {expected}",
                                direction, expected_direction_output=expected))
        return errors
    if adapter.quantity and (not builtin or kind in {"relay", "triac"}):
        count = "two" if required == 2 else str(required)
        return [issue("pulse_output_adapter_count_insufficient",
                      f"pulse output {name} requires {count} confirmed FX3U-2HSY-ADP adapters "
                      f"for {adapter_hz // 1000} kHz", pulse)]
    if kind in {"relay", "triac"}:
        if not adapter_paths:
            return [issue("pulse_transistor_output_required", f"{model} requires transistor output", pulse)]
        return [issue("pulse_transistor_output_or_adapter_required",
                      f"requires an FX3U transistor-output CPU or a confirmed high-speed output adapter, "
                      f"hardware_profile reports confirmed {kind} output without such an adapter")]
    if not builtin:
        names = [f"Y{point:o}" for point in _FX3_MAIN_OUTPUTS]
        allowed = ", ".join(names[:-1]) + ", or " + names[-1]
        return [issue("pulse_main_unit_output_not_supported",
                      f"{model} pulse output must be {allowed} for the confirmed hardware profile", pulse)]
    conditions["output_path"] = "main_unit"
    if errors := frequency_errors(builtin):
        return errors
    if kind == "unknown":
        return [issue("pulse_output_type_required", f"{name} requires confirmation of output_type",
                      pulse, severity="unverified", missing=["output_type"])]
    if direction is not None and destination != "Y":
        return [issue("pulse_physical_direction_routing_and_axis_configuration_required",
                      f"software direction {signal} requires verification of physical transistor output routing",
                      direction, severity="unverified",
                      missing=[] if profile.get("motion_wiring_mapping") else ["motion_wiring_mapping"])]
    return []
