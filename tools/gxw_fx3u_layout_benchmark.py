# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Generate, compile, and compare five fresh FX3U Structured Ladder/FBD projects."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
CPU = 'FX3U'
PREVIOUS_LAYOUT = '3bbef58'
SCENARIOS = ('conveyor', 'count-time-move', 'motors', 'alarm-reset', 'analog-limit')
SUM_METRICS = ('crossings', 'bottom_bus_fallbacks', 'node_collisions', 'text_collisions')
MAX_METRICS = ('max_wire_length', 'max_bends')
OFFICIAL_STREAMS = {'iec.lif', 'iecfunction.lif', 'melsec.lif', 'melsecfunction.lif'}


def element(id, template, symbol, **arguments):
    row = dict(id=id, template=template, symbol=symbol)
    if arguments:
        row['arguments'] = arguments
    return row


def operator(id, mnemonic, **arguments):
    return element(id, f'function:{mnemonic}', mnemonic, **arguments)


def binary(id, mnemonic, left, right, output=None):
    arguments = {'0': left, '1': right}
    if output is not None:
        arguments['2'] = output
    return operator(id, mnemonic, **arguments)


def fb(id, type, instance, **arguments):
    return element(id, f'function_block:{type}', instance, **arguments)


def network(comment, *nodes, wires=()):
    return dict(block_comment=comment, nodes=list(nodes),
                wires=[{'from': source, 'to': target} for source, target in wires])


def rail(id):
    return dict(id=id, kind='left_rail')


def conveyor():
    return [
        network('Start, seal in, and interlock the conveyor', rail('conveyorRail'),
                element('start', 'contact', 'X0'), element('sealIn', 'contact', 'Y0'),
                element('stopHealthy', 'contact', 'X1'), element('overload', 'contact_nc', 'X2'),
                element('runCoil', 'coil', 'Y0'),
                wires=[('conveyorRail.OUT', 'start.IN'), ('conveyorRail.OUT', 'sealIn.IN'),
                       ('start.OUT', 'stopHealthy.IN'), ('sealIn.OUT', 'stopHealthy.IN'),
                       ('stopHealthy.OUT', 'overload.IN'), ('overload.OUT', 'runCoil.IN')]),
    ]


def count_time_move():
    return [
        network('Count parts and delay batch release',
                fb('count', 'CTU', 'PartCounter', CU='X3', RESET='X4', PV='10', CV='PartCount'),
                fb('delay', 'TON', 'BatchDelay', PT='T#1s', Q='M11'),
                wires=[('count.Q', 'delay.IN')]),
        network('Compare and transfer the released count',
                binary('compare', '@GE-2', 'PartCount', '10'),
                operator('transferReady', '@AND-2', **{'1': 'M11'}),
                operator('transfer', 'MOV', s='PartCount', d='D30'),
                wires=[('compare.2', 'transferReady.0'), ('transferReady.2', 'transfer.EN')]),
    ]


MOTOR_DEFINITION = {
    'operation': 'create_st_fb', 'source_name': 'BenchMotor',
    'declarations': [
        dict(name='StartRequest', data_type='BOOL', class_name='VAR_INPUT'),
        dict(name='StopRequest', data_type='BOOL', class_name='VAR_INPUT'),
        dict(name='InterlockOK', data_type='BOOL', class_name='VAR_INPUT'),
        dict(name='Running', data_type='BOOL', class_name='VAR_OUTPUT'),
        dict(name='RunState', data_type='BOOL', class_name='VAR'),
    ],
    'st_text': ('IF StopRequest OR NOT(InterlockOK) THEN\n'
                '    RunState := FALSE;\n'
                'ELSIF StartRequest THEN\n'
                '    RunState := TRUE;\n'
                'END_IF;\n'
                'Running := RunState;'),
}


def motors():
    return [
        network(f'Motor {index}: interlocked request and output delay',
                fb(f'motor{index}', 'BenchMotor', f'Motor{index}', StartRequest=f'X1{index}',
                   StopRequest=f'X1{index+3}', InterlockOK='X6'),
                fb(f'motorDelay{index}', 'TON', f'MotorDelay{index}', PT='T#1s', Q=f'Y{index}'),
                wires=[(f'motor{index}.Running', f'motorDelay{index}.IN')])
        for index in range(1, 4)
    ]


