# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""ST reference locations and access directions shared by GXW and GX3."""
from functools import cached_property
import re

from plc.identifiers import GX2_NAME, GX2_NAME_PART
from plc.gx3_st_devices import TC_FUNCTIONS, TYPES, positional_accesses, tc_base, typed_words
from plc.st_frontend import GX3_TYPED_DEVICE, Node, Parser, STUncovered, parse_source
from plc.st_semantics import (Symbols, bind_arguments, gx3_call_form, gx3_device_unavailable,
                              gx3_input_signature, literal_value)
from plc.target_identity import PLATFORM_GXWORKS3, target_platform
from plc.validation import DEVICE_ADDRESS_RE, device_address_status

# Both dialects have already passed lexical analysis. Keep bit selectors as well.
_SYMBOL = re.compile(rf"(?:%[A-Z]+)?{GX2_NAME}(?:\.{GX2_NAME_PART}+)*")


class STReferences:
    def __init__(self, interfaces=None, *, gx3=False, scope_for=None, cpu=None):
        self.gx3 = gx3
        self.cpu = cpu
        self.scope_for = scope_for
        self.unit_index = 0
        self.interfaces = interfaces or {}
        self.references = []
        self.reasons = []
        self.guards = ()

    def add(self, node, symbol, access):
        self.references.append(dict(
            symbol=symbol, access=access, line=node.span.line, column=node.span.column,
            offset=node.span.start, end_offset=node.span.end, unit_index=self.unit_index,
            guards=self.guards,
        ))

    def visit(self, node, access="read"):
        if node is None:
            return
        if not isinstance(node, Node):
            if isinstance(node, (tuple, list)):
                for part in node:
                    self.visit(part, access)
            return
        kind, *fields = node
        if fields and isinstance(fields[-1], int):
            fields.pop()  # Expression tuples include their source offset.
        if kind == "atom":
            symbol = fields[0]
            device = self.gx3 and GX3_TYPED_DEVICE.fullmatch(symbol)
            if device:
                self.add(node, device[1], access)
                self.references[-1]["device_suffix"] = device[2].upper()
            elif _SYMBOL.fullmatch(symbol):
                try:
                    if literal_value(symbol) is None:
                        self.add(node, symbol, access)
                except ValueError:
                    self.reasons.append("ST literal could not be verified")
        elif kind == "index":
            base, indices = fields
            start = len(self.references)
            self.visit(base, access)
            if len(self.references) > start:
                self.references[start]["indexed"] = True
            self.visit(indices)
        elif kind == "member":
            base, _ = fields
            self.visit(base, access)
            self.reasons.append("ST access to an indexed structure member is only resolved to its base")
        elif kind == "assign":
            start = len(self.references)
            self.visit(fields[1])
            inputs = tuple(dict.fromkeys(ref["symbol"] for ref in self.references[start:]
                                       if ref["access"] in {"read", "read_write"}))
            indexed = tuple(ref["symbol"] for ref in self.references[start:] if ref.get("indexed"))
            input_types = {}
            counter_inputs = []
            block_inputs = {}
            for ref in self.references[start:]:
                if ref['access'] == 'read' and (area := ref.get('comparison_operand')):
                    block_inputs.setdefault(ref['symbol'], []).append(area)
                if ref.get("counter_inputs"):
                    counter_inputs.append(ref["symbol"])
                if ref["access"] in {"read", "read_write"} and (suffix := ref.get("device_suffix")):
                    previous = input_types.get(ref["symbol"])
                    if not previous or TYPES[suffix][1] > TYPES[previous][1]:
                        input_types[ref["symbol"]] = suffix
            start = len(self.references)
            self.visit(fields[0], "write")
            for ref in self.references[start:]:
                if ref["access"] == "write":
                    ref["inputs"] = inputs
                    if input_types:
                        ref["input_device_types"] = input_types
                    if counter_inputs:
                        ref["input_pairs"] = counter_inputs
                    if block_inputs:
                        ref["comparison_inputs"] = block_inputs
                    ref["statement_end"] = node.span.end
                    if indexed:
                        ref["indexed_inputs"] = indexed
        elif kind in {"binary", "unary"}:
            self.visit(fields[1:])
        elif kind == "call":
            self.call(node, *fields)
        elif kind == "if":
            self.if_statement(*fields)
        elif kind == "for":
            self.visit(fields[0], "read_write")
            self.visit(fields[1:])
        elif kind in {"while", "repeat", "case"}:
            self.visit(fields)
            self.reasons.append(f"ST {kind.upper()} execution conditions are not resolved")
        else:
            self.visit(fields, access)

    def if_statement(self, arms, otherwise):
        outer = self.guards
        rejected = ()
        for condition, body in arms:
            self.guards = outer + rejected
            self.visit(condition)
            self.guards += ((True, condition),)
            self.visit(body)
            rejected += ((False, condition),)
        self.guards = outer + rejected
        self.visit(otherwise)
        self.guards = outer

    def call(self, node, name, args):
        from plc.native_counters import MOVE, UP_DOWN, may_clear
        from plc.native_block_compare import block_operand
        from plc.native_inplace import ROOTS as updates, bits
        parameters = self.interfaces.get(name)
        builtin = positional_accesses(self.cpu, name, parameters, len(args)) if self.gx3 else None
        if (builtin and name in TC_FUNCTIONS and len(args) == 2 and args[0].kind == 'atom'
                and DEVICE_ADDRESS_RE.fullmatch(args[0][1]) and not tc_base(args[0][1])):
            # A truncated (EN, Coil) call does not write its enabling relay.
            builtin = parameters = None
        if builtin and (len(args) != len(builtin) or any(arg.kind == "named" for arg in args)):
            builtin = None
            parameters = None
        signature = gx3_input_signature(self.cpu, name) if self.gx3 and parameters is None else None
        if signature and len(args) == len(signature[0]) and all(arg.kind != "named" for arg in args):
            parameters = dict.fromkeys(range(len(args)), "VAR_INPUT")
        self.add(node, name, "call")
        self.references[-1].update(arity=len(args), positional=all(arg.kind != "named" for arg in args))
        outputs = {"VAR_OUTPUT": "write", "VAR_IN_OUT": "read_write", "VAR_INPUT": "read",
                   "VAR_INPUT_CONSTANT": "read", "VAR_IN_EXT": "read"}
        roles = {}
        if self.scope_for:
            try:
                symbols = self.scope_for(self.unit)
                definition, instance = symbols.callable(name)
                if instance or definition:
                    builtin = None
                    parameters = None  # A flattened name map cannot disambiguate scoped FB instances.
                if definition and (instance or definition.kind == 'function'):
                    roles = {id(value): outputs.get(formal.class_name)
                             for formal, value, _ in bind_arguments(definition, args).values()}
            except ValueError:
                builtin = None
                parameters = None
        for index, arg in enumerate(args):
            if arg.kind == "named":
                _, formal, operator, value, _ = arg
                role = outputs.get((parameters or {}).get(formal))
                if operator == "=>":
                    role = "write"
                elif formal == "EN":
                    role = "read"
            else:
                value = arg
                if builtin:
                    role = builtin[index]
                elif parameters is not None and all(cls == "VAR_INPUT" for cls in parameters.values()):
                    role = "read"
                else:
                    role = None
            role = roles.get(id(value), role)
            if (builtin and name in MOVE and index == len(args) - 3 and value.kind == 'atom'
                    and may_clear(self.cpu, value[1], args[-2][1] if args[-2].kind == 'atom' else None)):
                role = 'read_write'
            if role is None:
                self.reasons.append(f"ST call parameter direction is unresolved for {name}")
            start = len(self.references)
            self.visit(value, role or "unknown")
            if (builtin and role == 'read_write' and value.kind == 'atom' and name in updates
                    and bits(name) == 32 and len(self.references) == start + 1):
                self.references[start]['update_operation'] = name
            if (builtin and value.kind == 'atom' and len(self.references) == start + 1
                    and (area := block_operand(name, args, index))):
                self.references[start]['comparison_operand'] = area
                if area['count'] is None:
                    self.reasons.append(f"ST {name} block length depends on the count operand")
            if (builtin and name in UP_DOWN and index == len(args) - 3
                    and value.kind == 'atom' and len(self.references) == start + 1):
                self.references[start]['counter_inputs'] = True
            if (builtin and name == 'PID' and index == len(args) - 2 and value.kind == 'atom'
                    and len(self.references) == start + 1):
                self.references[start]['pid_parameters'] = True

    def collect(self, parsed):
        for self.unit_index, self.unit in enumerate(parsed.units):
            self.visit(self.unit.body)
        return self.references


