# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Project original public diagnostic reports without promoting completion."""
from __future__ import annotations
from .diagnostic_events import EventIndex
from gxworks2.workspace_observations import (native_code_reader_scope, check_input_kind,
    check_input_layout_bound, check_input_framing_bound, workspace_code_read_origin,
    source_reference_modules_bound, structured_input_reader_bound, public_report_converter_bound,
    source_named_check_diagnostics, check_input_versions, workspace_read_scope_verified)
from gxw.diagnostic_scope import (
    _id,
    PUBLIC_CHECK_REPORT_CONVERSION_CPUS,
)


# Read the selected installation's resources, not a bundled translation table.
# The 32-bit system host can use GX Works2's existing Jet/ADODB provider even
# when the application Python is 64-bit. All variable data arrives on stdin.
_INSTALLED_MESSAGE_QUERY = r'''
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$root = [IO.Path]::GetFullPath($request.installation)
$database = Join-Path $root 'Easysocket\ProductDataBase2\DataBaseE\Error.mdb'
$connection = $null
try {
    $builder = New-Object System.Data.Common.DbConnectionStringBuilder
    $builder['Provider'] = 'Microsoft.Jet.OLEDB.4.0'
    $builder['Data Source'] = [string]$database
    $builder['Mode'] = 'Read'
    $connection = New-Object -ComObject ADODB.Connection
    $connection.Open($builder.ConnectionString)
    $rows = @()
    foreach ($code in $request.codes) {
        $number = [int64]$code
        if ($number -lt 0 -or $number -gt 4294967295) { throw 'Invalid diagnostic code' }
        $stored = if ($number -gt 2147483647) { $number - 4294967296 } else { $number }
        $record = $connection.Execute('SELECT ID,Code,ServerID,Class,Define,Message,Recover FROM D_ServerError WHERE Code=' + $stored)
        try {
            while (-not $record.EOF) {
                $row = @{}
                foreach ($field in $record.Fields) {
                    $row[$field.Name] = if ($field.Value -is [DBNull]) { $null } else { $field.Value }
                }
                $rows += $row
                $record.MoveNext()
            }
        } finally { $record.Close() }
    }
    $servers = @()
    $record = $connection.Execute('SELECT ID,Name FROM M_ServerType')
    try {
        while (-not $record.EOF) {
            $servers += @{id=$record.Fields.Item('ID').Value; name=$record.Fields.Item('Name').Value}
            $record.MoveNext()
        }
    } finally { $record.Close() }
    $versions = @{}
    foreach ($relative in @('GPPW2\GD2.exe', 'Easysocket\Compiler\ECCompiler_IEC.dll')) {
        $path = Join-Path $root $relative
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $versions[$relative] = [Diagnostics.FileVersionInfo]::GetVersionInfo($path).FileVersion
        } else {
            throw 'Selected installation version is unavailable'
        }
    }
    @{status='queried'; database=$database; installation=$root; language='en';
      versions=$versions; servers=$servers; rows=$rows} | ConvertTo-Json -Depth 6 -Compress
} catch {
    @{status='unavailable'; reason=$_.Exception.Message} | ConvertTo-Json -Compress
} finally {
    if ($null -ne $connection -and $connection.State -ne 0) { $connection.Close() }
}
'''


