# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""ST inspection and compatibility adapters over the shared syntax frontend."""
from __future__ import annotations
from bisect import bisect_right
import re
from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
from plc.validation import DEVICE_ADDRESS_RE, SUPPORTED_PLC_MODELS, parse_device_address
from plc.st_frontend import Parser as _Parser, STParseError, STUncovered, BACKEND
from plc.st_semantics import GX3Inspector, Inspector as _Inspector, Symbols, _literal
from plc.st_references import STAnalysis

def inspect_st_program(source, *, plc_model, hardware_context=None, confirmed_spec=None,
                       project_context=None, callable_sources=None, language='st'):
    """Inspect an ST body or Inline ST row without modifying source.

    Timer/counter allocations can be supplied by family in project_context['device_points'].
    """
    analysis = STAnalysis(source, plc_model, language=language, project_context=project_context,
                          callable_sources=callable_sources)
    return inspect_analysis(analysis, hardware_context=hardware_context, confirmed_spec=confirmed_spec)


def inspect_analysis(analysis, *, hardware_context=None, confirmed_spec=None, require_pou_body=False,
                     native_block=False):
    """Inspect the same source and lexical scopes used by reference consumers."""
    source, model, language = analysis.source, analysis.cpu, analysis.language
    project_context, gx3 = analysis.context, analysis.gx3
    if language not in {'st', 'inline_st'}:
        raise ValueError(f'Unknown ST inspection language {language!r}')
    dialect = 'gx3_strict' if gx3 else 'gx2_legacy'
    inspector = (GX3Inspector if gx3 else _Inspector)(model, hardware_context)
    statement_count, ast_statement_count, syntax, kinds = 0, 0, 'unverified', set()
    try:
        if not isinstance(source, str) or len(source) > 512000:
            raise STUncovered('ST source is absent or exceeds the inspection size limit')
        parser = analysis.parser
        body = parser.unit.body
        inspector.symbols = analysis.scope(parser.unit)
        for code, message, severity in inspector.symbols.errors:
            inspector.finding(code, message, severity=severity)
        statement_count = parser.statements
        ast_statement_count = parser.ast_statement_count
        def coverage(statements):
            for statement in statements:
                kinds.add(statement[0])
                if statement[0] == 'if':
                    for _, arm in statement[1]:
                        coverage(arm)
                    coverage(statement[2])
                elif statement[0] == 'case':
                    for _, arm in statement[2]:
                        coverage(arm)
                    coverage(statement[3])
                elif statement[0] in {'for', 'while', 'repeat'}:
                    coverage(statement[-1])
        coverage(body)
        if require_pou_body and (not parser.parsed.body_only or parser.unit.declarations or parser.unit.types or not body):
            inspector.finding('GX3_POU_BODY', 'A new POU requires executable ST without a POU header or declarations.',
                              suggested_fix='在 new_pous 的 st_text 中填写可执行语句，接口和局部变量放入该项的 local_labels，类型放入 structs。')
        elif native_block and (not parser.parsed.body_only or parser.unit.declaration_ranges):
            inspector.finding('GX3_POU_BODY', 'GX Works3 ST blocks require executable statements without declarations.',
                              suggested_fix='正文只写执行语句，移除 PROGRAM 外壳。变量放入 local_labels 或 global_labels，类型放入 structs。')
        elif not body and gx3 and (parser.unit.declarations or parser.parsed.declarations or parser.parsed.types):
            inspector.finding('GX3_DECLARATION_COVERAGE', 'Declaration-only source requires native declaration verification',
                              severity='unverified')
        elif not body and not (gx3 and model in {'FX5U', 'R04CPU'} and language == 'st' and parser.parsed.body_only):
            raise STParseError('ST body has no executable statements')
        syntax = 'passed'
        inspector.declarations()
        inspector.body(body)
        if not gx3 and len(parser.parsed.units) > 1:
            for unit in parser.parsed.units:
                if unit.kind in {'function', 'function_block'}:
                    inspector.check_callable_body(unit)
    except STUncovered as error:
        inspector.finding('ST_SYNTAX_COVERAGE', str(error), offset=getattr(error, 'offset', 0), severity='unverified')
    except (STParseError, RecursionError) as error:
        syntax = 'failed'
        inspector.finding('ST_SYNTAX', str(error), offset=getattr(error, 'offset', 0),
                          suggested_fix=getattr(error, 'suggested_fix', None))
    except ValueError as error:
        inspector.finding('ST_SEMANTIC', str(error), offset=getattr(error, 'offset', 0))
    counts = {key: sum(item['severity'] == key for item in inspector.findings)
              for key in ('error', 'warning', 'unverified')}
    status = 'failed' if counts['error'] else 'unverified' if counts['unverified'] else 'passed'
    source_text = source if isinstance(source, str) else ''
    line_starts = [0, *(m.end() for m in re.finditer('\n', source_text))] if inspector.findings else [0]
    locations = {}
    if inspector.findings and syntax == 'passed':
        locations = {ref['offset']: ref for ref in analysis.references}
    for finding in inspector.findings:
        if 'source_name' not in finding:
            offset = slice(None, finding['offset']).indices(len(source_text))[1]
            line = bisect_right(line_starts, offset)
            finding.update(line=line, column=offset - line_starts[line - 1] + 1)
            ref = locations.get(offset)
            if ref and not finding['code'].startswith(('ST_DECLARATION', 'ST_STRUCTURE', 'ST_EXTERNAL')):
                finding.update(end_offset=ref['end_offset'], access=ref['access'], binding=analysis.resolve(ref),
                               repair_scope='declaration' if finding['code'] in {
                                   'ST_BINDING', 'ST_LABEL_COVERAGE', 'ST_DEVICE_BINDING_COVERAGE'} else 'expression')
    result = {'available': True, 'valid': status == 'passed', 'status': status,
        'plc_model': model, 'profile': 'st_body_static', 'syntax': syntax, 'dialect': dialect,
        'semantic': status if syntax == 'passed' else 'unverified',
        'native_compile': 'unverified', 'behavior': 'unverified', 'frontend': BACKEND,
        'coverage': {'statements': sorted(kinds), 'ast_statement_count': ast_statement_count,
                     'project_context_bound': project_context is not None,
                     **({'inline_st_runtime': 'unverified'} if language == 'inline_st' else {})},
        'evidence': {'source': 'current_input', 'cpu': model,
                     'language': language, 'software_version': (project_context or {}).get('software_version'),
                     'fact_bundle_version': getattr(DEFAULT_INSTRUCTION_REGISTRY, 'fact_bundle_version', None),
                     'selected_source': (project_context or {}).get('selected_source'),
                     'native_execution': 'not_run'},
        'statement_count': statement_count, 'counts': counts,
        'findings': inspector.findings, 'calls': inspector.calls,
        'constraint_checks': inspector.constraint_checks,
        'devices': sorted(inspector.devices),
        'native': 'unverified', 'requirements': 'unverified', 'runtime': 'unverified'}
    if gx3:
        # Branches may be mutually exclusive. Keep review locations separate from warnings.
        result['repeated_bit_writes'] = [
            dict(target=name, count=len(lines), lines=lines[:16])
            for name, lines in inspector.bit_writes.items() if len(lines) > 1
        ]
    if not gx3 and language == 'st' and confirmed_spec and confirmed_spec.get('behavior_constraints'):
        from simulator.bounded import check_confirmed_behavior
        behavior = check_confirmed_behavior({'st_code':source, **({'project_context':project_context} if project_context else {})},
                                           {**confirmed_spec,'plc_model':model})
        result['behavior_check'] = behavior
        result['requirements'] = behavior['status']
        result['behavior'] = ('passed' if behavior['status'] == 'no_violation_found_in_tested_scope' else
                              'failed' if behavior['status'] == 'violated' else 'unverified')
        if behavior.get('activation_blocked'):
            result.update(valid=False,status='failed')
    return result


