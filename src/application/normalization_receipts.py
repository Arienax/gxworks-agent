# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Bind completed normalization receipts to engineering operations before projection."""
from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from agent_runtime.tool_policy import GX2_REQUEST_TOOLS, GX3_FILE_TOOL_NAMES
from application.context_units import detail_action
from application.generation_receipts import ReceiptOwnerConflict
from shared.public_results import public_result_field


_STRUCTURAL = frozenset({
    'annotation_capacity', 'native_parallel_row_limit', 'annotated_absorption',
    'distinct_network_notes', 'different_branch_conditions', 'outside_scope',
    'scope_preserves_network_identity', 'edge_evaluation_site', 'shared_evaluation_site',
    'parallel_shared_form',
})


class NormalizationEnvelope(dict):
    """A host-issued marker, never accepted from JSON or included in the raw reply."""

    def __init__(self, envelope, marker):
        super().__init__(envelope)
        self.marker = marker


def public_normalization(value):
    """Keep engineering detail rows, without granting access to proposal bodies."""
    if isinstance(value, Mapping):
        return {key: public_normalization(item) for key, item in value.items()
                if public_result_field(key) and key not in {'candidate_ir', 'program_ir', 'pending_action'}}
    if isinstance(value, (list, tuple)):
        return [public_normalization(item) for item in value]
    return copy.deepcopy(value)


def apply_saved_version(envelope, result, saved):
    """Use the actual acceptance outcome for both service and local responses."""
    status = result.get('status')
    envelope['status'] = 'saved' if status == 'accepted' else status or 'unknown'
    envelope['version_id'] = result['version_id']
    data = envelope['data']
    data.update(requires_confirmation=False, version_id=result['version_id'], save_result=result,
                delivery=saved.get('delivery'), validation=saved.get('validation'),
                activation_blocked=bool(saved.get('activation_blocked')))
    if (data.get('request') or {}).get('state') == 'pending':
        data['request']['state'] = 'completed'
    for key in ('program_size', 'behavior_result', 'behavior_check'):
        if key in saved:
            data[key] = copy.deepcopy(saved[key])
    data.pop('pending_action', None)
    data['message'] = {
        'saved_native_diagnostic': '原生操作未通过，已保存诊断版本，未激活。请核对 validation 的失败阶段和原因。',
        'saved_behavior_draft': 'Candidate saved with validation findings. Activation is blocked.',
        'accepted': 'Local version saved. See validation and behavior results for the checks performed.',
    }.get(status, 'Check the operation status before continuing.')


def _saved(envelope):
    data = envelope['data']
    delivery = data.get('engineering_delivery')
    save = data.get('save_result', {})
    if not isinstance(delivery, Mapping) or not isinstance(save, Mapping):
        return False
    if (envelope.get('ok') is not True or data.get('pending_action') or data.get('passed') is False
            or any(row.get(key) for row in (envelope, data, delivery, save)
                   for key in ('requires_confirmation', 'activation_blocked', 'blocked', 'error', 'errors', 'blockers'))
            or data.get('proposal_status', 'accepted') != 'accepted'
            or delivery.get('goal_status') != 'passed'):
        return False
    checks = delivery.get('checks')
    required = delivery.get('required_checks', ())
    if (not isinstance(checks, Mapping) or checks.get('save') != 'passed'
            or not isinstance(required, (list, tuple))
            or any(not isinstance(key, str) or checks.get(key) != 'passed' for key in required)):
        return False
    for row in (checks, data.get('validation'), data.get('verification'), data.get('behavior_result'),
                data.get('behavior_check')):
        if isinstance(row, Mapping) and (row.get('passed') is False or row.get('blocked') or row.get('blockers')
                or any(row.get(key) in ('failed', 'blocked', 'error', 'unknown', 'pending', 'interrupted',
                                        'outcome_unknown', 'mismatch', 'rejected', 'cancelled', 'running')
                       for key in ('status', 'gx_compile', 'compile', 'native_save', 'cold_reopen', 'scenarios'))):
            return False
    if envelope.get('tool') in GX3_FILE_TOOL_NAMES:
        return data.get('status') == 'passed' and envelope.get('status', 'saved') in ('saved', 'passed')
    version_id = envelope.get('version_id') or data.get('version_id')
    return (envelope.get('tool') in GX2_REQUEST_TOOLS and envelope.get('status') == 'saved'
            and data.get('status', 'saved') in ('saved', 'accepted')
            and isinstance(version_id, str) and bool(version_id)
            and data.get('version_id', version_id) == version_id
            and save.get('version_id') == version_id
            and save.get('status') in ('accepted', 'saved'))