class STAnalysis:
    """Own a single source revision, its CPU and its declaration environment."""
    def __init__(self, source, cpu, *, language='st', project_context=None, callable_sources=None,
                 parsed=None, references=None, interfaces=None):
        from plc.target_support import normalize_target_cpu

        self.source = source
        self.cpu = normalize_target_cpu(cpu)
        self.gx3 = target_platform(self.cpu) == PLATFORM_GXWORKS3
        self.language = language
        self.context = project_context
        self.callable_sources = callable_sources
        self.interfaces = interfaces
        if parsed is not None:
            self.parsed = parsed
            # Calls need the selected POU's formals, which can differ between revisions.
            if references is not None and not any(ref['access'] == 'call' for ref in references):
                self.references = references
        self._scopes = {}

    @cached_property
    def parsed(self):
        if not isinstance(self.source, str) or len(self.source) > 512000:
            raise STUncovered('ST source is absent or exceeds the inspection size limit')
        return parse_source(self.source, gx3=self.gx3)

    @cached_property
    def parser(self):
        parser = Parser(self.source, gx3=self.gx3)
        parser.body(parsed=self.parsed)
        return parser

    def scope(self, unit):
        if id(unit) not in self._scopes:
            self._scopes[id(unit)] = Symbols(unit, parsed=self.parsed, project_context=self.context,
                                             callable_sources=self.callable_sources, gx3=self.gx3)
        return self._scopes[id(unit)]

    @cached_property
    def references(self):
        return STReferences(self.interfaces, gx3=self.gx3, scope_for=self.scope, cpu=self.cpu).collect(self.parsed)

    def resolve(self, ref, symbol=None):
        unit = self.parsed.units[ref['unit_index']]
        symbols = self.scope(unit)
        name = symbol or ref['symbol']
        root = name.split('.')[0]
        binding = symbols.binding(root)
        declaration = binding.declaration
        origin = dict(binding.origin)
        if unit.name != '__BODY__':
            origin['unit'] = unit.name
        if binding.error:
            return dict(origin, status='ambiguous' if origin.get('candidates') else 'unverified')
        indexed = ref.get('indexed') if symbol is None else name in ref.get('indexed_inputs', ())
        if declaration is not None:
            origin.update(data_type=declaration.data_type, name=declaration.name)
            # A member's address cannot be inferred from the base declaration.
            address = declaration.address.upper() if name == root and not origin.get('address_status') and not indexed else ''
            state = 'bound' if declaration.data_type and name == root else 'unverified'
        elif symbol is None and ref['access'] == 'call':
            if name in symbols.pous and symbols.pous[name].kind in {'function', 'function_block'}:
                return dict(origin, status='bound', scope='call')
            form = gx3_call_form(self.cpu, name, ref['arity'], ref['positional']) if self.gx3 else 'unverified'
            return dict(origin, status='bound' if form == 'bound' else 'unverified', scope='call', cpu_form=form)
        else:
            address = '' if indexed else name
            state = 'bound'
            if DEVICE_ADDRESS_RE.fullmatch(name):
                origin['scope'] = 'device'
        if address and self.gx3 and (gx3_device_unavailable(self.cpu, address)
                                     or self.cpu == 'R04CPU' and address.rstrip('0123456789') in {'LST', 'LSTS'}):
            address = ''
        if address and state == 'bound' and device_address_status(address, self.cpu) == 'valid':
            if declaration is None:
                origin['scope'] = 'device'
                suffix = ref.get('device_suffix') if symbol is None else ref.get('input_device_types', {}).get(name)
                if suffix and self.gx3:
                    words = typed_words(self.cpu, address, suffix)
                    if not words:
                        return dict(origin, status='unverified', address_status='unverified')
                    origin.update(occupied_devices=list(words), device_suffix=suffix)
                    address = words[0]
                if symbol is None and ref.get('pid_parameters') and self.gx3:
                    from plc.native_pid import storage
                    if block := storage(self.cpu, address):
                        origin['control_area'] = block
            if self.gx3:
                if symbol is None and (operation := ref.get('update_operation')):
                    from plc.native_inplace import double_words
                    if words := double_words(operation, self.cpu, address):
                        origin.update(occupied_devices=list(words), device_unit='word')
                    else:
                        origin['block_extent'] = 'unresolved'
                areas = ([ref['comparison_operand']] if symbol is None and 'comparison_operand' in ref
                         else ref.get('comparison_inputs', {}).get(name, ()) if symbol is not None else ())
                if areas:
                    from plc.native_block_compare import comparison_addresses
                    for area in areas:
                        span = comparison_addresses(self.cpu, address=address, **area)
                        if span is None:
                            origin['block_extent'] = 'unresolved'
                        elif len(span) >= len(origin.get('occupied_devices', ())):
                            origin.update(occupied_devices=list(span),
                                          device_unit='bit' if area['position'] == 2 else 'word')
            if self.gx3 and (ref.get('counter_inputs') if symbol is None else name in ref.get('input_pairs', ())):
                from plc.native_counters import input_pair
                if not (pair := input_pair(self.cpu, address)):
                    return dict(origin, status='unverified', address_status='unverified')
                origin.update(occupied_devices=pair, device_unit='bit')
                address = pair[0]
            return dict(origin, status=state, device=address, address_status='bound')
        if declaration is None:
            state = 'unverified'
        return dict(origin, status=state, address_status='unverified')

    def reference_rows(self):
        for ref in self.references:
            yield dict(reference_location(ref), symbol=ref['symbol'], binding=self.resolve(ref))


