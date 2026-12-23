# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Small search keys from checked effects and native ladder operand tables.

A key is a way to find an owner. Its other conditions, applicability, sources
and exact operand constraints stay with the original fact resolver.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple
import re


class Effect(NamedTuple):
    opcode: str
    role: str
    bits: int
    ports: str
    trigger: str
    direction: str
    encoding: str


NATIVE = "native_ladder_instruction"
# Ordered inputs, outputs and read/write (B) operands. A source-only table or
# the same number of parameters in another order cannot establish this form.
_PORTS = {
    "move": {"IO"}, "fill": {"IOI"}, "block_move": {"IOI", "BBI"},
    "increment": {"B", "O"}, "decrement": {"B", "O"},
    "addition": {"IIO", "IB", "BI"}, "subtraction": {"IIO", "IB", "BI"},
    "range_shift": {"IBII", "IOII"}, "shift": {"BI", "IOI"},
    "zone_compare": {"IIIO"}, "compare": {"IIO"},
}
_OPERATIONS = {
    "copy": "move", "transfer": "move", "fill": "fill", "block_copy": "block_move",
    "block_move": "block_move", "increment": "increment", "decrement": "decrement",
    "addition": "addition", "add": "addition", "subtraction": "subtraction", "subtract": "subtraction",
    "zone_comparison": "zone_compare", "compare_band": "zone_compare", "interval_comparison": "zone_compare",
    "comparison": "compare", "shift": "shift", "block_shift_with_source_insertion": "range_shift",
}
_EXECUTIONS = {
    "continuous": "level", "each_evaluation_when_execution_condition_true": "level", "precondition_on": "level",
    "pulse": "pulse", "execution_condition_rising_edge": "pulse", "precondition_rising_edge": "pulse",
}


def _bits(operand):
    for cls in (operand.get("value_type"), operand.get("type")):
        if isinstance(cls, Mapping):
            if cls.get("kind") == "bool":
                return 1
            if cls.get("kind") in {"int", "float", "real"} and cls.get("bits") in {16, 32, 64}:
                return cls["bits"]
        if isinstance(cls, str):
            if cls in {"ANY_BOOL", "BOOL"}:
                return 1
            if cls in {"REAL", "LREAL"}:
                return 32 if cls == "REAL" else 64
            if match := re.fullmatch(r"ANY(?:REAL_)?(16|32|64)(?:_[SU])?", cls):
                return int(match[1])
    return 0


def _encoding(operand):
    if "BCD" in str(operand.get("encoding")).upper():
        return "bcd"
    cls = operand.get("type")
    if isinstance(cls, Mapping) and cls.get("kind") in {"float", "real"} or isinstance(cls, str) and "REAL" in cls:
        return "real"
    return "binary" if _bits(operand) else ""


def _expression_role(rule):
    outputs = rule.get("outputs") or ()
    if len(outputs) != 1 or not isinstance(outputs[0], Mapping):
        return None
    expr = outputs[0].get("expression")
    if not isinstance(expr, Mapping):
        return None
    if expr.get("op") == "parameter":
        return "move"
    op, args = expr.get("op"), expr.get("args") or ()
    if op not in {"add", "sub"} or len(args) != 2 or not all(isinstance(a, Mapping) for a in args):
        return None
    if args[1].get("op") == "constant" and args[1].get("value") == 1:
        return "increment" if op == "add" else "decrement"
    if all(a.get("op") == "parameter" for a in args):
        return "addition" if op == "add" else "subtraction"