def alarm_reset():
    return [
        network('Latch the alarm when either fault is active', rail('alarmRail'),
                element('jam', 'contact', 'X5'), element('guard', 'contact', 'X7'),
                element('setAlarm', 'coil_set', 'Y4'),
                wires=[('alarmRail.OUT', 'jam.IN'), ('alarmRail.OUT', 'guard.IN'),
                       ('jam.OUT', 'setAlarm.IN'), ('guard.OUT', 'setAlarm.IN')]),
        network('Acknowledge only after both faults clear', rail('resetRail'),
                element('acknowledge', 'contact', 'X10'), element('jamCleared', 'contact_nc', 'X5'),
                element('guardCleared', 'contact_nc', 'X7'), element('resetAlarm', 'coil_reset', 'Y4'),
                wires=[('resetRail.OUT', 'acknowledge.IN'), ('acknowledge.OUT', 'jamCleared.IN'),
                       ('jamCleared.OUT', 'guardCleared.IN'), ('guardCleared.OUT', 'resetAlarm.IN')]),
    ]


def analog_limit():
    return [network('Clamp the analog setpoint to 0 through 1000', operator(
        'limit', 'LIMIT_E', EN='TRUE', _MN='0', _IN='D40', _MX='1000', LIMIT_E='D41'))]


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def previous_model(model):
    result = deepcopy(model)
    for block in result['networks']:
        for index, row in enumerate(block['nodes']):
            if row.get('kind') == 'left_rail':
                block['nodes'][index] = element(row['id'], 'input', 'TRUE')
            elif row.get('template') in ('coil_set', 'coil_reset'):
                # The previous parameter writer only supports ordinary coils.
                # Keep the old router's matching geometry without implying
                # that its output implements SET or RESET semantics.
                row['template'] = 'coil'
    return result


def extract_previous_source(directory):
    archive = directory / 'previous.zip'
    subprocess.run(['git', 'archive', '--format=zip', f'--output={archive}', PREVIOUS_LAYOUT, 'src', 'resources'],
                   cwd=ROOT, check=True)
    with ZipFile(archive) as contents:
        contents.extractall(directory)


def generate_previous(directory, source, model):
    input_project, input_model = directory / 'blank.gxw', directory / 'previous.json'
    output = directory / 'before.gxw'
    input_project.write_bytes(source)
    write_json(input_model, previous_model(model))
    entrypoint = (
        'import json, sys\n'
        'from pathlib import Path\n'
        'sys.path.insert(0, sys.argv[1])\n'
        'from gxw.object_model import generate_object_project\n'
        'base, model, output = map(Path, sys.argv[2:])\n'
        'data = generate_object_project(json.loads(model.read_text(encoding="utf-8")), baseline=base.read_bytes()).data\n'
        'output.write_bytes(data)\n'
    )
    completed = subprocess.run([sys.executable, '-X', 'utf8', '-c', entrypoint, str(directory / 'src'), str(input_project),
                                str(input_model), str(output)], cwd=directory, capture_output=True,
                               text=True, encoding='utf-8', errors='replace')
    if completed.returncode:
        raise ValueError(completed.stderr.strip() or f'Previous layout exited with code {completed.returncode}')
    return output.read_bytes()


@contextmanager
def owned_driver(driver, *, cleanup=None, readback=None):
    process = driver.finder.started_process
    if process is None or process.pid != driver.session.process_id or not driver.owned:
        raise RuntimeError('GX Works2 window is outside this benchmark process')
    try:
        yield driver
    finally:
        try:
            if process.poll() is None:
                try:
                    driver.close_owned_window(cold_readback=readback.get('bytes') if readback else None)
                    process.wait(timeout=driver.timeout)
                except Exception as error:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=driver.timeout)
                    if cleanup is None:
                        raise
                    cleanup.update(method='forced_after_close_error', message=str(error),
                                   observation=getattr(error, 'observation', None))
            if cleanup is not None:
                cleanup.setdefault('method', 'native_close')
                cleanup.update(pid=process.pid, exited=process.poll() is not None)
        finally:
            driver.close()


@contextmanager
def desktop():
    import pythoncom

    from application.execution import DesktopResourceLock

    with DesktopResourceLock():
        pythoncom.CoInitialize()
        try:
            yield
        finally:
            pythoncom.CoUninitialize()