def reference_location(ref):
    return {key: ref[key] for key in ('access', 'offset', 'end_offset', 'line', 'column')}


def reference_impact(before, after, *, limit=6):
    """Compare read/write targets within a single POU, ignoring formatting and repeated uses."""
    def targets(analysis):
        result, uncertain = {}, 0
        for ref in analysis.references:
            if ref['access'] == 'call':
                continue
            binding = analysis.resolve(ref)
            if binding['status'] != 'bound' or ref['access'] == 'unknown':
                uncertain += 1
                continue
            owner = {key: binding[key] for key in ('scope', 'unit', 'table', 'row_id', 'device') if key in binding}
            for access in ('read', 'write') if ref['access'] == 'read_write' else (ref['access'],):
                for name in binding.get('occupied_devices', [ref['symbol']]):
                    item = dict(owner, device=name) if 'occupied_devices' in binding else owner
                    key = (access, name, *item.items())
                    result[key] = dict(item, symbol=name, access=access)
        return result, uncertain

    try:
        old, old_unknown = targets(before)
        new, new_unknown = targets(after)
    except (ValueError, RecursionError):
        return dict(status='unverified')
    added = [row for key, row in new.items() if key not in old]
    removed = [row for key, row in old.items() if key not in new]
    return dict(status='partial' if old_unknown or new_unknown else 'compared',
                unverified_before=old_unknown, unverified_after=new_unknown,
                added_count=len(added), removed_count=len(removed),
                added=added[:limit], removed=removed[:limit], truncated=max(len(added), len(removed)) > limit)
