# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Native snapshot checks and manual evidence retain their actual provenance."""

from tests.private_materials import private_cases
from tools.offline_inputs import private_path
import base64
from copy import deepcopy
import json
from functools import lru_cache

import pytest
from hypothesis import given, settings, strategies as st

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from application.fbd import FBDValidationError
from application.native_validation import NativeValidationService
from application.workbench import WorkbenchService
from application.workspace import ConflictError
from gxw.object_model import generate_object_project
from gxworks2.project_profiles import NATIVE_PROJECT_PROFILES
from plc.target_identity import Q_CPUS, PARAMETER_ONLY
from tests.test_gxw_object_model import two_timers
from tests.test_web_fbd import service, generate, accept
from tests.test_web_api import _app, ORIGIN
from tests.test_gxw_compiler import native_request_semantics
from tests.native_fixtures import load_frozen_native_json


@pytest.fixture
def fake_validation_provider(monkeypatch):
    """Admit only the injected validation double used by archived contract tests."""
    from types import SimpleNamespace
    from application import native_providers

    monkeypatch.setattr(native_providers, 'build_default_registry',
                        lambda *args: SimpleNamespace(unsupported=lambda name: None))


def _recorded_sfc_model(value):
    """Fill additive step metadata from the frozen native cells themselves."""
    model = deepcopy(value)
    graph = model.get('graph') or {}
    cells = {row['id']: row for row in graph.get('cells', [])}
    for symbol in (graph.get('topology') or {}).get('symbols', []):
        if symbol['kind'] == 'step' and 'initial' not in symbol:
            # Native initial-step tags are retained in each archived cell.
            symbol['initial'] = cells[symbol['cell']]['type'] in {6, 10, 26}
    return model


def _recorded_sfc_document(value):
    if isinstance(value, list):
        return [_recorded_sfc_document(item) for item in value]
    if not isinstance(value, dict):
        return value
    value = {key: _recorded_sfc_document(item) for key, item in value.items()}
    graph = value.get('graph')
    if isinstance(graph, dict) and 'cells' in graph and 'topology' in graph:
        return _recorded_sfc_model(value)
    return value


def _sfc_source_model(value):
    """Compare source contents independently of native cache size and grid provenance."""
    def semantic(item):
        if isinstance(item, list):
            return [semantic(row) for row in item]
        if isinstance(item, dict):
            return {key: semantic(row) for key, row in item.items()
                    if key not in {'source_offset', 'record_offset', 'number_offset'}}
        return item
    result = semantic(value)
    # Historical unprofiled projections split an instruction into opaque
    # tokens. Compare their complete stored bytes, then test current decoding
    # through the ordinary source/tool assertions below.
    result.pop('lexical_profile', None)
    for child in result.get('children', []):
        child['records'] = ''.join(row['raw_hex'] for row in child['records'])
    graph = result['graph']
    for key in ('position_resolution', 'width', 'height', 'cells', 'topology', 'native_version',
                'source_graph', 'connections', 'write_symbols', 'edit_profile'):
        graph.pop(key, None)
    return result


def test_native_inspection_queries_bind_current_declarations_before_native_io():
    from gxw.native_diagnostics import native_inspection_queries
    raw = generate_object_project(two_timers()).data
    queries = {'assignments': [{'source': '1', 'name': 'TIMER_A'}], 'locations': [], 'saved_code': True}
    assert native_inspection_queries(raw, queries) == queries
    assert native_inspection_queries(raw, queries) is not queries
    for bad in ({'source': '1', 'name': 'old_instance'}, {'source': 'other', 'name': 'TIMER_A'},
                {'source': '1', 'name': 'TIMER_A', 'slot': 56}):
        with pytest.raises(ValueError):
            native_inspection_queries(raw, {**queries, 'assignments': [bad]})
    for bad in (True, 1.5, -1, 2147483648):
        with pytest.raises(ValueError):
            native_inspection_queries(raw, {**queries, 'locations': [{'resource': 'Sample', 'step': bad}]})
    with pytest.raises(ValueError, match='duplicate'):
        native_inspection_queries(raw, {**queries, 'assignments': queries['assignments'] * 2})


@pytest.mark.private_materials
@pytest.mark.parametrize('operation', ['validate', 'create'])
def test_q_remote_io_parameter_project_reads_and_names_the_program_operation_limit(operation):
    from zipfile import ZipFile
    from gxw.offline_project import read_offline_project
    from gxw.diagnostic_sources import native_validation_source_plan
    from gxw.native_write import native_source_creation_plan
    from gxw.models import GXWFormatError
    manifest = json.loads(private_path('research/results/gxworks2-native-cpu-send-20261011.json').read_text('utf-8'))
    case = next(row for row in manifest['cases'] if row['cpu'] in Q_CPUS and not row['program_supported'])
    with ZipFile(private_path(manifest['evidence'])) as archive:
        parent = case['raw'].rsplit('/', 1)[0] + '/'
        name = next(name for name in archive.namelist() if name.startswith(parent) and name.endswith('.gxw'))
        raw = archive.read(name)
    project = read_offline_project(raw)
    # The real project stores a generic label, not the selected menu spelling.
    assert case['cpu'] == 'QJ72LP25/QJ72BR15(RemoteI/O)'
    assert project.context['cpu'] == 'RemoteI/O' and project.sources() == []
    with pytest.raises(GXWFormatError) as error:
        if operation == 'validate':
            native_validation_source_plan(raw)
        else:
            native_source_creation_plan(raw, 'ForbiddenProgram')
    assert project.context['cpu'] in str(error.value)
    assert 'parameter-only' in str(error.value)


def test_native_inspection_local_query_does_not_require_unqueried_global_declarations():
    from gxw.container_writer import replace_project_stream, validate_cfb_streams
    from gxw.native_diagnostics import native_inspection_queries
    from gxw.project_metadata import logical_mapping
    raw = generate_object_project(two_timers()).data
    outer = validate_cfb_streams(raw)
    mapping = logical_mapping(outer['projectdatalist.xml'])
    nested = replace_project_stream(outer['_hdb'], mapping['Global1.gh'], b'unknown global record')[0]
    raw = replace_project_stream(raw, '_hdb', nested)[0]
    queries = {'assignments': [{'source': '1', 'name': 'TIMER_A'}], 'locations': [], 'saved_code': False}
    assert native_inspection_queries(raw, queries) == queries
    # This only validates the local query; native compilation still decides
    # whether it accepts the project containing the unknown global record.


@settings(max_examples=40, deadline=None, derandomize=True)
@given(st.integers(min_value=0, max_value=2), st.integers(min_value=0, max_value=255), st.booleans())
def test_native_saved_code_observation_uses_independent_bytes_and_never_attests_execution(channel, value, current):
    from gxw.native_diagnostics import project_native_inspection
    raw = generate_object_project(two_timers()).data
    saved = [bytes([17]), bytes([29]), bytes([43])]
    generated = list(saved); generated[channel] = bytes([value])
    events, snapshots = [], {}
    for operation, prefix, values in (('SavedResourceCode', 'saved', saved), ('Resource', 'new', generated)):
        channels = []
        for i, data in enumerate(values):
            filename = f'{prefix}-{i}.bin'; snapshots[filename] = data
            channels.append({'channel': i, 'bytes': 1, 'file': filename})
        events.append({'operation': operation, 'resource' if prefix == 'saved' else 'name': 'Sample', 'channels': channels})
    # A deliberately false collector comparison must never override the saved getter bytes.
    events.append({'operation': 'SavedVersusGeneratedCode', 'resource': 'Sample', 'channel_matches': [True, True, True]})
    validation = {'compilation': {'source_context': {'status': 'current' if current else 'unresolved'}}}
    result = project_native_inspection(raw, {'validation': {'events': events}}, snapshots, validation,
                                      {'assignments': [], 'locations': [], 'saved_code': True})
    assert result['execution_correspondence'] == 'unverified'
    if current:
        assert result['saved_code']['status'] == ('matches' if value == saved[channel][0] else 'differs')
        assert result['saved_code']['resources'][0]['channels'][channel]['matches'] == (value == saved[channel][0])
    else:
        assert result['saved_code']['status'] == 'unresolved'
    snapshots.pop('saved-0.bin')
    missing = project_native_inspection(raw, {'validation': {'events': events}}, snapshots, validation,
                                       {'assignments': [], 'locations': [], 'saved_code': True})
    assert missing['saved_code']['status'] == 'unresolved'


@pytest.mark.parametrize('damage', ['none', 'source_context', 'other_query', 'other_owner', 'wrong_count', 'failed_getter', 'boolean_code', 'duplicate'])
def test_native_assignment_projection_keeps_missing_or_unbound_getters_unresolved(damage):
    from gxw.native_diagnostics import project_native_inspection
    raw = generate_object_project(two_timers()).data
    query = {'source': '1', 'name': 'TIMER_A'}
    event = {'operation': 'NativeDeviceAssignment', 'query': query, 'hresult': 0, 'code': 0, 'count': 1,
             'assignments': [{'name': 'TIMER_A.ET', 'source': '1', 'type': 'INT', 'count': 1, 'address': 'D512'}]}
    events = [event]; status = 'current'
    if damage == 'source_context': status = 'unresolved'
    elif damage == 'other_query': event['query'] = {**query, 'name': 'TIMER_B'}
    elif damage == 'other_owner': event['assignments'][0]['source'] = 'other'
    elif damage == 'wrong_count': event['count'] = 0
    elif damage == 'failed_getter': event['code'] = -1
    elif damage == 'boolean_code': event['code'] = False
    elif damage == 'duplicate': events.append(deepcopy(event))
    result = project_native_inspection(raw, {'validation': {'events': events}}, {},
        {'compilation': {'source_context': {'status': status}}}, {'assignments': [query], 'locations': [], 'saved_code': False})
    assignment, = result['assignments']
    assert assignment['status'] == ('resolved' if damage == 'none' else 'unresolved')
    if damage != 'none': assert assignment['assignments'] == []


@lru_cache(maxsize=1)
def _native_assignment_base_source():
    return generate_object_project(two_timers()).data


def _native_assignment_array_source(bounds, scope='local'):
    from gxw.container_writer import replace_project_stream, validate_cfb_streams
    from gxw.declarations import edit_declarations, parse_declarations, serialize_declarations
    from gxw.native_diagnostics import _native_validation_sources
    from gxw.project_metadata import logical_mapping
    raw = _native_assignment_base_source()
    outer = validate_cfb_streams(raw)
    mapping = logical_mapping(outer['projectdatalist.xml'])
    if scope == 'global':
        nested = validate_cfb_streams(outer['_hdb'])
        document = parse_declarations(nested[mapping['Global1.gh']], logical_name='Global1.gh')
    else:
        _, programs = _native_validation_sources(raw)
        document = programs[0]['declarations']
    array_type = 'ARRAY [' + ','.join(f'{low}..{high}' for low, high in bounds) + '] OF WORD'
    document = edit_declarations(document, upserts=[{'name': 'FirstScanWords', 'data_type': array_type}])
    nested, _ = replace_project_stream(outer['_hdb'], mapping[document.logical_name], serialize_declarations(document))
    return replace_project_stream(raw, '_hdb', nested)[0]


def _array_boundary_cases(bounds):
    """Keep every distinct input/expectation of the original Cartesian checks."""
    from itertools import product
    cases = {}
    for indices in product(*[(low, high) for low, high in bounds]):
        cases[tuple(indices), True] = None
        for dimension, (low, high) in enumerate(bounds):
            for outside in (low - 1, high + 1):
                changed = list(indices)
                changed[dimension] = outside
                cases[tuple(changed), False] = None
    return tuple(cases)


@settings(max_examples=50, deadline=None, derandomize=True)
@given(st.lists(st.tuples(st.integers(-8, 8), st.integers(0, 8)), min_size=1, max_size=3))
def test_array_case_deduplication_preserves_every_original_input_and_expectation(dimensions):
    from itertools import product
    bounds = [(low, low + length) for low, length in dimensions]
    original = []
    # Keep the previous nested enumeration as an independent oracle.
    for point in product(*[(low, high) for low, high in bounds]):
        original.append((tuple(point), True))
        for dimension, (low, high) in enumerate(bounds):
            for outside in (low - 1, high + 1):
                changed = list(point)
                changed[dimension] = outside
                original.append((tuple(changed), False))
    actual = _array_boundary_cases(bounds)
    assert set(actual) == set(original)
    assert len(actual) == len(set(actual))
    for point, inside in actual:
        assert inside == all(low <= value <= high for value, (low, high) in zip(point, bounds))


@pytest.mark.parametrize('bounds,expected', [([(0, 2)] * 3, 32), ([(0, 0)] * 3, 7),
                                           ([(0, 0), (1, 3), (-2, 1)], 20)])
def test_array_case_deduplication_reduces_projection_calls_without_dropping_unique_cases(bounds, expected):
    assert len(_array_boundary_cases(bounds)) == expected


@pytest.mark.parametrize('scope', ['local', 'global'])
@pytest.mark.parametrize('bounds,expected', [([(0, 2)] * 3, 32), ([(0, 0)] * 3, 7),
                                           ([(0, 0), (1, 3), (-2, 1)], 20)])
def test_array_boundary_checks_count_actual_diagnostic_calls(monkeypatch, scope, bounds, expected):
    import gxw.native_diagnostics as diagnostics
    original = diagnostics.project_native_inspection
    calls = []
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(diagnostics, 'project_native_inspection', counted)
    # Execute the actual assertion body with an independent fixed boundary table.
    # The diagnostic still parses the source and verifies every returned result.
    test_native_array_assignments_follow_saved_bounds_and_reject_neighbor_indices.hypothesis.inner_test(
        scope=scope, dimensions=[(low, high - low) for low, high in bounds], current=True)
    assert len(calls) == expected


