# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""ST semantic binding over the existing GXW and PLC fact owners."""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass, replace
from copy import copy
import re
from plc.identifiers import GX2_NAME, GX3_NAME
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
from plc.gx3_st_devices import (BOOLEAN_EN, START_EDGES, TYPES as _GX3_SUFFIX_TYPES, bit_function_accesses,
                                instruction_accesses, sequence_accesses, tc_base, tc_support, typed_words)
from plc.gx3_conversion import qualified as gx3_conversion
from plc.target_identity import SERIES_IQF, gx3_target_identity, target_members, target_series
from plc.validation import (DEVICE_ADDRESS_RE, PLCJsonValidationError, is_bit_device,
    SUPPORTED_PLC_MODELS, parse_device_address, device_address_status, _validate_device_address,
    _is_read_only_special_device, _validate_instruction_boundaries, _validate_source_operand_types,
    _validate_writable_device)
from plc.st_frontend import GX3_TYPED_DEVICE, STUncovered, Declaration, Unit, indexed_target, parse_body, parse_initializer
from plc.st_feedback import call_hint, operator_hint
from plc.instruction_definition import ValueType, DefinitionError
from gxw.declarations import _type_parts, CLASS_CODES, BASIC_TYPES
from gxw.models import GXWFormatError

_STRUCTURED_EXPRESSION_OPERATORS = frozenset({'&', '**', '<', '<=', '<>', '=', '>', '>=',
                                              'MOD', 'XOR', 'NOT'})


def _iec_type_name(value_type):
    if value_type is None:
        return None
    if value_type.kind == 'bool':
        return 'BOOL'
    if value_type.kind == 'real':
        return 'LREAL' if value_type.bits == 64 else 'REAL'
    if value_type.kind == 'int':
        if value_type.unit == 'ms':
            return 'TIME'
        names = ({8: 'SINT', 16: 'INT', 32: 'DINT', 64: 'LINT'} if value_type.signed
                 else {8: 'USINT', 16: 'UINT', 32: 'UDINT', 64: 'ULINT'})
        return names.get(value_type.bits)
    return None


def scalar_type(data_type):
    if isinstance(data_type, Mapping):
        if 'type' in data_type:
            return scalar_type(data_type['type'])
        try:
            return ValueType.from_mapping(data_type)
        except DefinitionError:
            return None
    if not isinstance(data_type, str):
        return None
    try:
        return ValueType.from_iec(data_type)
    except DefinitionError:
        return None


def type_family(value_type):
    if value_type is None:
        return 'unknown'
    if value_type.kind == 'bool':
        return 'bit'
    if value_type.unit == 'ms':
        return 'time'
    if value_type.kind == 'int':
        return 'word' if value_type.bits <= 16 else 'dword'
    return value_type.kind


def expression_numeric_type(node, symbols, *, reference):
    """One scalar promotion rule for static inspection and ScanMachine."""
    if node[0] == 'atom':
        literal = literal_value(node[1])
        if literal:
            return literal[1]
    if node[0] in {'atom', 'index', 'member'}:
        declaration = reference(node)
        if declaration:
            base, _ = symbols.parts(declaration.data_type)
            value_type = scalar_type(base)
            if value_type:
                return value_type
    if node[0] == 'unary':
        return expression_numeric_type(node[2], symbols, reference=reference)
    if node[0] == 'binary':
        left, right = [expression_numeric_type(item, symbols, reference=reference) for item in node[2:4]]
        if left.kind == 'real' or right.kind == 'real':
            return ValueType.from_iec('LREAL' if left.bits == 64 or right.bits == 64 else 'REAL')
        if left.kind == right.kind == 'int' and left.signed == right.signed:
            return ValueType.from_mapping(dict(kind='int', bits=max(left.bits, right.bits), signed=left.signed))
    if node[0] == 'call':
        definition, _ = symbols.callable(node[1])
        if definition and definition.return_type:
            value_type = scalar_type(definition.return_type)
            if value_type:
                return value_type
    from plc.instruction_definition import UnknownInstructionSemantics
    raise UnknownInstructionSemantics('st_numeric_promotion_unverified')


def literal_value(text):
    """Decode source literals; names return None, malformed literals raise."""
    if not text.isascii() and not any(ch in text for ch in ("'", '"', '#')):
        # Full-width digits in a label are not an IEC decimal literal.
        return None
    token = text.upper().replace('_', '')
    declared, base, payload = None, None, text
    if '#' in token and token.split('#', 1)[0] not in {'2', '8', '16', 'T', 'TIME'}:
        prefix, token = token.split('#', 1)
        payload = text.split('#', 1)[1]
        declared = scalar_type(prefix)
        if declared is None:
            raise STUncovered('Unbound typed constant: ' + prefix)
    if token in {'TRUE', 'FALSE'}:
        value, kind = token == 'TRUE', ValueType.from_iec('BOOL')
    elif re.fullmatch(r'(TIME|T)#.+', token):
        duration = token.split('#', 1)[1]
        parts = re.findall(r'(\d+(?:\.\d+)?)(MS|D|H|M|S)', duration)
        if not parts or ''.join(a + b for a, b in parts) != duration:
            raise ValueError('Invalid TIME literal: ' + text)
        value = sum(float(a) * {'D': 86400000, 'H': 3600000, 'M': 60000, 'S': 1000, 'MS': 1}[b] for a, b in parts)
        if value != int(value) or not 0 <= value <= 2147483647:
            raise ValueError('TIME literal exceeds millisecond representation')
        value, kind = int(value), ValueType.from_iec('TIME')
    elif payload.startswith(("'", '"')):
        escapes = {'N': '\n', 'L': '\n', 'R': '\r', 'T': '\t', 'P': '\f', '$': '$', "'": "'", '"': '"'}
        def escape(match):
            word = match[1]
            if re.fullmatch('[0-9A-Fa-f]{2}|[0-9A-Fa-f]{4}', word):
                return chr(int(word, 16))
            if word.upper() not in escapes:
                raise ValueError('Unknown IEC string escape')
            return escapes[word.upper()]
        pattern = r'\$([0-9A-Fa-f]{4}|.)' if payload.startswith('"') else r'\$([0-9A-Fa-f]{2}|.)'
        value, kind = re.sub(pattern, escape, payload[1:-1]), ValueType.from_iec('WSTRING' if payload.startswith('"') else 'STRING')
    else:
        base = re.fullmatch(r'([+-]?)(2|8|16)#([0-9A-F]+)', token)
        if base:
            value = int(base[3], int(base[2])) * (-1 if base[1] == '-' else 1)
        elif re.fullmatch(r'H[0-9A-F]+', token):
            value = int(token[1:], 16)
        elif re.fullmatch(r'K[+-]?\d+', token):
            value = int(token[1:])
        elif re.fullmatch(r'[+-]?\d+', token):
            value = int(token)
        elif re.fullmatch(r'E\d+\.\d+(?:E[+-]?\d+)?', token):
            value = float(token[1:])
        elif re.fullmatch(r'[+-]?(?:\d+\.\d*|\d*\.\d+|\d+E[+-]?\d+)(?:E[+-]?\d+)?', token):
            value = float(token)
        else:
            return None
        kind = ValueType.from_iec('REAL' if type(value) is float else 'INT' if -32768 <= value <= 32767 else 'DINT')
    if declared:
        if declared.kind != kind.kind or bool(declared.unit) != bool(kind.unit):
            raise ValueError('Typed constant value does not match its type')
        if declared.kind == 'int' and not base and not declared.bounds[0] <= value <= declared.bounds[1]:
            raise ValueError('Typed integer literal is out of range')
        kind = declared
    return kind.decode_bits(value), kind


@dataclass(frozen=True)
class LabelBinding:
    """A lexical lookup, independent of whether a PLC address is available."""
    declaration: Declaration | None
    origin: dict
    error: ValueError | None = None
    native_class: int | None = None


class Symbols:
    """Bind one current POU using the existing GXW declaration projection."""
    def __init__(self, unit=None, *, parsed=None, project_context=None, callable_sources=None, gx3=False):
        self.unit = unit or Unit('__BODY__', 'program')
        self.context = project_context or {}
        selected_source = self.context.get('selected_source')
        if isinstance(selected_source, Mapping):
            selected_source = selected_source.get('program')
        selected = [pou for pou in self.context.get('pous', [])
                    if selected_source and pou.get('program') == selected_source and pou.get('kind') == 'function']
        if self.unit.name == '__BODY__' and self.unit.kind == 'program' and len(selected) == 1:
            # A saved FUNCTION stores only its implementation in the C1 source.
            # Its return slot is owned by the paired declaration header, rather
            # than a synthetic Program wrapper used by the body parser.
            source, = selected
            return_type = source.get('return_type')
            self.unit = replace(self.unit, name=source['name'], kind='function',
                return_type=return_type if return_type not in (None, "@'VOID'") else '')
        self.callable_sources = callable_sources
        self.gx3 = gx3
        self.locals, self.globals, self.pous, self.errors = {}, {}, {}, []
        self._origins = {}
        self._bindings = {}
        self.types = dict(parsed.types if parsed else self.unit.types)
        self.options = self.context.get('configuration', {}).get('compile_options', {})
        source_names = {d.name.upper() for d in self.unit.declarations if not d.class_name.startswith('VAR_GLOBAL')}
        for structure in self.context.get('structures', []):
            if structure.get('status') != 'available':
                self.errors.append(('ST_STRUCTURE_COVERAGE', 'Ambiguous structure: ' + structure['name'], 'unverified'))
                continue
            self.types[structure['name'].upper()] = [self.row(r, gx3=gx3) for r in structure.get('members', [])]
        for table in self.context.get('globals', []):
            for row in table.get('declarations', []):
                self.add(self.globals, self.row(row, gx3=gx3), table.get('source'), row)
        for declaration in (parsed.declarations if parsed else []):
            self.add(self.globals, declaration)
        for pou in self.context.get('pous', []):
            selected_pou = (pou.get('program') == selected_source if selected_source else
                            pou['name'].upper() == self.unit.name.upper())
            if selected_pou and parsed and parsed.body_only and pou.get('st_text') == self.unit.source:
                model = replace(self.unit)
            elif pou.get('language') == 'st' and isinstance(pou.get('st_text'), str):
                try:
                    model = parse_body(pou['st_text'], gx3=gx3)
                except ValueError as error:
                    model = Unit(pou['name'], pou['kind'])
                    model.parse_diagnostic = str(error)
            else:
                model = Unit(pou['name'], pou.get('kind', 'unknown'))
            model.name, model.kind = pou['name'], pou.get('kind', 'unknown')
            model.declarations = [self.row(r, gx3=gx3) for r in pou.get('declarations', [])]
            model.return_type = pou.get('return_type', '')
            model.project_source = pou
            self.pous[model.name.upper()] = model
            if selected_pou:
                for declaration, row in zip(model.declarations, pou.get('declarations', [])):
                    if declaration.name.upper() not in source_names:
                        self.add(self.locals, declaration, pou.get('labels') or pou.get('program'), row)
        for pou in parsed.units if parsed else []:
            if pou.kind in {'function', 'function_block'}:
                if pou.name.upper() in self.pous:
                    self.errors.append(('ST_CALL_COVERAGE', 'Duplicate callable source: ' + pou.name, 'error'))
                self.pous[pou.name.upper()] = pou
        for declaration in self.unit.declarations:
            if declaration.class_name.startswith('VAR_GLOBAL'):
                self.add(self.globals, declaration)
            elif declaration.class_name == 'VAR_EXTERNAL':
                global_declaration = self.globals.get(declaration.name.upper())
                if global_declaration is None:
                    self.errors.append(('ST_EXTERNAL_COVERAGE', 'External declaration has no bound global: ' + declaration.name, 'unverified'))
                elif global_declaration.data_type.upper() != declaration.data_type.upper():
                    self.errors.append(('ST_DECLARATION', 'External declaration type differs from its global: ' + declaration.name, 'error'))
            else:
                self.add(self.locals, declaration)
        if self.unit.kind == 'function' and self.unit.return_type:
            self.add(self.locals, Declaration(self.unit.name, self.unit.return_type, 'RETURN'))

    @staticmethod
    def row(row, *, gx3=False):
        classes = {v: k for k, v in CLASS_CODES.items()}
        initial_text = row.get('initial_value') or ''
        initial = None
        if initial_text:
            try:
                initial = parse_initializer(initial_text, row['data_type'], gx3=gx3)
            except ValueError:
                pass
        return Declaration(row['name'], row['data_type'], row.get('class_name') or classes.get(row.get('class_code'), 'VAR'),
            initial, initial_text, row.get('device') or '')

    def add(self, table, declaration, owner=None, row=None):
        name = declaration.name.upper()
        scope = 'local' if table is self.locals else 'global'
        origin = dict(scope=scope)
        if owner is not None:
            origin['table'] = owner
        if row is not None and row.get('row_id') is not None:
            origin['row_id'] = row['row_id']
        if row and row.get('address_storage_status') == 'unresolved':
            origin['address_status'] = 'unverified'
        if declaration.span:
            origin.update(start=declaration.span.start, end=declaration.span.end)
        self._origins.setdefault((scope, name), []).append(origin)
        self._bindings.pop(name, None)
        if name in table:
            self.errors.append(('ST_DECLARATION', 'Duplicate declaration: ' + declaration.name, 'error'))
        else:
            table[name] = declaration

    def binding(self, name):
        name = name.upper()
        if name not in self._bindings:
            self._bindings[name] = self._bind(name)
        return self._bindings[name]

    def _bind(self, name):
        if self.callable_sources is not None:
            try:
                match = self.callable_sources.label(name)
            except GXWFormatError as error:
                origins = [item for scope in ('local', 'global')
                           for item in self._origins.get((scope, name), ())]
                return LabelBinding(None, dict(candidates=origins[:2]) if len(origins) > 1 else {},
                                    GXWFormatError(str(error)))
            if match:
                table, row = match
                declaration = self.row({key: getattr(row, key) for key in
                                        ('name', 'data_type', 'class_code', 'device', 'initial_value')}, gx3=self.gx3)
                scope = 'global' if table.endswith('.gh') else 'local'
                origin = next((item for item in self._origins.get((scope, name), ()) if item.get('table') == table),
                              dict(scope=scope, table=table))
                return LabelBinding(declaration, origin, native_class=row.class_code)
        if name in self.context.get('unresolved_locals', ()) and name not in self.locals:
            return LabelBinding(None, {}, ValueError('Unresolved POU ownership for declaration: ' + name))
        for scope in ('local', 'global'):
            origins = self._origins.get((scope, name), ())
            if len(origins) > 1:
                return LabelBinding(None, dict(candidates=origins[:2]), ValueError('Duplicate declaration: ' + name))
        if name in self.locals and name in self.globals and self.options.get('global_variable_hiding') is not True:
            candidates = [self._origins.get((scope, name), [dict(scope=scope)])[0] for scope in ('local', 'global')]
            return LabelBinding(None, dict(candidates=candidates), ValueError('Ambiguous local/global declaration: ' + name))
        scope = 'local' if name in self.locals else 'global'
        declaration = self.locals.get(name) or self.globals.get(name)
        if declaration is None:
            return LabelBinding(None, {})
        origin = self._origins.get((scope, name), [dict(scope=scope)])[0]
        if not declaration.data_type:
            return LabelBinding(None, origin, ValueError('Unverified declaration type: ' + name))
        return LabelBinding(declaration, origin)

    def lookup(self, name):
        binding = self.binding(name)
        if binding.error is not None:
            raise type(binding.error)(str(binding.error))
        return binding.declaration

    def parts(self, data_type, seen=()):
        # Keep the GX declaration parser as the type owner. Resolve named
        # constant bounds before handing it the normalized declaration text.
        text = data_type
        if self.gx3:
            text = re.sub(r'\bWSTRING\s*\[\s*\d+\s*\]', 'WSTRING', text, flags=re.I)
        array = re.fullmatch(r'ARRAY\s*\[([^]]+)\]\s+OF\s+(.+)', text, re.I)
        if array:
            def bound(match):
                value = constant_expression(('atom', match[0].upper(), 0), self)
                if type(value) is not int:
                    raise STUncovered('Array bound is not a bound integer constant: ' + match[0])
                return str(value)
            dimensions = re.sub(GX3_NAME if self.gx3 else GX2_NAME, bound, array[1])
            text = 'ARRAY [' + dimensions + '] OF ' + array[2]
        base, bounds = _type_parts(text)
        if base.upper() in seen:
            raise ValueError('Recursive type alias: ' + base)
        alias = self.types.get(base.upper())
        if isinstance(alias, str):
            target, nested = self.parts(alias, (*seen, base.upper()))
            return target, bounds + nested
        return base, bounds

    def reference(self, node):
        if node[0] == 'atom':
            name = node[1]
            if DEVICE_ADDRESS_RE.fullmatch(name) and self.lookup(name.split('.')[0]) is None:
                return None
            parts = name.split('.')
            declaration = self.lookup(parts[0])
            for member in parts[1:]:
                declaration = self.member(declaration, member)
            return declaration
        if node[0] == 'member':
            return self.member(self.reference(node[1]), node[2])
        if node[0] == 'index':
            declaration = self.reference(node[1])
            if declaration is None:
                return None
            base, bounds = self.parts(declaration.data_type)
            if len(bounds) != len(node[2]):
                raise ValueError('Array index dimension mismatch')
            for dimension, (index, (low, high)) in enumerate(zip(node[2], bounds), 1):
                value = constant_expression(index, self)
                if value is not None and (type(value) is not int or not low <= value <= high):
                    if self.gx3:
                        raise _GX3ArrayBoundsError(index[-1], dimension, low, high)
                    raise ValueError('Array index out of bounds')
            return Declaration(declaration.name, base, declaration.class_name, address=declaration.address)
        return None

    def member(self, declaration, name):
        if declaration is None:
            return None
        base, bounds = self.parts(declaration.data_type)
        if bounds:
            raise ValueError('Array requires an index before member access')
        definition = self.pou_type(base)
        members = definition.declarations if definition else self.types.get(base.upper(), [])
        if not isinstance(members, list):
            return None
        found = [row for row in members if row.name.upper() == name.upper()]
        if len(found) != 1:
            raise ValueError('Missing or ambiguous member: ' + name)
        if definition and found[0].class_name not in {'VAR_INPUT', 'VAR_INPUT_CONSTANT', 'VAR_OUTPUT', 'VAR_IN_OUT'}:
            raise ValueError('FB member is not exposed by its interface: ' + name)
        member = found[0]
        if 'CONSTANT' in declaration.class_name:
            from dataclasses import replace
            member = replace(member, class_name='VAR_CONSTANT')
        return member

    def pou_type(self, name):
        return self.pous.get(name.upper()) or (_GX3_TON if self.gx3 and name.upper() == 'TON' else None)

    def callable(self, name):
        declaration = self.lookup(name)
        if declaration is not None and declaration.class_name == 'RETURN':
            # The implicit result slot shares its FUNCTION's spelling but is
            # never a function-block instance when that spelling is called.
            declaration = None
        definition = self.pou_type(declaration.data_type if declaration else name)
        if definition is None and self.callable_sources is not None:
            target = declaration.data_type if declaration else name
            kind = 'FUNCTION_BLOCK' if declaration else 'FUNCTION'
            try:
                interface = self.callable_sources.st_interface(target, kind)
            except GXWFormatError:
                return None, declaration
            rows = {r['name'].upper(): r for r in interface['inputs'] + interface['outputs']}
            return_type = interface.get('return_type')
            if kind == 'FUNCTION' and return_type not in (None, "@'VOID'"):
                rows.pop(target.upper(), None)
            definition = Unit(target, kind.lower(), declarations=[self.row(dict(name=r['name'],
                data_type=r['declared_type'], class_code=r['class_code'])) for r in rows.values()],
                return_type=return_type if return_type not in (None, "@'VOID'") else '')
            definition.project_source = {'language': 'unknown', 'source_status': 'unavailable',
                'library': interface.get('library'), 'source_kind': interface.get('source_kind'),
                'source_stream': interface.get('source_stream')}
            self.pous[target.upper()] = definition
        return definition, declaration