def create_motor_source(path, timeout):
    from gxw.offline_authoring import write_existing_definition
    from gxworks2.engineering_driver import NativeEngineeringDriver

    with desktop(), owned_driver(NativeEngineeringDriver.start_new(path, CPU, timeout=timeout)) as driver:
        driver._new_object(MOTOR_DEFINITION['source_name'], 'FB', 'ST')
        source = driver.snapshot()
    command = {**MOTOR_DEFINITION, 'operation': 'edit_st_fb'}
    return write_existing_definition(source, command).data


def main_program(raw):
    from gxw.fb_authoring import _context

    return _context(raw, require_fbd=True)[-1]


def source_comparison(candidate, compiled, reopened):
    from gxw.experiment import canonical_program, field_diff
    from gxw.native_write import native_task_scope_context
    from gxw.object_model import read_project_context
    from gxw.offline_project import read_offline_project
    from gxw.structured_pou import structured_block_text
    from gxw.visible_engineering import source_projection

    def comparable(raw, source):
        current = read_project_context(raw, main_program(raw))
        graphs = {}
        for name in current.fbd_programs:
            context = current if name == current.program.logical_name else read_project_context(raw, name)
            graph = canonical_program(context.program)
            model = context.object_model()
            graph['nodes'] = sorted(({key: value for key, value in node.items()
                                      if key not in ('id', 'source_offset')} for node in model['nodes']), key=repr)
            graph['network_headers'] = [structured_block_text(block.raw_header) for block in context.program.blocks]
            graphs[name] = graph
        project = read_offline_project(raw)
        comments, _, comment_issues = project.comments()
        return {'cpu': source['cpu'], 'declarations': source['declarations'], 'structures': source['structures'],
                'st_bodies': {name: row['body'] for name, row in source['sources'].items() if row['kind'] == 193},
                'configuration': {key: value for key, value in source['configuration'].items() if key != 'name'},
                'task_scopes': native_task_scope_context(raw), 'graphs': graphs,
                'device_comments': comments, 'comment_issues': comment_issues}

    before, saved, cold = (source_projection(raw) for raw in (candidate, compiled, reopened))
    differences = field_diff(comparable(candidate, before), comparable(compiled, saved))
    exact_cold = saved == cold
    return {'compile_source_preserved': not differences, 'compile_source_differences': differences,
            'compile_source_exact': before == saved,
            'project_configuration_streams': {'input': before['configuration']['name'],
                                               'compiled': saved['configuration']['name'],
                                               'reopened': cold['configuration']['name']},
            'cold_source_exact': exact_cold, 'cold_file_exact': compiled == reopened,
            'source_preserved': not differences and exact_cold}


def compile_and_reopen(path, candidate, timeout):
    from gxw.object_model import read_project_context
    from gxworks2.engineering_driver import NativeEngineeringDriver
    from gxworks2.warm_compile_session import WarmCompileSession

    cpu = read_project_context(candidate, main_program(candidate)).sources.cpu
    with desktop(), WarmCompileSession(timeout=timeout) as compiler:
        result = compiler.compile_prechecked(candidate, cpu=cpu, save_compiled=True)
    compiled = result.pop('compiled_snapshot')
    report = {'status': result['status'], 'summary_counts': result['summary_counts'],
              'output': result['compile']['output'], 'diagnostics': result['diagnostics'],
              'public_check_requested': result['compile']['public_checks_requested'],
              'gxworks2_version': result['compile']['identity']['software_version'],
              'save': 'passed' if compiled else 'not_saved', 'cold_reopen': 'not_run',
              'execution': 'not_run'}
    if compiled is None:
        return report, None
    path.write_bytes(compiled)
    cleanup, readback = {}, {}
    with desktop(), owned_driver(NativeEngineeringDriver.start_from_saved(path, cpu, timeout=timeout),
                                 cleanup=cleanup, readback=readback) as driver:
        reopened = driver.read_saved_project()
        readback['bytes'] = reopened
        if driver.session.process_id == result['compile']['pid']:
            raise RuntimeError('Cold reopen did not obtain an independent GX Works2 process')
        report['native_processes'] = {'compile': result['compile']['pid'], 'cold_reopen': driver.session.process_id}
        report['cold_reopen_gxworks2_version'] = driver.session.software_version
        report['cold_reopen'] = 'passed'
    report['cold_process_cleanup'] = cleanup
    report.update(source_comparison(candidate, compiled, reopened))
    return report, reopened