def _installed_diagnostic_messages(installation, codes):
    import base64
    import json
    import os
    from pathlib import Path
    import subprocess

    if os.name != 'nt':
        return {'status': 'unavailable', 'reason': 'Windows diagnostic resources are unavailable'}
    host = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'SysWOW64/WindowsPowerShell/v1.0/powershell.exe'
    command = base64.b64encode(_INSTALLED_MESSAGE_QUERY.encode('utf-16le')).decode('ascii')
    try:
        completed = subprocess.run(
            [str(host), '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
            input=json.dumps({'installation': str(installation), 'codes': sorted(codes)}).encode('utf-8'),
            capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if completed.returncode:
            return {'status': 'unavailable', 'reason': 'Installed diagnostic resource reader failed'}
        result = json.loads(completed.stdout.decode('utf-8-sig'))
        if not isinstance(result, dict):
            raise ValueError('Invalid diagnostic resource response')
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {'status': 'unavailable', 'reason': 'Installed diagnostic resource reader unavailable'}


def bind_installed_diagnostic_messages(result, installation):
    """Add literal local messages without interpreting arguments or outcomes.

    Original reports remain untouched. Resource identity belongs to the existing
    report provenance; readable message/recovery fields accompany the projection.
    """
    diagnostics, seen = [], set()

    def visit(value):
        if isinstance(value, dict):
            if id(value) in seen:
                return
            seen.add(id(value))
            original = value.get('original')
            if (isinstance(value.get('report_origin'), dict) and isinstance(original, dict)
                    and type(original.get('code')) is int):
                diagnostics.append(value)
            for child in value.values():
                visit(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                visit(child)

    visit(result)
    codes = {row['original']['code'] & 0xffffffff for row in diagnostics}
    if not codes:
        return
    lookup = _installed_diagnostic_messages(installation, codes)
    if lookup.get('status') != 'queried':
        # Supplemental lookup failure must never mask the native result.
        result.setdefault('adapter', {})['diagnostic_message_lookup'] = lookup
        return
    by_code = {}
    for row in lookup.get('rows', []):
        if isinstance(row, dict) and type(row.get('Code')) is int:
            by_code.setdefault(row['Code'] & 0xffffffff, []).append(row)
    servers = {row['id']: row['name'] for row in lookup.get('servers', [])}
    for diagnostic in diagnostics:
        matches = by_code.get(diagnostic['original']['code'] & 0xffffffff, [])
        if len(matches) != 1:
            continue
        row, = matches
        if not isinstance(row.get('Message'), str) or not row['Message']:
            continue
        diagnostic['message'] = row['Message']
        if isinstance(row.get('Recover'), str) and row['Recover']:
            diagnostic['recovery'] = row['Recover']
        diagnostic['report_origin']['message_resource'] = {
            'installation': lookup['installation'], 'database': lookup['database'],
            'language': lookup['language'], 'versions': lookup['versions'],
            'table': 'D_ServerError', 'row_id': row['ID'], 'code': row['Code'],
            'server_id': row['ServerID'], 'server': servers.get(row['ServerID']),
            'class': row['Class'], 'define': row['Define'],
        }


def _public_report_text(value):
    if not isinstance(value, dict) or not isinstance(value.get('text'), str):
        raise ValueError('public report text is missing')
    data = bytes.fromhex(value['raw_hex_utf16le'])
    if len(data) % 2 or data.decode('utf-16le') != value['text']:
        raise ValueError('public report text bytes differ')
    if type(value.get('is_null')) is not bool or value['is_null'] and data:
        raise ValueError('public report BSTR extent differs')
    return value['text']


def _validate_public_report_layout(report, interface):
    """Validate the observed public ABI without assigning source semantics."""
    if (not isinstance(report, dict) or report.get('report_interface') != interface
            or type(report.get('record_size')) is not int or report['record_size'] != 100):
        raise ValueError('public report ABI differs')
    numeric = ('kind', 'code', 'instance_kind', 'program_kind', 'step', 'network', 'left', 'top', 'right', 'bottom')
    if any(type(report.get(field)) is not int or not -(1 << 31) <= report[field] < (1 << 31) for field in numeric):
        raise ValueError('public report integer extent differs')
    identity = report.get('source_object_id')
    if (not isinstance(identity, list) or len(identity) != 12
            or any(type(word) is not int or not 0 <= word <= 0xffffffff for word in identity)):
        raise ValueError('public report object ID extent differs')
    _public_report_text(report.get('name'))
    _public_report_text(report.get('instance'))
    arguments = report.get('arguments')
    if not isinstance(arguments, list) or len(arguments) > 128:
        raise ValueError('public report argument extent differs')
    for value in arguments:
        _public_report_text(value)


def _public_diagnostic_identity(observation, *, events=None):
    """Check resource-named public reports against independently read resource IDs."""
    if (observation.get('cpu') not in PUBLIC_CHECK_REPORT_CONVERSION_CPUS
            or observation.get('native_version') != '1.635.0.1'):
        return None
    events = EventIndex.of(observation.get('validation', {}).get('events', []) if events is None else events)
    resources, iec_targets = {}, set()
    for row in events.rows('OwnedCheckInput', 'NativeTaskSelection'):
        if (row.get('operation') == 'OwnedCheckInput' and row.get('check_pass') in (None, 'public')
                and row.get('stage') == 'submitted'):
            target = _id(row.get('target'))
            inputs = row.get('rows')
            if (target is not None and all(type(word) is int and 0 <= word <= 0xffffffff for word in target)
                    and isinstance(inputs, list) and inputs
                    and all(structured_input_reader_bound(item) for item in inputs)):
                iec_targets.add(target)
        if row.get('operation') != 'NativeTaskSelection':
            continue
        facts = row.get('resource') or {}
        name = facts.get('read_name') or {}
        target = _id(facts.get('id'))
        if (target is not None and all(type(word) is int and 0 <= word <= 0xffffffff for word in target) and any(target)
                and facts.get('read_type') == {'hresult': 0, 'code': 0, 'data_type': 8}
                and name.get('hresult') == name.get('code') == 0 and isinstance(name.get('name'), str)):
            resources[target] = name['name']
    mismatches, checked = [], 0
    for index, row in events.numbered('ProgramCheckOriginalReports'):
        if row.get('operation') != 'ProgramCheckOriginalReports' or row.get('check_pass') not in (None, 'public'):
            continue
        target = _id(row.get('target'))
        if target is None or any(type(word) is not int or not 0 <= word <= 0xffffffff for word in target) or target not in iec_targets:
            continue
        name = resources.get(target)
        for report in row.get('reports', []):
            if (report.get('kind') not in (2, 3) or report.get('instance_kind') not in (3, 6)
                    or report.get('program_kind') != 1 or name is None
                    or report.get('name', {}).get('text') != name or report.get('instance', {}).get('text') != name):
                continue
            checked += 1
            actual = _id(report.get('source_object_id'))
            if report['instance_kind'] == 6 or actual != target:
                mismatches.append(dict(target=list(target), original=report, event_index=index,
                    expected_object_id=list(target), reported_object_id=list(actual) if actual else None,
                    reason='resource diagnostic uses POU-body scope' if report['instance_kind'] == 6
                        else 'resource diagnostic names a different object'))
    return dict(status='mismatched' if mismatches else 'verified' if checked else 'not_observed',
                checked_report_count=checked, mismatches=mismatches)


def _project_public_diagnostic_conversion(result, observation, *, events=None):
    """Project original public reports when their identity is bound."""
    events = EventIndex.of(observation.get('validation', {}).get('events', []) if events is None else events)
    unavailable = dict(status='not_observed', completed=False, current_source='not_established',
                       reports=[], public_check_promoted=False)
    if result['public_check'].get('completed') is True:
        identity = _public_diagnostic_identity(observation, events=events)
        if identity and identity['mismatches']:
            return {**unavailable, 'status': 'incomplete', 'origin': 'original-public-get-progress',
                    'reason': 'original public diagnostic resource identity differs',
                    'identity_mismatches': identity['mismatches']}
        reports = [report for row in events.rows('ProgramCheckOriginalReports')
                   if row.get('check_pass') in (None, 'public') for report in row.get('reports', [])]
        try:
            for report in reports:
                _validate_public_report_layout(report, 'public-compiler')
        except (KeyError, ValueError, TypeError, UnicodeError) as error:
            return {**unavailable, 'status': 'incomplete', 'origin': 'original-public-get-progress',
                    'reason': str(error), 'observed_report_count': len(reports)}
        return dict(status='completed', completed=True,
                    current_source=result['current_source_check'], reports=reports,
                    origin='original-public-get-progress', public_check_promoted=False)
    return unavailable