def _effect_roles(dim, value):
    operation = value.get("operation")
    if dim == "effects.transfer" and operation in ("copy", "transfer"):
        if value.get("repeat_source") is True:
            yield "fill"
        elif value.get("count", 1) == 1:
            yield "move"
        else:
            yield "block_move"
    elif dim == "effects.range_copy":
        yield "block_move"
    elif dim == "effects.zone_compare":
        yield "zone_compare"
    elif dim in {"effects.shift", "effects.range_shift"}:
        yield "range_shift" if dim == "effects.range_shift" or value.get("region_length") else "shift"
    elif dim == "effects.expression_write":
        yield _expression_role(value)
    elif dim == "effects.documented_processing":
        if operation == "block_shift_with_source_insertion":
            yield "range_shift"
        # Some device tables distinguish broadcast from sequential copy by
        # the source stride rather than a normalized transfer operation.
        digit = value.get("digit_specified_devices")
        if isinstance(digit, Mapping):
            stride = digit.get("digit_specified_source_stride_bits")
            if stride == "fixed_source_address_no_increment":
                yield "fill"
            elif stride == "4_times_source_digit_count":
                yield "block_move"
        for rule in value.get("rules") or ():
            if isinstance(rule, Mapping) and rule.get("kind") == "expression_write":
                yield _expression_role(rule)
    elif (dim in {"effects.operation", "effects.documented_operation", "effects.arithmetic", "effects.dataflow"}
          and isinstance(operation, str) and not value.get("block_operation")
          and value.get("encoding", "binary") == "binary"):
        yield _OPERATIONS.get(operation)


def verified_effects(owner, model, opcode):
    """Return distinct, ordered native signatures for this literal member/form."""
    if (not isinstance(owner, Mapping) or owner.get("target_model", model) != model
            or owner.get("opcode", opcode) != opcode or owner.get("call_available") is False):
        return ()
    roles, tables, triggers, directions = set(), set(), set(), set()
    high_speed = False
    for fact in owner.get("facts") or ():
        if (not isinstance(fact, Mapping) or fact.get("status") != "source_verified"
                or fact.get("verification") != "source_checked"
                or not fact.get("sources") or not isinstance(value := fact.get("value"), Mapping)):
            continue
        scope = fact.get("scope") or {}
        if not isinstance(scope, Mapping) or any(
                actual and (wanted != actual if isinstance(actual, str) else wanted not in actual)
                for actual, wanted in ((scope.get("languages"), "ladder"), (scope.get("models"), model),
                                       (scope.get("forms"), opcode))):
            continue
        modes = [c.get("equals") for c in fact.get("conditions") or ()
                 if isinstance(c, Mapping) and c.get("context") == "project_mode"]
        if modes and NATIVE not in modes:
            continue
        dim = fact.get("dimension") or ""
        if dim == "parameters.typed_operands" and (NATIVE in modes or value.get("representation") == NATIVE):
            operands = value.get("operands") or ()
            if not 1 <= len(operands) <= 4 or not all(isinstance(o, Mapping) for o in operands):
                continue
            ports = "".join({"input": "I", "output": "O", "in_out": "B"}.get(o.get("direction"), "?")
                            for o in operands)
            if value.get("operand_count", len(ports)) == len(ports):
                tables.add((_bits(operands[0]), ports, _encoding(operands[0])))
        elif dim in {"execution.form", "execution.trigger"}:
            form = value.get("trigger") or value.get("form")
            if isinstance(form, str) and form in _EXECUTIONS:
                triggers.add(_EXECUTIONS[form])
        elif dim.startswith("effects."):
            high_speed |= "high_speed_counter" in (value.get("predicates") or ())
            matches = set(filter(None, _effect_roles(dim, value)))
            roles.update(matches)
            relation = value.get("relation")
            direction = value.get("direction") or (relation.get("direction") if isinstance(relation, Mapping) else None)
            if matches & {"range_shift", "shift"} and direction in ("left", "right"):
                directions.add(direction)
    if high_speed:
        roles.difference_update({"zone_compare", "compare"})
    trigger = next(iter(triggers)) if len(triggers) == 1 else ""
    direction = next(iter(directions)) if len(directions) == 1 else ""
    # An additional untyped table must not bypass a known width conflict.
    typed = {ports for bits, ports, _ in tables if bits}
    return tuple(sorted(Effect(opcode, role, bits, ports, trigger, direction, encoding)
                        for role in roles for bits, ports, encoding in tables
                        if ports in _PORTS[role] and (bits or ports not in typed)))