@pytest.mark.parametrize('scope', ['local', 'global'])
@settings(max_examples=35, deadline=None, derandomize=True)
@given(st.lists(st.tuples(st.integers(-8, 8), st.integers(0, 8)), min_size=1, max_size=3), st.booleans())
def test_native_array_assignments_follow_saved_bounds_and_reject_neighbor_indices(scope, dimensions, current):
    from gxw.native_diagnostics import project_native_inspection
    bounds = [(low, low + length) for low, length in dimensions]
    raw = _native_assignment_array_source(bounds, scope)
    query = {'source': '1', 'name': 'FirstScanWords'} if scope == 'local' else {
        'scope': 'global', 'source': 'Global1.gh', 'name': 'FirstScanWords'}
    requested = {'assignments': [query], 'locations': [], 'saved_code': False}
    validation = {'compilation': {'source_context': {'status': 'current' if current else 'unresolved'}}}
    # Cartesian boundary points come from the declaration, independently of
    # the projection; move one coordinate outside its bounds for each control.
    for indices, inside in _array_boundary_cases(bounds):
        value = {'name': 'FirstScanWords[' + ','.join(map(str, indices)) + ']',
                 'address': 'D13281', 'source': '1' if scope == 'local' else '', 'type': 'WORD', 'count': 1}
        event = {'operation': 'NativeDeviceAssignment', 'query': query, 'hresult': 0, 'code': 0,
                 'count': 1, 'assignments': [value]}
        result = project_native_inspection(raw, {'validation': {'events': [event]}}, {}, validation, requested)
        assert result['assignments'][0]['status'] == ('resolved' if current and inside else 'unresolved')
        if current and inside:
            assert result['assignments'][0]['assignments'] == [value]
        elif not inside:
            assert result['assignments'][0]['assignments'] == []


@pytest.mark.parametrize('name', ['FirstScanWords[0]', 'FirstScanWords[1]', 'FirstScanWords[2]',
    'FirstScanWords[-1]', 'FirstScanWords[0,0]', 'FirstScanWords[0].other', 'FirstScanWords_extra[0]',
    'FirstScanWords[false]', 'FirstScanWords[0]tail', 'TIMER_A[0]',
    pytest.param('FirstScanWords[' + '9' * 5000 + ']', id='oversized_index')])
def test_native_array_assignment_names_retain_exact_root_and_rank(name):
    from gxw.native_diagnostics import project_native_inspection
    raw = _native_assignment_array_source([(0, 1)])
    query = {'source': '1', 'name': 'FirstScanWords' if name.startswith('FirstScanWords') else 'TIMER_A'}
    value = {'name': name, 'address': 'D13281', 'source': '1', 'type': 'WORD', 'count': 1}
    event = {'operation': 'NativeDeviceAssignment', 'query': query, 'hresult': 0, 'code': 0,
             'count': 1, 'assignments': [value]}
    result = project_native_inspection(raw, {'validation': {'events': [event]}}, {},
        {'compilation': {'source_context': {'status': 'current'}}},
        {'assignments': [query], 'locations': [], 'saved_code': False})
    assert result['assignments'][0]['status'] == ('resolved' if name in ('FirstScanWords[0]', 'FirstScanWords[1]') else 'unresolved')


@pytest.mark.private_materials
@settings(max_examples=24, deadline=None, derandomize=True)
@given(st.booleans(), st.booleans(), st.integers(min_value=0, max_value=8191), st.booleans())
def test_global_native_assignment_never_uses_same_named_local(current, local_first, address, global_assigned):
    from gxw.native_diagnostics import native_inspection_queries, project_native_inspection
    from tests.test_gxw_object_model import source_binding_shadow_baseline
    raw = source_binding_shadow_baseline()
    queries = [{'source': '1', 'name': 'TIMER_A'},
               {'scope': 'global', 'source': 'Global1.gh', 'name': 'TIMER_A'}]
    requested = {'assignments': queries, 'locations': [], 'saved_code': False}
    before = deepcopy(requested)
    assert native_inspection_queries(raw, requested) == before
    local = {'name': 'TIMER_A.ET', 'source': '1', 'type': 'INT', 'count': 1, 'address': 'D512'}
    global_ = {'name': 'TIMER_A', 'source': '', 'type': 'BOOL', 'count': 1, 'address': f'M{address}'}
    rows = [local, global_] if local_first else [global_, local]
    if not global_assigned:
        rows = [local]
    events = [{'operation': 'NativeDeviceAssignment', 'query': queries[0], 'hresult': 0, 'code': 0,
               'count': 1, 'assignments': [local]},
              {'operation': 'NativeDeviceAssignment', 'query': queries[1], 'hresult': 0, 'code': 0,
               'count': len(rows), 'assignments': rows}]
    result = project_native_inspection(raw, {'validation': {'events': events}}, {},
        {'compilation': {'source_context': {'status': 'current' if current else 'unresolved'}}}, requested)
    assert requested == before and events[1]['assignments'] == rows
    assert result['execution_correspondence'] == 'unverified'
    assert [r['assignments'] for r in result['assignments']] == (
        [[local], [global_] if global_assigned else []] if current else [[], []])
    assert result['assignments'][1]['status'] == (
        ('resolved' if global_assigned else 'not_assigned') if current else 'unresolved')


@pytest.mark.parametrize('query', [
    {'scope': 'global', 'source': '1', 'name': 'FirstScanWords'},
    {'scope': 'global', 'source': 'Global1.gh', 'name': 'missing'},
    {'scope': 'global', 'source': 'missing.gh', 'name': 'FirstScanWords'},
    {'scope': 'global', 'source': 'Global1.gh', 'name': 'TIMER_A'},
    {'scope': 'library', 'source': 'Global1.gh', 'name': 'FirstScanWords'},
    {'scope': False, 'source': 'Global1.gh', 'name': 'FirstScanWords'},
])
def test_native_global_queries_require_the_current_global_declaration(query):
    from gxw.native_diagnostics import native_inspection_queries
    raw = _native_assignment_array_source([(0, 1)], 'global')
    with pytest.raises(ValueError):
        native_inspection_queries(raw, {'assignments': [query], 'locations': [], 'saved_code': False})


@pytest.mark.parametrize('duplicate_kind', ['explicit_local', 'global_other_table'])
def test_native_assignment_rejects_ambiguous_or_duplicate_scope(duplicate_kind, monkeypatch):
    from gxw.native_diagnostics import _native_assignment_sources, native_inspection_queries
    raw = generate_object_project(two_timers()).data
    queries = [{'source': '1', 'name': 'TIMER_A'}, {'scope': 'local', 'source': '1', 'name': 'TIMER_A'}]
    if duplicate_kind == 'global_other_table':
        from dataclasses import replace
        raw = _native_assignment_array_source([(0, 1)], 'global')
        local, global_ = _native_assignment_sources(raw)
        document = global_['Global1.gh']
        # A second global declaration stream with the same symbol is ambiguous
        # even when the request identifies one of the two tables.
        monkeypatch.setattr('gxw.diagnostic_sources._native_assignment_sources',
            lambda _raw, **_options: (local, {**global_, 'Other.gh': replace(document, logical_name='Other.gh')}))
        queries = [{'scope': 'global', 'source': 'Global1.gh', 'name': 'FirstScanWords'}]
    with pytest.raises(ValueError, match='duplicate|ambiguous'):
        native_inspection_queries(raw, {'assignments': queries, 'locations': [], 'saved_code': False})


def test_web_and_mcp_public_projections_keep_diagnostics_without_native_implementation():
    from application.projects import public
    from agent_runtime.runtime import _public_value
    private = {'public_check': {'status': 'rejected', 'completed': True},
        'current_source_check': 'established', 'cpu': 'Q03UDV',
        'diagnostics': [{'message': 'C9521', 'program': 'Program', 'network': 2, 'node': 3, 'offset': 7}],
        'native_workspace': {'calls': [{'operation': 'Workspace.SetPOUBodyData'}]},
        'native_code_lexical_reads': {'module': 'ECCodeGenerator2.dll', 'rva': 48879},
        'source_references': {'compiled_interval': [1, 2]},
        'native': {'module_version': '15.41', 'native_cpu': 209, 'vtable': 4}}
    before = deepcopy(private)
    for projection in (public, _public_value):
        result = projection(private)
        assert result['public_check'] == private['public_check']
        assert result['current_source_check'] == 'established' and result['diagnostics'] == private['diagnostics']
        assert result['cpu'] == 'Q03UDV' and result['native'] == {}
        for secret in ('SetPOUBodyData', 'ECCodeGenerator2', '48879', 'compiled_interval', '15.41', 'vtable'):
            assert secret not in json.dumps(result)
    assert private == before


@lru_cache(maxsize=1)
def sfc_cpu_menu_witness():
    from zipfile import ZipFile
    from research.freeze_gxw_sfc_cpu_menus import ARCHIVE
    with ZipFile(ARCHIVE) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


@lru_cache(maxsize=1)
def q_native_sfc_programs():
    from zipfile import ZipFile
    with ZipFile(private_path('research/' + 'evidence/gxw-sfc-cpu-menus-20261014.zip')) as archive:
        origins = json.loads(archive.read('menu-cases.json'))['cases']
        result = {row['menu']: archive.read(row['check'] + '/input.gxw') for row in origins
                  if row['menu'] in Q_CPUS and row['menu'] not in PARAMETER_ONLY}
    assert set(result) == set(Q_CPUS) - PARAMETER_ONLY
    return result


@pytest.mark.private_materials
@pytest.mark.parametrize('cpu', [cpu for cpu in Q_CPUS if cpu not in PARAMETER_ONLY])
def test_each_q_sfc_scope_inventory_keeps_its_native_graph_and_declaration_owner(cpu):
    from gxw.native_write import _native_project_source_inventory
    from gxw.sfc_pou import read_sfc_project_context
    raw = q_native_sfc_programs()[cpu]
    context = read_sfc_project_context(raw)
    project, sources = _native_project_source_inventory(raw)
    assert project['cpu'] == cpu and len(sources) == 1
    source, = sources
    graph = context.source.layout['graph']
    document, = [row for row in context.declarations.values() if row.scope == 'local']
    assert source['program_kind'] == 240 and source['name'] == document.owner_name
    assert base64.b64decode(source['body']) == context.source.raw[graph['offset']:graph['offset'] + graph['size']]


@lru_cache(maxsize=1)
def q_mixed_sfc_native_rejection():
    root = private_path('research/experiments/q-gxw-compatibility-20261026')
    evidence = root / 'sfc-mixed-first-negative-sfc-evidence.json'
    project = root / 'sfc-mixed-first-negative-sfc.gxw'
    missing = [str(path) for path in (evidence, project) if not path.is_file()]
    if missing:
        pytest.skip('missing private SFC evidence: ' + ', '.join(missing))
    recorded = json.loads(evidence.read_text(encoding='utf-8'))
    return (project.read_bytes(), recorded['observation'],
            {name: base64.b64decode(data) for name, data in recorded['snapshots'].items()})


@pytest.mark.private_materials
@pytest.mark.parametrize('damage', ['none', 'missing-error', 'wrong-count', 'reader-version',
                                   'missing-owned-input', 'wrong-build-method', 'source-snapshot'])
def test_mixed_q_sfc_counts_original_child_errors_and_requires_complete_current_inputs(damage):
    from gxw.native_diagnostics import project_native_validation
    raw, observed, snapshots = q_mixed_sfc_native_rejection()
    observed, snapshots = deepcopy(observed), dict(snapshots)
    events = observed['validation']['events']
    batch = next(row for row in events if row.get('operation') == 'ProgramCheckOriginalReports'
                 and any(report.get('kind') == 2 for report in row['reports']))
    target, poll = batch['target'], batch['poll']
    if damage == 'missing-error':
        batch['reports'] = [row for row in batch['reports'] if row.get('kind') != 2]
        for index, report in enumerate(batch['reports']):
            report['report_index'] = index
        for event in events:
            if event.get('operation') == 'ProgramCheckOriginalProgress' and event.get('target') == target and event.get('poll') == poll:
                event['count'] = len(batch['reports'])
    elif damage == 'wrong-count':
        next(row for row in batch['reports'] if row['code'] == 0x23)['arguments'][0]['text'] = '2'
    elif damage == 'reader-version':
        for event in events:
            if event.get('operation') == 'OwnedCheckInput' and event.get('target') == target:
                for row in event['rows']:
                    row['framing']['reader_version'] = '15.51'
    elif damage == 'missing-owned-input':
        events[:] = [row for row in events if row.get('operation') != 'OwnedCheckInput']
    elif damage == 'wrong-build-method':
        next(row for row in events if row.get('operation') == 'Compiler.Build')['operation'] = 'Compiler.ChangeSFCProgram'
    elif damage == 'source-snapshot':
        event = next(row for row in events if row.get('operation') == 'NativeBodyRead' and row.get('stage') == 'after-build')
        before = snapshots[event['file']]
        snapshots[event['file']] = before[:-1] + bytes([before[-1] ^ 1])
    result = project_native_validation(raw, observed, snapshots)
    assert result['compilation']['acceptance'] == 'accepted'
    if damage in {'none', 'reader-version', 'missing-owned-input', 'wrong-build-method', 'source-snapshot'}:
        assert result['public_check'] == {'status': 'rejected', 'completed': True}
    else:
        assert result['public_check']['completed'] is False
    assert result['current_source_check'] == 'not_established'
    if damage == 'none':
        checked = next(row for row in result['diagnostic_projection']['target_checks'] if row['target'] == target)
        assert checked['reported_diagnostic_counts'] == checked['observed_diagnostic_counts'] == [1, 0]
        assert checked['diagnostic_count_scope'] == 'selected-resource-report-stream'
        diagnostic, = result['diagnostic_projection']['public_diagnostics']
        assert diagnostic['name']['text'].startswith('Block.') and diagnostic['name']['text'] != checked['completed_resource']