def bounded_st_instructions(source, *, plc_model, confirmed_spec=None, project_context=None):
    """Lower the single frontend AST into the existing ScanMachine host."""
    from simulator.st_execution import compile_st
    return compile_st(source, plc_model=plc_model, confirmed_spec=confirmed_spec, project_context=project_context)


def review_native_warnings(source, inspection, receipt, *, owner, plc_model, project_context=None):
    """Bind native warnings to shared facts and the exact checked ST source.

    A compiler warning is evidence to investigate, never an allowlist entry.
    Unknown codes, missing rows and unresolved numeric domains remain open.
    """
    from plc.st_frontend import Node
    compilation = receipt.get('compile', receipt)
    grid = compilation.get('diagnostics') or {}
    identity = compilation.get('identity') or receipt.get('identity') or {}
    rows = [row for row in grid.get('rows', []) if row.get('severity') in {'Warning', 'CheckWarning'}]
    expected = compilation.get('warnings')
    extra = compilation.get('check_warnings') or 0
    if (type(expected) is not int or len(rows) != expected + extra
            or (expected + extra and (grid.get('status') != 'observed' or compilation.get('source_unchanged') is not True))):
        return dict(status='unverified', checks=[], reason='current_native_warning_rows_required')
    if not rows:
        return dict(status='passed', checks=[])
    if (not DEFAULT_INSTRUCTION_REGISTRY.fact_bundle_current()
            or not compilation.get('compile_run_id') or grid.get('compile_run_id') != compilation['compile_run_id']
            or type(compilation.get('revision')) is not int or grid.get('revision') != compilation['revision']
            or grid.get('identity') != identity):
        return dict(status='unverified', checks=[], reason='warning_evidence_context_not_bound')
    # Matching the grid to its own receipt does not tie it to the source
    # target. A combined menu may represent a selected member, never the
    # reverse or a different member of that same menu.
    from plc.target_identity import target_identity_state
    models, target_error = target_identity_state(plc_model)
    observed, menu_error = target_identity_state(identity.get('cpu_menu'))
    if target_error or menu_error or not models or not observed or not set(models) <= set(observed):
        return dict(status='unverified', checks=[], reason='warning_cpu_menu_not_bound')
    checks = []
    try:
        parsed = _Parser(source)
        body = parsed.body()
        symbols = Symbols(parsed.unit, parsed=parsed.parsed, project_context=project_context)
    except (ValueError, RecursionError) as error:
        return dict(status='unverified', checks=[], reason='warning_source_could_not_be_bound', diagnostic=str(error))
    def nodes(value):
        if isinstance(value, Node):
            yield value
        if isinstance(value, (tuple, list)):
            for item in value:
                yield from nodes(item)
    ast = list(nodes(body))
    for row in rows:
        check = dict(code=row.get('code'), native_row=row.get('native_row'), owner=row.get('data_name'), status='unverified')
        checks.append(check)
        feature = DEFAULT_INSTRUCTION_REGISTRY.language_feature('ST.DIAGNOSTIC.' + str(row.get('code', '')))
        facts = [f for f in (feature or {}).get('facts', []) if f['dimension'] == 'parameters.compiler_diagnostic'
                 and f['status'] == 'source_verified' and f.get('verification') == 'source_checked'
                 and set(models) <= set(f.get('scope', {}).get('models', []))]
        if len(facts) != 1 or row.get('data_name') != owner:
            check['reason'] = 'warning_definition_or_source_binding_missing'
            continue
        fact, = facts
        rule = fact['value']
        check.update(fact_id=fact['id'], sources=fact.get('sources', []))
        if rule.get('software_version') != identity.get('software_version'):
            check['reason'] = 'compiler_version_not_bound'
        elif rule.get('check') == 'special_relay_reset':
            device = rule['effect']['device']
            # Older publications list the GX2 message on every CPU.
            # On Q/L, M8023 can be an ordinary relay, not FX special M.
            if device == 'M8023' and any(not model.startswith('FX') for model in models):
                check['reason'] = 'warning_special_relay_not_bound_for_cpu'
                continue
            accesses = [node for node in ast if node[0] == 'atom' and (node[1].upper() == device
                or (symbols.lookup(node[1]) and symbols.lookup(node[1]).address.upper() == device))]
            check.update(effect=rule['effect'], status='unverified' if accesses else 'passed',
                reason='special_relay_dependency_requires_order_check' if accesses else 'reset_relay_has_no_bound_source_dependency')
        elif rule.get('check') == 'signed_word_comparison':
            from plc.validation import is_bit_device
            from plc.st_semantics import expression_numeric_type
            from plc.st_frontend import Declaration
            from plc.instruction_definition import UnknownInstructionSemantics
            raw = [node for node in ast if node[0] == 'binary' and node[1] in {'=', '<>', '<', '>', '<=', '>='}
                   and any(arg[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(arg[1])
                           and not symbols.lookup(arg[1]) and not is_bit_device(arg[1], plc_model) for arg in node[2:4])]
            def reference(node):
                declaration = symbols.reference(node)
                if declaration is None and node[0] == 'atom' and DEVICE_ADDRESS_RE.fullmatch(node[1]):
                    return Declaration(node[1], 'BOOL' if is_bit_device(node[1], plc_model) else 'INT', 'VAR')
                return declaration
            try:
                types = [expression_numeric_type(arg, symbols, reference=reference) for node in raw for arg in node[2:4]]
                resolved = bool(raw) and all(t.kind == 'int' and t.bits == 16 and t.signed for t in types)
            except (ValueError, UnknownInstructionSemantics):
                resolved = False
            check.update(effect=rule['effect'], status='passed' if resolved else 'unverified',
                source_offsets=[node[-1] for node in raw],
                reason='raw_word_comparisons_use_signed_INT' if resolved else 'comparison_types_not_fully_bound')
        elif rule.get('evaluation') == 'EXP(In2*LOG(In1))':
            numeric = [item for item in inspection.get('constraint_checks', [])
                       if item['target'] in {'ST.OPERATOR.POWER', 'EXPT', 'EXPT_E'}]
            offsets = [node[-1] for node in ast if node[0] == 'binary' and node[1] == '**'
                       or node[0] == 'call' and node[1].upper() in {'EXPT', 'EXPT_E'}]
            # A profile or CPU match alone says nothing about the domain
            # of the base or the actual result at another expression.
            domains = {(item.get('source_offset'), item.get('phase')) for item in numeric
                       if item.get('dimension') in {'constraints.predicate', 'constraints.numeric_domain'}
                       and item['status'] == 'passed' and item.get('sources')}
            statuses = {item['status'] for item in numeric}
            complete = offsets and all((pos, phase) in domains for pos in offsets for phase in ('input', 'result'))
            status = ('failed' if 'failed' in statuses else 'passed'
                      if complete and statuses <= {'passed', 'not_applicable'} else 'unverified')
            check.update(status=status, reason='power_input_and_result_constraints_' + status,
                         source_offsets=offsets,
                         constraint_fact_ids=sorted({item['fact_id'] for item in numeric}))
        else:
            check['reason'] = 'warning_semantic_check_not_defined'
    statuses = {check['status'] for check in checks}
    return dict(status='failed' if 'failed' in statuses else 'unverified' if 'unverified' in statuses else 'passed', checks=checks)
