# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Resolve compact references against Core facts for the active Ladder CPU."""
from __future__ import annotations

import re
from collections import Counter

from application.compact_protocol import CompactProtocolError
from plc.specification.conditions import generation_input_conditions

_FORM_ID = re.compile(r"([^:]+):(.+):(\d{1,2})\Z")
_CONDITION_FIELDS = {"active": "active_when", "inactive": "inactive_when", "run_permit": "run_permit_when"}


def _verified_order(spec):
    return {"arity", "operand_order"}.issubset(spec.verified_fields) and bool(spec.contract_sources)


def _merge_serial_minimum(requirements, condition):
    key = "cpu_serial_first_five_minimum"
    if key in condition:
        requirements[key] = max(requirements.get(key, 0), condition[key])


class CompactBindingError(CompactProtocolError):
    def __init__(self, path, reason, *, actual=None, expected=None, opcode=None):
        super().__init__(f"{path}: {reason}", reason=reason)
        self.observed_opcode = opcode
        self.binding_diagnostic = {
            "category": "binding", "path": self.path, "reason": reason,
            "actual": actual, "expected": expected,
            **({"opcode": opcode} if opcode else {}),
        }


class CompactBindings:
    def __init__(self, plc_model, confirmed_spec=None):
        from plc.validation import _confirmed_instruction_versions

        self.plc_model = str(plc_model).strip().upper()
        self.versions = _confirmed_instruction_versions(confirmed_spec)
        self.serial = self.versions.get("cpu_serial_first_five")
        self.applicability = {}
        bindings = (confirmed_spec or {}).get("io_bindings")
        self.conditions = generation_input_conditions(bindings, plc_model=self.plc_model)
        rows = self.conditions["level_predicates"]
        counts = Counter(row["binding_id"] for row in rows)
        self._conditions = {row["binding_id"]: row for row in rows if counts[row["binding_id"]] == 1}
        self._forms = {}

    def condition(self, ref, path):
        row = self._conditions.get(ref["condition_ref"], {})
        contact = row.get(_CONDITION_FIELDS[ref["when"]])
        if contact is None:
            raise CompactBindingError(path, "input_condition_unresolved", actual=ref,
                                      expected={"available": [name for name, key in _CONDITION_FIELDS.items() if key in row]})
        return contact

    def timer(self, value, path):
        from plc.runtime_semantics import timer_runtime_fact
        from plc.timing import exact_duration_ticks
        from plc.validation import device_address_status

        address = value['timer'].upper()
        if device_address_status(address, self.plc_model) == 'invalid':
            raise CompactBindingError(path, 'invalid_timer_address', actual={'timer': address},
                                      expected={'plc_model': self.plc_model, 'device_class': 'T'}, opcode='OUT')
        fact = timer_runtime_fact(self.plc_model, address)
        if fact and value['tick_ms'] != fact['unit_ms']:
            raise CompactBindingError(path, 'timer_timebase_mismatch', actual=value,
                expected={'timer': address, 'tick_ms': fact['unit_ms'], 'source': fact['source']})
        try:
            count = exact_duration_ticks(value['duration_ms'], value['tick_ms'])
        except ValueError as error:
            raise CompactBindingError(path, 'invalid_timer_duration', actual=value,
                expected={'duration_ms': 'exact multiple of tick_ms', 'detail': str(error)}) from error
        return {'type': 'TIMER', 'address': address, 'value': f'K{count}'}

    def ordered_record(self, value, path):
        if 'condition_ref' in value:
            polarity, address = self.condition(value, path).split()
            op = value['op']
            if polarity == 'NC':
                op = {'LD': 'LDI', 'AND': 'ANI', 'OR': 'ORI'}[op]
            return {'op': op, 'args': [address]}
        if 'timer' in value:
            timer = self.timer(value, path)
            return {'op': 'OUT', 'args': [timer['address'], timer['value']]}
        if 'form_ref' in value:
            call = self.call(value, path)
            return {'op': call['opcode'], 'args': call['operands']}
        return value

    def _form(self, opcode, count=None):
        from plc.native_scope import native_exclusion
        if native_exclusion(opcode, self.plc_model):
            return None
        from plc.instructions import (
            DEFAULT_INSTRUCTION_REGISTRY, GENERATION_FORBIDDEN_APP_INSTR_CATEGORIES,
            GENERATION_TYPED_OUTPUT_OPCODES,
        )
        registry = DEFAULT_INSTRUCTION_REGISTRY
        form = registry.resolve_form(opcode, cpu=self.plc_model, operand_count=count)
        if (form is None or form.opcode != opcode or opcode in GENERATION_TYPED_OUTPUT_OPCODES
                or form.spec.category in GENERATION_FORBIDDEN_APP_INSTR_CATEGORIES
                or not form.spec.supports_cpu(self.plc_model)):
            return None
        owner = registry.definition_header(opcode, cpu=self.plc_model) or {}
        return None if owner.get("call_available") is False else form

    def _member_parameters(self, opcode, count, requirements):
        """A combined CPU name may have separate, equivalent owner facts."""
        from plc.target_identity import target_identity_state

        members, reason = target_identity_state(self.plc_model)
        if reason or not members or len(members) < 2:
            return None
        common = None
        for cpu in members:
            signature = CompactBindings(cpu)._signature(opcode, count)
            if signature is None:
                return None
            _merge_serial_minimum(requirements, signature.get("applicability", {}))
            params = [{**param, "name": param["name"].upper()} for param in signature["parameters"]]
            if len({param["name"] for param in params}) != count or (common is not None and params != common):
                return None
            common = params
        return common

    def _fact_names(self, opcode, spec, requirements, *, model=None):
        from plc.instruction_constraints import bind_operand_signature

        return bind_operand_signature(spec.definition_facts, target=opcode, plc_model=model or self.plc_model,
            language="ladder", context={"project_mode": "native_ladder_instruction"},
            structural_requirements=requirements)

    def _applicability(self, opcode, requirements):
        from plc.native_scope import native_limit, native_requirement
        limit = native_limit(opcode, self.plc_model)
        if limit and limit.environment:
            issue = native_requirement(opcode, self.plc_model, self.versions)
            return ({k: issue[k] for k in ("status", "reason", "requirements", "source")} if issue
                    else {"status": "passed", "source": limit.source})
        minimum = max(requirements.get("cpu_serial_first_five_minimum", 0), limit.serial or 0 if limit else 0)
        if minimum:
            return {"cpu_serial_first_five_minimum": minimum,
                    "status": "unverified" if self.serial is None else "passed" if self.serial >= minimum else "failed",
                    **({"cpu_serial_check_required": True} if self.serial is None else {})}
        if limit and (limit.version or limit.before) and self.versions.get("check_cpu_version"):
            issue = native_requirement(opcode, self.plc_model, self.versions)
            bounds = ({"cpu_version_maximum_exclusive": limit.before} if limit.before else
                      {"cpu_version_minimum": limit.version})
            if limit.earlier:
                bounds.update(cpu_version_minimum=limit.earlier[0], other_minimum=limit.version,
                              source=limit.source)
            if issue and issue["status"] == "unverified":
                bounds.update(cpu_version_check_required=True, reason=issue["reason"])
            return {**bounds, "status": issue["status"] if issue else "passed"}
        return None

    def _signature(self, opcode, count):
        key = opcode, count
        if key in self._forms:
            return self._forms[key]
        form = self._form(opcode, count)
        if form is None or not form.spec.accepts_arity(count):
            return None
        spec = form.spec
        requirements = {}
        if _verified_order(spec):
            # The catalogue owns the order. Merged definitions still scope
            # hardware requirements to individual CPUs and operand counts.
            names = spec.native_operand_order
            if spec.definition_facts:
                from plc.target_identity import target_members
                for cpu in target_members(self.plc_model):
                    condition = {}
                    bound = self._fact_names(opcode, spec, condition, model=cpu)
                    if bound is not None and len(bound) == count:
                        _merge_serial_minimum(requirements, condition)
        else:
            names = self._fact_names(opcode, spec, requirements)
        if names is None:
            params = self._member_parameters(opcode, count, requirements) if "/" in self.plc_model else None
            if params is None:
                return None
        else:
            if len(names) != count or len(set(names)) != count:
                return None
            params = []
            for index, name in enumerate(names):
                item = {"name": name}
                if index < len(spec.operands):
                    operand = spec.operands[index]
                    if operand.data_type != "any":
                        item.update(type=operand.data_type, role=operand.role.value)
                    if operand.word_count > 1:
                        item["words"] = operand.word_count
                params.append(item)
        result = {"form_ref": f"{self.plc_model}:{opcode}:{count}", "opcode": opcode, "parameters": params}
        if condition := self._applicability(opcode, requirements):
            result["applicability"] = condition
        self._forms[key] = result
        return result

    def instruction_forms(self, opcodes):
        result = []
        for opcode in sorted(set(opcodes)):
            form = self._form(opcode)
            if form is None:
                continue
            spec = form.spec
            counts = {len(spec.native_operand_order), len(spec.operands), *(len(s.operands) for s in spec.native_overloads)}
            if spec.min_operands is not None:
                counts.add(spec.min_operands)
            if spec.max_operands is not None:
                counts.add(spec.max_operands)
            # A conditional owner can publish an exact signature without an
            # unconditional catalogue arity. Rebind it below to retain all
            # applicability checks, including unresolved serial requirements.
            if (spec.min_operands is None and spec.max_operands is None
                    and not spec.native_overloads and spec.definition_facts):
                names = self._fact_names(opcode, spec, {})
                if names:
                    counts.add(len(names))
            for count in sorted(counts):
                if count <= 32 and (signature := self._signature(opcode, count)):
                    result.append(signature)
        return result

    def _can_use_arity(self, form, count):
        spec = form.spec
        if spec.definition_facts:
            return False
        if "/" not in self.plc_model or _verified_order(spec):
            return True
        # Purely positional instructions (e.g. SET) have no named signature.
        # A shared arity cannot override a member's distinct contract.
        from plc.target_identity import target_identity_state
        members, reason = target_identity_state(self.plc_model)
        if reason or not members or spec.native_operand_order:
            return False
        return all((member := CompactBindings(cpu)._form(form.opcode, count)) is not None
                   and member.spec == spec for cpu in members)

    def positional_binding(self, opcode, count, *, literal=False):
        """Return structural acceptance and any separate hardware conditions."""
        form = self._form(opcode, count)
        if form is None:
            return False, None
        spec = form.spec
        # Existing complete positional contracts remain callable. An opcode
        # entry with no arity does not authorize arbitrary operands.
        bounded = spec.min_operands is not None and spec.max_operands is not None
        if (bounded or literal) and self._can_use_arity(form, count):
            return spec.accepts_arity(count), self._applicability(opcode, {})
        signature = self._signature(opcode, count)
        if signature:
            return True, signature.get("applicability")
        return False, self._applicability(opcode, {})

    def accepts_positional(self, opcode, count):
        accepted, condition = self.positional_binding(opcode, count)
        return accepted and (not condition or condition["status"] != "failed")

    def matches_stored_arity(self, opcode, count):
        """Check public positional syntax independently of manual interpretation."""
        from knowledge.mode import is_references_only
        from plc.instructions import source_instruction_arities

        if not is_references_only():
            return False
        form = self._form(opcode, count)
        if (form is None or not self._can_use_arity(form, count) or not form.spec.operands
                or not form.spec.accepts_arity(count)):
            return False
        return source_instruction_arities(opcode, self.plc_model) == {count}

    def check_literal_widths(self, opcode, operands):
        from plc.validation import _validate_reviewed_integer_literal_width

        form = self._form(opcode, len(operands))
        if form is None:
            return
        for index, token in enumerate(operands):
            _validate_reviewed_integer_literal_width(form.spec, index, token, f'operands[{index}]')

    def call(self, value, path):
        ref = value["form_ref"]
        match = _FORM_ID.fullmatch(ref)
        signature = None
        opcode = None
        if match and match[1] == self.plc_model:
            opcode = match[2]
            signature = self._signature(opcode, int(match[3]))
        if signature is None or signature["form_ref"] != ref:
            raise CompactBindingError(path, "instruction_form_unresolved", actual=ref,
                                      expected={"plc_model": self.plc_model, "language": "ladder"}, opcode=opcode)
        if signature.get("applicability", {}).get("status") == "failed":
            if "cpu_version_maximum_exclusive" in signature["applicability"]:
                raise CompactBindingError(path, "cpu_version_retired", actual=self.versions["cpu_version"],
                                          expected=signature["applicability"], opcode=opcode)
            if "cpu_version_minimum" in signature["applicability"]:
                raise CompactBindingError(path, "cpu_version_below_minimum", actual=self.versions["cpu_version"],
                                          expected=signature["applicability"], opcode=opcode)
            raise CompactBindingError(path, "cpu_serial_below_minimum", actual=self.serial,
                                      expected=signature["applicability"], opcode=opcode)
        names = [item["name"] for item in signature["parameters"]]
        supplied = {item["name"]: item["value"] for item in value["parameters"]}
        if set(supplied) != set(names) or len(supplied) != len(value["parameters"]):
            raise CompactBindingError(path, "instruction_parameters_mismatch",
                                      actual=[item["name"] for item in value["parameters"]],
                                      expected=signature, opcode=opcode)
        operands = []
        for name in names:
            value = supplied[name]
            if isinstance(value, dict):
                from plc.timing import exact_duration_ticks
                try:
                    if set(value) != {"duration_ms", "tick_ms"}:
                        raise ValueError("expected duration_ms and tick_ms")
                    value = f"K{exact_duration_ticks(value['duration_ms'], value['tick_ms'])}"
                except ValueError as error:
                    raise CompactBindingError(path, "invalid_instruction_parameters",
                        actual={"parameter": name, "value": value, "detail": str(error)},
                        expected=signature, opcode=opcode) from error
            operands.append(value)
        output = {"type": "APP_INSTR", "opcode": opcode, "operands": operands}
        from plc.validation import _validate_element, PLCJsonValidationError, VALID_OUTPUT_TYPES
        try:
            _validate_element(output, path, VALID_OUTPUT_TYPES, is_output=True,
                              plc_model=self.plc_model, require_catalogued_instructions=True)
        except PLCJsonValidationError as error:
            location = re.fullmatch(re.escape(path) + r"\.operands\[(\d+)\]", getattr(error, "path", ""))
            actual = {"detail": str(error)}
            if location and (index := int(location[1])) < len(names):
                name = names[index]
                actual.update(parameter=name, operand_index=index, value=supplied[name])
            else:
                actual["parameters"] = supplied
            raise CompactBindingError(path, "invalid_instruction_parameters", actual=actual,
                                      expected=signature, opcode=opcode) from error
        return output