@pytest.mark.private_materials
@pytest.mark.parametrize('cpu', [cpu for cpu in Q_CPUS if cpu not in PARAMETER_ONLY])
def test_each_q_sfc_web_and_mcp_share_two_edits_download_and_reimport(tmp_path, monkeypatch, cpu):
    from agent_runtime.runtime import build_default_tool_runtime
    from shared.model_context import technical_value
    from integrations.mcp.context_provider import SessionToolContextProvider
    from integrations.mcp.tool_adapter import MCPToolAdapter
    import gxworks2.workspace_adapter as adapter
    def forbidden(*args, **kwargs):
        pytest.fail('offline source editing started a native operation')
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'save', forbidden)
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'read_sfc_graph', forbidden)
    monkeypatch.setattr(adapter.NativeWorkspaceValidation, 'validate', forbidden)
    workspace = tmp_path / 'workspace'
    raw = q_native_sfc_programs()[cpu]
    app = _app(workspace, tmp_path / 'state')
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        imported = client.post('/api/gxw/import', headers=headers, json=dict(
            request_id='q-sfc-import', filename='q-sfc.gxw', data_base64=base64.b64encode(raw).decode()))
        assert imported.status_code == 201, imported.text
        pid, vid = imported.json()['project_id'], imported.json()['version_id']
        for turn in (1, 2):
            source = client.get('/api/sfc/source', params=dict(project_id=pid, version_id=vid))
            assert source.status_code == 200, source.text
            before = source.json()['model']
            assert before['cpu'] == cpu
            child = next(row for row in before['children'] if row['kind'] == 'zoom' and row['records'])
            first = child['records'][0]
            edits = [dict(kind='zoom', name=child['name'], instruction_edits=[dict(
                operation='insert_before' if turn == 1 else 'replace', record_index=0,
                expected=dict(op=first['op'], args=first['args']), instructions=[dict(op='NOP', args=[])] * turn)])]
            command = dict(project_id=pid, version_id=vid, child_edits=edits)
            preview = client.post('/api/sfc/preview', headers=headers, json=command)
            assert preview.status_code == 200, preview.text
            transport = MCPToolAdapter(build_default_tool_runtime(), SessionToolContextProvider(workspace, pid, vid))
            candidate = transport.call_tool('create_sfc_candidate', dict(operation='edit', child_edits=edits), 'q-sfc-candidate')
            assert not candidate.is_error, candidate
            assert candidate.structured_content['data']['model'] == technical_value(preview.json()['program'])
            saved = client.post('/api/sfc/proposals', headers=headers,
                json={**command, 'operation': 'edit', 'request_id': f'q-sfc-edit-{turn}'})
            assert saved.status_code == 201, saved.text
            vid = saved.json()['result']['version_id']
            current = client.get('/api/sfc/source', params=dict(project_id=pid, version_id=vid)).json()['model']
            assert current == preview.json()['program']
            read = MCPToolAdapter(build_default_tool_runtime(), SessionToolContextProvider(workspace, pid, vid)).call_tool(
                'read_sfc_project', {}, 'q-sfc-read')
            assert not read.is_error and read.structured_content['data']['model'] == technical_value(current)
        downloaded = client.get(f'/api/projects/{pid}/versions/{vid}/artifacts/gxw?download=true')
        assert downloaded.status_code == 200 and downloaded.content != raw
        again = client.post('/api/gxw/import', headers=headers, json=dict(request_id='q-sfc-reimport',
            data_base64=base64.b64encode(downloaded.content).decode(), filename='q-sfc-edited.gxw'))
        assert again.status_code == 201, again.text
        reopened = client.get('/api/sfc/source', params=dict(project_id=again.json()['project_id'],
            version_id=again.json()['version_id']))
        assert reopened.status_code == 200 and reopened.json()['model'] == current


@pytest.mark.private_materials
@pytest.mark.parametrize('menu', ['FX3G/FX3GC', 'FX0S/FX0'])
def test_sfc_fx_measured_edit_profile_reaches_shared_preview_and_candidate(tmp_path, monkeypatch, menu):
    from zipfile import ZipFile
    import gxworks2.workspace_adapter as adapter
    from gxw.native_write import native_source_plan, verify_native_save, _native_sfc_graph_output
    from gxw.project_writer import prepare_sfc_project_write
    from gxw.sfc_pou import read_sfc_project_context
    from research.freeze_gxw_sfc_fx_edits import ARCHIVE, EDITS
    with ZipFile(ARCHIVE) as archive:
        prefix = 'shared-complete-' + menu.replace('/', '_') + '/'
        files = {name.removeprefix(prefix): archive.read(name) for name in archive.namelist() if name.startswith(prefix)}
    raw = files['input.gxw']; calls = []; save_number = iter((2, 3))
    def read(_self, current, program_name=None, *, timeout=None):
        assert current == raw and timeout is None
        context = read_sfc_project_context(raw)
        prepared = prepare_sfc_project_write(raw, context.program_name, context.source, {})
        body = files['native-01-read_sfc_graph/sfc-graph-after.bin']
        _, graph = _native_sfc_graph_output(prepared, {**native_source_plan(prepared), 'graph_edits': []}, body,
            load_frozen_native_json(files['native-01-read_sfc_graph/observation.json']))
        graph.update(logical_name=context.program_name, source_body_hex=body.hex()); calls.append('read')
        return graph
    def save(_self, prepared, *, timeout=None, graph_edits=None):
        prefix = f'native-{next(save_number):02d}-save_source/'
        assert graph_edits == EDITS and prepared.baseline == raw and timeout is None
        assert native_source_plan(prepared, graph_edits=graph_edits) == native_request_semantics(json.loads(files[prefix + 'request.json'])['source'])
        calls.append('save')
        return verify_native_save(prepared, files[prefix + 'candidate.gxw'], load_frozen_native_json(files[prefix + 'observation.json']),
            graph_edits=graph_edits, graph_body=files[prefix + 'sfc-graph-after.bin'])
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'read_sfc_graph', read)
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'save', save)
    # Replay the two independent native saves separately from offline Web edits.
    context = read_sfc_project_context(raw)
    prepared = prepare_sfc_project_write(raw, context.program_name, context.source, {})
    for _ in range(2):
        measured = save(None, prepared, graph_edits=EDITS)
        assert _sfc_source_model(read_sfc_project_context(measured.data).object_model()) == _sfc_source_model(
            _recorded_sfc_model(json.loads(files['current.json'])['model']))
    assert calls == ['save', 'save']
    calls.clear()
    with TestClient(_app(tmp_path / 'workspace', tmp_path / 'state'), base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post('/api/projects', headers=headers, json=dict(name='FX references', plc_model=menu, target_mode='ladder')).json()['id']
        imported = client.post('/api/sfc/proposals', headers=headers, json=dict(operation='import', project_id=pid,
            request_id='fx-import', data_base64=base64.b64encode(raw).decode()))
        assert imported.status_code == 201
        base = imported.json()['result']['version_id']
        before = client.get('/api/sfc/source', headers=headers, params=dict(project_id=pid, version_id=base, native=True))
        assert before.json()['model']['graph']['edit_profile'] == 'fx-references'
        command = dict(project_id=pid, version_id=base, graph_edits=EDITS)
        preview = client.post('/api/sfc/preview', headers=headers, json=command)
        assert preview.status_code == 200, preview.text
        proposal = client.post('/api/sfc/proposals', headers=headers, json={**command, 'operation': 'edit', 'request_id': 'fx-edit'})
        assert proposal.status_code == 201, proposal.text
        current = client.get('/api/sfc/source', headers=headers,
            params=dict(project_id=pid, version_id=proposal.json()['result']['version_id'])).json()['model']
        assert current == preview.json()['program']
        assert _sfc_source_model(current) == _sfc_source_model(
            _recorded_sfc_model(json.loads(files['current.json'])['model']))
        assert current['graph']['position_resolution'] == 'not-established'
        assert [edge['target'] for edge in current['graph']['source_graph']['edges']
                if edge['kind'] == 'jump'] == ['step:1']
    assert calls == ['read']


@pytest.mark.private_materials
def test_sfc_ql_web_and_mcp_swaps_publish_the_saved_cold_grid(tmp_path, monkeypatch):
    from zipfile import ZipFile
    import gxworks2.workspace_adapter as adapter
    from gxw.native_write import native_source_plan, verify_native_save
    from research.freeze_gxw_sfc_ql_rebuild import ARCHIVE, cold_graph
    from agent_runtime.runtime import build_default_tool_runtime
    from integrations.mcp.context_provider import SessionToolContextProvider
    from integrations.mcp.tool_adapter import MCPToolAdapter
    with ZipFile(ARCHIVE) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()
                   if name.startswith(('shared-complete-Q00J/', 'mcp-candidate-Q00J/'))}
    root = 'shared-complete-Q00J'
    raw = entries[root + '/input.gxw']
    reads = iter([root + f'/native-{number:02d}-read_sfc_graph' for number in (1, 3, 5)]
                 + ['mcp-candidate-Q00J/native-02-read_sfc_graph'])
    saves = iter([root + f'/native-{number:02d}-save_source' for number in (2, 4)]
                 + ['mcp-candidate-Q00J/native-01-save_source'])
    calls = []
    def read(_self, current, program_name=None, *, timeout=None):
        prefix = next(reads)
        observed_raw, _context, graph = cold_graph(entries, prefix)
        assert current == observed_raw and timeout is None
        calls.append('cold-read')
        return graph
    def save(_self, prepared, *, timeout=None, graph_edits=None):
        prefix = next(saves)
        assert prepared.baseline == entries[prefix + '/input.gxw'] and timeout is None
        assert native_source_plan(prepared, graph_edits=graph_edits) == native_request_semantics(json.loads(entries[prefix + '/request.json'])['source'])
        calls.append('save')
        return verify_native_save(prepared, entries[prefix + '/candidate.gxw'], load_frozen_native_json(entries[prefix + '/observation.json']),
            graph_edits=graph_edits, graph_body=entries[prefix + '/sfc-graph-after.bin'])
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'read_sfc_graph', read)
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'save', save)
    workspace = tmp_path / 'workspace'
    app = _app(workspace, tmp_path / 'state')
    edit = dict(kind='swap_steps', left_step_reference=1, right_step_reference=2)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post('/api/projects', headers=headers,
            json=dict(name='Q/L graph swap', plc_model='Q00J', target_mode='ladder')).json()['id']
        imported = client.post('/api/sfc/proposals', headers=headers, json=dict(operation='import', project_id=pid,
            request_id='import-rebuild', data_base64=base64.b64encode(raw).decode()))
        assert imported.status_code == 201
        base = imported.json()['result']['version_id']
        command = dict(project_id=pid, version_id=base, graph_edits=[edit])
        initial_preview = client.post('/api/sfc/preview', headers=headers, json=command)
        assert initial_preview.status_code == 200, initial_preview.text
        assert initial_preview.json()['program']['graph']['position_resolution'] == 'not-established'
        assert not calls
        assert client.get('/api/sfc/source', headers=headers,
            params=dict(project_id=pid, version_id=base, native=True)).status_code == 200
        invalid = {**command, 'graph_edits': [{**edit, 'left_step_reference': True}]}
        assert client.post('/api/sfc/preview', headers=headers, json=invalid).status_code == 422
        assert calls == ['cold-read']
        preview = client.post('/api/sfc/preview', headers=headers, json=command)
        assert preview.status_code == 200, preview.text
        proposal = client.post('/api/sfc/proposals', headers=headers,
            json={**command, 'operation': 'edit', 'request_id': 'swap-rebuild'})
        assert proposal.status_code == 201, proposal.text
        vid = proposal.json()['result']['version_id']
        current = client.get('/api/sfc/source', headers=headers,
            params=dict(project_id=pid, version_id=vid)).json()['model']
        assert current == preview.json()['program']
        assert _sfc_source_model(current) == _sfc_source_model(
            _recorded_sfc_model(json.loads(entries[root + '/current.json'])['model']))
        assert current['graph']['position_resolution'] == 'not-established'
        assert current['graph']['edit_profile'] == 'q-l-symbols'
        assert [step['step_reference'] for step in current['graph']['source_graph']['steps']] == [0, 2, 1, 3, 4, 5]
    transport = MCPToolAdapter(build_default_tool_runtime(), SessionToolContextProvider(workspace, pid, vid))
    candidate = transport.call_tool('create_sfc_candidate', dict(operation='edit', graph_edits=[edit]), 'swap-back')
    assert not candidate.is_error
    assert _sfc_source_model(candidate.structured_content['data']['model']) == _sfc_source_model(
        _recorded_sfc_model(json.loads(entries['mcp-candidate-Q00J/model.json'])))
    assert candidate.structured_content['data']['requires_confirmation']
    assert calls == ['cold-read']


@pytest.mark.parametrize('cpu', ['FX5U', 'Q2AS', 'FX3UC', 'LJ72GF15-T2', 'QJ72LP25/QJ72BR15(RemoteI/O)'])
def test_sfc_native_graph_reader_does_not_infer_unmeasured_cpu_aliases_or_series(cpu):
    from gxw.sfc_pou import native_sfc_graph_profile
    assert native_sfc_graph_profile(cpu) is None