def matches_publication(result, inspection):
    """Recheck both GX3 snapshots without opening a native project or publishing anything."""
    from application.engineering_delivery import gx3_file_id
    from application.gx3_inspection import MAX_FILE_BYTES

    def matches(path, identity):
        path = Path(path)
        if not path.is_absolute() or path.suffix.casefold() != '.gx3' or not path.is_file():
            return False
        with path.open('rb') as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
        return 0 < len(raw) <= MAX_FILE_BYTES and gx3_file_id(path, raw) == identity

    if not matches(result['output_path'], result['artifact_id']):
        return False
    if result.get('source_ref'):
        entry = inspection.gx3.load(gx3_ref=result['source_ref'])
        return gx3_file_id(entry.path, inspection.gx3.project_bytes(entry)) == result['source_id']
    return not result.get('source_id') or matches(result['source_path'], result['source_id'])


def _publication(data, arguments, inspection):
    artifact = data['engineering_delivery']['artifact']
    if artifact['platform'] != 'gx3':
        return None
    result = dict(platform='gx3', output_path=data['output_path'], artifact_id=artifact['artifact_id'],
                  source_id=artifact.get('source_id'))
    if result['source_id']:
        if arguments.get('gx3_ref'):
            entry = inspection.gx3.load(gx3_ref=arguments['gx3_ref'])
            if entry.path:
                result['source_path'] = str(entry.path)
            else:
                result['source_ref'] = arguments['gx3_ref']
        else:
            result['source_path'] = str(Path(arguments['path']).expanduser().resolve(strict=True))
    elif arguments.get('gx3_ref') or arguments.get('path'):
        return None
    return result if matches_publication(result, inspection) else None


def bind_normalization(receipts, envelope, *, subject, project_id, base_version_id, operation_id,
                       arguments=None, inspection=None):
    """Write the full original first. Failed storage must not lose the engineering outcome."""
    data = envelope.get('data')
    normalization = data.get('normalization') if isinstance(data, Mapping) else None
    tool = envelope.get('tool')
    if (not receipts or not subject or not operation_id or not isinstance(normalization, Mapping)
            or 'skipped_summary' in normalization
            or not all(isinstance(normalization.get(key), list) for key in ('skipped', 'changes'))
            or not (normalization['skipped'] or normalization['changes'])):
        return envelope
    try:
        saved = _saved(envelope)
        if tool in GX3_FILE_TOOL_NAMES:
            if not saved:
                return envelope
            result = _publication(data, arguments or {}, inspection)
            if not result:
                return envelope
            project_id, base_version_id = '', result['source_id']
        elif tool in GX2_REQUEST_TOOLS and project_id:
            artifact = (data.get('engineering_delivery') or {}).get('artifact') or {}
            version_id = envelope.get('version_id') or data.get('version_id')
            if artifact.get('project_id', project_id) != project_id or artifact.get('version_id', version_id) != version_id:
                return envelope
            result = {'platform': 'gx2', 'version_id': version_id} if saved else None
        else:
            return envelope
        binding = dict(subject=subject, project_id=project_id, base_version_id=base_version_id or None,
                       tool=tool, operation_id=operation_id)
        if tool in GX3_FILE_TOOL_NAMES:
            binding['artifact_id'] = result['artifact_id']
            if (arguments or {}).get('request_key'):
                binding['operation_id'] = 'request:' + arguments['request_key']
        marker = receipts.remember(binding, normalization, result=result)
        if marker:
            return NormalizationEnvelope(envelope, marker)
    except ReceiptOwnerConflict:
        return {'ok': False, 'tool': tool, 'error': {
            'code': 'DETAIL_UNAVAILABLE', 'message': '请使用原操作的调用身份读取回执。'}}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        # Includes missing or stale file references and unreadable workspace state.
        pass
    return envelope


def project_normalization(original, public):
    """Pure, idempotent projection after application privacy filtering."""
    if not isinstance(original, NormalizationEnvelope) or not _saved(original):
        return public
    data = public['data']
    normalization = data['normalization']
    if 'skipped_summary' in normalization or not isinstance(data.get('next_actions', []), list):
        return public
    keep, counts = [], Counter()
    for row in normalization['skipped']:
        reason = row.get('reason') if isinstance(row, Mapping) else None
        if (isinstance(reason, str) and reason in _STRUCTURAL
                and row.keys() <= {'reason', 'message', 'network_ids'}):
            counts[reason] += 1
        else:
            keep.append(row)
    if counts:
        ref = original.marker['detail_ref']
        normalization.update(skipped=keep, skipped_summary={
            'count': sum(counts.values()), 'by_reason': dict(counts), 'detail_ref': ref})
        data['normalization_detail'] = {'optional': True, 'lifetime': original.marker['lifetime'],
                                        'expires_at': original.marker['expires_at']}
        data.setdefault('next_actions', []).append(detail_action(ref))
    return public