def instruction_targets(units):
    return {row["opcode"] for unit in units if unit.get("kind") == "instruction"
            for row in unit.get("value", {}).get("forms", []) if isinstance(row.get("opcode"), str)}


def instruction_form_units(plc_model, units, *, targets=()):
    forms = CompactBindings(plc_model).instruction_forms(instruction_targets(units) | set(targets))
    return [{"kind": "ladder_instruction_form", **form} for form in forms]


def positional_form_issues(ladder, spec, bindings, *, previous=None):
    """Check documented application instruction forms on changed graphical rungs."""
    from plc.validation import PLCJsonValidationError
    from plc.generation_contract import intent_context

    issues = []
    bindings.applicability.clear()
    selected = spec.get("selected_approach") or {}
    explicit = [*selected.get("explicit_user_constraints", {}).get("instruction_instances", []),
                *intent_context(spec).get("explicit_instruction_instances", [])]
    prior = {rung["rung_id"]: rung for rung in (previous or {}).get("rungs", [])}
    rows = ladder.get("rungs")
    if not isinstance(rows, list):
        return issues
    for rung_index, rung in enumerate(rows):
        if not isinstance(rung, dict) or prior.get(rung.get("rung_id")) == rung:
            continue
        for branch_index, branch in enumerate(rung.get("branches", []) or []):
            if not isinstance(branch, dict):
                continue
            for output_index, output in enumerate(branch.get("outputs", []) or []):
                if not isinstance(output, dict) or output.get("type") != "APP_INSTR":
                    continue
                opcode, operands = output.get("opcode"), output.get("operands", [])
                if not isinstance(opcode, str) or not isinstance(operands, list):
                    continue
                literal = any(
                    row.get("opcode") == opcode and row.get("operands") == operands
                    for row in explicit if isinstance(row, dict)
                )
                accepted, condition = bindings.positional_binding(opcode, len(operands), literal=literal)
                reason, actual = "instruction_form_unresolved", operands
                if condition:
                    bindings.applicability[opcode] = condition
                    if condition["status"] == "failed":
                        accepted = False
                        if "cpu_version_maximum_exclusive" in condition:
                            reason, actual = "cpu_version_retired", bindings.versions["cpu_version"]
                        elif "cpu_version_minimum" in condition:
                            reason, actual = "cpu_version_below_minimum", bindings.versions["cpu_version"]
                        else:
                            reason, actual = "cpu_serial_below_minimum", bindings.serial
                elif not accepted and bindings.matches_stored_arity(opcode, len(operands)):
                    accepted = True
                    bindings.applicability[opcode] = {"status": "unverified", "basis": "stored_arity"}
                path = f'$.rungs[{rung_index}].branches[{branch_index}].outputs[{output_index}]'
                field = 'opcode'
                if accepted:
                    try:
                        bindings.check_literal_widths(opcode, operands)
                    except PLCJsonValidationError as error:
                        reason = "invalid_instruction_parameters"
                        field = error.path
                        actual = {"operands": operands, "detail": str(error)}
                    else:
                        continue
                issues.append({
                    "category": "binding", "reason": reason, "opcode": opcode, "path": f'{path}.{field}',
                    "actual": actual, "expected": bindings.instruction_forms([opcode]),
                    "rung_ids": [rung.get("rung_id")],
                })
    return issues