@pytest.mark.private_materials
@settings(max_examples=24, deadline=None, derandomize=True)
@given(menu_index=st.integers(0, 56), byte_index=st.integers(0, 26), mask=st.integers(1, 255))
def test_sfc_menu_current_check_does_not_survive_one_changed_native_child_read(menu_index, byte_index, mask):
    from gxw.native_diagnostics import project_native_validation
    entries = sfc_cpu_menu_witness()
    row = json.loads(entries['menu-cases.json'])['cases'][menu_index]
    prefix = row['check'] + '/'
    observation = deepcopy(load_frozen_native_json(entries[prefix + 'observation.json']))
    snapshots = {name.removeprefix(prefix): raw for name, raw in entries.items()
                 if name.startswith(prefix) and name.endswith('.bin') and '/' not in name.removeprefix(prefix)}
    reads = [event for event in observation['validation']['events']
             if event['operation'] == 'NativeSfcChildRead' and event['stage'] == 'after-check']
    assert reads
    read = reads[0]
    native_body = bytearray(snapshots[read['file']])
    assert len(native_body) == 27
    native_body[byte_index] ^= mask
    snapshots[read['file']] = bytes(native_body)
    result = project_native_validation(entries[prefix + 'input.gxw'], observation, snapshots)
    # The original public report still passed; a changed current source getter
    # prevents that report from establishing a check of these source bytes.
    assert result['public_check'] == {'status': 'passed', 'completed': True}
    assert result['current_source_check'] == 'not_established'
    assert result['source_bodies']['status'] != 'current'


@lru_cache(maxsize=1)
def retained_sfc_diagnostic_witness():
    from zipfile import ZipFile
    from research.freeze_gxw_sfc_application_graph import ARCHIVE
    prefix = 'retained-diagnostic/native-02-validate_project/'
    with ZipFile(ARCHIVE) as archive:
        return {'raw': archive.read(prefix + 'input.gxw'),
                'observation': load_frozen_native_json(archive.read(prefix + 'observation.json')),
                'snapshots': {name.removeprefix(prefix): archive.read(name) for name in archive.namelist()
                              if name.startswith(prefix) and name.endswith('.bin')},
                'graph': json.loads(archive.read('retained-diagnostic/native-graph.json'))}


@pytest.mark.private_materials
def test_sfc_save_and_check_plans_use_the_paired_block_declaration_layout():
    import struct
    from gxw.declarations import serialize_declarations
    from gxw.lossless import _replace_token_program
    from gxw.native_diagnostics import native_validation_source_plan
    from gxw.native_write import native_source_plan
    from gxw.project_writer import prepare_sfc_project_write
    from gxw.sfc_pou import read_sfc_project_context

    raw = retained_sfc_diagnostic_witness()['raw']
    original = read_sfc_project_context(raw)
    labels = original.declarations['Block.Labels.lh']
    data = bytearray(labels.raw)
    # This is a source-layout control, not a native block renumber operation.
    struct.pack_into('<I', data, 90, 1)
    patched = _replace_token_program(raw, labels.logical_name, labels.raw, bytes(data)).data
    context = read_sfc_project_context(patched)
    selected = context.declarations[labels.logical_name]
    assert selected.owner_sfc_block_number == 1 and selected.rows == ()
    assert not context.issues and serialize_declarations(selected) == bytes(data)
    assert native_validation_source_plan(patched)['programs'][0]['name'] == 'Block'
    plan = native_source_plan(prepare_sfc_project_write(patched, context.program_name, context.source, {}))
    assert plan['program_name'] == 'Block' and plan['program_kind'] == 240
    assert plan['before_children'] == plan['after_children']


@pytest.mark.private_materials
@pytest.mark.parametrize('stale_graph', [False, True])
def test_sfc_native_name_normalization_keeps_shared_candidate_and_current_graph_binding(tmp_path, monkeypatch, stale_graph):
    from zipfile import ZipFile
    from research.freeze_gxw_sfc_application_graph import ARCHIVE
    from gxw.container_writer import replace_project_stream, validate_cfb_streams
    from gxw.project_metadata import current_rows
    from gxw.native_write import verify_native_save, native_source_plan, _native_sfc_graph_output
    from gxw.project_writer import prepare_sfc_project_write, ProjectWriteResult
    from gxw.sfc_pou import read_sfc_project_context
    from agent_runtime.runtime import build_default_tool_runtime
    from integrations.mcp.context_provider import SessionToolContextProvider
    from integrations.mcp.tool_adapter import MCPToolAdapter
    import gxworks2.workspace_adapter as adapter

    with ZipFile(ARCHIVE) as archive:
        raw = archive.read('retention-application/input.gxw')
        saved = archive.read('retention-application/candidate.gxw')
        observed = load_frozen_native_json(archive.read('retention-application/native-03-save_source/observation.json'))
        graph_body = archive.read('retention-application/native-01-read_sfc_graph/sfc-graph-after.bin')
        graph_observation = load_frozen_native_json(archive.read('retention-application/native-01-read_sfc_graph/observation.json'))
    context = read_sfc_project_context(raw)
    edits = [{'kind': 'zoom', 'name': '2dcf5e45d1e9449c9afb12a6e21d6bc6', 'records_hex': '032003049d0304'}]
    prepared = prepare_sfc_project_write(raw, context.program_name, context.source,
        {(edits[0]['kind'], edits[0]['name']): bytes.fromhex(edits[0]['records_hex'])})
    frozen = verify_native_save(prepared, saved, observed)
    xml = validate_cfb_streams(raw)['projectdatalist.xml']
    _, encoding = current_rows(xml, 'DSPROJECTDATA', 'D_Projectdata')
    localized = 'Block.程序.pou'
    changed, _ = replace_project_stream(raw, 'projectdatalist.xml',
        xml.decode(encoding).replace(context.program_name, localized).encode(encoding))
    graph_prepared = prepare_sfc_project_write(raw, context.program_name, context.source, {})
    _, graph = _native_sfc_graph_output(graph_prepared,
        {**native_source_plan(graph_prepared), 'graph_edits': []}, graph_body, graph_observation)
    graph.update(logical_name=localized, source_body_hex=graph_body.hex())
    assert read_sfc_project_context(changed).native_graph(graph) is not None
    if stale_graph:
        graph['source_body_hex'] = '00' + graph['source_body_hex'][2:]
    calls = []

    def save(_self, actual, *, timeout=None, graph_edits=None):
        assert actual.baseline == changed and list(actual.programs) == [localized]
        report = deepcopy(frozen.report)
        report['objects'][0]['object'] = localized
        report['objects'][0]['saved_object'] = context.program_name
        calls.append(localized)
        return ProjectWriteResult(saved, report)

    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'save', save)
    localized_context = read_sfc_project_context(changed)
    normalized = save(None, prepare_sfc_project_write(changed, localized, localized_context.source,
        {(edits[0]['kind'], edits[0]['name']): bytes.fromhex(edits[0]['records_hex'])}))
    assert normalized.saved_object_name(localized) == context.program_name
    calls.clear()
    app = _app(tmp_path / 'workspace', tmp_path / 'state')
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post('/api/projects', headers=headers, json={
            'name': 'SFC normalized source', 'plc_model': 'FX3U', 'target_mode': 'ladder'}).json()['id']
        imported = client.post('/api/sfc/proposals', headers=headers, json={'operation': 'import', 'project_id': pid,
            'request_id': 'localized-import', 'program': localized, 'data_base64': base64.b64encode(changed).decode()})
        assert imported.status_code == 201, imported.text
        base = imported.json()['result']['version_id']
        app.state.service.sfc._graph_reads[(pid, base, localized)] = graph
        command = {'project_id': pid, 'version_id': base, 'program': localized, 'child_edits': edits}
        preview = client.post('/api/sfc/preview', headers=headers, json=command)
        assert preview.status_code == 200, preview.text
        proposal = client.post('/api/sfc/proposals', headers=headers,
            json={**command, 'operation': 'edit', 'request_id': 'normalized-edit'})
        assert proposal.status_code == 201, proposal.text
        vid = proposal.json()['result']['version_id']
        current = client.get('/api/sfc/source', headers=headers, params={'project_id': pid, 'version_id': vid})
        assert current.status_code == 200 and current.json()['model'] == preview.json()['program']
        assert current.json()['model']['program'] == localized
        assert current.json()['model']['graph']['position_resolution'] == ('not-established' if stale_graph else 'native-source-bound')
        assert app.state.service.projects.artifact(pid, base, 'gxw').read_bytes() == changed
        mcp = MCPToolAdapter(build_default_tool_runtime(), SessionToolContextProvider(tmp_path / 'workspace', pid, vid))
        read = mcp.call_tool('read_sfc_project', {}, 'normalized-source')
        assert not read.is_error and read.structured_content['data']['model'] == current.json()['model']
    cold = _app(tmp_path / 'workspace', tmp_path / 'cold-state')
    with TestClient(cold, base_url=ORIGIN) as client:
        reread = client.get('/api/sfc/source', headers={"Origin": ORIGIN}, params={'project_id': pid, 'version_id': vid})
        assert reread.status_code == 200 and reread.json()['model'] == current.json()['model']
    assert not calls


@pytest.mark.private_materials
@pytest.mark.parametrize('block,report_block', [(0, 0), (1, 1), (0, 1), (1, 0)])
def test_sfc_instruction_report_requires_current_checker_provenance(block, report_block):
    import struct
    from gxw.lossless import _replace_token_program
    from gxw.native_diagnostics import (_native_validation_sources, project_native_validation,
                                       project_native_sfc_instruction_position)
    from gxw.sfc_pou import read_sfc_project_context

    witness = retained_sfc_diagnostic_witness()
    result = project_native_validation(witness['raw'], witness['observation'], witness['snapshots'])
    audit = next(row for row in result['diagnostic_projection']['source_audits']
                 if row['original_public_diagnostic']['code'] == 0x050c9319)
    context = read_sfc_project_context(witness['raw'])
    labels = context.declarations['Block.Labels.lh']
    data = bytearray(labels.raw); struct.pack_into('<I', data, 90, block)
    raw = _replace_token_program(witness['raw'], labels.logical_name, labels.raw, bytes(data)).data
    _, sources = _native_validation_sources(raw)
    # Exercise the report-to-source relation after source checking; this
    # synthetic metadata variant is not evidence of another native check.
    report = deepcopy(audit['original_public_diagnostic'])
    report['network'] = report_block
    report['name'] = {'text': report['name']}; report['instance'] = {'text': report['instance']}
    position = project_native_sfc_instruction_position(report, audit['native_source_projection'], sources,
        cpu='FX3U/FX3UC', native_version='1.635.0.1', current_check=True)
    assert position['status'] == 'unresolved'


@pytest.mark.private_materials
@pytest.mark.parametrize('damage', ['before-child', 'after-child', 'checked-child', 'graph', 'selection',
    'phase-order', 'changed-child-id', 'missing-getter', 'imported-source', 'old-check-input', 'unfinished-check'])
def test_sfc_referenced_diagnostic_requires_complete_current_phases_without_promoting_stored_source(damage):
    from gxw.native_diagnostics import project_native_validation, project_native_sfc_graph_diagnostics
    witness = retained_sfc_diagnostic_witness()
    observation, snapshots = deepcopy(witness['observation']), dict(witness['snapshots'])
    events = observation['validation']['events']
    if damage in ('before-child', 'after-child', 'checked-child'):
        stage = {'before-child': 'before-build', 'after-child': 'after-build', 'checked-child': 'after-check'}[damage]
        event = next(row for row in events if row['operation'] == 'NativeSfcChildRead' and row['stage'] == stage)
        snapshots[event['file']] = snapshots[event['file']][:-1] + b'\xff'
    elif damage == 'graph':
        event = next(row for row in events if row['operation'] == 'NativeBodyRead' and row['stage'] == 'before-build')
        snapshots[event['file']] = snapshots[event['file']][:-1] + b'\xff'
    elif damage == 'selection':
        event = next(row for row in events if row['operation'] == 'NativeBodySelection' and row['stage'] == 'before-build')
        events.append(deepcopy(event))
    elif damage == 'phase-order':
        event = next(row for row in events if row['operation'] == 'NativeSfcChildRead' and row['stage'] == 'before-build')
        events.remove(event); events.append(event)
    elif damage == 'changed-child-id':
        event = next(row for row in events if row['operation'] == 'NativeSfcChildRead' and row['stage'] == 'before-build')
        event['identity']['id'][11] ^= 1
    elif damage == 'missing-getter':
        event = next(row for row in events if row['operation'] == 'NativeSfcChildRead' and row['stage'] == 'after-build')
        events.remove(event)
    elif damage == 'imported-source':
        snapshots.pop('imported-hdb.bin')
    elif damage == 'old-check-input':
        event = next(row for row in events if row['operation'] == 'OwnedCheckInput')
        name = event['rows'][0]['file']; snapshots[name] = snapshots[name][:-1] + b'\xff'
    else:
        event = next(row for row in events if row['operation'] == 'ProgramCheckOriginalProgress' and row.get('percent') == 100)
        event['percent'] = 99
        events[:] = [row for row in events if row['operation'] != 'ProgramCheckTargetOutcome']
    result = project_native_validation(witness['raw'], observation, snapshots)
    assert result['current_source_check'] == 'not_established'
    assert result['referenced_sfc_check']['status'] == 'unresolved'
    mapped = project_native_sfc_graph_diagnostics(witness['raw'], result, witness['graph'])
    assert all(row['graph_projection']['status'] != 'uniquely_correlated'
               for row in mapped['diagnostic_projection']['source_diagnostics'])