def implementation_mix(context):
    from gxw.models import COIL_NODE_KINDS, GRAPH_CONTACT_NODE_KINDS, GXWFormatError, NodeKind

    counts = dict(official=0, relay=0, custom=0, native_operator=0, unresolved_callable=0)
    calls = []
    for node in context.program.nodes:
        if node.kind in (COIL_NODE_KINDS | GRAPH_CONTACT_NODE_KINDS):
            counts['relay'] += 1
        elif node.kind in (NodeKind.FUNCTION, NodeKind.FUNCTION_BLOCK):
            entry = {'symbol': node.symbol, 'type': node.type_name}
            try:
                binding = context.sources.callable(node)
            except GXWFormatError as error:
                category = 'unresolved_callable'
                entry['error'] = str(error)
            else:
                stream = binding.get('source_stream')
                entry['source_stream'] = stream
                if binding.get('binding') == 'source_instruction_block' or str(stream).casefold() in OFFICIAL_STREAMS:
                    category = 'official'
                elif binding.get('binding') == 'serialized_operator':
                    category = 'native_operator'
                else:
                    category = 'custom' if stream else 'unresolved_callable'
            counts[category] += 1
            calls.append({**entry, 'category': category})
    total = sum(counts.values())
    call_count = len(calls)
    return {'counts': counts, 'callable_count': call_count, 'calls': calls,
            'share_of_implementation_nodes': {key: count / total if total else None
                                              for key, count in counts.items()},
            'share_of_callables': None if not call_count else
                {key: count / call_count for key, count in counts.items() if key != 'relay'}}


def inspect_artifact(data, path):
    from gxw.object_model import read_project_context, source_checks
    from gxw.topology import layout_metrics

    context = read_project_context(data, main_program(data))
    svg = context.svg()
    root = ElementTree.fromstring(svg)
    namespace = '{http://www.w3.org/2000/svg}'
    if root.tag != namespace + 'svg' or len(root.findall('.//' + namespace + 'g[@data-node-offset]')) != len(context.program.nodes):
        raise RuntimeError('SVG does not cover every saved FBD node')
    metrics = layout_metrics(context.program, sources=context.sources)
    if [row['network_index'] for row in metrics] != list(range(len(context.program.blocks))) or any(
            type(row[key]) is not int or row[key] < 0 for row in metrics for key in (*SUM_METRICS, *MAX_METRICS)):
        raise RuntimeError('Layout metrics do not cover every saved FBD network')
    summary = {key: sum(row[key] for row in metrics) for key in SUM_METRICS}
    summary.update({key: max((row[key] for row in metrics), default=0) for key in MAX_METRICS})
    checks = source_checks(context)
    quality = checks.get('fbd_lint')
    if not isinstance(quality, dict) or not isinstance(quality.get('findings'), list):
        raise RuntimeError('Saved FBD quality checks have no findings result')
    lint_counts = {severity: sum(row.get('severity') == severity for row in quality['findings'])
                   for severity in ('error', 'warning', 'advisory')}
    path.write_text(svg, encoding='utf-8')
    return {'cpu': context.sources.cpu, 'blocks': len(context.program.blocks), 'nodes': len(context.program.nodes),
            'wire_records': len(context.program.wires), 'layout_metrics': metrics, 'layout_summary': summary,
            'lint': {'counts': lint_counts, 'findings': quality['findings']},
            'source_check_status': checks['status'], 'implementation': implementation_mix(context), 'svg': path.name}


