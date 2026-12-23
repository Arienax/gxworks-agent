# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""One recursive argument validator for all registered tools."""
from collections.abc import Mapping
import math
import re


def validate_schema(rule, value, path='arguments'):
    """Validate the shared tool JSON Schema subset, including nested operations."""
    if not rule:
        return
    types = {'object': lambda x: isinstance(x, Mapping), 'array': lambda x: isinstance(x, list),
             'string': lambda x: isinstance(x, str), 'integer': lambda x: type(x) is int,
             'boolean': lambda x: type(x) is bool, 'null': lambda x: x is None,
             'number': lambda x: type(x) in (int, float) and math.isfinite(x)}
    expected = rule.get('type')
    if isinstance(expected, list):
        if not any(kind in types and types[kind](value) for kind in expected):
            raise ValueError(path + ' must be one of ' + ', '.join(expected))
    elif expected in types and not types[expected](value):
        raise ValueError(path + ' must be ' + expected)
    if 'enum' in rule and not any(value == item and isinstance(value, bool) == isinstance(item, bool) for item in rule['enum']):
        choices = ', '.join(str(item) for item in rule['enum'][:20])
        raise ValueError(f'{path} is not an allowed value. Choose from {choices}' + (' …' if len(rule['enum']) > 20 else ''))
    if isinstance(value, Mapping):
        fields = rule.get('properties', {})
        missing = [key for key in rule.get('required', ()) if key not in value]
        if missing:
            raise ValueError(path + ' is missing required fields: ' + ', '.join(missing))
        if not rule.get('minProperties', 0) <= len(value) <= rule.get('maxProperties', float('inf')):
            raise ValueError(path + ' has an invalid field count')
        for key, item in value.items():
            if 'propertyNames' in rule:
                validate_schema(rule['propertyNames'], key, path + '.key')
            additional = rule.get('additionalProperties', True)
            if key not in fields and additional is False:
                raise ValueError(path + ' has an unknown field: ' + str(key))
            child = fields.get(key, additional if isinstance(additional, dict) else {})
            validate_schema(child, item, path + '.' + str(key))
    elif isinstance(value, list):
        if not rule.get('minItems', 0) <= len(value) <= rule.get('maxItems', float('inf')):
            raise ValueError(path + ' has an invalid item count')
        if 'items' in rule:
            for index, item in enumerate(value):
                validate_schema(rule['items'], item, path + '[' + str(index) + ']')
    elif isinstance(value, str):
        if not rule.get('minLength', 0) <= len(value) <= rule.get('maxLength', float('inf')):
            raise ValueError(path + ' has an invalid text length')
        if 'pattern' in rule and not re.fullmatch(rule['pattern'], value):
            raise ValueError(path + ' has invalid text syntax')
    elif type(value) in (int, float) and not rule.get('minimum', -float('inf')) <= value <= rule.get('maximum', float('inf')):
        limits = ', '.join(f'{key}={rule[key]}' for key in ('minimum', 'maximum') if key in rule)
        raise ValueError(f'{path} has an out-of-range number ({limits})')
    if 'oneOf' in rule:
        matches = 0
        operation_errors = []
        for option in rule['oneOf']:
            try:
                validate_schema(option, value, path)
            except ValueError as error:
                operations = option.get('properties', {}).get('operation', {}).get('enum', ())
                if isinstance(value, Mapping) and value.get('operation') in operations:
                    operation_errors.append(str(error))
            else:
                matches += 1
        if matches == 0 and len(operation_errors) == 1:
            raise ValueError(f"{operation_errors[0]} (operation={value['operation']})")
        if matches != 1:
            if all(set(option) == {'required'} for option in rule['oneOf']):
                choices = [' + '.join(option['required']) for option in rule['oneOf']]
                raise ValueError(path + ' requires exactly one of: ' + ', '.join(choices))
            raise ValueError(path + ' must match one operation or value structure')