@pytest.mark.private_materials
@settings(max_examples=24, deadline=None, derandomize=True)
@given(st.permutations(range(4)), st.sampled_from(('before-build', 'after-build', 'after-check')))
def test_sfc_archived_read_order_cannot_restore_retired_checker_provenance(order, stage):
    from gxw.native_diagnostics import project_native_validation, project_native_sfc_graph_diagnostics
    witness = retained_sfc_diagnostic_witness(); observation = deepcopy(witness['observation'])
    events = observation['validation']['events']
    positions = [i for i, row in enumerate(events) if row['operation'] == 'NativeSfcChildRead' and row['stage'] == stage]
    original = [events[i] for i in positions]
    for position, index in zip(positions, order): events[position] = original[index]
    result = project_native_validation(witness['raw'], observation, witness['snapshots'])
    assert result['referenced_sfc_check']['status'] == 'unresolved'
    assert result['current_source_check'] == 'not_established'
    assert result['public_check'] == {'status': 'rejected', 'completed': True}
    assert result['diagnostic_projection']['public_diagnostics']
    mapped = project_native_sfc_graph_diagnostics(witness['raw'], result, witness['graph'])
    assert all(row.get('graph_projection', {}).get('status') != 'uniquely_correlated'
               for row in mapped['diagnostic_projection']['source_diagnostics'])



@pytest.mark.private_materials
@pytest.mark.parametrize('case,acceptance,public', [
    ('linear-native-compile', 'rejected', 'not_requested'),
    ('step10-native-compile', 'accepted', 'passed'),
])
def test_sfc_compiler_result_does_not_promote_incomplete_child_source_selection(case, acceptance, public):
    from zipfile import ZipFile
    from research.freeze_gxw_sfc_application_graph import ARCHIVE
    from gxw.native_diagnostics import project_native_validation
    from gxw.sfc_pou import read_sfc_project_context

    prefix = 'binding-loader/' + case + '/'
    with ZipFile(ARCHIVE) as archive:
        raw = archive.read(prefix + 'input.gxw')
        observed = load_frozen_native_json(archive.read(prefix + 'observation.json'))
        snapshots = {name.removeprefix(prefix): archive.read(name) for name in archive.namelist()
                     if name.startswith(prefix) and name.endswith('.bin')}
    assert not read_sfc_project_context(raw).object_model()['issues']
    result = project_native_validation(raw, observed, snapshots)
    assert result['compilation']['acceptance'] == acceptance
    assert result['public_check'] == {'status': public, 'completed': public == 'passed'}
    assert result['current_source_check'] == 'not_established'
    assert result['compilation']['source_context']['status'] == 'unresolved'
    assert not result['compilation']['source_context']['public_check_promoted']
    assert result['diagnostic_projection']['source_diagnostics'] == []
    if public == 'passed':
        assert result['published_resources']['correspondence'] == 'current'
        assert result['owned_check_inputs']['correspondence'] == 'unresolved'


@pytest.mark.private_materials
@settings(max_examples=24, derandomize=True, deadline=None)
@given(st.integers(0, 4), st.integers(1, 4))
def test_sfc_child_edit_sequences_keep_retained_action_identity_bound_to_the_current_source(index, copies):
    from zipfile import ZipFile
    from research.freeze_gxw_sfc_application_graph import ARCHIVE
    from gxw.sfc_pou import read_sfc_project_context
    from gxw.project_writer import prepare_sfc_project_write
    from gxw.native_write import native_source_plan

    with ZipFile(ARCHIVE) as archive:
        raw = archive.read('retention-application/input.gxw')
    context = read_sfc_project_context(raw)
    child = context.source.layout['children'][index]
    original = bytes.fromhex(child['token_hex'])
    prepared = prepare_sfc_project_write(raw, context.program_name, context.source,
                                       {(child['kind'], child['name']): original * copies})
    plan = native_source_plan(prepared)
    assert plan['retained_actions'] == [{'number': 20, 'action_name': 'ee392677d964411bbffe7ba92abb2d2f',
                                        'zoom_name': '5d05d0bb1e5c42ca9581959ed41b38e6'}]
    before = {(row['type'], row['name']): base64.b64decode(row['body']) for row in plan['before_children']}
    after = {(row['type'], row['name']): base64.b64decode(row['body']) for row in plan['after_children']}
    assert before.keys() == after.keys() and len(before) == 5
    for key in before:
        if key == (68 if child['kind'] == 'zoom' else 66, child['name']):
            assert after[key][20:] == original * copies
        else:
            assert after[key] == before[key]


@pytest.mark.private_materials
@settings(max_examples=24, derandomize=True, deadline=None)
@given(st.permutations(range(4)), st.sets(st.integers(0, 3)),
       st.sampled_from(('before-build', 'after-build', 'after-check')))
def test_sfc_partial_source_witness_order_and_loss_cannot_hide_missing_children(order, removed, stage):
    from zipfile import ZipFile
    from research.freeze_gxw_sfc_application_graph import ARCHIVE
    from gxw.native_diagnostics import bind_native_sfc_child_snapshots
    from gxw.sfc_pou import read_sfc_project_context

    prefix = 'source-scope/linear-step10/'
    with ZipFile(ARCHIVE) as archive:
        raw = archive.read(prefix + 'input.gxw')
        observation = load_frozen_native_json(archive.read(prefix + 'observation.json'))
        snapshots = {name.removeprefix(prefix): archive.read(name) for name in archive.namelist()
                     if name.startswith(prefix) and name.endswith('.bin')}
    native = [row for row in observation['validation']['events']
              if row['operation'] == 'NativeSfcChildRead' and row['stage'] == stage]
    assert len(native) == 4
    selected = [native[index] for index in order if index not in removed]
    result = bind_native_sfc_child_snapshots(read_sfc_project_context(raw).source.raw,
        owner_id=native[0]['parent'], stage=stage, reads=selected, snapshots=snapshots)
    assert result['status'] == 'unresolved'
    assert len(result['children']) == 4 - len(removed)
    assert all(row['role'] == 'referenced' and row['status'] == 'current' for row in result['children'])
    # Frozen native reads cover four referenced sources; action 20 is retained only.
    assert sum(row['role'] == 'referenced' for row in result['missing']) == len(removed)
    assert sum(row['role'] == 'retained' for row in result['missing']) == 1
    assert not result['source_scope']['native_check_promoted']


@pytest.mark.private_materials
@pytest.mark.parametrize('damage', ['unknown-graph', 'unbound-action', 'unbound-transition'])
def test_sfc_unresolved_reference_inventory_does_not_classify_children_as_unused(damage):
    import struct
    from zipfile import ZipFile
    from research.freeze_gxw_sfc_application_graph import ARCHIVE
    from gxw.native_diagnostics import sfc_child_source_scope
    from gxw.sfc_pou import read_sfc_project_context

    with ZipFile(ARCHIVE) as archive:
        source = read_sfc_project_context(archive.read('source-scope/linear-step10/input.gxw')).source
    raw = bytearray(source.raw)
    if damage == 'unknown-graph':
        raw[source.layout['graph']['code_offset'] + 1] = 0x7f
    elif damage == 'unbound-action':
        struct.pack_into('<I', raw, source.layout['actions'][1]['number_offset'], 11)
    else:
        transition = next(row for row in source.layout['children'] if row['kind'] == 'transition')
        # In this frozen frame, number and storage flag precede the body size.
        number_offset = transition['size_offset'] - 8
        assert struct.unpack_from('<I', raw, number_offset)[0] == transition['number']
        struct.pack_into('<I', raw, number_offset, 11)
    result = sfc_child_source_scope(bytes(raw))
    assert result['status'] == 'unresolved' and result['children'] == []


@pytest.mark.private_materials
@pytest.mark.parametrize('case', ['baseline', 'jump-closure'])
def test_sfc_graph_web_preview_and_mcp_candidate_use_the_shared_current_source(tmp_path, monkeypatch, case):
    import zipfile
    import gxworks2.workspace_adapter as adapter
    from gxw.native_write import native_source_plan, verify_native_save, _native_sfc_graph_output
    from gxw.project_writer import prepare_sfc_project_write
    from gxw.sfc_pou import read_sfc_project_context
    from research.freeze_gxw_sfc_application_graph import ARCHIVE, EDITS as ACTION_EDITS
    from agent_runtime.runtime import build_default_tool_runtime
    from integrations.mcp.context_provider import SessionToolContextProvider
    from integrations.mcp.tool_adapter import MCPToolAdapter
    prefix = 'jump-edits/jump-closure/' if case == 'jump-closure' else 'baseline/'
    EDITS = ([dict(kind='jump', x=0, y=6, before_step_reference=0, target_step_reference=1)] + ACTION_EDITS
             if case == 'jump-closure' else ACTION_EDITS)
    with zipfile.ZipFile(ARCHIVE) as z:
        files = {name.removeprefix(prefix): z.read(name) for name in z.namelist() if name.startswith(prefix)}
    raw = files['input.gxw']; calls = []
    def save(_self, prepared, *, timeout=None, graph_edits=None):
        assert prepared.baseline == raw and graph_edits == EDITS and timeout is None
        prefix = 'save-save_source/'
        assert native_source_plan(prepared, graph_edits=graph_edits) == native_request_semantics(
            json.loads(files[prefix+'request.json'])['source'])
        calls.append('save')
        return verify_native_save(prepared, files[prefix+'candidate.gxw'], load_frozen_native_json(files[prefix+'observation.json']),
            graph_edits=graph_edits, graph_body=files[prefix+'sfc-graph-after.bin'])
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'save', save)
    context = read_sfc_project_context(raw)
    prepared = prepare_sfc_project_write(raw, context.program_name, context.source, {})
    measured = save(None, prepared, graph_edits=EDITS)
    measured_model = read_sfc_project_context(measured.data).object_model()
    calls.clear()
    def read_graph(_self, current, program_name=None, *, timeout=None):
        assert current == raw and timeout is None and case == 'jump-closure'
        prefix = 'read-read_sfc_graph/'
        assert files[prefix + 'input.gxw'] == raw
        body = files[prefix + 'sfc-graph-after.bin']
        _, graph = _native_sfc_graph_output(prepared, {**native_source_plan(prepared), 'graph_edits': []},
            body, load_frozen_native_json(files[prefix + 'observation.json']))
        graph.update(logical_name=context.program_name, source_body_hex=body.hex())
        calls.append('read')
        return graph
    monkeypatch.setattr(adapter.NativeWorkspaceSourceSave, 'read_sfc_graph', read_graph)
    app = _app(tmp_path/'sfc-workspace', tmp_path/'sfc-state')
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        pid = client.post('/api/projects', headers=headers, json={'name':'SFC graph', 'target_mode':'ladder'}).json()['id']
        imported = client.post('/api/sfc/proposals', headers=headers, json=dict(operation='import',project_id=pid,request_id='sfc-import',data_base64=base64.b64encode(raw).decode()))
        assert imported.status_code == 201
        base = imported.json()['result']['version_id']
        command = dict(project_id=pid,version_id=base,graph_edits=EDITS)
        for invalid in [True,1.5,-1,65536]:
            rejected = client.post('/api/sfc/preview', headers=headers, json={**command,'graph_edits':[dict(step_reference=invalid,action_number=10)]})
            assert rejected.status_code == 422
            rejected_jump = client.post('/api/sfc/preview', headers=headers, json={**command, 'graph_edits':[
                dict(kind='jump', x=0, y=6, before_step_reference=0, target_step_reference=invalid)]})
            assert rejected_jump.status_code == 422
        assert not calls
        if case == 'jump-closure':
            # Coordinate edits require the original getter's current grid.
            assert client.post('/api/sfc/preview', headers=headers, json=command).status_code == 400
            graph = client.get('/api/sfc/source', headers=headers,
                params=dict(project_id=pid, version_id=base, native=True))
            assert graph.status_code == 200, graph.text
            from application.projects import ProjectError
            stored = SessionToolContextProvider(tmp_path/'sfc-workspace', pid, base).get_context().sfc_graph
            assert stored is not None
            stale = deepcopy(stored)
            stale['source_body_hex'] = '00' + stale['source_body_hex'][2:]
            with pytest.raises(ProjectError, match='does not match'):
                app.state.service.projects.record_sfc_graph(pid, base, context.program_name, stale)
            assert app.state.service.projects.artifact(pid, base, 'gxw').read_bytes() == raw
        preview = client.post('/api/sfc/preview',headers=headers,json=command)
        assert preview.status_code == 200, preview.text
        saved = client.post('/api/sfc/proposals',headers=headers,json={**command,'operation':'edit','request_id':'sfc-graph'})
        assert saved.status_code == 201, saved.text
        version = saved.json()['result']['version_id']
        current = client.get('/api/sfc/source',params={'project_id':pid,'version_id':version}).json()['model']
        assert current == preview.json()['program']
        assert current['graph']['position_resolution'] == 'not-established'
        assert _sfc_source_model(current) == _sfc_source_model(measured_model)
        assert SessionToolContextProvider(tmp_path/'sfc-workspace', pid, version).get_context().sfc_graph is None
        if case == 'jump-closure':
            assert [edge['target'] for edge in current['graph']['source_graph']['edges']
                    if edge['kind'] == 'jump'] == ['step:1']
        assert calls == (['read'] if case == 'jump-closure' else [])
        transport = MCPToolAdapter(build_default_tool_runtime(),SessionToolContextProvider(tmp_path/'sfc-workspace',pid,version))
        read = transport.call_tool('read_sfc_project',{},'read-current')
        assert not read.is_error and read.structured_content['data']['model'] == current
        proposed = MCPToolAdapter(build_default_tool_runtime(),SessionToolContextProvider(tmp_path/'sfc-workspace',pid,base)).call_tool(
            'create_sfc_candidate',{'operation':'edit','graph_edits':EDITS},'graph-candidate')
        assert not proposed.is_error and proposed.structured_content['data']['model'] == current
        assert calls == (['read'] if case == 'jump-closure' else [])