def constant_expression(node, symbols=None, seen=(), *, numeric_evaluator=None):
    if node is None:
        return None
    if node[0] == 'atom':
        result = literal_value(node[1])
        if result:
            return result[0]
        declaration = symbols.lookup(node[1]) if symbols else None
        if declaration and 'CONSTANT' in declaration.class_name and declaration.name.upper() not in seen:
            return constant_expression(declaration.initial, symbols, (*seen, declaration.name.upper()),
                                       numeric_evaluator=numeric_evaluator)
        return None
    if node[0] == 'unary':
        value = constant_expression(node[2], symbols, seen, numeric_evaluator=numeric_evaluator)
        return None if value is None else -value if node[1] == '-' else +value if node[1] == '+' else not value
    if node[0] == 'binary':
        left, right = (constant_expression(n, symbols, seen, numeric_evaluator=numeric_evaluator) for n in node[2:4])
        if left is None or right is None or type(left) not in {int, bool, float} or type(right) not in {int, bool, float}:
            return None
        op = node[1]
        if op in {'/', 'MOD'} and right == 0:
            raise ValueError('Constant division by zero')
        if op == '**':
            if abs(right) > 1024 or abs(left) > 1e30 or left < 0:
                return None
            try:
                if numeric_evaluator is not None:
                    return numeric_evaluator(node, left, right)
                return left ** right
            except (ValueError, OverflowError):
                return None
        if op in {'+', '-', '*', '/', 'MOD'}:
            quotient = (abs(left) // abs(right)) * (-1 if (left < 0) != (right < 0) else 1) if op in {'/', 'MOD'} else 0
            result = {'+': lambda: left + right, '-': lambda: left - right, '*': lambda: left * right,
                      '/': lambda: left / right if float in {type(left), type(right)} else quotient,
                      'MOD': lambda: left - quotient * right}[op]()
            if not -2**63 <= result < 2**64:
                raise STUncovered('Constant arithmetic exceeds the inspection bound')
            return result
    return None

def _literal(node):
    if node[0] == 'atom':
        text = node[1]
        if re.fullmatch(r'[+-]?[0-9]+', text):
            return 'K' + text
        base = re.fullmatch(r'(2|8|16)\#([0-9A-F_]+)', text, re.I)
        if base:
            try:
                return 'K' + str(int(base[2].replace('_', ''), int(base[1])))
            except ValueError:
                return None
        return text
    if node[0] == 'unary' and node[1] in {'+', '-'}:
        value = _literal(node[2])
        if value and re.fullmatch(r'K\d+', value):
            return 'K' + node[1] + value[1:]
    return None


class _DeviceInspector:
    def __init__(self, model, context=None, *, bound_device_types=None):
        self.model, self.findings, self.calls, self.devices = model, [], [], set()
        self.context, self.device_fact_seen = context, set()
        self.bound_device_types = bound_device_types or {}

    def partial_device_type(self, text):
        from plc.device_definitions import resolve_device_definition
        from plc.device_identity import canonical_reference_device
        fact = resolve_device_definition(text, self.model, context=self.context)
        if fact['definitions']:
            return fact.get('value_type') or 'unknown'
        return self.bound_device_types.get(canonical_reference_device(text), 'unknown')

    def device_fact(self, text, *, write=False):
        from plc.device_definitions import device_access_finding
        from plc.device_profiles import timer_counter_allocation
        key = (text,write)
        if key not in self.device_fact_seen:
            self.device_fact_seen.add(key)
            context = getattr(getattr(self, 'symbols', None), 'context', None)
            if issue := timer_counter_allocation(text, self.model, context=context):
                detail = dict(issue, offset=0, device=text)
                if detail not in self.findings:
                    self.findings.append(detail)
            finding = device_access_finding(text,self.model,write=write,context=self.context)
            if finding:
                self.findings.append({**finding,'offset':0})

    def finding(self, code, message, *, offset=0, severity='error', suggested_fix=None):
        self.findings.append({'code': code, 'severity': severity, 'message': message, 'offset': offset,
                              **({'suggested_fix': suggested_fix} if suggested_fix else {})})

    def guard(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except PLCJsonValidationError as error:
            self.finding('ST_OPERAND', str(error))
            return None

    def value_type(self, node):
        kind = node[0]
        if kind == 'call':
            return self.call(node)
        if kind == 'atom':
            text = node[1].upper()
            if text in {'TRUE', 'FALSE'}:
                return 'bit'
            if text[0] in {'"', "'"}:
                return 'string'
            if re.fullmatch(r'K[+-]?\d+|H[0-9A-F]+|\d+(?:\.\d+)?', text) or '#' in text:
                if '#' in text and _literal(node) is None:
                    self.finding('ST_LITERAL', f'Invalid based integer {text}', offset=node[-1])
                return 'word'
            if DEVICE_ADDRESS_RE.fullmatch(text):
                self.devices.add(text)
                self.device_fact(text)
                status = device_address_status(text, self.model)
                if status == 'unverified':
                    self.finding('ST_DEVICE_COVERAGE', f'No address coverage for {self.model} device {text}', severity='unverified')
                    return self.partial_device_type(text)
                self.guard(_validate_device_address, text, '$.st_code', self.model)
                if status == 'invalid':
                    return 'unknown'
                return 'bit' if is_bit_device(text, self.model) else 'word'
            self.finding('ST_LABEL_COVERAGE', f'Label {text} has no bound declaration/type', offset=node[-1], severity='unverified')
            return 'unknown'
        if kind == 'unary':
            value = self.value_type(node[2])
            if node[1] == 'NOT':
                return value
            if value == 'bit':
                self.finding('ST_TYPE', 'Unary numeric operator requires numeric data', offset=node[-1])
            return value
        left, right = self.value_type(node[2]), self.value_type(node[3])
        if 'unknown' not in {left, right} and left != right:
            self.finding('ST_TYPE', f'{node[1]} combines incompatible operand types {left}/{right}', offset=node[-1])
        if node[1] in {'=', '<>', '<', '>', '<=', '>='}:
            return 'bit'
        if node[1] in {'+', '-', '*', '/', 'MOD'} and 'bit' in {left, right}:
            self.finding('ST_TYPE', 'Numeric operator requires numeric data', offset=node[-1])
        return left if left == right else 'unknown'

    def expect_bit(self, node):
        kind = self.value_type(node)
        if kind not in {'bit', 'unknown'}:
            self.finding('ST_TYPE', 'Condition/EN requires Boolean data', offset=node[-1])

    def call(self, node):
        _, name, args, offset = node
        form = DEFAULT_INSTRUCTION_REGISTRY.resolve_st_call(name, cpu=self.model)
        if form is None:
            native = DEFAULT_INSTRUCTION_REGISTRY.resolve_form(name, cpu=self.model)
            # A native-only declaration says nothing about the ST pin order.
            # Inspect nested expressions and devices without designating a
            # positional LD output (e.g. SFL d,n vs SFL(EN,n,d)).
            wrong_form = native and not (native.spec.supports_cpu(self.model)
                                         and native.spec.native_signature_only)
            self.finding('ST_CALL_FORM' if wrong_form else 'ST_CALL_COVERAGE',
                (f'{name} has no direct ST call form for {self.model}' if wrong_form else
                 f'ST call form for {name} is unverified for {self.model}'), offset=offset,
                severity='error' if wrong_form else 'unverified', suggested_fix=call_hint(self.model, name))
            if native and not wrong_form:
                # A known native spelling can identify a missing ST executor.
                # It cannot supply the ST parameter binding.
                self.findings[-1]['opcode'] = native.opcode
            for arg in args:
                self.value_type(arg[3] if arg[0] == 'named' else arg)
            return 'unknown'
        spec = form.spec
        profile_available = self.model in SUPPORTED_PLC_MODELS
        if not profile_available:
            self.finding('ST_DEVICE_COVERAGE', f'No operand/device profile for {self.model}', severity='unverified')
        enable = bool(spec.st_call.get('enable')) if spec.st_call else True
        operands = args[1:] if enable else args
        if enable and args:
            self.expect_bit(args[0])
        if (enable and not args) or not spec.accepts_arity(len(operands)):
            self.finding('ST_CALL_ARITY', f'{name} has an incorrect argument count', offset=offset)
            return 'unknown'
        if not spec.st_call:
            self.finding('ST_CALL_COVERAGE', f'{name} ST signature has not been source-verified for {self.model}',
                         offset=offset, severity='unverified', suggested_fix=call_hint(self.model, name))
            self.findings[-1]['opcode'] = form.opcode
        values = []
        for index, arg in enumerate(operands):
            self.value_type(arg)
            literal = _literal(arg)
            if literal is None:
                self.finding('ST_EXPRESSION_COVERAGE', f'{name} operand {index + 1} is an unbound expression',
                             offset=arg[-1], severity='unverified', suggested_fix=call_hint(self.model, name))
                literal = '__UNVERIFIED_EXPRESSION__'
            values.append(literal)
            if index in spec.write_indexes:
                if arg[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(literal):
                    self.device_fact(literal,write=True)
                    if profile_available:
                        self.guard(_validate_writable_device, literal, '$.st_code', self.model, opcode=form.opcode)
                if not profile_available or device_address_status(literal, self.model) == 'unverified':
                    continue
                if arg[0] != 'atom' or parse_device_address(literal, self.model) is None:
                    self.finding('ST_WRITE_TARGET', f'{name} requires a device write target at operand {index}')
        if profile_available and '__UNVERIFIED_EXPRESSION__' not in values:
            self.guard(_validate_source_operand_types, spec, values, '$.st_code', self.model,
                       allow_unverified_devices=True)
            self.guard(_validate_instruction_boundaries, spec, values, '$.st_code', self.model)
        self.calls.append({'name': name, 'opcode': form.opcode, 'operands': values})
        return spec.st_call.get('returns', 'unknown') if spec.st_call else 'unknown'

    def body(self, statements):
        for statement in statements:
            if statement[0] == 'if':
                for condition, body in statement[1]:
                    self.expect_bit(condition)
                    self.body(body)
                self.body(statement[2])
            elif statement[0] == 'invoke':
                self.call(statement[1])
            else:
                target, value = statement[1:]
                left, right = self.value_type(target), self.value_type(value)
                if DEVICE_ADDRESS_RE.fullmatch(target[1]):
                    self.device_fact(target[1],write=True)
                if self.model in SUPPORTED_PLC_MODELS and DEVICE_ADDRESS_RE.fullmatch(target[1]):
                    self.guard(_validate_writable_device, target[1], '$.st_code', self.model)
                if 'unknown' not in {left, right} and left != right:
                    self.finding('ST_TYPE', f'Assignment types differ: {left}/{right}', offset=target[-1])


def fx_negated_int_quotient(node, model, label_type):
    """Match a negated signed 16-bit division without guessing device or expression widths."""
    if (node[0] != 'unary' or node[1] != '-' or node[2][:2] != ('binary', '/')
            or target_series(model) != target_series('FX3U')):
        return False

    def is_int(expr):
        if expr[0] == 'atom':
            if re.fullmatch(r'[0-9]{1,5}', expr[1]):
                return int(expr[1]) <= 32767
            return label_type(expr[1]) == 'INT'
        return (expr[0] == 'binary' and expr[1] in {'+', '-', '*', '/', 'MOD'}
                and is_int(expr[2]) and is_int(expr[3]))

    return is_int(node[2])


def bind_arguments(definition, args):
    formals = [d for d in definition.declarations if d.class_name in
        {'VAR_INPUT', 'VAR_INPUT_CONSTANT', 'VAR_IN_EXT', 'VAR_OUTPUT', 'VAR_IN_OUT'}]
    inputs = [d for d in formals if d.class_name != 'VAR_OUTPUT']
    by_name = {d.name.upper(): d for d in formals}
    bound, positional, named = {}, 0, False
    for argument in args:
        if argument[0] == 'named':
            named = True
            name, direction, value = argument[1:4]
        else:
            if named:
                raise ValueError(f'{definition.name}: Positional arguments must precede named arguments')
            if positional >= len(inputs):
                raise ValueError(f'{definition.name} accepts at most {len(inputs)} positional argument(s)')
            name, direction, value = inputs[positional].name.upper(), ':=', argument
            positional += 1
        if name not in by_name:
            raise ValueError('Unknown formal parameter: ' + name)
        if name in bound:
            raise ValueError('Duplicate formal parameter: ' + name)
        formal = by_name[name]
        if direction == '=>' and formal.class_name != 'VAR_OUTPUT':
            raise ValueError('Output association requires a VAR_OUTPUT formal')
        bound[name] = (formal, value, direction)
    required = [d for d in inputs if definition.kind == 'function' or d.class_name == 'VAR_IN_OUT']
    if any(d.name.upper() not in bound for d in required):
        raise ValueError('Missing required input or VAR_IN_OUT parameter')
    return bound


class Inspector(_DeviceInspector):
    def __init__(self, model, context=None, *, bound_device_types=None, symbols=None):
        super().__init__(model, context, bound_device_types=bound_device_types)
        self.symbols = symbols or Symbols()
        self._checked, self._checking = set(), set()
        self.structured_call_result_types = {}
        self.assignment_targets = {}
        self.constraint_checks = []
        for code, message, severity in self.symbols.errors:
            self.finding(code, message, severity=severity)

    def finding(self, code, message, *, offset=0, severity='error', suggested_fix=None, device=None):
        row = {'code': code, 'severity': severity, 'message': message, 'offset': offset}
        if not suggested_fix:
            if code == 'ST_FB_OUTPUT_OPTION':
                suggested_fix = (f'{self.model}：核对工程编译选项是否允许 FB 输出参数关联（=>）。'
                                 '若禁用，请先调用实例，再读取实例的输出成员。')
            elif code == 'ST_TYPE':
                suggested_fix = f'{self.model}：核对表达式、声明和目标类型，转换前确认符号、精度和范围。'
        if suggested_fix is not None:
            row['suggested_fix'] = suggested_fix
        if device is not None:
            row['device'] = device
        if row not in self.findings:
            self.findings.append(row)

    def constraints(self, report, offset):
        for check in report.get('checks', []):
            if check.get('target') in {'ST.OPERATOR.POWER', 'EXPT', 'EXPT_E'}:
                check = dict(check, source_offset=offset)
            if check not in self.constraint_checks:
                self.constraint_checks.append(check)
        for finding in report.get('findings', []):
            self.finding(finding['code'], finding['message'], offset=offset, severity=finding['severity'])

    def constraint_context(self):
        return {**self.symbols.context, 'project': self.symbols.context,
                'options': self.symbols.options, 'hardware': self.context or self.symbols.context.get('hardware_profile', {})}

    def native_constraints(self, node, form):
        from plc.instruction_constraints import check_instruction_constraints
        opcode = form.opcode if form else node[1].upper()
        entry = DEFAULT_INSTRUCTION_REGISTRY.definition_entry(opcode, cpu=self.model) or {}
        if not entry and opcode in {'EXPT', 'EXPT_E'}:
            from plc.st_power import bundled_expt_constraints
            entry = {'facts': bundled_expt_constraints(DEFAULT_INSTRUCTION_REGISTRY, opcode, self.model, 'st')}
        sig_facts = [f for f in entry.get('facts', [])
                     if f['dimension'] == 'parameters.st_signature' and f['status'] == 'source_verified']
        flat_sigs = [f['value'] for f in sig_facts
                     if isinstance(f.get('value', {}).get('returns'), str)
                     and all(isinstance(p.get('type'), str) for p in f.get('value', {}).get('parameters', ()))]
        structured_sigs = [f['value'] for f in sig_facts if f.get('value') not in flat_sigs]
        if len(flat_sigs) == 1 and all(
            bool(s.get('enable')) == bool(flat_sigs[0].get('enable'))
            and [p.get('name') for p in s.get('parameters', ())] == [p.get('name') for p in flat_sigs[0].get('parameters', ())]
            for s in structured_sigs
        ):
            signature = flat_sigs[0]
        else:
            signature = sig_facts[0]['value'] if len(sig_facts) == 1 else None
        described = DEFAULT_INSTRUCTION_REGISTRY.describe_call(opcode, cpu=self.model) if form else {}
        parameters = signature['parameters'] if signature else described.get('st_parameters')
        if not parameters:
            return None
        formal = Unit(node[1], 'function', declarations=[Declaration(p['name'],
            'BOOL' if p.get('type') == 'BOOL' or p.get('type') == 'bit' else 'REAL' if p.get('type') == 'REAL' else 'INT',
            'VAR_INPUT') for p in parameters])
        try:
            bound = bind_arguments(formal, node[2])
            if len(bound) != len(parameters):
                raise ValueError('Native ST signature requires all parameters')
        except ValueError as error:
            self.finding('ST_CALL_ARGUMENT', str(error), offset=node[-1])
            return signature
        values, tokens = {}, {}
        for index, p in enumerate(parameters):
            argument = bound[p['name'].upper()][1]
            if p['name'].upper() != 'EN':
                declaration = self.reference(argument) if argument[0] in {'atom', 'member', 'index'} else None
                tokens[p['name'].upper()] = ((getattr(declaration, 'address', '') or argument[1])
                    if argument[0] == 'atom' else None)
            values[p['name'].upper()] = self.constant(argument)
            if signature:
                actual = self.value_type(argument)
                expected = 'real' if p['type'] == 'REAL' else 'bit' if p['type'] == 'BOOL' else None
                if expected and actual not in {expected, 'unknown'}:
                    self.finding('ST_TYPE', 'Native ST parameter type differs: ' + p['name'], offset=argument[-1])
                if p.get('direction') == 'output':
                    if argument[0] not in {'atom', 'member', 'index'} or self.constant(argument) is not None:
                        self.finding('ST_WRITE_TARGET', 'Native ST output requires a writable reference', offset=argument[-1])
                    else:
                        self.reference(argument, write=True)
        # ST formal order differs from the native operand order (for example
        # SFTL(EN,s,n1,n2,d)). Bind shared operand rules by symbol, never index.
        spec = getattr(form, 'spec', None)
        source_orders = {tuple(f['value']['symbols']) for f in entry.get('facts', [])
                         if f['dimension'] == 'parameters.source_order' and f['status'] == 'source_verified'}
        order = spec.native_operand_order if spec else next(iter(source_orders)) if len(source_orders) == 1 else ()
        values['$OPERANDS'] = [tokens.get(name.upper()) for name in order]
        for index, name in enumerate(order):
            values['$' + str(index)] = values.get(name.upper())
        self.constraints(check_instruction_constraints(opcode, values, plc_model=self.model, language='st',
            version=self.symbols.context.get('software_version'), context=self.constraint_context()), node[-1])
        return signature

    @staticmethod
    def _reviewed_structured_call_admitted(entry):
        details = entry.get('call_admission_details')
        if (entry.get('call_available') is not True
                or not isinstance(details, dict)
                or not isinstance(details.get('interfaces'), (list, tuple))
                or 'st' not in details['interfaces']):
            return False
        status = entry.get('support_status')
        structured = details.get('structured_call')
        if (status in {'reviewed_st_signature', 'reviewed_native_signature'}
                and isinstance(structured, dict) and structured.get('available') is True):
            return True
        # Compatibility for existing reviewed ST-only owner metadata. New
        # native+ST owners require the independent structured-call marker.
        return status == 'reviewed_st_signature' and structured is None

    @staticmethod
    def _reviewed_structured_expression_admitted(entry):
        details = entry.get('call_admission_details')
        marker = details.get('structured_expression') if isinstance(details, dict) else None
        return (entry.get('call_available') is True
            and isinstance(details, dict)
            and isinstance(details.get('interfaces'), (list, tuple))
            and 'st' in details['interfaces']
            and entry.get('support_status') in {
                'reviewed_st_expression', 'reviewed_st_signature', 'reviewed_native_signature'}
            and isinstance(marker, dict) and marker.get('available') is True
            and marker.get('call_kind') == 'expression')

    @staticmethod
    def _operator_expression_arity(node, operator):
        if node[0] == 'binary' and node[1] == operator:
            return 2
        return 1

    @staticmethod
    def _is_fx_k_expression_contract(contract):
        return any(source.get('manual_id') == 'fxcpu_application_k'
                   and source.get('revision') == 'K'
                   for source in contract.sources)

    def _structured_expression_contract(self, node):
        operator, offset = node[1], node[-1]

        def report(code, message, severity='error'):
            self.finding(code, message, offset=offset, severity=severity,
                         suggested_fix=operator_hint(self.model, operator, unverified=severity == 'unverified'))

        expression_entry = getattr(DEFAULT_INSTRUCTION_REGISTRY, 'expression_entry', None)
        entry = (expression_entry(operator, cpu=self.model)
                 if callable(expression_entry) else None)
        if entry is None:
            # Older focused registries do not expose expression_entry yet.
            # Keep their exact-owner lookup behavior while the runtime registry
            # resolves admitted operator tokens through the source marker.
            entry = DEFAULT_INSTRUCTION_REGISTRY.definition_entry(operator, cpu=self.model)
        if not entry:
            # Both knowledge modes can supply scoped ST grammar and operand rules.
            # Never use this fallback in place of a present but unadmitted entry.
            feature = DEFAULT_INSTRUCTION_REGISTRY.language_feature('ST.OPERATORS', language='st', cpu=self.model) or {}
            models = set(target_members(self.model))
            if models and any(fact.get('dimension') == 'parameters.operator_binding'
                    and fact.get('status') == 'source_verified'
                    and models.issubset(fact.get('scope', {}).get('models', ()))
                    and operator in fact.get('value', {}).get('precedence', {})
                    and any(operator in rule['operators'] for rule in fact['value'].get('types', {}).values())
                    for fact in feature.get('facts', ())):
                return None
            report('ST_EXPRESSION_COVERAGE', f'{operator} has no CPU-specific ST operand rule for {self.model}',
                   'unverified')
            return None
        has_source_expression = any(fact.get('dimension') in {
                                        'parameters.language_expression',
                                        'parameters.operator_expression'}
                                    for fact in entry.get('facts', []))
        if not self._reviewed_structured_expression_admitted(entry):
            report('ST_EXPRESSION_COVERAGE',
                   (f'{operator} ST operand rules need verification for {self.model}' if has_source_expression else
                    f'{operator} has no reviewed ST expression contract for {self.model}'), 'unverified')
            return None

        from plc.structured_expression_contract import resolve_structured_expression_contract
        feature = DEFAULT_INSTRUCTION_REGISTRY.language_feature(
            'ST.OPERATORS', language='st', cpu=self.model)
        result = resolve_structured_expression_contract(entry.get('facts', []),
            operator=operator, model=self.model,
            owner_opcode=entry.get('opcode'),
            version=self.symbols.context.get('software_version'),
            language_feature=feature if feature is not None else {'target': 'ST.OPERATORS', 'facts': []})
        if not result.accepted:
            reason = ', '.join(result.refusal_reasons)
            report('ST_EXPRESSION_CONTRACT', f'{operator} ST expression rule for {self.model} could not be resolved: {reason}')
            return None
        contract = result.contract
        is_prefix = node[0] == 'unary'
        if (contract.operator_form == 'prefix') != is_prefix:
            report('ST_EXPRESSION_FORM', f'{operator} requires {contract.operator_form} expression form for {self.model}')
            return None
        if is_prefix and self._is_fx_k_expression_contract(contract):
            source = getattr(self.symbols.unit, 'source', None)
            if isinstance(source, str):
                cursor = offset + len(operator)
                while cursor < len(source) and source[cursor].isspace():
                    cursor += 1
                if cursor >= len(source) or source[cursor] != '(':
                    span = node[2].span
                    operand = source[span.start:span.end]
                    if not operand or len(operand) > 80 or '\n' in operand:
                        operand = 'expr'
                    self.finding('ST_EXPRESSION_FORM', f'{operator} requires a parenthesized prefix operand',
                                 offset=offset, suggested_fix=f'{self.model}：写成 {operator}({operand})，保持原运算范围。')
                    return None
        owner_opcode = contract.owner_opcode or entry.get('opcode') or operator
        self._check_structured_call_applicability(
            contract, owner_opcode, offset, contract_kind='expression')
        arity = self._operator_expression_arity(node, operator)
        if not contract.minimum_operands <= arity <= contract.maximum_operands:
            report('ST_EXPRESSION_ARITY', f'{operator} expression has {arity} operands; source allows '
                   f'{contract.minimum_operands}..{contract.maximum_operands}')
        return contract

    @staticmethod
    def _expression_type_matches(actual, expected):
        if actual == 'unknown':
            return True
        families = {
            'ANY_REAL': {'real'}, 'REAL': {'real'}, 'LREAL': {'real'},
            'ANY_INT': {'word', 'dword'}, 'INT': {'word'}, 'UINT': {'word'},
            'SINT': {'word'}, 'USINT': {'word'}, 'DINT': {'dword'},
            'UDINT': {'dword'}, 'LINT': {'dword'}, 'ULINT': {'dword'},
            'ANY_NUM': {'word', 'dword', 'real'},
            'ANY_BIT': {'bit', 'word', 'dword'}, 'BOOL': {'bit'}, 'BIT': {'bit'},
            'WORD': {'word'}, 'DWORD': {'dword'},
            'ANY_SIMPLE': {'bit', 'word', 'dword', 'real', 'time', 'string'},
            'TIME': {'time'}, 'STRING': {'string'},
        }
        return actual in families.get(str(expected).upper(), set())

    @staticmethod
    def _expression_result_family(contract, actual_operands):
        result_type = contract.result_type.upper()
        if result_type in {'BOOL', 'BIT'}:
            return 'bit'
        if result_type in {'REAL', 'LREAL', 'ANY_REAL'}:
            return 'real'
        allowed = {'ANY_INT': {'word', 'dword'},
                   'ANY_BIT': {'bit', 'word', 'dword'},
                   'ANY_NUM': {'word', 'dword', 'real'}}.get(result_type)
        if allowed is None:
            return 'unknown'
        known = [family for family in actual_operands if family != 'unknown']
        if known and all(family == known[0] for family in known) and known[0] in allowed:
            return known[0]
        return 'unknown'

    def _check_structured_call_applicability(self, contract, opcode, offset, *, contract_kind='call'):
        """Evaluate every retained contract scope and condition in this project."""
        members = target_members(self.model)
        if len(members) > 1:
            saved_model = self.model
            start = len(self.findings)
            seen_findings = set()
            unique_findings = []
            outcomes = []
            try:
                for member in members:
                    self.model = member
                    del self.findings[start:]
                    outcomes.append(self._check_structured_call_applicability(
                        contract, opcode, offset, contract_kind=contract_kind))
                    for item in self.findings[start:]:
                        key = (item.get('code'), item.get('severity'), item.get('message'), item.get('offset'))
                        if key not in seen_findings:
                            seen_findings.add(key)
                            unique_findings.append(item)
                self.findings[start:] = unique_findings
                return all(outcomes)
            finally:
                self.model = saved_model
        from plc.instruction_constraints import _condition, _scope, version_condition_bounds
        from plc.instruction_definition import (DefinitionError, InstructionFactGroup,
                                                UnknownInstructionSemantics)

        version = self.symbols.context.get('software_version')
        context = {**self.constraint_context(), '$PLC_MODEL': self.model, '$LANGUAGE': 'st'}
        prefix = 'ST_EXPRESSION' if contract_kind == 'expression' else 'ST_CALL'
        noun = 'expression' if contract_kind == 'expression' else 'call'
        groups = {fact['id']: InstructionFactGroup.from_mapping(fact) for fact in contract.facts}
        if contract.conditions_evaluated:
            self.finding(prefix + '_CONDITION', f'{opcode} {noun} contract was already evaluated outside this project context',
                         offset=offset, severity='error')
            return False
        condition_rows = {}
        for row in contract.conditions:
            if isinstance(row, Mapping) and isinstance(row.get('fact_id'), str):
                scoped_fact = groups.get(row['fact_id'])
                if scoped_fact is None:
                    self.finding(prefix + '_CONDITION', f'{opcode} structured ST condition has no bound fact',
                                 offset=offset, severity='error')
                    return False
                condition_rows.setdefault(row['fact_id'], []).extend(row.get('conditions', ()))
                continue
            # Contract resolvers preserve source conditions in their original
            # form. Bind each one back to every fact that actually declares it;
            # this keeps the source association while allowing the shared
            # applicability evaluator to check raw condition objects.
            owners = [identity for identity, group in groups.items() if row in group.conditions]
            if not owners:
                self.finding(prefix + '_CONDITION', f'{opcode} structured ST condition has no bound fact',
                             offset=offset, severity='error')
                return False
            for identity in owners:
                condition_rows.setdefault(identity, []).append(row)

        for identity, group in groups.items():
            value = group.value
            states = value.get('model_states')
            model_state = states.get(self.model) if isinstance(states, dict) else None
            available = value.get('available')
            has_cpu_claim = ('available' in value or isinstance(states, dict) and self.model in states)
            is_cpu_applicability = (group.dimension == 'constraints.cpu_availability'
                                    or group.dimension == 'identity.applicability' and has_cpu_claim)
            conditional_cpu = (is_cpu_applicability and model_state == 'conditional'
                               and 'available' not in value)
            cpu_supported = ((available is None or available is True)
                             and (model_state is None or model_state == 'supported'))
            cpu_claim = is_cpu_applicability and has_cpu_claim and not cpu_supported
            scope_status = _scope(group, target=opcode, model=self.model, language='st', version=version)
            if scope_status != 'passed':
                if cpu_claim and scope_status == 'not_applicable':
                    continue
                severity = 'error' if scope_status == 'not_applicable' else 'unverified'
                self.finding(prefix + '_SCOPE', f'{opcode} structured ST {noun} scope is {scope_status}',
                             offset=offset, severity=severity)
                return False

            # Argument-dependent rule guards (for example EN) are evaluated
            # after binding, by check_fact_constraints with the actual values.
            if contract_kind == 'call' and group.dimension in {
                    'constraints.numeric_ranges', 'constraints.documented_requirements'}:
                continue

            matched_all = True
            unknown_reason = None
            conditional_version_guard_matched = False
            for condition in condition_rows.get(identity, ()):
                try:
                    matched = _condition(condition, {}, context)
                    version_bounds = version_condition_bounds(condition, model=self.model)
                except (DefinitionError, TypeError, ValueError, KeyError, OverflowError,
                        UnknownInstructionSemantics) as error:
                    unknown_reason = str(error)
                    continue
                if not matched:
                    matched_all = False
                    break
                if conditional_cpu and version_bounds is not None:
                    path, minimum, maximum, minimum_exclusive = version_bounds
                    conditional_version_guard_matched |= (
                        path == 'cpu_version' and not minimum_exclusive
                        and ((minimum is not None and maximum is None)
                             or (minimum is None and maximum is not None)))
            if not matched_all:
                if cpu_claim:
                    if conditional_cpu:
                        self.finding(prefix + '_CPU',
                            f'{opcode} CPU version is outside its documented range',
                            offset=offset, severity='error')
                        return False
                    continue
                self.finding(prefix + '_CONDITION', f'{opcode} structured ST condition does not apply',
                             offset=offset, severity='error')
                return False
            if unknown_reason is not None:
                self.finding(prefix + '_CONDITION',
                    f'{opcode} structured ST condition cannot be checked: {unknown_reason}',
                    offset=offset, severity='unverified')
                return False
            if cpu_claim:
                if available is False or model_state == 'unsupported':
                    self.finding(prefix + '_CPU', f'{opcode} is unavailable for the current CPU context',
                                 offset=offset, severity='error')
                elif conditional_cpu and conditional_version_guard_matched:
                    continue
                else:
                    self.finding(prefix + '_CPU', f'{opcode} CPU applicability is unresolved',
                                 offset=offset, severity='unverified')
                return False
        return True

    def _exact_iec_type(self, node):
        """Return an exact scalar IEC spelling when existing bindings establish it."""
        kind = node[0]
        if kind == 'call':
            return self.structured_call_result_types.get(node[-1])
        if kind == 'atom':
            token = node[1].strip()
            declaration = self.reference(node)
            if declaration is not None:
                try:
                    base, bounds = self.symbols.parts(declaration.data_type)
                except ValueError:
                    return None
                return base.upper() if not bounds and scalar_type(base) is not None else None
            if '#' in token:
                prefix = token.split('#', 1)[0].upper()
                if prefix not in {'2', '8', '16', 'T', 'TIME'} and scalar_type(prefix) is not None:
                    return prefix
            try:
                literal = literal_value(token)
            except (ValueError, STUncovered):
                return None
            if literal:
                return _iec_type_name(literal[1])
            return None
        if kind in {'index', 'member'}:
            declaration = self.reference(node)
            if declaration is None:
                return None
            try:
                base, bounds = self.symbols.parts(declaration.data_type)
            except ValueError:
                return None
            return base.upper() if not bounds and scalar_type(base) is not None else None
        if kind == 'unary':
            return self._exact_iec_type(node[2])
        if kind == 'binary':
            try:
                exact = expression_numeric_type(node, self.symbols, reference=self.reference)
            except (ValueError, DefinitionError):
                return None
            left_exact, right_exact = self._exact_iec_type(node[2]), self._exact_iec_type(node[3])
            if left_exact and left_exact == right_exact and node[1] in {'+', '-', '*', '/', 'MOD'}:
                return left_exact
            if exact.kind != 'int' or exact.unit == 'ms' or exact.signed:
                return _iec_type_name(exact)
        return None

    @staticmethod
    def _source_verifies_positional_output_order(contract):
        """Require explicit source evidence before binding an output by position.

        The general ST binder keeps VAR_OUTPUT out of positional arguments.
        This exception is limited to reviewed owner contracts whose source
        records either verify a complete documented call or cross-check the
        exact ST argument order and arity.
        """
        parameters = list(contract.parameters)
        if not parameters or not any(parameter.get('direction') == 'output' for parameter in parameters):
            return False
        if contract.variadic_parameter_name is not None:
            return contract.positional_arguments_verified
        if contract.call_kind == 'statement':
            return contract.positional_arguments_verified
        if contract.call_kind == 'instruction':
            return contract.positional_arguments_verified
        facts = [fact for fact in contract.facts
                 if fact.get('status') == 'source_verified'
                 and fact.get('verification') == 'source_checked']
        signatures = [fact for fact in facts if fact.get('dimension') == 'parameters.st_signature']
        if len(signatures) != 1 or not isinstance(signatures[0].get('value'), dict):
            return False
        value = signatures[0]['value']
        expected = [str(parameter.get('symbol') or parameter['name']).casefold()
                    for parameter in parameters]
        if (value.get('arguments_are_named') is False
                and value.get('call_form_verification') == 'documented_arguments_verified'):
            order = value.get('argument_order')
            return (isinstance(order, (list, tuple))
                    and [str(symbol).casefold() for symbol in order] == expected)

        orders = [fact for fact in facts if fact.get('dimension') == 'parameters.order'
                  and isinstance(fact.get('value'), dict)
                  and fact['value'].get('order_source') == 'ST_call_arguments']
        arities = [fact for fact in facts if fact.get('dimension') == 'parameters.arity'
                   and isinstance(fact.get('value'), dict)
                   and fact['value'].get('count_kind') == 'ST_call_arguments']
        if len(orders) != 1 or len(arities) != 1:
            return False
        order = orders[0]['value'].get('symbols')
        arity = arities[0]['value']
        return (isinstance(order, (list, tuple))
                and [str(symbol).casefold() for symbol in order] == expected
                and type(arity.get('minimum')) is int
                and type(arity.get('maximum')) is int
                and arity['minimum'] == arity['maximum'] == len(parameters))

    def _array_element_argument(self, actual, binding, arguments, *, label):
        reference = binding.get('array_element_reference')
        if not reference and binding.get('argument_passing') != 'array_element_reference':
            return True
        extent = reference.get('extent') if isinstance(reference, Mapping) else None
        if (not isinstance(extent, Mapping) or extent.get('unit') != 'logical_elements'
                or reference.get('start') != 'selected_array_element'):
            self.finding('ST_CALL_CONTRACT', label + ' has an unsupported array reference contract',
                         severity='unverified')
            return False
        if actual is None or actual[0] != 'index':
            self.finding('ST_ARRAY_REFERENCE', label + ' requires a declared array element reference')
            return False
        declaration = self.reference(actual[1])
        if declaration is None:
            self.finding('ST_ARRAY_REFERENCE', label + ' has no bound array declaration',
                         offset=actual[-1], severity='unverified')
            return False
        try:
            base, bounds = self.symbols.parts(declaration.data_type)
            expected = ValueType.from_mapping(reference['element_type'])
        except (ValueError, KeyError, DefinitionError) as error:
            self.finding('ST_ARRAY_REFERENCE', label + ': ' + str(error), offset=actual[-1])
            return False
        if scalar_type(base) != expected:
            self.finding('ST_TYPE', label + ' array element type differs from the source contract',
                         offset=actual[-1])
            return False
        if len(bounds) != 1 or len(actual[2]) != 1:
            self.finding('ST_ARRAY_REFERENCE', label + ' requires a verified contiguous array layout',
                         offset=actual[-1], severity='unverified')
            return False
        count_node = arguments.get(str(extent.get('parameter') or '').upper())
        count = self.constant(count_node) if count_node is not None else None
        if type(count) is not int:
            self.finding('ST_ARRAY_LENGTH', label + ' extent requires a bound integer constant',
                         offset=actual[-1], severity='error' if extent.get('constant_only') is True else 'unverified')
            return False
        allowed = extent.get('allowed_counts')
        if count < 1 or (allowed is not None and count not in allowed):
            self.finding('ST_ARRAY_LENGTH', label + ' extent is outside the source allowed counts',
                         offset=actual[-1])
            return False
        start = self.constant(actual[2][0])
        if type(start) is not int:
            self.finding('ST_ARRAY_EXTENT', label + ' array start/extent cannot be established',
                         offset=actual[-1], severity='unverified')
            return False
        low, high = bounds[0]
        if start < low or start + count - 1 > high:
            self.finding('ST_ARRAY_EXTENT', label + ' extent exceeds the declared array', offset=actual[-1])
            return False
        return True

    def _start_data_reference_argument(self, actual, binding, *, label):
        """Bind the source table's address input without treating it as a cast."""
        if actual[0] not in {'atom', 'index', 'member'}:
            self.finding('ST_REFERENCE_SOURCE_UNRESOLVED',
                         label + ' needs a source-supported data reference; expressions are not established',
                         offset=actual[-1], severity='unverified')
            return False
        declaration = self.reference(actual)
        root = actual
        while root[0] in {'index', 'member'}:
            root = root[1]
        root_name = root[1].split('.')[0].upper() if root[0] == 'atom' else ''
        is_global = (root_name in self.symbols.globals and root_name not in self.symbols.locals)
        direct_counter = False
        bounds = ()
        if declaration is not None:
            if 'CONSTANT' in declaration.class_name:
                self.finding('ST_REFERENCE_SOURCE_UNRESOLVED', label + ' constant-address input is not established',
                             offset=actual[-1], severity='unverified')
                return False
            try:
                base, bounds = self.symbols.parts(declaration.data_type)
            except ValueError as error:
                self.finding('ST_TYPE', str(error), offset=actual[-1])
                return False
            base = base.upper()
            is_global |= declaration.class_name.startswith('VAR_GLOBAL')
        elif actual[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(actual[1]):
            from plc.device_profiles import native_word_value_bits
            from plc.validation import parse_device_address, is_bit_device
            parsed = parse_device_address(actual[1], self.model)
            if parsed is None:
                self.finding('ST_REFERENCE_SOURCE_UNRESOLVED', label + ' device type is not established',
                             offset=actual[-1], severity='unverified')
                return False
            bits = native_word_value_bits(parsed[0], parsed[1], self.model)
            direct_counter = parsed[0] == 'C' and bits == 32
            # C/T can also name contacts. This data-reference position uses
            # their numeric device value width, not their contact Boolean.
            base = ('DINT' if direct_counter else
                    'INT' if parsed[0] in {'C', 'T'} and bits == 16 else
                    'BOOL' if is_bit_device(actual[1], self.model) else
                    'INT' if bits == 16 else '')
        else:
            self.finding('ST_REFERENCE_SOURCE_UNRESOLVED',
                         label + ' has no bound data reference; literals are not established',
                         offset=actual[-1], severity='unverified')
            return False
        allowed = binding['array_element_types'] if bounds else binding['scalar_types']
        if base not in allowed:
            uncertain = 'BIT_STRING' in binding['source_type_domains'] and (
                base in {'BOOL', 'WORD', 'DWORD'} or bool(bounds))
            self.finding('ST_REFERENCE_SOURCE_UNRESOLVED' if uncertain else 'ST_TYPE',
                         label + ' input type is not established by its own source table',
                         offset=actual[-1], severity='unverified' if uncertain else 'error')
            return False
        requirement = binding.get('label_requirement')
        if requirement and (bounds or base in {'DINT', 'DWORD', 'REAL', 'TIME'}):
            if not is_global and not (direct_counter and requirement['direct_32bit_counter']):
                self.finding('ST_REFERENCE_GLOBAL_LABEL',
                             label + ' requires a global label for array or 32-bit data, or a direct 32-bit counter',
                             offset=actual[-1])
                return False
        return True

    def _structured_call(self, node, entry, *, statement_context=False, instance=None):
        from plc.structured_call_contract import resolve_structured_call_contract

        _, name, args, offset = node
        resolution = resolve_structured_call_contract(entry.get('facts', []), opcode=entry.get('opcode', name),
            model=self.model, version=self.symbols.context.get('software_version'))
        if not resolution.accepted:
            reason = ','.join(resolution.refusal_reasons) or 'source_contract_unavailable'
            self.finding('ST_CALL_CONTRACT', f'{name} structured ST contract refused: {reason}',
                         offset=offset, severity='error')
            return 'unknown'
        contract = resolution.contract
        if contract.instance_required:
            if instance is None or instance.data_type.upper() != contract.opcode.upper():
                self.finding('ST_FB_INSTANCE', 'FB invocation requires a declared instance of ' + contract.opcode,
                             offset=offset)
                return 'unknown'
            if not statement_context:
                self.finding('ST_CALL_CONTEXT', 'A function-block instance has no assignable return value',
                             offset=offset)
                return 'unknown'
            sources = self.symbols.callable_sources
            if (sources is None or not sources.st_instance_contract_interface(
                    contract.opcode, contract.as_mapping())):
                self.finding('ST_CALL_CONTRACT', 'The current project FB interface differs from its source contract',
                             offset=offset)
                return 'unknown'
            if any(argument[0] != 'named' for argument in args):
                self.finding('ST_CALL_ARGUMENT', 'This FB source documents named instance arguments', offset=offset)
                return 'unknown'
        if contract.call_kind == 'statement' and not statement_context:
            self.finding('ST_CALL_CONTEXT',
                f'{name} is documented as a statement and has no assignable function result',
                offset=offset, severity='error')
            return 'unknown'
        if contract.call_kind == 'instruction' and statement_context:
            self.finding('ST_CALL_CONTEXT',
                f'{name} is documented with an assigned BOOL result and cannot be used as a bare statement',
                offset=offset, severity='error')
            return 'unknown'
        if not self._check_structured_call_applicability(contract, contract.opcode, offset):
            return 'unknown'

        variadic = contract.variadic_parameter_name is not None
        source_parameters = list(contract.parameters)
        if variadic:
            if any(argument[0] == 'named' for argument in args):
                self.finding('ST_CALL_ARGUMENT',
                    'Variadic structured ST calls require the documented positional form', offset=offset)
                return 'unknown'
            positions = [index for index, parameter in enumerate(source_parameters)
                         if parameter['name'].casefold() == contract.variadic_parameter_name.casefold()]
            if not positions:
                self.finding('ST_CALL_CONTRACT', f'{name} has an invalid variadic source binding', offset=offset)
                return 'unknown'
            optional_positions = [index for index, parameter in enumerate(source_parameters)
                                  if parameter.get('optional') is True]
            if len(positions) == 1 and optional_positions:
                start = positions[0]
                optional_start, optional_end = optional_positions[0], optional_positions[-1] + 1
                if (optional_positions != list(range(optional_start, optional_end))
                        or optional_start <= start
                        or any(parameter.get('direction') != 'input'
                               for parameter in source_parameters[start:optional_end])
                        or any(parameter.get('direction') != 'output'
                               for parameter in source_parameters[optional_end:])):
                    self.finding('ST_CALL_CONTRACT', f'{name} has an invalid optional trailing source binding',
                                 offset=offset)
                    return 'unknown'
                variable_parameters = source_parameters[start:optional_end]
                fixed_prefix = source_parameters[:start]
                fixed_suffix = source_parameters[optional_end:]
                fixed_count = len(fixed_prefix) + len(fixed_suffix)
                variadic_count = len(args) - fixed_count
                if (contract.minimum_variadic_arguments != optional_start - start
                        or contract.maximum_variadic_arguments != optional_end - start):
                    self.finding('ST_CALL_CONTRACT', f'{name} optional parameter range differs from its source signature',
                                 offset=offset)
                    return 'unknown'
                if (type(variadic_count) is not int
                        or not contract.minimum_variadic_arguments <= variadic_count
                            <= contract.maximum_variadic_arguments):
                    self.finding('ST_CALL_ARITY',
                        f'{name} variadic input count must be between '
                        f'{contract.minimum_variadic_arguments} and {contract.maximum_variadic_arguments}',
                        offset=offset)
                    return 'unknown'
                source_parameters = (fixed_prefix + variable_parameters[:variadic_count]
                                     + fixed_suffix)
            else:
                if (len(positions) < 2
                        or positions != list(range(positions[0], positions[-1] + 1))
                        or optional_positions):
                    self.finding('ST_CALL_CONTRACT', f'{name} has an invalid repeated source binding', offset=offset)
                    return 'unknown'
                fixed_count = len(source_parameters) - len(positions)
                variadic_count = len(args) - fixed_count
                if (type(contract.minimum_variadic_arguments) is not int
                        or type(contract.maximum_variadic_arguments) is not int
                        or not contract.minimum_variadic_arguments <= variadic_count
                            <= contract.maximum_variadic_arguments):
                    self.finding('ST_CALL_ARITY',
                        f'{name} variadic input count must be between '
                        f'{contract.minimum_variadic_arguments} and {contract.maximum_variadic_arguments}',
                        offset=offset)
                    return 'unknown'
                template = source_parameters[positions[0]]
                source_parameters = (source_parameters[:positions[0]]
                                     + [template] * variadic_count
                                     + source_parameters[positions[-1] + 1:])

        formal_names = []
        used_formal_names = set()
        for index, parameter in enumerate(source_parameters):
            formal_name = parameter['name']
            suffix = 2
            while formal_name.upper() in used_formal_names:
                formal_name = f"{parameter['name']}_{suffix}"
                suffix += 1
            used_formal_names.add(formal_name.upper())
            formal_names.append(formal_name)

        declarations = []
        for parameter, formal_name in zip(source_parameters, formal_names):
            class_name = {'input': 'VAR_INPUT', 'output': 'VAR_OUTPUT', 'in_out': 'VAR_IN_OUT'}[
                parameter['direction']]
            declarations.append(Declaration(formal_name, parameter['type'], class_name))
        definition = Unit(name, 'function', declarations=declarations)
        positional_output_call = (bool(args) and all(argument[0] != 'named' for argument in args)
                                  and self._source_verifies_positional_output_order(contract))
        try:
            if variadic and any(parameter['direction'] == 'output'
                                for parameter in source_parameters):
                if (not positional_output_call
                        or len(args) != len(source_parameters)):
                    raise ValueError('Structured ST signature requires every declared parameter')
                formals = {declaration.name.upper(): declaration for declaration in declarations}
                bindings = {formal_name.upper(): (formals[formal_name.upper()], argument, ':=')
                            for formal_name, argument in zip(formal_names, args)}
            elif variadic:
                bindings = bind_arguments(definition, args)
            elif positional_output_call:
                if len(args) != len(contract.parameters):
                    raise ValueError('Structured ST signature requires every declared parameter')
                formals = {declaration.name.upper(): declaration for declaration in declarations}
                bindings = {parameter['name'].upper():
                            (formals[parameter['name'].upper()], argument, ':=')
                            for parameter, argument in zip(contract.parameters, args)}
            else:
                bindings = bind_arguments(definition, args)
            if set(bindings) != {formal_name.upper() for formal_name in formal_names}:
                raise ValueError('Structured ST signature requires every declared parameter')
            binding_rows = []
            for parameter, formal_name in zip(source_parameters, formal_names):
                formal, actual, direction = bindings[formal_name.upper()]
                binding_rows.append((parameter, formal, actual, direction))
                if (formal.class_name == 'VAR_OUTPUT' and direction != '=>'
                        and not contract.instance_required
                        and not positional_output_call):
                    raise ValueError('Output parameter requires => association: ' + formal.name)
                if formal.class_name != 'VAR_OUTPUT' and direction == '=>':
                    raise ValueError('=> association requires an output parameter: ' + formal.name)
        except ValueError as error:
            self.finding('ST_CALL_ARGUMENT', str(error), offset=offset)
            return 'unknown'

        argument_nodes = {parameter['name'].upper(): actual for parameter, _, actual, _ in binding_rows}
        for parameter, _, actual, _ in binding_rows:
            if not self._array_element_argument(actual, parameter, argument_nodes,
                                                 label=name + '.' + parameter['name']):
                return 'unknown'
        if contract.return_binding and not self._array_element_argument(
                self.assignment_targets.get(offset), contract.return_binding, argument_nodes,
                label=name + ' result'):
            return 'unknown'

        generic_families = {
            'ANY_REAL': {'real'},
            'ANY_INT': {'word', 'dword'},
            'ANY16': {'word'},
            'ANY32': {'dword'},
            'ANY_NUM': {'word', 'dword', 'real'},
            'ANY_BIT': {'bit', 'word', 'dword'},
            'ANY_SIMPLE': {'bit', 'word', 'dword', 'real', 'time', 'string'},
        }
        unified_generics = {}
        for parameter, formal, actual, _ in binding_rows:
            source_name = contract.variadic_parameter_name if (
                variadic and parameter['name'].casefold()
                    == contract.variadic_parameter_name.casefold()) else parameter['name']
            reference_binding = parameter.get('input_reference')
            if reference_binding:
                if not self._start_data_reference_argument(actual, reference_binding,
                                                          label=name + '.' + source_name):
                    return 'unknown'
                self.value_type(actual)
                continue
            actual_family = self.value_type(actual)
            expected = str(parameter['type']).upper()
            verified_branches = parameter.get('source_verified_type_branches')
            if verified_branches:
                exact_branch = self._exact_iec_type(actual)
                if (exact_branch is None
                        or exact_branch.upper() not in {item.upper() for item in verified_branches}):
                    self.finding('ST_TYPE_SOURCE_UNRESOLVED',
                                 f'{name} parameter {source_name} has source-verified branches '
                                 + ', '.join(verified_branches)
                                 + '; this input type remains unresolved',
                                 offset=actual[-1], severity='unverified')
                    return 'unknown'
            if expected in generic_families:
                if actual_family not in generic_families[expected] and actual_family != 'unknown':
                    self.finding('ST_TYPE', f'{name} parameter {source_name} requires {expected}',
                                 offset=actual[-1])
                    return 'unknown'
                exact = self._exact_iec_type(actual)
                if exact is None:
                    self.finding('ST_TYPE', f'{name} parameter {source_name} needs an exact bound IEC type',
                                 offset=actual[-1], severity='unverified')
                    return 'unknown'
                if actual_family == 'unknown':
                    return 'unknown'
                if expected == 'ANY16':
                    exact_type = scalar_type(exact)
                    if (exact_type is None or exact_type.kind != 'int'
                            or exact_type.bits != 16 or exact_type.unit):
                        self.finding('ST_TYPE', f'{name} parameter {source_name} requires ANY16 (a 16-bit IEC integer type)',
                                     offset=actual[-1])
                        return 'unknown'
                if expected == 'ANY32' and exact.upper() not in {'DINT', 'UDINT', 'DWORD'}:
                    self.finding('ST_TYPE', f'{name} parameter {source_name} requires ANY32 (a 32-bit integer or bit-string type)',
                                 offset=actual[-1])
                    return 'unknown'
                alternatives = parameter.get('type_alternatives')
                if (alternatives and exact.upper() not in {str(item).upper() for item in alternatives}):
                    self.finding('ST_TYPE', f'{name} parameter {source_name} requires one of '
                                 + ', '.join(str(item) for item in alternatives), offset=actual[-1])
                    return 'unknown'
                # In the documented M statement, ANY32 constrains each input
                # independently; the source does not bind S1 and S2 to one
                # exact IEC type. Keep ordinary function generic unification.
                independent_statement_any32 = (expected == 'ANY32'
                    and contract.call_kind == 'statement' and contract.returns is None)
                generic_key = (expected + ':' + formal.name.upper()
                               if independent_statement_any32 else expected)
                prior = unified_generics.setdefault(generic_key, exact)
                if prior != exact:
                    self.finding('ST_TYPE', f'{name} generic {expected} parameters have different exact types',
                                 offset=actual[-1])
                    return 'unknown'
            else:
                exact = self._exact_iec_type(actual)
                alternatives = parameter.get('type_alternatives')
                if alternatives:
                    if (not isinstance(alternatives, (list, tuple))
                            or any(not isinstance(item, str) for item in alternatives)):
                        self.finding('ST_CALL_CONTRACT',
                                     f'{name} parameter {source_name} has invalid type alternatives',
                                     offset=actual[-1])
                        return 'unknown'
                    allowed_types = {item.upper() for item in alternatives}
                    if exact is None:
                        self.finding('ST_TYPE', f'{name} parameter {source_name} needs an exact bound IEC type '
                                     'to select a documented alternative',
                                     offset=actual[-1], severity='unverified')
                        return 'unknown'
                    if exact.upper() not in allowed_types:
                        self.finding('ST_TYPE', f'{name} parameter {source_name} requires one of '
                                     + ', '.join(alternatives), offset=actual[-1])
                        return 'unknown'
                else:
                    expected_family = type_family(scalar_type(expected))
                    if actual_family != expected_family and actual_family != 'unknown':
                        self.finding('ST_TYPE', f'{name} parameter type differs: {source_name}', offset=actual[-1])
                        return 'unknown'
                    if exact is not None and scalar_type(expected) is not None:
                        actual_scalar, expected_scalar = scalar_type(exact), scalar_type(expected)
                        if actual_scalar != expected_scalar:
                            self.finding('ST_TYPE', f'{name} parameter type differs: {source_name}', offset=actual[-1])
                            return 'unknown'
                    elif actual_family == 'unknown':
                        return 'unknown'

            if formal.class_name in {'VAR_OUTPUT', 'VAR_IN_OUT'}:
                if contract.instance_required and formal.class_name == 'VAR_OUTPUT':
                    from plc.instruction_constraints import check_language_constraints
                    self.constraints(check_language_constraints('ST.FB.OUTPUT_ARGUMENT',
                        {'OPTION': self.symbols.options.get('allow_fb_output_arguments')},
                        plc_model=self.model, context={**self.constraint_context(), 'using_output_argument': True}),
                        offset)
                if actual[0] not in {'atom', 'index', 'member'}:
                    self.finding('ST_WRITE_TARGET', f'{name} parameter {source_name} requires a writable reference',
                                 offset=actual[-1])
                    return 'unknown'
                declaration = self.reference(actual, write=True)
                if declaration is None:
                    if actual[0] != 'atom' or not DEVICE_ADDRESS_RE.fullmatch(actual[1]):
                        self.finding('ST_WRITE_TARGET', f'{name} parameter {source_name} is not a bound writable reference',
                                     offset=actual[-1])
                        return 'unknown'
                    self.device_fact(actual[1], write=True)
                    if self.model in SUPPORTED_PLC_MODELS:
                        try:
                            _validate_writable_device(actual[1], '$.st_code', self.model, opcode=contract.opcode)
                        except PLCJsonValidationError as error:
                            self.finding('ST_OPERAND', str(error), offset=actual[-1])
                            return 'unknown'
                elif 'CONSTANT' in declaration.class_name:
                    self.finding('ST_WRITE_TARGET', f'{name} parameter {source_name} is constant',
                                 offset=actual[-1])
                    return 'unknown'

        constraint_roots = [fact['id'] for fact in contract.facts
            if fact.get('dimension') in {'constraints.numeric_ranges',
                                          'constraints.documented_requirements'}]
        constraint_status = None
        if constraint_roots:
            from plc.instruction_constraints import check_fact_constraints
            values = {}
            argument_tokens = []
            for index, (parameter, formal, actual, _) in enumerate(binding_rows):
                constant = self.constant(actual)
                values[parameter['name']] = constant
                values[parameter['name'].upper()] = constant
                values['$' + str(index)] = constant
                token = None
                if actual[0] in {'atom', 'index', 'member'}:
                    declaration = self.reference(actual)
                    token = ((getattr(declaration, 'address', '') or actual[1])
                             if declaration is not None and actual[0] == 'atom'
                             else actual[1] if actual[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(actual[1])
                             else None)
                argument_tokens.append(token)
            values['$OPERANDS'] = argument_tokens
            values['$OPERAND_TOKENS'] = list(argument_tokens)
            values['$PARAMETER_NAMES'] = [parameter['name'] for parameter in source_parameters]
            report = check_fact_constraints(contract.facts, values, target=contract.opcode,
                plc_model=self.model, language='st',
                version=self.symbols.context.get('software_version'),
                context=self.constraint_context(), phase='input', root_ids=constraint_roots)
            self.constraints(report, offset)
            constraint_status = report.get('status')
            if constraint_status == 'failed':
                return 'unknown'

        call_row = {'name': name, 'opcode': contract.opcode,
            'kind': ('structured_function_block' if contract.instance_required else
                     'structured_statement' if contract.call_kind == 'statement' else
                     'structured_instruction' if contract.call_kind == 'instruction' else
                     'structured_function'),
            'source': 'reviewed_st_signature', 'structured_call': True,
            'parameters': (list(bindings) if not variadic else
                           [parameter['name'].upper() for parameter, _, _, _ in binding_rows]),
            'contract_fact_ids': list(contract.fact_ids)}
        if contract.instance_required:
            call_row.update(instance_name=instance.name, definition=contract.opcode,
                            return_role='no_return_value')
        elif contract.call_kind == 'statement':
            call_row.update(return_role=contract.return_role,
                            execution_outputs=[dict(output) for output in contract.execution_outputs],
                            documented_form=contract.documented_form)
        else:
            result_type = contract.returns.upper()
            if result_type in generic_families:
                generic_result = result_type
                result_type = unified_generics.get(generic_result)
                if result_type is None and generic_result in {'ANY16', 'ANY32', 'ANY_BIT'}:
                    # Output-only bit-pattern functions have no same-domain
                    # input to unify. Bind a direct assignment only within the
                    # return alternatives explicitly retained by its source.
                    target = self.assignment_targets.get(offset)
                    expected = self._exact_iec_type(target) if target is not None else None
                    alternatives = {item.upper() for item in contract.return_type_alternatives}
                    exact = scalar_type(expected) if expected else None
                    width_matches = (generic_result in {'ANY16', 'ANY32'}
                        and exact is not None and exact.kind == 'int'
                        and exact.bits == (16 if generic_result == 'ANY16' else 32)
                        and not exact.unit)
                    bit_type_matches = (generic_result == 'ANY_BIT'
                        and expected in {'BOOL', 'WORD', 'DWORD'})
                    if (expected in alternatives and exact is not None
                            and (width_matches or bit_type_matches)):
                        result_type = expected
                        call_row['source_return_type'] = generic_result
                if result_type is None:
                    self.finding('ST_TYPE', f'{name} return type has no unified generic binding', offset=offset)
                    return 'unknown'
            if (contract.return_type_alternatives
                    and result_type.upper() not in {item.upper() for item in contract.return_type_alternatives}):
                self.finding('ST_TYPE', f'{name} return type requires one of '
                             + ', '.join(contract.return_type_alternatives), offset=offset)
                return 'unknown'
            if scalar_type(result_type) is None:
                self.finding('ST_CALL_CONTRACT', f'{name} return type cannot be represented by the ST binder',
                             offset=offset, severity='unverified')
                return 'unknown'
            self.structured_call_result_types[offset] = result_type
            call_row['return_type'] = result_type
            if contract.return_binding and contract.return_binding.get('kind') == 'start_data_reference':
                call_row['return_binding'] = dict(contract.return_binding)
        if constraint_status is not None:
            call_row['applicability_constraints_status'] = constraint_status
        self.calls.append(call_row)
        return 'void' if contract.instance_required or contract.call_kind == 'statement' else type_family(scalar_type(result_type))

    def reference(self, node, *, write=False):
        try:
            declaration = self.symbols.reference(node)
        except (ValueError, GXWFormatError) as error:
            self.finding('ST_BINDING', str(error), offset=node[-1])
            return None
        if write and declaration and 'CONSTANT' in declaration.class_name:
            self.finding('ST_WRITE_TARGET', 'Constant declaration cannot be assigned', offset=node[-1])
        return declaration

    def declaration_type(self, declaration):
        try:
            base, bounds = self.symbols.parts(declaration.data_type)
        except ValueError as error:
            self.finding('ST_TYPE', str(error))
            return 'unknown'
        if bounds:
            return 'array:' + declaration.data_type.upper()
        family = type_family(scalar_type(base))
        if family == 'unknown' and base.upper() in self.symbols.types:
            return 'structure:' + base.upper()
        return family

    def value_type(self, node):
        kind = node[0]
        if kind == 'call':
            return self.call(node)
        if kind == 'named':
            return self.value_type(node[3])
        if kind == 'array_repeat':
            if self.value_type(node[1]) not in {'word', 'dword', 'unknown'}:
                self.finding('ST_TYPE', 'Array repetition requires an integer count', offset=node[-1])
            for value in node[2]:
                self.value_type(value)
            return 'array'
        if kind in {'array', 'structure'}:
            for value in node[1]:
                self.value_type(value[1] if kind == 'structure' else value)
            return kind
        if kind == 'atom':
            try:
                literal = literal_value(node[1])
            except (ValueError, STUncovered) as error:
                self.finding('ST_LITERAL', str(error), offset=node[-1], severity='unverified' if isinstance(error, STUncovered) else 'error')
                return 'unknown'
            if literal:
                return type_family(literal[1])
            if DEVICE_ADDRESS_RE.fullmatch(node[1]):
                binding = self.symbols.binding(node[1].split('.')[0])
                if not binding.error and binding.declaration is None:
                    return super().value_type(node)
        if kind in {'atom', 'index', 'member'}:
            if kind == 'index':
                for index in node[2]:
                    if self.value_type(index) not in {'word', 'dword', 'unknown'}:
                        self.finding('ST_TYPE', 'Array index requires an integer', offset=index[-1])
            declaration = self.reference(node)
            if declaration:
                if kind == 'index' and declaration.data_type.upper() == 'BOOL' and not self.symbols.gx3:
                    from plc.st_feedback import gx2_array_hint
                    hint = gx2_array_hint(self.model)
                    if hint and any(constant_expression(index, self.symbols) is None for index in node[2]):
                        self.finding('ST_BOOL_ARRAY_INDEX', f'{declaration.name} 使用变量下标访问 BOOL 数组。',
                                     offset=node[-1], severity='warning', suggested_fix=hint)
                return self.declaration_type(declaration)
            self.finding('ST_LABEL_COVERAGE', 'Label or member has no bound declaration/type', offset=node[-1], severity='unverified')
            return 'unknown'
        if kind == 'unary':
            family = self.value_type(node[2])
            if not self.symbols.gx3 and fx_negated_int_quotient(
                    node, self.model, lambda key: getattr(self.symbols.binding(key).declaration, 'data_type', '').upper()):
                self.finding('ST_NEGATED_INT_QUOTIENT', 'FX3U 上直接对整数商取负可能使目标保留旧值。',
                             offset=node[-1], severity='warning',
                             suggested_fix='将 -(整数除法表达式) 写成 (0 - (整数除法表达式))，并用负值验证。')
            expression_contract = None
            if node[1] == 'NOT':
                expression_entry = getattr(DEFAULT_INSTRUCTION_REGISTRY, 'expression_entry', None)
                if callable(expression_entry) and expression_entry('NOT', cpu=self.model):
                    expression_contract = self._structured_expression_contract(node)
            if expression_contract:
                expected = expression_contract.operand_types[0]
                if not self._expression_type_matches(family, expected):
                    self.finding('ST_TYPE', f'NOT operand 1 requires {expected}', offset=node[-1],
                                 suggested_fix=operator_hint(self.model, 'NOT'))
                return self._expression_result_family(expression_contract, [family])
            if node[1] in {'+', '-'} and family not in {'word', 'dword', 'real', 'time', 'unknown'}:
                self.finding('ST_TYPE', 'Unary numeric operator requires numeric data', offset=node[-1])
            if node[1] == 'NOT' and family not in {'bit', 'word', 'dword', 'unknown'}:
                self.finding('ST_TYPE', 'NOT requires Boolean or bit-string data', offset=node[-1],
                             suggested_fix=operator_hint(self.model, 'NOT'))
            return family
        expression_contract = (self._structured_expression_contract(node)
            if node[1] in _STRUCTURED_EXPRESSION_OPERATORS else None)
        if node[1] in {'AND', 'OR'}:
            # An admitted FX operator adds its own operand bounds to the
            # shared AND/OR grammar; other models retain their language contract.
            expression_entry = getattr(DEFAULT_INSTRUCTION_REGISTRY, 'expression_entry', None)
            if callable(expression_entry) and expression_entry(node[1], cpu=self.model):
                expression_contract = self._structured_expression_contract(node)
        left, right = self.value_type(node[2]), self.value_type(node[3])
        if not self.symbols.gx3 and node[1] in {'+', '-', '*', '/', 'MOD'}:
            # Family 'word' covers both INT and WORD. GX2 does not accept
            # bit-string labels as numeric counters, even for "+ 1".
            for operand in node[2:4]:
                if operand[0] not in {'atom', 'index', 'member'}:
                    continue
                exact = self._exact_iec_type(operand)
                if exact in {'WORD', 'DWORD'}:
                    name = operand[1] if operand[0] == 'atom' else ''
                    self.finding('ST_TYPE', f"GX Works2 算术运算 {node[1]} 的操作数 {name} 为位串 {exact}。",
                                 offset=operand[-1], suggested_fix=(
                                     '计数、索引和算术量按范围声明为 INT 或 DINT，并同步核对关联赋值。'
                                     '需要保留位串时，先确认范围再显式转换为整数。'))
        numeric = {'word', 'dword', 'real', 'time'}
        fx_k_expression = bool(expression_contract and self._is_fx_k_expression_contract(expression_contract))
        if (not fx_k_expression and left != right and 'unknown' not in {left, right}
                and not {left, right} <= numeric):
            self.finding('ST_TYPE', f'{node[1]} combines incompatible operand types {left}/{right}', offset=node[-1],
                         suggested_fix=operator_hint(self.model, node[1]))
        from plc.st_frontend import operator_binding
        rule = next((rule for rule in operator_binding()['types'].values() if node[1] in rule['operators']), None)
        families = {'ANY_REAL': {'real'}, 'ANY_INT': {'word', 'dword'}, 'ANY_NUM': {'word', 'dword', 'real'},
                    'ANY_BIT': {'bit', 'word', 'dword'}, 'ANY_SIMPLE': {'bit', 'word', 'dword', 'real', 'time', 'string'},
                    'REAL': {'real'}, 'LREAL': {'real'}, 'INT': {'word'}, 'UINT': {'word'},
                    'SINT': {'word'}, 'USINT': {'word'}, 'DINT': {'dword'}, 'UDINT': {'dword'},
                    'LINT': {'dword'}, 'ULINT': {'dword'}, 'BOOL': {'bit'}, 'BIT': {'bit'},
                    'WORD': {'word'}, 'DWORD': {'dword'}, 'TIME': {'time'}, 'STRING': {'string'}}
        if rule or expression_contract:
            expected_types = (list(expression_contract.operand_types) if expression_contract
                              else list(rule['inputs']))
            for index, actual in enumerate((left, right)):
                expected = expected_types[min(index, len(expected_types) - 1)]
                if actual != 'unknown' and actual not in families[expected]:
                    self.finding('ST_TYPE', f'{node[1]} operand {index + 1} requires {expected}, got {actual}',
                                 offset=node[index + 2][-1], suggested_fix=operator_hint(self.model, node[1]))
        if (node[1] == '**'
                and DEFAULT_INSTRUCTION_REGISTRY.language_feature('ST.OPERATOR.POWER', language='st', cpu=self.model) is not None):
            from plc.instruction_constraints import check_language_constraints
            values = {'LEFT': self.constant(node[2]), 'RIGHT': self.constant(node[3])}
            from plc.instruction_definition import UnknownInstructionSemantics
            base_iec, exp_iec = self._exact_iec_type(node[2]), self._exact_iec_type(node[3])
            try:
                base_numeric = expression_numeric_type(node[2], self.symbols, reference=self.reference)
                precision = base_numeric.bits
                if base_iec is None:
                    base_iec = _iec_type_name(base_numeric)
            except UnknownInstructionSemantics:
                precision = None
            if exp_iec is None:
                try:
                    exp_iec = _iec_type_name(expression_numeric_type(node[3], self.symbols, reference=self.reference))
                except UnknownInstructionSemantics:
                    pass
            operand_types = {'IN1': base_iec, 'IN2': exp_iec} if base_iec and exp_iec else None
            context = {**self.constraint_context(), 'numeric_precision': precision,
                       **({'operand_types': operand_types} if operand_types else {})}
            self.constraints(check_language_constraints('ST.OPERATOR.POWER', values, plc_model=self.model,
                version=self.symbols.context.get('software_version'), context=context), node[-1])
            result = None
            if all(type(value) in {int, float} for value in values.values()) and values['LEFT'] > 0:
                from plc.instruction_constraints import evaluate_language_numeric
                try:
                    result = evaluate_language_numeric('ST.OPERATOR.POWER', values['LEFT'], values['RIGHT'],
                        plc_model=self.model, precision=precision, version=self.symbols.context.get('software_version'))
                except (ValueError, UnknownInstructionSemantics):
                    pass
            result_context = context
            if operand_types:
                try:
                    res_iec = _iec_type_name(expression_numeric_type(node, self.symbols, reference=self.reference))
                except UnknownInstructionSemantics:
                    res_iec = None
                if res_iec:
                    result_context = {**context, 'operand_types': {**operand_types, 'RESULT': res_iec}}
            self.constraints(check_language_constraints('ST.OPERATOR.POWER', {**values, 'RESULT': result},
                plc_model=self.model, version=self.symbols.context.get('software_version'),
                context=result_context, phase='result'), node[-1])
        if node[1] in {'=', '<>', '<', '>', '<=', '>='}:
            return 'bit'
        if expression_contract:
            return self._expression_result_family(expression_contract, [left, right])
        return 'unknown' if 'unknown' in {left, right} else 'real' if 'real' in {left, right} else 'dword' if 'dword' in {left, right} else left

    def constant(self, node):
        def numeric(expression, left, right):
            from plc.instruction_constraints import evaluate_language_numeric
            precision = expression_numeric_type(expression[2], self.symbols, reference=self.reference).bits
            return evaluate_language_numeric('ST.OPERATOR.POWER', left, right, plc_model=self.model,
                precision=precision, version=self.symbols.context.get('software_version'))
        try:
            return constant_expression(node, self.symbols, numeric_evaluator=numeric)
        except ValueError as error:
            self.finding('ST_CONSTANT', str(error), offset=node[-1],
                severity='unverified' if isinstance(error, STUncovered) else 'error')
            return None

    def initializer(self, data_type, value):
        base, bounds = self.symbols.parts(data_type)
        if bounds and value[0] == 'array':
            expected = 1
            for low, high in bounds:
                expected *= high - low + 1
            count = 0
            for item in value[1]:
                if item[0] == 'array_repeat':
                    repeats = self.constant(item[1])
                    if type(repeats) is not int or repeats < 0:
                        self.finding('ST_INITIALIZER', 'Array repetition requires a nonnegative constant', offset=item[-1])
                        continue
                    count += repeats * len(item[2])
                    elements = item[2]
                else:
                    count += 1
                    elements = [item]
                for element in elements:
                    family = self.declaration_type(Declaration('', base))
                    actual = self.value_type(element)
                    if family != actual and 'unknown' not in {family, actual} and not {family, actual} <= {'word', 'dword', 'real'}:
                        self.finding('ST_TYPE', 'Array initializer element type differs', offset=element[-1])
                    self.initializer(base, element)
            if count > expected:
                self.finding('ST_INITIALIZER', 'Too many array initializer elements', offset=value[-1])
            elif count < expected:
                self.finding('ST_INITIALIZER_COVERAGE', 'Partial array initialization needs native default-value evidence', offset=value[-1], severity='unverified')
        elif not bounds and value[0] == 'structure':
            members = self.symbols.types.get(base.upper())
            if not isinstance(members, list):
                self.finding('ST_TYPE', 'Structure initializer requires a structure destination', offset=value[-1])
                return
            seen = set()
            for name, item in value[1]:
                fields = [d for d in members if d.name.upper() == name]
                if len(fields) != 1 or name in seen:
                    self.finding('ST_INITIALIZER', 'Missing or duplicate structure member: ' + name, offset=item[-1])
                else:
                    field = fields[0]
                    family, actual = self.declaration_type(field), self.value_type(item)
                    if family != actual and 'unknown' not in {family, actual} and not {family, actual} <= {'word', 'dword', 'real'}:
                        self.finding('ST_TYPE', 'Structure initializer member type differs', offset=item[-1])
                    self.initializer(field.data_type, item)
                seen.add(name)
        elif not bounds:
            scalar = scalar_type(base)
            constant = self.constant(value)
            if scalar and scalar.kind == 'int' and type(constant) is int and not scalar.bounds[0] <= constant <= scalar.bounds[1]:
                self.finding('ST_LITERAL_RANGE', 'Constant exceeds destination type', offset=value[-1])
            length = re.fullmatch(r'STRING\s*\[(\d+)\]', data_type, re.I)
            if length and isinstance(constant, str) and len(constant) > int(length[1]):
                self.finding('ST_LITERAL_RANGE', 'String exceeds its declared length', offset=value[-1])

    def assignment(self, target, value, *, initializing=False):
        if target[0] not in {'atom', 'index', 'member'}:
            self.finding('ST_WRITE_TARGET', 'Assignment requires a writable reference', offset=target[-1])
            return
        declaration = self.reference(target, write=not initializing)
        left = self.value_type(target)
        if value[0] == 'call':
            self.assignment_targets[value[-1]] = target
        try:
            right = self.value_type(value)
        finally:
            if value[0] == 'call':
                self.assignment_targets.pop(value[-1], None)
        if declaration and declaration.address and not initializing:
            self.device_fact(declaration.address, write=True)
            self.guard(_validate_writable_device, declaration.address, '$.st_code', self.model)
        if (target[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(target[1]) and declaration is None
                and not self.symbols.binding(target[1].split('.')[0]).error):
            self.device_fact(target[1], write=True)
            if self.model in SUPPORTED_PLC_MODELS:
                self.guard(_validate_writable_device, target[1], '$.st_code', self.model)
        numeric = {'word', 'dword', 'real'}
        if (not self.symbols.gx3 and declaration and left == right and left in {'word', 'dword'}
                and value[0] in {'atom', 'index', 'member'} and self.reference(value) is not None):
            dest, src = self._exact_iec_type(target), self._exact_iec_type(value)
            if {dest, src} in ({'WORD', 'INT'}, {'DWORD', 'DINT'}):
                self.finding('ST_TYPE', f'GX Works2 目标 {declaration.name} 赋值类型不一致，{dest} := {src}。',
                             offset=target[-1], suggested_fix=(
                                 '两端计数量统一使用 INT 或 DINT。需保留位串时，确认范围后显式转换。'))
        if left != right and 'unknown' not in {left, right} and not {left, right} <= numeric:
            if not (left.startswith('array:') and right == 'array' or left.startswith('structure:') and right == 'structure'):
                self.finding('ST_TYPE', f'Assignment types differ: {left}/{right}', offset=target[-1])
        if value[0] == 'call':
            actual_return = self.structured_call_result_types.get(value[-1])
            destination_type = self._exact_iec_type(target)
            if (actual_return and destination_type and scalar_type(actual_return) != scalar_type(destination_type)):
                self.finding('ST_TYPE', f'Assignment type differs: {destination_type}/{actual_return}',
                             offset=target[-1])
        if declaration:
            self.initializer(declaration.data_type, value)

    def check_callable_body(self, definition):
        """Visit each submitted or referenced GX2 implementation in its own scope once."""
        key = definition.name.upper()
        owner = getattr(definition, 'project_source', {})
        if key in self._checked or owner.get('language', 'st') != 'st':
            return
        self._checking.add(key)
        source = owner.get('program')
        callable_sources = self.symbols.callable_sources
        if callable_sources is not None and source:
            callable_sources = copy(callable_sources)
            callable_sources.program_name = source
        symbols = Symbols(definition, callable_sources=callable_sources)
        symbols.context = dict(self.symbols.context, selected_source=source) if source else self.symbols.context
        symbols.globals, symbols.types = self.symbols.globals, self.symbols.types
        symbols.pous, symbols.options = self.symbols.pous, self.symbols.options
        child = Inspector(self.model, self.context, symbols=symbols)
        child._checking, child._checked = self._checking, self._checked
        child.declarations()
        child.body(definition.body)
        for finding in child.findings:
            if 'source_name' not in finding:
                prefix = definition.source[:finding['offset']]
                finding.update(source_name=definition.name, line=prefix.count('\n') + 1,
                               column=len(prefix.rsplit('\n', 1)[-1]) + 1)
            self.findings.append(finding)
        self._checking.remove(key)
        self._checked.add(key)

    def _integer_conversion(self, node, statement_context):
        """Check signed ST conversions as expressions, without assigning a device opcode."""
        _, name, args, offset = node
        source, result = name.split('_TO_')
        hint = call_hint(self.model, name)
        families = [self.value_type(arg) for arg in args]
        if statement_context:
            self.finding('ST_CALL_FORM', f'{name} 返回 {result}，需要使用返回值。',
                         offset=offset, suggested_fix=hint)
        if len(args) != 1 or args[0][0] == 'named':
            self.finding('ST_CALL_ARGUMENT', f'{name} 需要一个 {source} 位置实参。',
                         offset=offset, suggested_fix=hint)
        else:
            arg = args[0]
            exact = self._exact_iec_type(arg)
            expected = type_family(scalar_type(source))
            # A bare integer literal can take the formal's width when it fits.
            implicit = (arg[0] == 'atom' and re.fullmatch(r'[0-9][0-9_]*', arg[1])
                        and int(arg[1].replace('_', '')) < (1 << (15 if source == 'INT' else 31)))
            if not implicit and ((exact and exact != source) or families[0] not in {expected, 'unknown'}):
                self.finding('ST_TYPE', f'{name} 输入应为 {source}，实际为 {exact or families[0]}。',
                             offset=arg[-1], suggested_fix=hint)
        self.calls.append(dict(name=name, kind='function', source='st_integer_conversion', returns=result))
        self.structured_call_result_types[offset] = result
        return type_family(scalar_type(result))

    def call(self, node, *, statement_context=False):
        _, name, args, offset = node
        try:
            definition, instance = self.symbols.callable(name)
        except (ValueError, GXWFormatError) as error:
            self.finding('ST_BINDING', str(error), offset=offset)
            return 'unknown'
        if definition:
            if definition.kind == 'function_block' and instance is None:
                self.finding('ST_FB_INSTANCE', 'FB invocation requires a declared instance', offset=offset)
                return 'unknown'
            if (instance is not None and definition.kind == 'function_block'
                    and getattr(definition, 'project_source', {}).get('library')):
                entry = DEFAULT_INSTRUCTION_REGISTRY.definition_entry(definition.name, cpu=self.model) or {}
                if any(fact.get('dimension') == 'identity.form'
                       and fact.get('value', {}).get('call_basis') == 'instance_call'
                       for fact in entry.get('facts', ())):
                    if not self._reviewed_structured_call_admitted(entry):
                        self.finding('ST_CALL_COVERAGE', 'This source-backed FB instance has no qualified call admission',
                                     offset=offset, severity='unverified', suggested_fix=call_hint(self.model, definition.name))
                        return 'unknown'
                    return self._structured_call(node, entry, statement_context=statement_context, instance=instance)
            if getattr(definition, 'parse_diagnostic', None):
                self.finding('ST_CALL_SOURCE_COVERAGE', 'Callable source could not be parsed: ' + definition.name + ': ' + definition.parse_diagnostic,
                    offset=offset, severity='unverified')
            try:
                bindings = bind_arguments(definition, args)
            except ValueError as error:
                self.finding('ST_CALL_ARGUMENT', str(error), offset=offset)
                return 'unknown'
            if (not self.symbols.gx3 and definition.kind == 'function'
                    and any(arg[0] == 'named' for arg in args)):
                self.finding('ST_FUNCTION_POSITIONAL', f'{name} 使用命名实参，GX Works2 编译可能报 C1028。',
                             severity='unverified', offset=offset,
                             suggested_fix='按 FUNCTION 接口声明顺序传入位置实参，省略形参名和 :=。')
            for formal, actual, direction in bindings.values():
                actual_type, formal_type = self.value_type(actual), self.declaration_type(formal)
                if actual_type != formal_type and 'unknown' not in {actual_type, formal_type} and not {actual_type, formal_type} <= {'word', 'dword', 'real'}:
                    self.finding('ST_TYPE', 'Callable parameter type mismatch: ' + formal.name, offset=actual[-1])
                if formal.class_name in {'VAR_OUTPUT', 'VAR_IN_OUT'}:
                    if actual[0] not in {'atom', 'index', 'member'} or actual[0] == 'atom' and literal_value(actual[1]) is not None:
                        self.finding('ST_WRITE_TARGET', 'Callable parameter requires a writable reference', offset=actual[-1])
                    else:
                        self.reference(actual, write=True)
                        if actual[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(actual[1]):
                            self.guard(_validate_writable_device, actual[1], '$.st_code', self.model)
                    if formal.class_name == 'VAR_OUTPUT':
                        allowed = self.symbols.options.get('allow_fb_output_arguments')
                        from plc.instruction_constraints import check_language_constraints
                        self.constraints(check_language_constraints('ST.FB.OUTPUT_ARGUMENT', {'OPTION': allowed},
                            plc_model=self.model, context={**self.constraint_context(), 'using_output_argument': True}), offset)
            self.calls.append(dict(name=name, kind=definition.kind, definition=definition.name,
                parameters=list(bindings), source='current_declarations'))
            key = definition.name.upper()
            if key in self._checking:
                self.finding('ST_CALL_GRAPH_COVERAGE', 'Recursive callable requires native and bounded execution checks', offset=offset, severity='unverified')
            else:
                self.check_callable_body(definition)
            return self.declaration_type(Declaration('', definition.return_type)) if definition.kind == 'function' and definition.return_type else 'void'
        if instance:
            self.finding('ST_CALL_COVERAGE', 'Declared callable type has no bound interface: ' + instance.data_type,
                         offset=offset, severity='unverified', suggested_fix=call_hint(self.model, instance.data_type))
            return 'unknown'
        entry = DEFAULT_INSTRUCTION_REGISTRY.definition_entry(name, cpu=self.model) or {}
        if self._reviewed_structured_call_admitted(entry):
            return self._structured_call(node, entry, statement_context=statement_context)
        availability = [f for f in entry.get('facts', []) if f['dimension'] == 'constraints.cpu_availability']
        if availability:
            from plc.instruction_constraints import check_fact_constraints
            self.constraints(check_fact_constraints(availability, {}, target=name, plc_model=self.model,
                language='st', version=self.symbols.context.get('software_version'),
                context=self.constraint_context()), offset)
        form = DEFAULT_INSTRUCTION_REGISTRY.resolve_st_call(name, cpu=self.model)
        if not form and self._reviewed_structured_expression_admitted(entry):
            self.finding('ST_CALL_FORM', name + ' is an operator expression, not a function call',
                         offset=offset)
            for argument in args:
                self.value_type(argument[3] if argument[0] == 'named' else argument)
            return 'unknown'
        identified = form or DEFAULT_INSTRUCTION_REGISTRY.resolve_fact_form(name, cpu=self.model)
        signature = self.native_constraints(node, identified) if identified or name in {'EXPT', 'EXPT_E'} else None
        # GX Works2 1.635 compiled both forms in an FX3U ST project. Keep
        # project declarations and registry contracts ahead of this fallback.
        if (not identified and not entry and not self.symbols.gx3 and self.model == 'FX3U'
                and name in {'INT_TO_DINT', 'DINT_TO_INT'}):
            return self._integer_conversion(node, statement_context)
        if signature and not form:
            self.calls.append({'name': name, 'opcode': identified.opcode if identified else name,
                               'source': 'source_signature', 'call_available': False})
            self.finding('ST_CALL_COVERAGE', name + ' is catalogued but has not been admitted as an executable call',
                         offset=offset, severity='unverified', suggested_fix=call_hint(self.model, name))
            if signature.get('call_kind') == 'statement':
                return 'void'
            returns = signature.get('returns')
            if isinstance(returns, Mapping) and returns.get('role') == 'not_assigned_in_documented_statement':
                return 'void'
            return type_family(scalar_type(returns))
        if not form:
            return super().call(node)
        if not form.spec.st_call:
            return super().call(node)
        if any(arg[0] == 'named' for arg in args):
            signature = DEFAULT_INSTRUCTION_REGISTRY.describe_call(form.opcode, cpu=self.model).get('st_parameters', [])
            formal = Unit(name, 'function', declarations=[Declaration(p['name'], 'BOOL' if p['type'] == 'bit' else 'INT',
                'VAR_OUTPUT' if p['role'] == 'write' else 'VAR_IN_OUT' if p['role'] == 'read_write' else 'VAR_INPUT') for p in signature])
            try:
                bound = bind_arguments(formal, args)
                if len(bound) != len(signature):
                    raise ValueError('Native ST signature requires all parameters')
                args = [bound[p['name'].upper()][1] for p in signature]
            except ValueError as error:
                self.finding('ST_CALL_ARGUMENT', str(error), offset=offset)
                return 'unknown'
            node = ('call', name, args, offset)
        if any(self.reference(arg) is not None for arg in args if arg[0] in {'atom', 'index', 'member'}):
            enable = bool(form.spec.st_call.get('enable'))
            if enable and args:
                self.expect_bit(args[0])
            operands = args[1:] if enable else args
            if not form.spec.accepts_arity(len(operands)):
                self.finding('ST_CALL_ARITY', name + ' has an incorrect argument count', offset=offset)
            for index, argument in enumerate(operands):
                self.value_type(argument)
                if index in form.spec.write_indexes:
                    if self.reference(argument, write=True) is None and not (argument[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(argument[1])):
                        self.finding('ST_WRITE_TARGET', name + ' requires a writable operand', offset=argument[-1])
            self.calls.append(dict(name=name, opcode=form.opcode, operands=[_literal(a) for a in operands]))
            self.finding('ST_CALL_OPERAND_COVERAGE', 'Label/expression operands require native address/type checks', offset=offset, severity='unverified')
            return form.spec.st_call.get('returns', 'unknown')
        return super().call(node)

    def _source_scalar_type_supported(self, data_type):
        """Resolve ST declaration support separately from native label codes."""
        members = target_members(self.model)
        if len(members) > 1:
            saved_model = self.model
            try:
                outcomes = []
                for member in members:
                    self.model = member
                    outcomes.append(self._source_scalar_type_supported(data_type))
                return all(outcomes)
            finally:
                self.model = saved_model
        from plc.instruction_constraints import _condition, _scope
        from plc.instruction_definition import (DefinitionError, InstructionFactGroup,
            UnknownInstructionSemantics, select_fact_dependencies)

        if scalar_type(data_type) is None:
            return False
        feature = DEFAULT_INSTRUCTION_REGISTRY.language_feature(
            'ST.DATATYPES', language='st', cpu=self.model)
        if not feature:
            return False
        version = self.symbols.context.get('software_version')
        context = {**self.constraint_context(), '$PLC_MODEL': self.model, '$LANGUAGE': 'st'}
        supported = False
        try:
            for raw in feature.get('facts', []):
                if (raw.get('dimension') != 'constraints.datatype_availability'
                        or raw.get('value', {}).get('data_type') != data_type):
                    continue
                group = InstructionFactGroup.from_mapping(raw)
                state = _scope(group, target='ST.DATATYPES', model=self.model,
                               language='st', version=version)
                if state == 'not_applicable':
                    continue
                if (state != 'passed' or self.model not in group.scope.get('models', [])
                        or 'ST.DATATYPES' not in group.scope.get('forms', [])
                        or 'st' not in group.scope.get('languages', [])):
                    return False
                closure = select_fact_dependencies(feature['facts'], [group.id],
                    opcode='ST.DATATYPES', model=self.model, language='st', version=version)
                if not closure['source_verification_complete']:
                    return False
                applicable = True
                for fact in closure['groups']:
                    if (fact.get('verification') != 'source_checked' or not any(
                            source.get('manual_id') and source.get('revision')
                            and (source.get('pdf_pages') or source.get('pdf_page'))
                            for source in fact.get('sources', []))):
                        return False
                    if not all(_condition(condition, {}, context)
                               for condition in fact.get('conditions', [])):
                        applicable = False
                if not applicable:
                    continue
                if group.value.get('available') is not True:
                    return False
                supported = True
        except (DefinitionError, UnknownInstructionSemantics, TypeError, ValueError, KeyError):
            return False
        return supported

    def declarations(self):
        for declaration in [*self.symbols.globals.values(), *self.symbols.locals.values()]:
            try:
                if not self.symbols.gx3 and declaration.name.upper() == 'SUM':
                    self.finding('ST_RESERVED_NAME', 'GX Works2 将 SUM 识别为保留字，可能报 C5054。',
                                 offset=declaration.span.start if declaration.span else 0, severity='unverified',
                                 suggested_fix='在当前作用域改用非保留名称，并同步更新引用及命名实参。')
                if declaration.address:
                    self.guard(_validate_device_address, declaration.address, '$.declarations', self.model)
                base, _ = self.symbols.parts(declaration.data_type)
                if (self.symbols.callable_sources is not None and base.upper() not in BASIC_TYPES
                        and base.upper() not in self.symbols.types and base.upper() not in self.symbols.pous):
                    self.symbols.callable(declaration.name)
                if (base.upper() not in BASIC_TYPES and base.upper() not in self.symbols.types
                        and base.upper() not in self.symbols.pous
                        and not self._source_scalar_type_supported(base.upper())):
                    self.finding('ST_TYPE_COVERAGE', 'Declared type has no GX target evidence: ' + base, severity='unverified')
                if declaration.initial:
                    self.assignment(('atom', declaration.name.upper(), declaration.span.start if declaration.span else 0), declaration.initial, initializing=True)
                elif declaration.initial_text:
                    self.finding('ST_INITIALIZER_COVERAGE', 'Declaration initializer is not mapped: ' + declaration.name, severity='unverified')
                if declaration.class_name == 'VAR_TEMP':
                    self.finding('ST_DECLARATION_COVERAGE', 'GX temporary storage lifetime needs native evidence', severity='unverified')
                if declaration.class_name == 'VAR_RETAIN':
                    self.finding('ST_RETAIN_COVERAGE',
                        'Retained declaration storage is recognized; initialization, reset and power-cycle behavior need separate evidence',
                        severity='unverified')
            except ValueError as error:
                self.finding('ST_DECLARATION', str(error))

    def body(self, statements, loop_depth=0):
        for statement in statements:
            kind = statement[0]
            if kind == 'if':
                for condition, body in statement[1]:
                    self.expect_bit(condition)
                    self.body(body, loop_depth)
                self.body(statement[2], loop_depth)
            elif kind == 'case':
                selector_type = self.value_type(statement[1])
                if not self.symbols.gx3 and self._exact_iec_type(statement[1]) in {'WORD', 'DWORD'}:
                    name = statement[1][1] if statement[1][0] == 'atom' else ''
                    self.finding('ST_TYPE', f'GX Works2 CASE 选择量 {name} 不能直接使用 WORD 或 DWORD 位串。',
                                 offset=statement[1][-1], suggested_fix='按取值范围使用 INT 或 DINT 整数选择量。')
                elif selector_type not in {'word', 'dword', 'unknown'}:
                    self.finding('ST_TYPE', 'CASE selector requires an integer')
                ranges = []
                for selections, body in statement[2]:
                    for lower, upper in selections:
                        low, high = self.constant(lower), self.constant(upper) if upper else self.constant(lower)
                        if type(low) is not int or type(high) is not int:
                            self.finding('ST_CASE_COVERAGE', 'CASE selection must resolve to integer constants', severity='unverified')
                        elif low > high or any(low <= b and a <= high for a, b in ranges):
                            self.finding('ST_CASE_SELECTION', 'Invalid or overlapping CASE selections')
                        else:
                            ranges.append((low, high))
                    self.body(body, loop_depth)
                self.body(statement[3], loop_depth)
            elif kind == 'for':
                self.assignment(statement[1], statement[2])
                for expression in statement[1:5]:
                    if self.value_type(expression) not in {'word', 'dword', 'unknown'}:
                        self.finding('ST_TYPE', 'FOR control and bounds require integers')
                if self.constant(statement[4]) == 0:
                    self.finding('ST_LOOP_STEP', 'FOR step cannot be zero')
                self.body(statement[5], loop_depth + 1)
            elif kind in {'while', 'repeat'}:
                self.expect_bit(statement[1])
                self.finding('ST_SCAN_TIME', 'Loop termination and scan time require bounded behavior verification', severity='warning')
                self.body(statement[2], loop_depth + 1)
            elif kind == 'exit':
                if not loop_depth:
                    self.finding('ST_EXIT_SCOPE', 'EXIT requires an enclosing loop')
            elif kind == 'return':
                if statement[1] is not None:
                    self.finding('ST_RETURN_DIALECT', 'GX RETURN has no value expression')
            elif kind == 'invoke':
                self.call(statement[1], statement_context=True)
            elif kind == 'assign':
                self.assignment(statement[1], statement[2])
            else:
                self.finding('ST_STATEMENT_COVERAGE', 'Statement semantics not mapped: ' + kind, severity='unverified')


class _GX3ArrayBoundsError(ValueError):
    def __init__(self, offset, dimension, low, high):
        super().__init__(f'Array index in dimension {dimension} is outside {low}..{high}')
        self.offset = offset


# JY997D55701-M pp. 53, 61–62 / SH-081265ENG-R pp. 58, 67–68 (PDF pages).
_GX3_TON = Unit('TON', 'function_block', declarations=[
    Declaration('IN', 'BOOL', 'VAR_INPUT'), Declaration('PT', 'TIME', 'VAR_INPUT'),
    Declaration('Q', 'BOOL', 'VAR_OUTPUT'), Declaration('ET', 'TIME', 'VAR_OUTPUT'),
])
_GX3_CONVERSIONS = {'WORD_TO_INT': 'INT', 'INT_TO_DINT': 'DINT', 'INT_TO_REAL': 'REAL'}
# GX Works3 1.128.0.1, FX5U and R04CPU. Keep other overloads open for verification.
_GX3_INPUT_FUNCTIONS = {
    'MIN': (('INT', 'INT'), 'INT'), 'MAX': (('INT', 'INT'), 'INT'),
    'LIMIT': (('INT', 'INT', 'INT'), 'INT'), 'SEL': (('BOOL', 'INT', 'INT'), 'INT'),
}
# Native GX Works3 1.128.0.1 witnesses for one typed positional input.
_GX3_TYPED_CONVERSIONS = {
    'REAL_TO_INT': ('REAL', 'INT'), 'DINT_TO_INT': ('DINT', 'INT'),
    'INT_TO_WORD': ('INT', 'WORD'), 'BOOL_TO_INT': ('BOOL', 'INT'),
    'DINT_TO_REAL': ('DINT', 'REAL'), 'REAL_TO_DINT': ('REAL', 'DINT'),
}
_GX3_COMPARISONS = {'=', '<>', '<', '>', '<=', '>='}
_GX3_ARITHMETIC = {'+', '-', '*', '/', 'MOD'}
_GX3_COUNTER_FBS = {'CTU', 'CTD', 'CTUD'}
_GX3_LONG_TIMER_CONTACT = re.compile(r'(LTS|LSTS)\d+', re.ASCII)
_GX3_ST_CALLS = {
    'MOV': {3},
    'ADD': {2, 3}, 'ADD_E': {4}, 'MOVE_E': {3}, 'ABS': {1},
    **dict.fromkeys(_GX3_CONVERSIONS, {1}),
}


def gx3_input_signature(cpu, name):
    """Typed, positional, input-only functions checked for this target."""
    return _GX3_INPUT_FUNCTIONS.get(name) if cpu in {'FX5U', 'R04CPU'} else None


def gx3_call_form(cpu, name, arity, positional):
    """Classify the instruction form, separately from operand validation."""
    if roles := instruction_accesses(cpu, name):
        return 'bound' if positional and arity in (len(roles), len(roles) - 1) else 'unverified'
    if name == 'PID':
        from plc.native_pid import st_support
        return 'unavailable' if st_support(cpu) is False else 'unverified'
    if (accesses := bit_function_accesses(cpu, name, arity)) is not None:
        return 'bound' if positional and accesses else 'unverified'
    if tc_support(cpu, name) is False:
        return 'unavailable'
    signature = gx3_input_signature(cpu, name)
    if positional and signature and arity == len(signature[0]):
        return 'bound'
    if positional and arity in _GX3_ST_CALLS.get(name, ()):
        return 'bound'
    return 'unverified'


def gx3_device_unavailable(cpu, base):
    # JY997D55401-AG pp. 58–67 / SH-082488ENG-J pp. 422–439.
    word = base.split('.')[0]
    if match := re.fullmatch(r'(SM|SD)([0-9]+)(?:\.([0-9A-F]))?', base):
        from plc.gx3_special import special_access
        access = special_access(cpu, match[1], int(match[2]), bit=int(match[3], 16) if match[3] else None)
        if access and access['access'] == 'not_applicable':
            return True
    if gx3_target_identity(cpu)[0] == SERIES_IQF:
        return word in {'M8000', 'D8000'} or word.rstrip('0123456789') in {'LT', 'LST', 'LTS', 'LSTS'}
    return cpu == 'R04CPU' and word in {'SM8000', 'SD8000'}


class GX3Inspector(Inspector):
    """Inspect GX3 source without applying GX2 call or device contracts."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.bit_writes = {}
        self.counter_results = set()

    @property
    def fx5(self):
        return gx3_target_identity(self.model)[0] == SERIES_IQF

    def device(self, address, offset, *, write=False):
        self.devices.add(address)
        base, _, suffix = address.partition(':')
        match = DEVICE_ADDRESS_RE.fullmatch(base)
        prefix, _, bit = match.groups() if match else (base.rstrip('0123456789'), None, None)
        r04 = self.model == 'R04CPU'
        if gx3_device_unavailable(self.model, base):
            self.finding('GX3_DEVICE_UNAVAILABLE', f'{base} is unavailable on {self.model}', offset=offset, device=base)
            return None
        from plc.device_profiles import timer_counter_allocation
        context = self.symbols.context
        points_by_device = context.get('device_points')
        if r04 and prefix in {'LST', 'LSTS'}:
            points = (points_by_device.get('LST', context.get('lst_points', 0)) if isinstance(points_by_device, dict)
                      else context.get('lst_points', 0))
            if type(points) is int and points == 0:
                self.finding('GX3_LST_UNALLOCATED', f'{base} requires LST points. The project allocation is 0 (the default).',
                             offset=offset, suggested_fix='Configure the project LST point allocation and verify the address in GX Works3.')
            elif allocation := timer_counter_allocation(base, self.model, context={'device_points': {'LST': points}}):
                self.findings.append(dict(allocation, offset=offset, device=base))
            else:
                self.finding('GX3_LST_ALLOCATION_COVERAGE', f'{base} with a nondefault LST allocation needs native verification',
                             offset=offset, severity='unverified')
            return None
        if allocation := timer_counter_allocation(base, self.model, context=context):
            detail = dict(allocation, offset=offset, device=base)
            if detail not in self.findings:
                self.findings.append(detail)
        # These spellings represent contacts in the tested ST read contexts.
        if ((self.fx5 or r04) and base == 'LC0') or (r04 and base in {'LT0', 'LTS0'}):
            if not write:
                return 'BOOL'
        if device_address_status(base, self.model) != 'valid':
            octal = self.fx5 and re.fullmatch(r'[XY][0-9]*[89][0-9]*', base)
            self.finding('GX3_DEVICE_COVERAGE', f'{base} has no bound GX3 device coverage for {self.model}',
                         offset=offset, severity='unverified', device=base,
                         suggested_fix=(f'{self.model} 的 X/Y 使用八进制编号，核对 {base} 的接线和地址，数字应为 0 至 7。'
                                        if octal else f'按 {self.model} 的设备范围和工程分配核对 {base}。'))
            return None
        if write and (prefix == 'X' or _is_read_only_special_device(base, self.model)):
            self.finding('ST_WRITE_TARGET', f'{base} is a read-only device', offset=offset)
        elif prefix in ('SM', 'SD'):
            from plc.device_definitions import device_access_finding
            finding = device_access_finding(base, self.model, write=write, context=self.context)
            if finding:
                self.findings.append({**finding, 'offset': offset})
        if suffix:
            words = typed_words(self.model, base, suffix)
            if not words:
                self.finding('GX3_TYPED_DEVICE_RANGE', f'{address} requires an available {suffix} form and '
                             f'{_GX3_SUFFIX_TYPES[suffix][1]} contiguous word(s) on {self.model}',
                             severity='error' if words == () else 'unverified', offset=offset, device=address)
                return None
            return _GX3_SUFFIX_TYPES[suffix][0]
        # JY997D55701-M, ST device types. LC is the contact, LCN the current value.
        if self.fx5 and prefix == 'LCN' and bit is None:
            return 'DWORD'
        if bit is not None or is_bit_device(base, self.model):
            return 'BOOL'
        # A raw word device can be read as INT, but a destination has its own
        # rules for untyped operands. Keep it distinct from an INT label.
        return None

    def reference_type(self, node, *, write=False):
        try:
            if node[0] == 'index':
                for index in node[2]:
                    self.expression_type(index)
            if node[0] == 'atom':
                address = node[1].partition(':')[0]
                if ((GX3_TYPED_DEVICE.fullmatch(node[1]) or DEVICE_ADDRESS_RE.fullmatch(address)
                     or _GX3_LONG_TIMER_CONTACT.fullmatch(address)) and not self.symbols.lookup(address.split('.')[0])):
                    return self.device(node[1], node[-1], write=write)
            declaration = self.symbols.reference(node)
            if declaration is None:
                self.finding('ST_LABEL_COVERAGE', 'Label or member has no bound declaration/type',
                             offset=node[-1], severity='unverified')
                return None
            if write and 'CONSTANT' in declaration.class_name:
                self.finding('ST_WRITE_TARGET', 'Constant declaration cannot be assigned', offset=node[-1])
            if declaration.address:
                if DEVICE_ADDRESS_RE.fullmatch(declaration.address.upper()):
                    self.device(declaration.address.upper(), node[-1], write=write)
                else:
                    self.finding('ST_DEVICE_BINDING_COVERAGE', 'Label address mapping requires verification',
                                 offset=node[-1], severity='unverified')
            base, bounds = self.symbols.parts(declaration.data_type)
            if bounds:
                dimensions = ','.join(f'{low}..{high}' for low, high in bounds)
                return f'ARRAY[{dimensions}] OF {base.upper()}'
            return base.upper()
        except _GX3ArrayBoundsError as error:
            self.finding('GX3_ARRAY_BOUNDS', str(error), offset=error.offset)
        except (ValueError, GXWFormatError) as error:
            self.finding('ST_BINDING', str(error), offset=node[-1], severity='unverified')
        return None

    def expression_type(self, node, *, write=False):
        kind = node[0]
        if kind == 'atom':
            try:
                literal = literal_value(node[1])
            except ValueError as error:
                self.finding('ST_LITERAL', str(error), offset=node[-1],
                             severity='unverified' if isinstance(error, STUncovered) else 'error')
                return None
            if literal is not None:
                token = node[1].upper()
                if token.startswith(('"', 'WSTRING#')):
                    self.finding('GX3_WSTRING_COVERAGE', 'WSTRING requires native verification',
                                 offset=node[-1], severity='unverified')
                    return 'WSTRING'
                if '#' in token and scalar_type(token.split('#', 1)[0]):
                    return token.split('#', 1)[0]
                if type(literal[0]) is int and not literal[1].unit:
                    return None  # Plain, K, H and radix literals take their context's type.
                return _iec_type_name(literal[1])
        if kind in {'atom', 'index', 'member'}:
            return self.reference_type(node, write=write)
        if kind == 'unary':
            operand = self.expression_type(node[2])
            if node[1] == 'NOT' and operand in {'REAL', 'LREAL', 'TIME', 'STRING', 'WSTRING'}:
                self.finding('GX3_EXPRESSION_TYPE', f'NOT requires Boolean or bit-string data, got {operand}',
                             offset=node[2][-1], suggested_fix=operator_hint(self.model, 'NOT'))
                return None
            return operand
        if kind == 'binary':
            operator = node[1]
            left, right = [self.expression_type(operand) for operand in node[2:4]]
            if {left, right} == {'WORD', 'INT'} and operator in {'+', '='}:
                self.finding('GX3_MIXED_WORD_INT', f'{operator} combines WORD and INT operands', offset=node[-1],
                             suggested_fix='Use WORD_TO_INT(...) for an INT operation or INT_TO_WORD(...) for a WORD operation.')
                return None
            if operator in {'MOD', 'AND', '&', 'OR', 'XOR'}:
                for operand, dtype in zip(node[2:4], (left, right)):
                    if dtype in {'REAL', 'LREAL', 'TIME', 'STRING', 'WSTRING'} or (operator == 'MOD' and dtype == 'BOOL'):
                        self.finding('GX3_EXPRESSION_TYPE', f'{operator} operand has incompatible type {dtype}',
                                     offset=operand[-1], suggested_fix=operator_hint(self.model, operator))
                        return None
            if operator in _GX3_COMPARISONS:
                self.check_counter_types(node[2], left, node[3], right, operator)
                return 'BOOL'
            if (operator in _GX3_ARITHMETIC and 'DWORD' in (left, right)
                    and self.has_counter_operand(node[2], node[3])):
                result = self.check_counter_types(node[2], left, node[3], right, operator)
                if result == 'DWORD':
                    # Track only this expression. A conversion or comparison
                    # above it supplies its own result type.
                    self.counter_results.add(id(node))
                return result
            if operator in _GX3_ARITHMETIC and (left is None) != (right is None):
                unknown, known = (node[2], right) if left is None else (node[3], left)
                if unknown[0] == 'atom' and (literal := literal_value(unknown[1])) and type(literal[0]) is int:
                    return known
            return left if left == right else None
        if kind == 'call':
            return self.call(node)
        if kind in {'array', 'structure', 'array_repeat'}:
            values = node[2] if kind == 'array_repeat' else node[1]
            for value in values:
                self.expression_type(value[1] if kind == 'structure' else value)
        return None

    def value_type(self, node):
        return type_family(scalar_type(self.expression_type(node)))

    def has_counter_operand(self, a, b):
        return self.fx5 and any(
            id(node) in self.counter_results or (
                node[0] == 'atom' and re.fullmatch(r'LC[NS]?[0-9]+', node[1])
                and not self.symbols.lookup(node[1])) for node in (a, b))

    def check_counter_types(self, a, left, b, right, operator):
        if operator not in _GX3_ARITHMETIC and not self.has_counter_operand(a, b):
            return
        if left is None and self.raw_d(a):
            left = 'WORD'
        if right is None and self.raw_d(b):
            right = 'WORD'
        if not left or not right:
            # Only a plain integer literal inherits the other operand's type.
            unknown = a if not left else b
            if operator in _GX3_ARITHMETIC and unknown[0] == 'atom':
                try:
                    literal = literal_value(unknown[1])
                except ValueError:
                    return  # expression_type already diagnosed the literal.
                if literal and type(literal[0]) is int:
                    return left or right
            return
        # FX5U accepts LCN0 = DWORD#10, but rejects a typed bit-string
        # literal in arithmetic or compared with the arithmetic result.
        if (operator in _GX3_ARITHMETIC or operator in _GX3_COMPARISONS
                and (id(a) in self.counter_results or id(b) in self.counter_results)):
            for node in (a, b):
                if node[0] == 'atom' and node[1].upper().startswith(('WORD#', 'DWORD#')):
                    self.finding('GX3_COUNTER_TYPE', f'Typed literal {node[1]} in long counter arithmetic',
                                 offset=node[-1], suggested_fix='Use a plain integer literal or a DWORD register.')
                    return
        if left == right:
            return left
        # FX5U warns on WORD extension. It rejects the reverse assignment.
        if {left, right} == {'WORD', 'DWORD'} and (operator != ':=' or left == 'DWORD'):
            self.finding('GX3_COUNTER_WIDTH', f'Implicit WORD extension in {left} {operator} {right}',
                         offset=b[-1], severity='warning',
                         suggested_fix='Use a DWORD operand or explicitly widen the WORD source.')
            return 'DWORD'
        else:
            self.finding('GX3_COUNTER_TYPE', f'Incompatible long counter operands: {left} {operator} {right}',
                         offset=b[-1], suggested_fix='Use LC for BOOL, LCN for DWORD, or convert explicitly '
                         'with DWORD_TO_DINT(LCN0) for DINT.')

    def raw_d(self, node):
        return (node[0] == 'atom' and re.fullmatch(r'D\d+', node[1]) is not None
                and not self.symbols.binding(node[1]).error and not self.symbols.lookup(node[1])
                and device_address_status(node[1], self.model) == 'valid')

    def aggregate_shape(self, data_type):
        if data_type.startswith('ARRAY['):
            base, bounds = self.symbols.parts(data_type)
            return base, tuple(high - low + 1 for low, high in bounds)
        if data_type in self.symbols.types:
            return data_type, ()
        return None

    def assignment(self, target, value, *, initializing=False):
        if target[0] not in {'atom', 'index', 'member'} or target[0] == 'atom' and literal_value(target[1]) is not None:
            self.finding('ST_WRITE_TARGET', 'Assignment requires a writable reference', offset=target[-1])
            return
        left = self.expression_type(target, write=not initializing)
        right = self.expression_type(value)
        self.check_counter_types(target, left, value, right, ':=')
        if not initializing and left == 'BOOL':
            if target[0] == 'atom':
                self.bit_writes.setdefault(target[1], []).append(target.span.line)
            elif element := indexed_target(target):
                table, member = element
                index = (target[1] if member else target)[2][0]
                slot = index[1] if index.kind == 'atom' and index[1].isdigit() else '*'
                key = f'{table}[{slot}]' + ('.' + member if member else '')
                self.bit_writes.setdefault(key, []).append(target.span.line)
        if left and right and left != right and self.aggregate_shape(left) != self.aggregate_shape(right):
            self.finding('GX3_AGGREGATE_TYPE', f'Aggregate assignment differs: {left} := {right}',
                         offset=value[-1], suggested_fix='Match the structure type, array dimension lengths and element type.')
            return
        if left == 'REAL' and right is None and self.raw_d(value):
            right = 'INT'
        if (self.model == 'R04CPU' and right == 'DINT' and value[0] == 'atom'
                and GX3_TYPED_DEVICE.fullmatch(value[1]) and self.raw_d(target)):
            left = 'INT'
        if left == 'REAL' and right == 'INT':
            self.finding('GX3_IMPLICIT_INT_REAL', 'Implicit INT to REAL conversion', offset=value[-1],
                         severity='warning', suggested_fix='Convert the expression with INT_TO_REAL(...).')
        elif (left, right) in {('WORD', 'INT'), ('INT', 'WORD'), ('INT', 'DINT'), ('WORD', 'DWORD')}:
            self.finding('GX3_ASSIGNMENT_TYPE', f'Cannot implicitly assign {right} to {left}', offset=value[-1],
                         suggested_fix=f'Convert the expression with {right}_TO_{left}(...).')

    def sequence_call(self, name, roles, values, types, offset):
        from plc.runtime_semantics import control_runtime_facts, standard_scan_issue
        if standard_scan_issue(control_runtime_facts(self.model), self.symbols.context or {}):
            self.finding('GX3_CALL_COVERAGE', f'Check {name} in this program context',
                         offset=offset, severity='unverified')
            return None
        if name in START_EDGES and len(values) == 2:
            en = values[0]
            # SH-081266ENG-AF pp.160,163 / SH-082172CHN-C pp.147,150 /
            # MX pp.209,212 and 215,218 require an always-on input.
            # An unknown label could still be a constant.
            if en[0] != 'atom' or en[1] not in {'TRUE', 'BOOL#TRUE', 'SM400'}:
                rejected = (en[0] == 'atom' and (en[1] in {'FALSE', 'BOOL#FALSE', 'SM401'}
                            or re.fullmatch(r'(?:M[0-9]+|X[0-9A-F]+)', en[1]) and not self.symbols.lookup(en[1])))
                self.finding('GX3_EDGE_START_ENABLE', f'{name} starts a new operation. Use TRUE as EN.',
                             offset=en[-1], severity='error' if rejected else 'unverified',
                             suggested_fix=f'{name}(TRUE, M1)')
        if (name in {'ORP', 'ORF', 'ORPI', 'ORFI'} and values[0][0] == 'atom'
                and values[0][1] in {'TRUE', 'BOOL#TRUE', 'SM400'}):
            self.finding('GX3_EDGE_PARALLEL_ENABLE', f'{name} uses EN as a logical input. It is always on.',
                         offset=values[0][-1], severity='warning',
                         suggested_fix='Pass the preceding Boolean result or use the corresponding LD pulse.')
        for value, actual, role in zip(values, types, roles):
            if role == 'write':
                try:
                    constant = value[0] == 'atom' and literal_value(value[1]) is not None
                except ValueError:
                    continue
                if constant or value[0] not in {'atom', 'member', 'index'}:
                    self.finding('ST_WRITE_TARGET', f'{name} needs a writable destination', offset=value[-1])
                    continue
            if actual != 'BOOL':
                message = ('Check the device or word overload for RST' if name == 'RST' and role == 'write'
                           else f'Check the BOOL operands of {name}')
                self.finding('GX3_CALL_COVERAGE', message, severity='unverified', offset=value[-1])
        return 'BOOL'

    def inplace_call(self, name, values, types, offset):
        from plc.native_inplace import bits, operand_issue, ROOTS, EXCHANGE
        from plc.runtime_semantics import control_runtime_facts, standard_scan_issue
        if standard_scan_issue(control_runtime_facts(self.model), self.symbols.context or {}):
            self.finding('GX3_CALL_COVERAGE', f'{name} requires a standard program context',
                         severity='unverified', offset=offset)
            return None
        if types[0] != 'BOOL':
            self.finding('GX3_CALL_COVERAGE', f'{name} requires a BOOL enable',
                         severity='unverified', offset=values[0][-1])
        operands = [_literal(v) or '' for v in values[1:]]
        if issue := operand_issue(name, operands, self.model):
            idx = issue['operand_index'] + 1
            self.findings.append(dict(issue, offset=values[idx][-1],
                                      operand_index=idx - int(self.calls[-1].get('implicit_en', False))))
            return None
        size = bits(name)
        valid = ('INT','UINT','WORD') if size == 16 else ('DINT','UDINT','DWORD')
        if ROOTS[name] not in EXCHANGE:
            valid = (valid[1 if name.endswith('_U') else 0], valid[2])
        for node, kind in zip(values[1:], types[1:]):
            try:
                if node[0] not in ('atom','member','index') or node[0] == 'atom' and literal_value(node[1]):
                    self.finding('ST_WRITE_TARGET', f'{name} requires writable storage', offset=node[-1])
                    return None
            except ValueError:
                return None
            if not self.raw_d(node) and kind not in valid:
                self.finding('GX3_CALL_COVERAGE', f'Check {name} storage type and {size}-bit extent',
                             severity='unverified', offset=node[-1])
        self.calls[-1]['in_place'] = dict(width_bits=size, access='read_write')
        return 'BOOL'

    def block_comparison_call(self, name, values, types, offset):
        from plc.native_block_compare import ST_NAMES, qualified, operand_issue
        from plc.native_scope import _tool_release
        from plc.runtime_semantics import control_runtime_facts, standard_scan_issue

        op = ST_NAMES[name]
        context = self.symbols.context or {}
        if standard_scan_issue(control_runtime_facts(self.model), context):
            self.finding('GX3_CALL_COVERAGE', f'{name} needs a verified standard program context',
                         severity='unverified', offset=offset)
            return None
        if qualified(op, self.model) in ('iqf', 'iqr'):
            version = _tool_release(context.get('software_version'), '1.035M')
            if version is not True:
                self.finding('GX3_BLOCK_COMPARE_VERSION', f'{name} requires GX Works3 1.035M or later',
                             severity='unverified' if version is None else 'error', offset=offset)
        double, unsigned = op.startswith('D'), op.endswith('_U')
        width = 32 if double else 16
        kinds = ('DWORD', 'UDINT' if unsigned else 'DINT') if double else ('WORD', 'UINT' if unsigned else 'INT')
        order = (1, 2, 4, 3)
        tokens = [_literal(values[i]) or '' for i in order]
        for pos in (0, 1, 3):
            node = values[order[pos]]
            if node[0] != 'atom':
                continue
            try:
                literal = literal_value(node[1])
            except ValueError:
                return None
            if literal is not None:
                if pos == 1:
                    self.finding('GX3_BLOCK_COMPARE_SOURCE', f'{name} requires a device or label for s2',
                                 offset=node[-1])
                    return None
                if type(literal[0]) is int and '#' in node[1]:
                    tokens[pos] = 'K' + str(literal[0])
        if problem := operand_issue(op, tokens, self.model):
            idx = order[problem['operand_index']]
            self.findings.append(dict(problem, offset=values[idx][-1],
                                      operand_index=idx - int(self.calls[-1].get('implicit_en', False))))
            return None
        if types[0] != 'BOOL':
            self.finding('GX3_CALL_COVERAGE', f'{name} expects a BOOL execution condition',
                         severity='unverified', offset=values[0][-1])
        for idx, valid in enumerate((kinds, kinds, ('WORD', 'INT', 'UINT'), ('BOOL',)), 1):
            node = values[idx]
            text = _literal(node) or ''
            try:
                constant_target = idx == 4 and node[0] == 'atom' and literal_value(node[1]) is not None
            except ValueError:
                return None
            if idx == 4 and (node[0] not in ('atom', 'member', 'index') or constant_target):
                self.finding('ST_WRITE_TARGET', f'{name} requires a writable bit', offset=node[-1])
                return None
            if idx in (1, 3) and re.fullmatch(r'K[+-]?[0-9]{1,16}', text):
                if idx == 1:
                    n = int(text[1:])
                    lower = 0 if unsigned else -(1 << (width - 1))
                    if not lower <= n < lower + (1 << width):
                        self.finding('GX3_BLOCK_COMPARE_RANGE', f'{name} comparison value exceeds its numeric range',
                                     offset=node[-1])
                continue
            if idx != 4 and self.raw_d(node):
                continue
            if types[idx] not in valid:
                self.finding('GX3_CALL_COVERAGE', f'Check the {name} operand type for {("EN","s1","s2","n","d")[idx]}',
                             severity='unverified', offset=node[-1])
        self.calls[-1]['block_comparison'] = dict(native_opcode=op, element_bits=width,
                                                  count=tokens[3], destination_unit='bits')
        return 'BOOL'

    def queue_call(self, name, values, types, offset):
        from plc.native_queue import cautions, operand_issue, st_roles
        from plc.runtime_semantics import control_runtime_facts, standard_scan_issue

        def check(i, message):
            self.finding('GX3_CALL_COVERAGE', f'{name} {message}', severity='unverified', offset=values[i][-1])

        if standard_scan_issue(control_runtime_facts(self.model), self.symbols.context or {}):
            check(0, 'needs a verified standard program context')
            return None
        if types[0] != 'BOOL':
            check(0, 'requires a BOOL execution condition')
        accesses = st_roles(self.model, name)
        for i, role in enumerate(accesses[1:], 1):
            value = values[i]
            try:
                literal = value[0] == 'atom' and literal_value(value[1]) is not None
            except ValueError:
                return None
            if role != 'read' and (literal or value[0] not in {'atom', 'member', 'index'}):
                self.finding('ST_WRITE_TARGET', f'{name} requires a writable word', offset=value[-1])
                return None
            if role == 'read' and literal and re.fullmatch(r'[0-9]{1,5}', value[1]):
                continue
            if not self.raw_d(value) and types[i] not in ('WORD', 'INT', 'UINT'):
                check(i, 'requires a 16-bit word')
        # Native diagram S,D,n. ST returns ENO and takes [EN,] S,n,D.
        order = (1, 3, 2) if len(values) == 4 else (1, 2)
        tokens = [_literal(values[i]) or '' for i in order]
        findings = cautions(name, tokens, self.model)
        if issue := operand_issue(name, tokens, self.model):
            findings.append(issue)
        for issue in findings:
            index = order[issue['operand_index']]
            self.findings.append(dict(issue, offset=values[index][-1],
                                      operand_index=index - int(self.calls[-1].get('implicit_en', False))))
        self.calls[-1]['table_extent'] = 'depends_on_stored_count'
        return 'BOOL'

    def counter_call(self, name, values, types, offset):
        from plc.native_counters import UP_DOWN, input_pair, operand_issue
        from plc.native_scope import native_requirement
        from plc.runtime_semantics import control_runtime_facts, standard_scan_issue

        def check(message, i):
            self.finding('GX3_CALL_COVERAGE', f'{name} {message}', offset=values[i][-1], severity='unverified')

        context = self.symbols.context or {}
        if standard_scan_issue(control_runtime_facts(self.model), context):
            check('needs a verified standard program context', 0)
            return None
        if need := native_requirement(name, self.model, context):
            self.findings.append(dict(need, offset=offset))
        if types[0] != 'BOOL':
            check('requires a BOOL execution condition', 0)
        if values[3][0] not in {'atom', 'member', 'index'} or (
                values[3][0] == 'atom' and re.fullmatch(r'(?:TRUE|FALSE|[KH]?[0-9]+)', values[3][1])):
            self.finding('ST_WRITE_TARGET', f'{name} requires a writable result', offset=values[3][-1])
            return None
        head, setting, dest = (_literal(value) or '' for value in values[1:])
        if name in UP_DOWN:
            if self.symbols.lookup(head) or self.symbols.lookup(dest):
                check('needs labels assigned to physical X and C devices', 1)
                return 'BOOL'
            if not (pair := input_pair(self.model, head)):
                check('needs two adjacent assigned X inputs', 1)
            else:
                self.calls[-1]['count_inputs'] = pair
            if not re.fullmatch(r'C[0-9]+', dest):
                check('needs an assigned C device', 3)
            if not (re.fullmatch(r'K[+-]?[0-9]+', setting) or self.raw_d(values[2])
                    or types[2] in ('INT', 'UINT', 'WORD')):
                check('needs a signed 16-bit preset', 2)
        else:
            if not ((types[1] == types[3] and types[1] in ('BOOL', 'DINT', 'DWORD'))):
                check('needs a bit or signed 32-bit transfer', 1)
            if not (re.fullmatch(r'K[+-]?[0-9]+', setting) or types[2] in ('WORD', 'UINT')):
                check('needs a 16-bit clear flag', 2)
        if issue := operand_issue(name, [head, dest, setting], self.model):
            index = (1, 3, 2)[issue['operand_index']]
            self.findings.append(dict(issue, offset=values[index][-1],
                                      operand_index=index - int(self.calls[-1].get('implicit_en', False))))
        return 'BOOL'

    def pid_call(self, values, types, offset):
        from plc.native_pid import storage, operand_findings
        from plc.native_scope import native_requirement
        from plc.runtime_semantics import standard_scan_issue, control_runtime_facts

        context = self.symbols.context or {}
        if standard_scan_issue(control_runtime_facts(self.model), context):
            self.finding('GX3_CALL_COVERAGE', 'PID requires a verified standard program context',
                         severity='unverified', offset=offset)
            return None
        if need := native_requirement('PID', self.model, context):
            self.findings.append(dict(need, offset=offset, fact_id='st:PID'))
        operands = [_literal(v) for v in values[1:]]
        if types[0] != 'BOOL':
            self.finding('GX3_CALL_COVERAGE', 'Check PID execution condition (BOOL)',
                         severity='unverified', offset=values[0][-1])
        for index, raw in enumerate(operands, 1):
            if raw and DEVICE_ADDRESS_RE.fullmatch(raw) and not self.symbols.lookup(raw):
                continue
            # A local scalar or formal of matching value type does not
            # establish a consecutive PID data area at a device address.
            self.finding('GX3_CALL_COVERAGE', 'Check PID device binding and contiguous storage',
                         severity='unverified', offset=values[index][-1])
            if raw and self.symbols.lookup(raw):
                operands[index - 1] = None
        for f in operand_findings('PID', operands, self.model):
            index = f['operand_index'] + 1
            self.findings.append(dict(f, offset=values[index][-1],
                                      operand_index=index - int(self.calls[-1].get('implicit_en', False))))
        if block := storage(self.model, operands[2]):
            self.calls[-1].update(control_area=block)
        elif not any(item.get('offset') == values[3][-1] for item in self.findings):
            self.finding('GX3_CALL_COVERAGE', 'PID control data area requires verification',
                         severity='unverified', offset=values[3][-1])
        return 'BOOL'

    def conversion_call(self, name, conversion, values, types, offset):
        from plc.gx3_conversion import TYPES
        from plc.native_scope import _tool_release
        from plc.runtime_semantics import control_runtime_facts, standard_scan_issue
        family, root, _ = conversion
        context = self.symbols.context or {}
        if standard_scan_issue(control_runtime_facts(self.model), context):
            self.finding('GX3_CALL_COVERAGE', f'Check {name} for this program context',
                         offset=offset, severity='unverified')
            return None
        if family in {'iqf', 'iqr'}:
            version = _tool_release(context.get('software_version'), '1.035M')
            if version is not True:
                self.finding('GX3_CONVERSION_VERSION', f'{name} in ST requires GX Works3 1.035M or later',
                             offset=offset, severity='error' if version is False else 'unverified')
        source, target = root.split('2')
        self.calls[-1].update(source_bits=TYPES[source][1] * 16, target_bits=TYPES[target][1] * 16)
        for index, (value, actual, expected) in enumerate(zip(values, types, ('BOOL', TYPES[source][3], TYPES[target][3]))):
            try:
                literal = value[0] == 'atom' and literal_value(value[1]) is not None
            except ValueError:
                continue  # expression_type already diagnosed this literal
            if index == 2 and (value[0] not in {'atom', 'member', 'index'} or literal):
                self.finding('ST_WRITE_TARGET', f'{name} requires a writable result', offset=value[-1])
                continue
            if actual == expected or (expected == 'INT' and self.raw_d(value)):
                continue
            # An implicit conversion of a literal or a raw word requires
            # separate evidence. A conflicting explicit device suffix is
            # different from an untyped argument.
            explicit = value[0] == 'atom' and GX3_TYPED_DEVICE.fullmatch(value[1])
            position = index + 1 - int(self.calls[-1].get('implicit_en', False))
            self.finding('GX3_CONVERSION_TYPE', f'{name} argument {position} expects {expected}',
                         severity='error' if actual and (explicit or actual == 'BOOL') else 'unverified',
                         offset=value[-1])
        return 'BOOL'

    def timer_counter_call(self, name, values, types, offset):
        from plc.runtime_semantics import control_runtime_facts, standard_scan_issue
        from plc.scan_operands import tc_finding

        def uncovered(message, where):
            self.finding('GX3_CALL_COVERAGE', message, offset=where, severity='unverified')

        if standard_scan_issue(control_runtime_facts(self.model), self.symbols.context or {}):
            uncovered(f'{name} in this program context needs verification', offset)
            return None
        enable, target, preset = values
        if types[0] != 'BOOL':
            uncovered(f'Check the BOOL execution condition of {name}', enable[-1])
        coil = target[1] if target[0] == 'atom' else ''
        if not coil or self.symbols.lookup(coil):
            uncovered(f'{name} needs a bound timer or counter coil', target[-1])
            return None
        base = tc_base(coil)
        if not base:
            if DEVICE_ADDRESS_RE.fullmatch(coil) or coil.isdecimal() or types[1] == 'BOOL':
                self.finding('PLC_TC_COIL_FORM', f'{name} cannot use {coil} as its coil', offset=target[-1])
            else:
                uncovered(f'Check the coil of {name}', target[-1])
            return None
        kind = base.rstrip('0123456789')
        if (kind in {'C', 'LC'}) != (name == 'OUT_C') or self.fx5 and kind in {'LT', 'LST'}:
            self.finding('PLC_TC_COIL_FORM', f'{name} cannot use {coil} on {self.model}', offset=target[-1])
            return None
        # Check decimal presets against the common instruction table, not
        # the maximum signed literal width inferred by the ST parser. ANY_INT
        # arguments can be expressions. A raw ST argument does not prove the
        # consecutive-device layout of a ladder word pair.
        op = 'OUT' if name in {'OUT_T', 'OUT_C'} else name
        token = _literal(preset) or ''
        literal = re.fullmatch(r'K[+-]?[0-9]+', token)
        data = re.fullmatch(r'(?:(?:D|SD|R|ZR|RD)[0-9]+|W[0-9A-F]+)(?::D)?', token)
        if issue := tc_finding(op, [base, token if literal else ''], self.model):
            self.findings.append(dict(issue, operand_index=issue['operand_index'] +
                                      (0 if self.calls[-1].get('implicit_en') else 1),
                                      offset=values[issue['operand_index'] + 1][-1]))
        elif not literal and not data and types[2] not in {'INT', 'UINT', 'DINT', 'UDINT'}:
            if types[2] in {'BOOL', 'REAL', 'LREAL', 'STRING', 'TIME'}:
                self.finding('PLC_TC_PRESET_DEVICE', f'{name} requires an integer preset', offset=preset[-1])
            else:
                uncovered(f'Check the integer preset of {name}', preset[-1])
        self.calls[-1].update(coil=coil, base_device=base, preset_bits=32 if kind.startswith('L') else 16)
        return 'BOOL'

    def bit_function_call(self, name, values, types, offset):
        enabled = name.endswith('_E')
        if enabled:
            eno = values[1]
            try:
                constant = eno[0] == 'atom' and literal_value(eno[1]) is not None
            except ValueError:
                return None  # expression_type has reported the malformed literal
            if eno[0] not in {'atom', 'index', 'member'} or constant:
                self.finding('ST_WRITE_TARGET', f'{name} ENO requires a writable BOOL', offset=eno[-1])
                return None
            if types[:2] != ['BOOL', 'BOOL']:
                self.finding('GX3_CALL_COVERAGE', f'{name} requires BOOL for EN and ENO',
                             offset=offset, severity='unverified')
                return None
            values, types = values[2:], types[2:]
        if name in BOOLEAN_EN:
            if types[0] in {'BOOL', 'WORD', 'DWORD'} and len(set(types)) == 1:
                return types[0]
        else:
            source, count = values
            width = {'WORD': 16, 'DWORD': 32}.get(types[0])
            if (width and source[0] in {'atom', 'member', 'index', 'call'}
                    and (source[0] != 'atom' or '#' not in source[1])):
                # Only the low four or five bits select the shift or rotation.
                # Never fold a run-time count to a literal.
                if count[0] == 'atom' and re.fullmatch(r'[0-9]{1,5}', count[1]) and int(count[1]) <= 32767:
                    self.calls[-1].update(source_bits=width, effective_count=int(count[1]) % width)
                    return types[0]
                if types[1] == 'WORD' and count[0] in {'atom', 'member', 'index'}:
                    self.calls[-1].update(source_bits=width)
                    return types[0]
        example = ('M2' if name == 'NOT_E' else 'M2, M3') if name in BOOLEAN_EN else 'D0:U, 1'
        if enabled:
            example = 'M0, M1, ' + example
        self.finding('GX3_CALL_COVERAGE', f'{name} operand types need native verification',
                     offset=offset, severity='unverified',
                     suggested_fix=f'Checked positional form: {name}({example})')
        return None

    def call(self, node, *, statement_context=False):
        _, name, args, offset = node
        try:
            definition, instance = self.symbols.callable(name)
        except (ValueError, GXWFormatError) as error:
            self.finding('ST_BINDING', str(error), offset=offset, severity='unverified')
            return None
        if definition and (definition.kind == 'function' or instance is not None):
            try:
                bindings = bind_arguments(definition, args)
            except ValueError as error:
                self.finding('ST_CALL_ARGUMENT', str(error), offset=offset)
                return None
            for formal, actual, direction in bindings.values():
                writable = formal.class_name in {'VAR_OUTPUT', 'VAR_IN_OUT'}
                if writable and (actual[0] not in {'atom', 'index', 'member'}
                                 or actual[0] == 'atom' and literal_value(actual[1]) is not None):
                    self.finding('ST_WRITE_TARGET', f'{formal.class_name} parameter {formal.name} requires a writable reference',
                                 offset=actual[-1])
                else:
                    actual_type = self.expression_type(actual, write=writable)
                    if definition is _GX3_TON and actual_type and actual_type != formal.data_type:
                        self.finding('GX3_TON_ARGUMENT_TYPE',
                                     f'TON.{formal.name} expects {formal.data_type}, got {actual_type}', offset=actual[-1],
                                     suggested_fix=f'{self.model}：TON 的 IN 和 Q 使用 BOOL，PT 和 ET 使用 TIME，'
                                                   '例如 PT := T#500ms。输出用 => 关联可写变量。')
                if definition.kind == 'function_block' and formal.class_name == 'VAR_OUTPUT' and direction == ':=':
                    self.finding('GX3_FB_OUTPUT_ASSOCIATION', f'GX Works3 warning 0x11042FD0: use => for {formal.name}',
                                 offset=actual[-1], severity='warning', suggested_fix=f'Connect {formal.name} using =>.')
            self.calls.append(dict(name=name, kind=definition.kind, definition=definition.name,
                                   parameters=list(bindings), offset=offset))
            return (definition.return_type or '').upper() or None

        values = [arg[3] if arg[0] == 'named' else arg for arg in args]
        positional = all(arg[0] != 'named' for arg in args)
        bit_roles = (bit_function_accesses(self.model, name, len(values))
                     if instance is None and not definition and positional else None)
        types = []
        tc = tc_support(self.model, name) if instance is None and not definition else None
        conversion = gx3_conversion(name, self.model) if instance is None and not definition else None
        roles = (instruction_accesses(self.model, name)
                 if positional and instance is None and not definition else None)
        implicit = bool(roles and len(values) == len(roles) - 1)
        if implicit:
            roles = roles[1:]
        elif roles and len(values) != len(roles):
            roles = None
        pid = name == 'PID' and instance is None and not definition
        for index, value in enumerate(values):
            write = (roles and roles[index] in {'write', 'read_write'} or bit_roles and bit_roles[index] == 'write')
            types.append(self.expression_type(value, write=bool(write)))
        self.calls.append(dict(name=name, kind='unbound' if instance or definition else 'instruction',
                               operands=[_literal(v) for v in values], offset=offset))
        form = gx3_call_form(self.model, name, len(args), positional)
        if implicit:
            from plc.native_scope import _tool_release
            version = _tool_release((self.symbols.context or {}).get('software_version'), '1.105K')
            if version is not True:
                self.finding('GX3_IMPLICIT_EN_VERSION', f'{name} without EN requires GX Works3 1.105K or later',
                             offset=offset, severity='error' if version is False else 'unverified',
                             suggested_fix='Pass TRUE as the first instruction argument.')
            self.calls[-1]['implicit_en'] = True
            # Keep source operands and references unchanged. Restore the
            # logical positions only for type, role and range validation.
            values = [('atom', 'TRUE', offset), *values]
            types.insert(0, 'BOOL')
        if roles is not None and (sequence := sequence_accesses(self.model, name)):
            return self.sequence_call(name, sequence, values, types, offset)
        if roles and name in {'UDCNT1', 'UDCNT2', 'DHCMOV', 'DHCMOVP'}:
            return self.counter_call(name, values, types, offset)
        if roles:
            from plc.native_queue import ROOTS
            if name in ROOTS:
                return self.queue_call(name, values, types, offset)
            from plc.native_block_compare import ST_NAMES
            if name in ST_NAMES:
                return self.block_comparison_call(name, values, types, offset)
            from plc.native_inplace import ROOTS as updates
            if name in updates:
                return self.inplace_call(name, values, types, offset)
        if roles and name == 'MOV':
            try:
                constant = values[2][0] == 'atom' and literal_value(values[2][1]) is not None
            except ValueError:
                return None
            if constant or values[2][0] not in {'atom', 'member', 'index'}:
                self.finding('ST_WRITE_TARGET', 'MOV requires a writable destination', offset=values[2][-1])
            if types[0] != 'BOOL' or any(t not in ('INT', 'UINT', 'WORD') and not self.raw_d(v)
                                         for t, v in zip(types[1:], values[1:])):
                self.finding('GX3_CALL_COVERAGE', 'Check the MOV enable and word operands',
                             offset=offset, severity='unverified')
            return 'BOOL'
        if bit_roles:
            return self.bit_function_call(name, values, types, offset)
        elif conversion and form == 'bound':
            return self.conversion_call(name, conversion, values, types, offset)
        elif conversion and positional:
            self.finding('GX3_CONVERSION_ARITY', f'{name} takes [EN,] source and destination and returns ENO',
                         offset=offset)
        elif pid and form == 'bound':
            return self.pid_call(values, types, offset)
        elif pid and form == 'unavailable':
            self.finding('GX3_PID_UNAVAILABLE', f'PID is unavailable on {self.model}', offset=offset)
        elif pid and positional:
            self.finding('GX3_PID_ARITY', 'PID takes [EN,] S1, S2, S3 and D and returns ENO.', offset=offset)
        elif tc and form == 'bound':
            return self.timer_counter_call(name, values, types, offset)
        elif instance is None and form == 'unavailable':
            self.finding('GX3_OUTHS_UNAVAILABLE', f'OUTHS is unavailable on {self.model}', offset=offset,
                         suggested_fix='Use OUT_T or OUTH with the appropriate timer time base.')
        elif (instance is None and self.fx5 and name == 'DWORD_TO_DINT' and types == ['DWORD']
              and args[0][0] != 'named'):
            return 'DINT'
        elif (instance is None and self.model in {'FX5U', 'R04CPU'} and name in _GX3_TYPED_CONVERSIONS
              and len(args) == 1 and args[0][0] != 'named'):
            expected, destination = _GX3_TYPED_CONVERSIONS[name]
            actual = 'INT' if types[0] is None and expected == 'INT' and self.raw_d(values[0]) else types[0]
            if actual == expected:
                return destination
            self.finding('GX3_CALL_COVERAGE', f'{name} requires a verified {expected} input', offset=offset,
                         severity='unverified', suggested_fix=call_hint(self.model, name))
        elif instance is None and (signature := gx3_input_signature(self.model, name)):
            inputs, result = signature
            def matches(expected, actual, value):
                decimal = value[0] == 'atom' and value[1].isdecimal() and len(value[1]) <= 5
                return (actual == expected or (expected == 'INT' and actual is None and
                        (self.raw_d(value) or decimal and int(value[1]) <= 32767)))
            if form == 'bound' and all(matches(*arg) for arg in zip(inputs, types, values)):
                return result
            example = f'{name}(D0:U, 1)' if result == 'WORD' else f'{name}({", ".join(inputs)})'
            self.finding('GX3_CALL_COVERAGE', f'{name} call form or operand types need native verification',
                         offset=offset, severity='unverified', suggested_fix=f'Checked positional form: {example} '
                         f'returns {result}. Check other overloads against the target CPU.')
        elif instance is None and form == 'bound':
            return _GX3_CONVERSIONS.get(name) or (types[0] if name == 'ABS' else None)
        elif (instance.data_type.upper() if instance else name) in _GX3_COUNTER_FBS:
            self.finding('GX3_COUNTER_FB_COVERAGE', 'IEC counter FB compilation and runtime behavior need native verification',
                         offset=offset, severity='unverified')
        else:
            self.finding('GX3_CALL_COVERAGE', f'{name} call form or interface needs native verification',
                         offset=offset, severity='unverified',
                         suggested_fix=call_hint(self.model, name))
        return None

    def declarations(self):
        for declaration in [*self.symbols.globals.values(), *self.symbols.locals.values()]:
            offset = declaration.span.start if declaration.span else 0
            try:
                base, _ = self.symbols.parts(declaration.data_type)
            except (ValueError, GXWFormatError) as error:
                self.finding('ST_DECLARATION_COVERAGE', str(error), offset=offset, severity='unverified')
                continue
            if base.upper() == 'WSTRING':
                self.finding('GX3_WSTRING_COVERAGE', 'WSTRING requires native verification',
                             offset=offset, severity='unverified')
            elif base.upper() in _GX3_COUNTER_FBS:
                self.finding('GX3_COUNTER_FB_COVERAGE', 'IEC counter FB requires native verification',
                             offset=offset, severity='unverified')
            elif not scalar_type(base) and base.upper() not in self.symbols.types and not self.symbols.pou_type(base):
                self.finding('ST_TYPE_COVERAGE', 'Declaration has no bound type: ' + base, offset=offset, severity='unverified')
            name = declaration.name.upper()
            if declaration.span and (name in {'A', 'AND', 'INT', 'EN', 'ENO'} or DEVICE_ADDRESS_RE.fullmatch(name)):
                self.finding('GX3_LABEL_NAME_COVERAGE', 'Label spelling requires native declaration verification: ' + name,
                             offset=offset, severity='unverified')
            if declaration.initial:
                self.assignment(('atom', name, offset), declaration.initial, initializing=True)