def run_case(scenario, factory, directory, output, timeout, offline):
    from gxw.object_model import generate_object_project
    from gxw.project_templates import blank_fbd_baseline

    case = dict(scenario=scenario, status='running', before={'status': 'not_run'},
                native={'status': 'not_run', 'save': 'not_run', 'cold_reopen': 'not_run'})
    try:
        source = blank_fbd_baseline(CPU)
        model = dict(schema_version=2, networks=factory())
        input_file = output / f'{scenario}-input.json'
        if offline and scenario == 'motors':
            return {**case, 'status': 'skipped', 'reason': 'Motor definition requires native ST authoring'}
        if scenario == 'motors':
            source = create_motor_source(directory / 'motors-author.gxw', timeout)
        model['program'] = main_program(source)
        if scenario == 'count-time-move':
            from gxw.object_model import read_project_context

            tables = read_project_context(source, model['program']).declarations
            table = next(name for name, doc in tables.items() if doc.scope == 'global')
            model['declaration_edits'] = {table: {'upserts': [
                dict(name='PartCount', data_type='INT', class_name='VAR_GLOBAL', device='D20')]}}
        write_json(input_file, {'cpu': CPU, 'model': model,
                                **({'definitions': [MOTOR_DEFINITION]} if scenario == 'motors' else {})})
        case['input'] = input_file.name
        after = generate_object_project(model, baseline=source).data
        case['after'] = inspect_artifact(after, output / f'{scenario}-after.svg')
        try:
            before = generate_previous(directory, source, model)
            case['before'] = {'status': 'measured', **inspect_artifact(before, output / f'{scenario}-before.svg')}
            if scenario == 'alarm-reset':
                case['before']['geometry_only'] = (
                    'Ordinary coils preserve the previous router’s SET/RESET footprint and pins. '
                    'The previous parameter writer could not create SET/RESET coils, so this is only a layout comparison.')
        except ValueError as error:
            case['before'] = {'status': 'generation_failed', 'layout_metrics': None, 'error': str(error)}
        if offline:
            return {**case, 'status': 'offline_only'}
        report, reopened = compile_and_reopen(directory / f'{scenario}-cold.gxw', after, timeout)
        case['native'] = report
        passed = False
        if reopened is not None:
            case['reopened'] = inspect_artifact(reopened, output / f'{scenario}-reopened.svg')
            report['layout_preserved'] = case['after']['layout_metrics'] == case['reopened']['layout_metrics']
            passed = (report['status'] == 'compiled' and report['save'] == 'passed' and report['cold_reopen'] == 'passed'
                      and not any(report['summary_counts'].values())
                      and report['source_preserved'] and report['layout_preserved']
                      and not any(case['reopened']['lint']['counts'].values())
                      and not any(case['reopened']['layout_summary'][key] for key in SUM_METRICS)
                      and case['reopened']['source_check_status'] != 'failed')
            if passed:
                project = output / f'{scenario}.gxw'
                project.write_bytes(reopened)
                case['project'] = project.name
        return {**case, 'status': 'passed' if passed else 'failed'}
    except Exception as error:
        return {**case, 'status': 'interrupted', 'error': {'type': type(error).__name__, 'message': str(error),
            'observation': getattr(error, 'observation', None)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--case', choices=SCENARIOS, action='append')
    parser.add_argument('--timeout', type=float, default=40)
    parser.add_argument('--offline', action='store_true', help='Export layouts without starting GX Works2')
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / 'src'))
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    selected = list(dict.fromkeys(args.case or SCENARIOS))
    report = {'cpu': CPU, 'previous_layout_commit': PREVIOUS_LAYOUT,
              'lint_engine': 'current source checks, applied to each generated and reopened project',
              'previous_rail_representation': 'TRUE input terminal', 'requested_cases': selected, 'cases': []}
    factories = dict(zip(SCENARIOS, (conveyor, count_time_move, motors, alarm_reset, analog_limit)))
    with TemporaryDirectory(prefix='gxw-fx3u-layout-') as temporary:
        directory = Path(temporary)
        extract_previous_source(directory)
        for scenario in selected:
            result = run_case(scenario, factories[scenario], directory, output, args.timeout, args.offline)
            report['cases'].append(result)
            write_json(output / 'comparison.json', report)
            print(f'{scenario}: {result["status"]}', flush=True)
            if result['status'] == 'interrupted' and result['error']['observation'] is not None:
                break  # A native startup or compile may have left its owned process active.
    good_statuses = {'offline_only', 'skipped'} if args.offline else {'passed'}
    return int(any(row['status'] not in good_statuses or
                   row['status'] != 'skipped' and row['before']['status'] != 'measured'
                   for row in report['cases']))


if __name__ == '__main__':
    raise SystemExit(main())