@pytest.mark.private_materials
def test_sfc_checked_graph_cell_is_shared_by_application_and_mcp(tmp_path, monkeypatch, fake_validation_provider):
    import zipfile
    from research.freeze_gxw_sfc_application_graph import ARCHIVE
    from application.native_validation import validate_native_snapshot
    from agent_runtime.plc_tools import build_tool_context
    from agent_runtime.runtime import build_default_tool_runtime
    from integrations.mcp.tool_adapter import MCPToolAdapter
    import gxworks2.workspace_adapter as adapter
    import application.execution as execution
    with zipfile.ZipFile(ARCHIVE) as z:
        raw = z.read('action-error/candidate.gxw')
        check = json.loads(z.read('action-error/check.json'))['data']['data']
        name = next(n for n in z.namelist() if n.startswith('action-error/workspace/') and n.endswith('v0002/write_report.json'))
        geometry = json.loads(z.read(name))['sfc_graph']
    calls = []
    def validate(_self, data, *, timeout=None):
        assert data == raw and timeout is None
        calls.append('check'); return deepcopy(check)
    monkeypatch.setattr(adapter.NativeWorkspaceValidation, 'validate', validate)
    resource_lock = execution.DesktopResourceLock
    monkeypatch.setattr(execution, 'DesktopResourceLock', lambda: resource_lock(tmp_path/'native.lock'))
    web = validate_native_snapshot(raw,project_id='sfc-test',version_id='v0002',program='Block.Program.pou',
                                   target_mode='sfc',expected_cpu='FX3U/FX3UC',sfc_graph=geometry)
    context = build_tool_context({'id':'sfc-test','plc_model':'FX3U/FX3UC'},
        version={'id':'v0002','target_mode':'sfc','program_name':'Block.Program.pou'},native_snapshot=raw,sfc_graph=geometry)
    class Provider:
        def get_context(self): return context
    result = MCPToolAdapter(build_default_tool_runtime(),Provider()).call_tool('validate_project',{'native':True},'sfc-graph-check')
    assert not result.is_error and result.structured_content['data'] == web
    row, = web['diagnostic_projection']['source_diagnostics']
    assert row['graph_projection']['cell']['id'] == 'cell:1:3'
    assert row['source_projection']['native_location_query']['code'] == 0x2d010025
    assert web['public_check'] == {'status':'rejected','completed':True} and calls == ['check','check']


@pytest.mark.private_materials
def test_sfc_agent_import_uses_the_shared_candidate_transaction(service):
    from tests.test_gxw_lossless import sfc_object_edit_witness
    raw = sfc_object_edit_witness()['shared-save/input.gxw']
    project = service.create_project(name='SFC Agent import', target_mode='ladder')
    command = {'project_id': project['id'], 'name': 'create_sfc_candidate', 'call_id': 'sfc-candidate',
               'arguments': {'operation': 'import', 'data_base64': base64.b64encode(raw).decode()}}
    response = service.agent_call(command)
    assert not response['is_error'], response
    vid = accept(service, service.proposals.get(response['proposal_id']))
    assert service.projects.raw_version(project['id'], vid)['target_mode'] == 'sfc'
    assert service.projects.artifact(project['id'], vid, 'gxw').read_bytes() == raw
    assert service.agent_call(command) == response and len(service.projects.raw_project(project['id'])['versions']) == 1
    assert service.mcp_activity(project['id'])['candidate_proposal_id'] == response['proposal_id']


# Original L02 simple/non-label source from the version-bound CSV import.
# Independent GX CSV readback: LD M0; MOV K5 D100; END. Header/trailer kept.
L02_SIMPLE_SOURCE = bytes.fromhex(
    '01000000000001000000000001000a00000000000200000001000000010000000000'
    'ea070a0002000d0006003a003100000000000000012b0000002b00000001000000'
    '0c00000000000000ffffffff03000304900004054c02000504e8050404a86404033403'
    '000000000000000000000000000000000000000000000000')

# Original 1.635.0.1 simple/non-label source bodies after CSV readback.
# Independent listings: FX1S LD M0 / OUT M8028; Q03UDE and L26-BT
# LD M0 / AND status / ANI M1 / OUT M20. Each listing ends with END.
MODEL_DIFFERENCE_SIMPLE_SOURCES = [
    ('FX1S','M8028',
     '01000000000001000000000001000a00000000000200000001000000010000000000'
     'ea070a0002000d00080000002800000000000000012700000027000000010000000c'
     '00000000000000ffffffff030003049000040420020405905c1f05033403000000000000000000000000000000000000000000000000'),
    ('Q03UDE','SD1282.0',
     '01000000000001000000000001000a00000000000200000001000000010000000000'
     'ea070a0002000d00080009000d00000000000000013800000038000000010000000c'
     '00000000000000ffffffff03000304900004030c0304f2000405a9020505030d030490010403200304901404033403000000000000000000000000000000000000000000000000'),
    ('L26-BT','SB0041',
     '01000000000001000000000001000a00000000000200000001000000010000000000'
     'ea070a0002000d0008000b001100000000000000013300000033000000010000000c'
     '00000000000000ffffffff03000304900004030c0304a14104030d030490010403200304901404033403000000000000000000000000000000000000000000000000'),
]


@pytest.mark.parametrize('cpu,device,source_hex',MODEL_DIFFERENCE_SIMPLE_SOURCES)
@pytest.mark.parametrize('damage',[None,'device','cpu'])
def test_native_difference_witness_binds_exact_cpu_and_special_address(monkeypatch,cpu,device,source_hex,damage, fake_validation_provider):
    from agent_runtime.plc_tools import build_tool_context, build_default_tool_registry
    from plc.ir import build_plc_ir
    from tests.test_simulator_verification import _bounded_ladder
    import gxw.native_diagnostics as diagnostics
    import gxw.diagnostic_sources as source_owner
    import gxworks2.workspace_adapter as adapter
    chosen={'M8028':'M8029','SD1282.0':'SD1282.1','SB0041':'SB0042'}[device] if damage=='device' else device
    ladder=(_bounded_ladder((['NO M0'],['COIL '+chosen])) if cpu=='FX1S' else
            _bounded_ladder((['NO M0','NO '+chosen,'NC M1'],['COIL M20'])))
    selected={'FX1S':'FX1N','Q03UDE':'Q03UDV','L26-BT':'L02'}[cpu] if damage=='cpu' else cpu
    program=build_plc_ir(ladder,plc_model=selected)
    source={'name':'MAIN','logical_name':'MAIN.Program.pou','program_kind':1,'raw':bytes.fromhex(source_hex)}
    monkeypatch.setattr(source_owner,'_native_validation_sources',lambda _:({'cpu':cpu,'codepage':936,'text_encoding':'gb18030'},[source]))
    monkeypatch.setattr(source_owner,'_native_validation_library_sources',lambda _:[])
    calls=[]
    def validate(self,raw,**kwargs):
        calls.append(raw)
        return {'compilation':{'completed':True,'acceptance':'accepted'}}
    monkeypatch.setattr(adapter.NativeWorkspaceValidation,'validate',validate)
    context=build_tool_context({'id':'source-witness','plc_model':selected,'target_mode':'ladder'},
        version={'id':'v1','target_mode':'ladder','plc_model':selected,'program_name':'MAIN'},
        program_ir=program,native_snapshot=b'original-source-witness')
    result=build_default_tool_registry().call('validate_project',{'native':True},context)
    assert result['ok'] is (damage is None),result
    assert len(calls)==int(damage is None)
    if damage is None:
        assert result['data']['snapshot']['candidate_binding']['status']=='current'


@settings(max_examples=60, derandomize=True)
@given(m=st.integers(min_value=0, max_value=255), k=st.integers(min_value=0, max_value=255),
       d=st.integers(min_value=0, max_value=255))
def test_l02_lexical_subset_preserves_original_envelope_and_independent_operand_values(m,k,d):
    from gxw.token_listing import decode_token_listing
    raw = bytearray(L02_SIMPLE_SOURCE)
    # Native witness offsets; expected values do not come from a product writer.
    raw[84], raw[93], raw[97] = m,k,d
    listing = decode_token_listing(bytes(raw), profile='l02')
    assert listing.reconstruct() == bytes(raw)
    assert listing.instruction_ir() == [{'op':'LD','args':['M'+str(m)]},
        {'op':'MOV','args':['K'+str(k),'D'+str(d)]}, {'op':'END','args':[]}]


@pytest.mark.parametrize('cpu', ['L02','Q03UDV','FX1S','Q_UNKNOWN','LJ72MS15'])
def test_simple_ladder_native_plan_retains_real_body_and_requires_programmable_identity(monkeypatch,cpu):
    import gxw.native_diagnostics as diagnostics
    import gxw.diagnostic_sources as source_owner
    context = {'cpu':cpu,'codepage':936}
    source = {'name':'MAIN','logical_name':'MAIN.Program.pou','program_kind':1,'raw':L02_SIMPLE_SOURCE}
    monkeypatch.setattr(source_owner,'_native_validation_sources',lambda raw:(context,[source]))
    monkeypatch.setattr(source_owner,'_native_validation_library_sources',lambda raw:[])
    if cpu in {'Q_UNKNOWN','LJ72MS15'}:
        with pytest.raises(ValueError,match='known programmable native CPU identity'):
            diagnostics.native_validation_source_plan(b'snapshot')
    else:
        plan = diagnostics.native_validation_source_plan(b'snapshot')
        assert base64.b64decode(plan['programs'][0]['body']) == L02_SIMPLE_SOURCE[59:102]
        assert plan['programs'][0]['program_kind']==1


@pytest.mark.parametrize('language,library,expected', [(1, '', 'source-resolved'), (193, '', 'unresolved'),
    (True, '', 'unresolved'), (1, 'foreign', 'unresolved')])
def test_compiled_task_root_language_uses_its_actual_local_source(language, library, expected):
    from gxw.diagnostic_declarations import _native_task_source_bindings
    bodies = {'sources': [dict(pou='MAIN', status='current', body_id=[1] * 12)]}
    result = _native_task_source_bindings([dict(resource='MAIN', task='MAIN', programs=['MAIN'])],
        {'MAIN': L02_SIMPLE_SOURCE}, bodies, [], [dict(source='MAIN', instance='MAIN', resource='MAIN',
            task='MAIN', library=library, program_kind=language)], project_id=[2] * 12, native_version='1.635.0.1')
    assert result[0]['status'] == expected


@pytest.mark.private_materials
@pytest.mark.parametrize('cpu', [cpu for cpu in Q_CPUS if cpu not in PARAMETER_ONLY])
def test_q_candidate_binding_keeps_labels_titles_trailing_text_and_one_end(cpu):
    import struct
    from tests.test_gxw_offline_application import q_native_origin_projects
    from gxw.offline_project import read_offline_project, read_ordered_program, edit_ladder_project
    from gxw.project_writer import write_project_replacements
    from gxw.token_encoder import encode_text_record
    from gxw.token_pou import frame_token_pou
    from gxw.token_profiles import source_token_profile
    from gxw.diagnostic_sources import bind_native_ladder_candidate
    raw = q_native_origin_projects()[cpu]
    before = read_offline_project(raw)
    ordered = read_ordered_program(before)
    source_name = ordered['selected']['source_name']
    first = next(row for row in ordered['source_records'] if row.get('op') == 'LD')
    raw = edit_ladder_project(raw, source_name, [dict(operation='insert_before', record_index=first['record_index'],
        expected=dict(op=first['op'], args=first['args']), instructions=[
            dict(kind='statement', text='Circuit title'), dict(op='P10', args=[])])], save_policy='draft').data
    project = read_offline_project(raw)
    source = project.streams[source_name]
    frame = frame_token_pou(source)
    note = encode_text_record('note', 'Trailing text', profile=source_token_profile(cpu),
                              text_encoding=project.context['text_encoding'])
    changed = bytearray(source[:frame.body_end] + note + source[frame.body_end:])
    for offset in (frame.body_offset - 24, frame.body_offset - 20):
        struct.pack_into('<I', changed, offset, struct.unpack_from('<I', source, offset)[0] + len(note))
    saved = write_project_replacements(raw, {source_name: (project.mapping[source_name], source, bytes(changed))}).data
    current = read_ordered_program(read_offline_project(saved), source_name)
    assert current['coverage']['parse_status'] == 'complete'
    assert current['coverage']['unknown_instructions'] == []
    assert current['coverage']['semantic_status'] == 'unverified'
    binding = bind_native_ladder_candidate(saved, current['program_ir'], source_name)
    assert binding['cpu'] == cpu and binding['status'] == 'current'
    assert sum(row.get('op') == 'END' for row in binding['instructions']) == 1
    assert next(row for row in binding['instructions'] if row.get('kind') == 'label')['text'] == 'P10'
    first = next(row for row in current['source_records'] if row.get('op') == 'LD')
    edited = edit_ladder_project(saved, source_name, [dict(operation='replace', record_index=first['record_index'],
        expected=dict(op='LD', args=first['args']), instructions=[dict(op='LD', args=['M2'])])], save_policy='draft').data
    reread = read_ordered_program(read_offline_project(edited), source_name)
    assert reread['source_records'][-1]['text'] == 'Trailing text'
    assert next(row for row in reread['source_records'] if row.get('op') == 'LD')['args'] == ['M2']
    assert bind_native_ladder_candidate(edited, reread['program_ir'], source_name)['status'] == 'current'
    trailing = reread['source_records'][-1]
    with pytest.raises(ValueError, match='terminal END'):
        edit_ladder_project(edited, source_name, [dict(operation='insert_before', record_index=trailing['record_index'],
            expected=dict(kind=trailing['kind'], text=trailing['text']), instructions=[dict(op='NOP', args=[])])],
            save_policy='draft')
    tampered = deepcopy(current['program_ir'])
    label = next(row for network in tampered['networks'] for row in network['ladder']['ordered_instructions']
                 if row.get('kind') == 'label')
    label['text'] = 'P11'
    with pytest.raises(ValueError, match='instruction list differs'):
        bind_native_ladder_candidate(saved, tampered, source_name)


def native_body_envelope_cases():
    return json.loads(private_path('tests/fixtures/gxw_native_body_envelopes.json').read_text(encoding='utf-8'))


@pytest.mark.private_materials
@pytest.mark.parametrize('case', private_cases(lambda: native_body_envelope_cases()['cases']), ids=lambda case: case['id'])
def test_ladder_native_body_accepts_independent_source_tails_and_retains_the_self_sized_header(case):
    from zipfile import ZipFile
    from gxw.diagnostic_sources import _native_validation_source_body
    with ZipFile(private_path(native_body_envelope_cases()['archive'])) as archive:
        raw = archive.read(case['source_member'])
        expected = archive.read(case['body_member'])
    actual = _native_validation_source_body(raw)
    assert actual == expected
    assert len(actual) == case['body_bytes'] == int.from_bytes(actual[:4], 'little')
    assert raw[case['body_offset'] + len(actual):] == raw[-case['source_tail_bytes']:]
    assert actual[:20] == expected[:20] and len(actual) > 20


@pytest.mark.private_materials
@pytest.mark.parametrize('case', private_cases(lambda: native_body_envelope_cases()['cases']), ids=lambda case: case['id'])
@pytest.mark.parametrize('damage', ['tail', 'size', 'token'])
def test_ladder_native_body_still_rejects_malformed_source_boundaries(case, damage):
    from zipfile import ZipFile
    from gxw.diagnostic_sources import _native_validation_source_body
    from gxw.models import GXWFormatError
    with ZipFile(private_path(native_body_envelope_cases()['archive'])) as archive:
        raw = bytearray(archive.read(case['source_member']))
    if damage == 'tail':
        del raw[-5:]
    elif damage == 'size':
        raw[case['body_offset'] - 4] ^= 1
    else:
        raw[case['body_offset'] + 20] = 0
    with pytest.raises(GXWFormatError):
        _native_validation_source_body(bytes(raw))


@pytest.mark.private_materials
@pytest.mark.parametrize('language', ['st', 'fbd'])
def test_ladder_tail_support_does_not_relax_other_native_source_envelopes(language):
    from zipfile import ZipFile
    from gxw.diagnostic_sources import _native_validation_source_body
    from gxw.models import GXWFormatError
    from gxw.source_header import source_payload_offset
    if language == 'fbd':
        from gxw.object_model import read_project, default_baseline
        program, _, _ = read_project(default_baseline())
        raw = program.raw
    else:
        from gxw.offline_project import read_offline_project
        with ZipFile(private_path('research/' + 'evidence/gxw-offline-l-st-20261021.zip')) as archive:
            project = read_offline_project(archive.read('native-baseline.gxw'))
        raw, = [value for name, value in project.streams.items() if name.endswith('.pou')
                and value[source_payload_offset(value)] == 193]
    assert raw[source_payload_offset(raw)] == (193 if language == 'st' else 208)
    body = _native_validation_source_body(raw)
    assert body
    if language == 'st':
        # The C1 envelope has its own 20-byte reserved tail and optional
        # four-byte flag. Removing the whole flag preserves the same body.
        assert _native_validation_source_body(raw[:-4]) == body
        for truncated in (raw[:-1], raw[:-5]):
            with pytest.raises(GXWFormatError, match='invalid ST source'):
                _native_validation_source_body(truncated)
    else:
        with pytest.raises(GXWFormatError, match='outside the observed native body envelope'):
            _native_validation_source_body(raw[:-4])


@pytest.mark.parametrize('damage', [None, 'constant', 'condition', 'target', 'cpu', 'missing_ir', 'unknown_opcode'])
def test_simple_ladder_native_candidate_binding_never_launches_for_another_program(monkeypatch, damage, fake_validation_provider):
    from agent_runtime.plc_tools import build_tool_context, build_default_tool_registry
    from plc.ir import build_plc_ir
    from tests.test_simulator_verification import _bounded_ladder
    import gxw.native_diagnostics as diagnostics
    import gxw.diagnostic_sources as source_owner
    import gxworks2.workspace_adapter as adapter
    ladder = _bounded_ladder((['NO M0'], ['MOV K5 D100']))
    if damage == 'constant': ladder['rungs'][0]['branches'][0]['outputs'][0]['operands'][0] = 'K6'
    if damage == 'condition': ladder['rungs'][0]['branches'][0]['inputs'][0]['address'] = 'M1'
    if damage == 'target': ladder['rungs'][0]['branches'][0]['outputs'][0]['operands'][1] = 'D101'
    program = build_plc_ir(ladder, plc_model='Q03UDV' if damage == 'cpu' else 'L02')
    original = L02_SIMPLE_SOURCE
    if damage == 'unknown_opcode':
        original = original[:87] + b'\x4d' + original[88:]
    context_info = {'cpu': 'L02', 'text_encoding': 'gb18030'}
    sources = [{'name': 'MAIN', 'logical_name': 'MAIN.Program.pou', 'program_kind': 1, 'raw': original}]
    monkeypatch.setattr(source_owner, '_native_validation_sources', lambda raw: (context_info, sources))
    monkeypatch.setattr(diagnostics, 'native_validation_source_plan', lambda *a, **k:
                        {**context_info, 'programs': [{k: v for k, v in row.items() if k != 'raw'} for row in sources]})
    calls = []
    def validate(self, raw, **kwargs):
        calls.append(raw)
        return {'compilation': {'completed': True, 'acceptance': 'accepted'}}
    monkeypatch.setattr(adapter.NativeWorkspaceValidation, 'validate', validate)
    context = build_tool_context({'id': 'isolated-ladder', 'plc_model': 'L02', 'target_mode': 'ladder'},
        version={'id': 'v1', 'target_mode': 'ladder', 'plc_model': 'L02', 'program_name': 'MAIN'},
        program_ir=None if damage == 'missing_ir' else program, native_snapshot=b'original-saved-l02')
    result = build_default_tool_registry().call('validate_project', {'native': True}, context)
    assert result['ok'] is (damage is None)
    assert len(calls) == int(damage is None)
    if damage is None:
        binding = result['data']['snapshot']['candidate_binding']
        assert binding['status'] == 'current'
        assert binding['instructions'] == [{'op': 'LD', 'args': ['M0']}, {'op': 'MOV', 'args': ['K5','D100']}, {'op': 'END', 'args': []}]


@pytest.mark.parametrize('cpu,text,allowed', [('L02','IF M0 THEN D100 := 5; END_IF;',True),
    ('Q03UDV','IF M0 THEN D100 := 5; END_IF;',False),('L02','D100 := 0;',False)])
def test_saved_st_native_snapshot_is_cpu_and_source_bound(monkeypatch,cpu,text,allowed, fake_validation_provider):
    from types import SimpleNamespace
    from agent_runtime.plc_tools import build_tool_context, build_default_tool_registry
    import gxw.native_diagnostics as diagnostics
    import gxw.text_pou as text_pou
    import gxworks2.workspace_adapter as adapter
    plan={'cpu':'L02','programs':[{'logical_name':'MAIN.Program.pou','name':'MAIN','program_kind':193}]}
    monkeypatch.setattr(diagnostics,'native_validation_source_plan',lambda *a,**k:deepcopy(plan))
    monkeypatch.setattr(diagnostics,'_native_validation_sources',lambda raw:({},[{'logical_name':'MAIN.Program.pou','raw':b'source'}]))
    monkeypatch.setattr(text_pou,'parse_st_pou',lambda raw:SimpleNamespace(text='IF M0 THEN D100 := 5; END_IF;'))
    calls=[]
    def validate(self,raw,**kwargs):
        calls.append(raw)
        return {'status':'unverified','cpu':'L02','compilation':{'completed':False}}
    monkeypatch.setattr(adapter.NativeWorkspaceValidation,'validate',validate)
    context=build_tool_context({'id':'isolated','plc_model':cpu,'target_mode':'st'},
        version={'id':'v1','target_mode':'st','plc_model':cpu,'program_name':'MAIN'},
        st_text=text,native_snapshot=b'saved-gxw')
    result=build_default_tool_registry().call('validate_project',{'native':True},context)
    assert result['ok'] is allowed
    assert len(calls)==int(allowed)
    if allowed:
        assert result['data']['snapshot']['version_id']=='v1'
        assert result['data']['compilation']['completed'] is False


def test_static_context_preserves_st_source_and_native_snapshot():
    from agent_runtime.plc_tools import build_tool_context
    from integrations.mcp.context_provider import StaticToolContextProvider
    context=build_tool_context({'id':'isolated','plc_model':'L02','target_mode':'st'},
        version={'id':'v1','target_mode':'st'},st_text='D0 := 1;',native_snapshot=b'bound')
    loaded=StaticToolContextProvider(context).get_context()
    assert loaded.st_text==context.st_text and loaded.native_snapshot==b'bound'


def test_engineering_acceptance_reports_conditional_and_all_candidate_denominators():
    from application.engineering_acceptance import acceptance_record, acceptance_summary
    first = acceptance_record(cpu="FX3U", results={"identity_interface": {"status": "passed", "evidence": "source binding"},
        "save_cold_read": {"status": "failed", "reason": "lost port binding"}})
    second = acceptance_record(cpu="FX3U", results={"identity_interface": {"status": "failed", "reason": "wrong source"},
        "save_cold_read": {"status": "not_entered", "reason": "prior layer failed"}})
    summary = acceptance_summary([first, second])
    assert summary["layers"][1]["entering"] == 1
    assert summary["layers"][1]["counts"] == {"failed": 1, "not_entered": 1}
    assert summary["layers"][0]["all_candidate_pass_rate"] == .5
    assert summary["layers"][-1]["counts"] == {"unverified": 2}
    with pytest.raises(ValueError, match="actual evidence"):
        acceptance_record(cpu="FX3U", results={"current_source_compile": {"status": "passed"}})


def command(digest, **updates):
    return {"request_id": "native-result", "source_gxw_sha256": digest, "operator": "工程师甲",
            "tool_version": "GX Works2 1.6xx", "outcome": "passed", "report": "模拟的操作员报告：编译完成，0 错误。",
            "attested": True, **updates}


def test_draft_preview_matches_candidate_without_creating_proposals_or_versions(service):
    from tests.test_web_fbd import fresh_two_timers
    project = service.create_project(name="Preview", target_mode="fbd")
    before = deepcopy(service.projects.raw_project(project["id"]))
    preview = service.fbd.preview(project["id"], fresh_two_timers())
    assert "TIMER_A" in preview["svg"] and preview["gx_compile"] == "not_run"
    assert service.proposals.list(project["id"]) == []
    assert service.projects.raw_project(project["id"]) == before
    proposal = service.fbd.propose({"operation": "generate", "project_id": project["id"],
                                   "request_id": "confirm", "model": fresh_two_timers()})
    assert proposal["status"] == "accepted"
    assert len(service.projects.raw_project(project["id"])["versions"]) == 1
    candidate = service.proposal_preview(proposal["id"])
    assert candidate["svg"] == preview["svg"]
    vid = accept(service, proposal)
    assert service.projects.program(project["id"], vid) == preview["model"]
    draft = service.projects.program(project["id"], vid)
    draft["nodes"][-1]["symbol"] = "Y1"
    changed = service.fbd.preview(project["id"], draft, vid)
    assert "Y1" in changed["svg"] and changed["svg"] != preview["svg"]
    draft["nodes"][0]["x"] = -1
    with pytest.raises(FBDValidationError, match="coordinates"):
        service.fbd.preview(project["id"], draft, vid)


def test_native_report_persists_exact_source_binding_without_upgrading_compilation(service):
    project, _, proposal = generate(service)
    vid = accept(service, proposal)
    native = NativeValidationService(service)
    initial = native.list(project["id"], vid)
    assert initial["records"] == [] and initial["automatic_verification"] == "not_run"
    source = service.projects.artifact(project["id"], vid, "gxw").read_bytes()
    upload = {"filename": "saved.gxw", "data_base64": base64.b64encode(source).decode()}
    payload = command(initial["source_gxw_sha256"], native_gxw=upload)
    record = native.record(project["id"], vid, payload)
    assert native.record(project["id"], vid, payload) == record
    assert record["binding_current"] and record["native_gxw"]["matches_source_bytes"]
    assert record["native_gxw"]["selected_program_matches"] and record["native_gxw"]["integrity_verified"]
    assert record["automatic_verification"] == "not_run"
    assert native.artifact(project["id"], vid, record["id"]).read_bytes() == source
    assert service.projects.version(project["id"], vid)["validation"]["gx_compile"] == "not_run"
    assert NativeValidationService(service).list(project["id"], vid)["records"] == [record]
    with pytest.raises(ConflictError, match="request ID"):
        native.record(project["id"], vid, {**payload, "outcome": "failed"})


def test_changed_source_and_native_attachment_never_inherit_reported_pass(service):
    project, _, proposal = generate(service)
    vid = accept(service, proposal)
    native = NativeValidationService(service)
    initial = native.list(project["id"], vid)
    source = service.projects.artifact(project["id"], vid, "gxw")
    model = service.projects.program(project["id"], vid)
    model["nodes"][-1]["symbol"] = "Y1"
    changed_native = generate_object_project(model, baseline=source.read_bytes()).data
    payload = command(initial["source_gxw_sha256"], native_gxw={"filename": "changed.gxw", "data_base64": base64.b64encode(changed_native).decode()})
    record = native.record(project["id"], vid, payload)
    assert not record["native_gxw"]["matches_source_bytes"]
    assert not record["native_gxw"]["selected_program_matches"]
    attachment = native.artifact(project["id"], vid, record["id"])
    attachment.write_bytes(b"changed evidence")
    assert native.list(project["id"], vid)["records"][0]["native_gxw"]["integrity_verified"] is False
    with pytest.raises(ConflictError, match="evidence changed"):
        native.artifact(project["id"], vid, record["id"])
    source.write_bytes(source.read_bytes() + b"changed source")
    assert native.list(project["id"], vid)["records"][0]["binding_current"] is False
    with pytest.raises(ConflictError, match="GXW changed"):
        native.record(project["id"], vid, {**payload, "request_id": "retry"})


def test_report_is_scoped_to_version_and_read_only_session_cannot_record(service, tmp_path):
    project, _, proposal = generate(service)
    vid = accept(service, proposal)
    native = NativeValidationService(service)
    payload = command(native.list(project["id"], vid)["source_gxw_sha256"])
    native.record(project["id"], vid, payload)
    model = service.projects.program(project["id"], vid)
    model["nodes"][-1]["symbol"] = "Y1"
    newer = accept(service, service.fbd.propose({"operation": "edit", "project_id": project["id"],
        "version_id": vid, "request_id": "new-version", "model": model}))
    assert native.list(project["id"], newer)["records"] == []
    readonly = WorkbenchService(service.store.base_dir, tmp_path / "read-only-state", read_only=True)
    readonly_native = NativeValidationService(readonly)
    assert len(readonly_native.list(project["id"], vid)["records"]) == 1
    with pytest.raises(PermissionError):
        readonly_native.record(project["id"], vid, payload)
    assert not (tmp_path / "read-only-state").exists()


def test_copied_report_cannot_bind_to_another_version_with_identical_gxw(service):
    project, _, proposal = generate(service)
    vid = accept(service, proposal)
    native = NativeValidationService(service)
    source = service.projects.artifact(project["id"], vid, "gxw").read_bytes()
    upload = {"filename": "source.gxw", "data_base64": base64.b64encode(source).decode()}
    record = native.record(project["id"], vid, command(native.list(project["id"], vid)["source_gxw_sha256"], native_gxw=upload))
    path = service.store.version_dir(project["id"], vid) / "native-validation" / (record["id"] + ".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["version_id"] = "another-version-with-identical-bytes"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert native.list(project["id"], vid)["records"][0]["binding_current"] is False
    with pytest.raises(ConflictError, match="different project or version"):
        native.artifact(project["id"], vid, record["id"])
    with pytest.raises(ConflictError, match="already bound"):
        native.record(project["id"], vid, command(native.list(project["id"], vid)["source_gxw_sha256"], native_gxw=upload))


def test_http_routes_require_local_origin_and_explicit_attestation(tmp_path):
    app = _app(tmp_path / "workspace", tmp_path / "state")
    with TestClient(app, base_url=ORIGIN) as client:
        headers = {"Origin": ORIGIN}
        project, _, proposal = generate(app.state.service)
        vid = accept(app.state.service, proposal)
        route = f'/api/projects/{project["id"]}/versions/{vid}/native-validation'
        current = client.get(route)
        assert current.status_code == 200, current.text
        payload = command(current.json()["source_gxw_sha256"])
        assert client.post(route, json=payload, headers={"Origin": "https://other.example"}).status_code == 403
        assert client.post(route, json={**payload, "attested": False}, headers=headers).status_code == 422
        response = client.post(route, json=payload, headers=headers)
        assert response.status_code == 201, response.text
        assert response.json()["automatic_verification"] == "not_run"
        assert "command_hash" not in response.text
        unavailable = client.post(route + '/check', json={'request_id': 'retired-check'}, headers=headers)
        assert unavailable.status_code == 200, unavailable.text
        error = unavailable.json()['data']['error']
        assert error['code'] == 'CAPABILITY_UNSUPPORTED'
        assert error['status'] == 'unsupported'
        model = app.state.service.projects.program(project["id"], vid)
        response = client.post('/api/fbd/preview', json={"project_id": project["id"], "version_id": vid, "model": model}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["gx_compile"] == "not_run"


def test_native_check_missing_snapshot_or_occupied_resource_never_starts(service, monkeypatch, fake_validation_provider):
    import gxworks2.workspace_adapter as adapter
    from application.execution import DesktopResourceLock, ExecutionUnavailableError
    from agent_runtime.plc_tools import build_tool_context
    from agent_runtime.runtime import build_default_tool_runtime
    from agent_runtime.messages import ToolCall
    def forbidden(*args, **kwargs):
        pytest.fail('Native operation must not start without a snapshot and resource lock')
    monkeypatch.setattr(adapter.NativeWorkspaceValidation, 'validate', forbidden)
    runtime = build_default_tool_runtime()
    result = runtime.invoke(ToolCall('missing', 'validate_project', {'native': True}),
                            build_tool_context({'id': 'empty', 'target_mode': 'fbd'}))
    assert result.is_error and '已保存' in result.data['error']['message']
    project, _, proposal = generate(service)
    vid = accept(service, proposal)
    def occupied(self):
        raise ExecutionUnavailableError('owned by another operation')
    monkeypatch.setattr(DesktopResourceLock, '__enter__', occupied)
    result = service.agent_call({'project_id': project['id'], 'version_id': vid, 'name': 'validate_project',
        'arguments': {'native': True}, 'call_id': 'occupied'})
    assert result['is_error'] and '本次未启动' in result['data']['error']['message']
@pytest.mark.parametrize("change,compile_status,check_status", [
    (None, "passed", "passed"), ("projection_failure", "passed", "unverified"),
    ("cpu", "unverified", "unverified"), ("source", "unverified", "unverified"),
    ("empty_task", "unverified", "unverified"), ("compile_rejected", "failed", "unverified"),
])
def test_layered_acceptance_requires_bound_current_complete_native_observations(change, compile_status, check_status):
    from application.engineering_acceptance import native_acceptance_results
    observed = {"cpu": "FX3U/FX3UC", "native_version": "1.635.0.1",
                "selection": {"status": "verified", "source_bytes_current": True, "configuration_bytes_current": True,
                              "selected_sources": ["1"], "empty_task": False},
                "compilation": {"completed": True, "acceptance": "accepted", "diagnostics_complete": True,
                                "source_context": {"status": "current"}, "diagnostic_conversion": {"status": "completed"}},
                "public_check": {"status": "passed", "completed": True}, "current_source_check": "established",
                "diagnostic_projection": {"status": "completed"}}
    if change == "projection_failure":
        observed["public_check"] = {"status": "failed", "completed": False}
        observed["diagnostic_projection"]["status"] = "failed"
    elif change == "cpu": observed["cpu"] = "Q03UDV"
    elif change == "source": observed["compilation"]["source_context"]["status"] = "stale"
    elif change == "empty_task": observed["selection"]["empty_task"] = True
    elif change == "compile_rejected":
        observed["compilation"]["acceptance"] = "rejected"
        observed["public_check"] = {"status": "not_requested", "completed": False}
        observed["current_source_check"] = "not_established"
    result = native_acceptance_results(observed, cpu="FX3U/FX3UC", software_version="1.635.0.1")
    assert result["current_source_compile"]["status"] == compile_status
    assert result["native_check_complete"]["status"] == check_status
    assert all(r["status"] == "unverified" for r in native_acceptance_results(observed, cpu="FX3U/FX3UC", software_version="1.636.0.1").values())


@pytest.mark.private_materials
@pytest.mark.parametrize('case', [
    'sfc-passed', 'sfc-rejected', 'compile-rejected', 'diagnostic-recheck',
    'public-conversion', 'identity-conflict', 'nested-fbd-st', 'sfc-grid',
])
def test_native_http_contract_preserves_real_frozen_public_diagnostics(case):
    from application.projects import public
    from gxw.native_diagnostics import project_native_validation, project_native_sfc_graph_diagnostics
    from integrations.web.native_contracts import NativeCheck, NativeDiagnostic
    from tests.test_gxw_compiler import (
        authored_fbd_validation_case, compile_location_case, native_recheck_validation_case,
        original_sfc_public_validation_case, public_identity_recheck_witness, sfc_shared_check_witness,
    )

    if case.startswith('sfc-') and case != 'sfc-grid':
        witness = sfc_shared_check_witness(
            'current-grown-name-fixed' if case == 'sfc-passed' else 'action-out-x0-count-fixed',
            diagnostic=case == 'sfc-rejected',
        )
    elif case == 'sfc-grid':
        witness = retained_sfc_diagnostic_witness()
    else:
        loaded = {
            'compile-rejected': lambda: compile_location_case('q00j-production-tables'),
            'diagnostic-recheck': lambda: native_recheck_validation_case('FX3U-FX3UC'),
            'public-conversion': original_sfc_public_validation_case,
            'identity-conflict': public_identity_recheck_witness,
            'nested-fbd-st': lambda: authored_fbd_validation_case('application-motion', 'candidate'),
        }[case]()
        witness = dict(zip(('raw', 'observation', 'snapshots'), loaded[:3]))
    observation = witness['observation']
    value = project_native_validation(witness['raw'], observation, witness['snapshots'])
    if case == 'sfc-grid':
        value = project_native_sfc_graph_diagnostics(witness['raw'], value, witness['graph'])
    value = public({**value, 'mode': 'native', 'snapshot': {
        'project_id': 'contract-project', 'version_id': 'contract-version',
        'requested_program': 'Program.Program.pou', 'cpu': observation['cpu'],
    }})
    parsed = NativeCheck.model_validate(value)
    assert parsed.model_dump(mode='json', exclude_unset=True) == value
    for owner in (value['compilation'], value['diagnostic_projection'], value):
        for row in owner.get('source_diagnostics', []) + owner.get('raw_diagnostics', []):
            assert NativeDiagnostic.model_validate(row).model_dump(mode='json', exclude_unset=True) == row


@pytest.mark.parametrize('completed', [None, 'true', 1])
def test_native_http_contract_never_invents_completed_evidence(completed):
    from pydantic import ValidationError
    from integrations.web.native_contracts import NativeCheckState

    value = {'status': 'future-unverified'}
    if completed is not None:
        value['completed'] = completed
    with pytest.raises(ValidationError):
        NativeCheckState.model_validate(value)
    assert NativeCheckState.model_validate({**value, 'completed': False}).model_dump(exclude_unset=True) == {
        'status': 'future-unverified', 'completed': False,
    }





@pytest.mark.parametrize(('method', 'args', 'kwargs'), [
    ('create_project', ('L02', 'st'), {}),
    ('compile_project', (b'project',), {}),
    ('author', (b'project', {}), {}),
    ('import_library', (b'project', b'donor', 'Lib'), {}),
    ('read_sfc_graph', (b'project',), {}),
    ('create', (b'project', 'FB'), {}),
    ('create_resource', (b'project', 'Resource'), {}),
    ('create_task', (b'project', 'Task'), {'resource': 'Resource'}),
    ('bind_program', (b'project', 'Main'), {'resource': 'Resource', 'task': 'Task'}),
    ('save', ({},), {}),
])
def test_headless_workspace_rejects_all_execution_entry_points(tmp_path, method, args, kwargs):
    from gxworks2.workspace_adapter import NativeWorkspaceSourceSave, WorkspaceSaveError

    adapter = NativeWorkspaceSourceSave(executable=tmp_path / 'legacy.exe', installation=tmp_path)
    with pytest.raises(WorkspaceSaveError, match='无头内部 COM') as caught:
        getattr(adapter, method)(*args, **kwargs)
    assert caught.value.observation['status'] == 'unsupported'
    assert caught.value.observation['code'] == 'CAPABILITY_UNSUPPORTED'
    assert not list(tmp_path.iterdir())


def test_headless_workspace_validation_is_unsupported():
    from gxworks2.workspace_adapter import NativeWorkspaceValidation

    result = NativeWorkspaceValidation().validate(b'project')
    assert result['status'] == 'unsupported'
    assert result['capability'] == 'gxw2_headless_workspace'


def test_native_snapshot_unsupported_without_reporting_compile_failure():
    from application.native_validation import validate_native_snapshot

    raw = generate_object_project(two_timers()).data
    result = validate_native_snapshot(raw, project_id='project', version_id='version', program='1')
    assert result['status'] == 'unsupported'
    assert result['code'] == 'CAPABILITY_UNSUPPORTED'
    assert 'compilation' not in result


def test_offline_projection_without_private_events_keeps_checks_unestablished():
    from gxw.native_diagnostics import native_validation_source_plan, project_native_validation

    raw = generate_object_project(two_timers()).data
    observed = {'protocol_version': 1, 'native_version': '1.635.0.1',
                'cpu': native_validation_source_plan(raw)['cpu'], 'status': 'observed',
                'validation': {'events': []}}
    projected = project_native_validation(raw, observed, {})
    assert projected['current_source_check'] == 'not_established'
    assert projected['owned_check_inputs']['correspondence'] == 'not_observed'
    assert not projected['public_check']['completed']
