# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Separate live GX Works2 diagnostics from the per-user UI profile."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re

from agent_runtime.tool_errors import ToolPreconditionError
from gxw.native_locale import ui_text
from gxworks2.finder import GXWorks2Finder
from gxworks2.ui_diagnostics import host_locale, language_from_title, read_live_ui
from storage.session import SessionStore
from storage.user_data import settings_lock, user_data_dir


_PROFILE = 'gxworks2-ui-profile.json'
_LIMIT = 256 * 1024
_SAMPLE_LIMIT = 12
_SAMPLE_FIELDS = 8
_NEXT = ({'tool': 'list_gxworks2_sessions'},)
_IDENTITY = ('process_id', 'window_handle', 'process_started', 'executable', 'software_version')


def session_identity(session):
    return tuple(getattr(session, key) for key in _IDENTITY)


def _profile_path():
    return user_data_dir() / _PROFILE


def _read_profile(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(_LIMIT + 1)
        profile = json.loads(raw) if len(raw) <= _LIMIT else None
    except FileNotFoundError:
        return None, 'miss'
    except (OSError, ValueError, RecursionError):
        return None, 'stale'
    if (not isinstance(profile, dict) or profile.get('schema_version') != 1
            or not isinstance(profile.get('fingerprint'), dict)
            or not isinstance(profile.get('updated_at'), str)
            or any(not isinstance(profile.get(key), list) or len(profile[key]) > _SAMPLE_LIMIT
                   for key in ('dialog_samples', 'statusbar_samples', 'title_patterns'))):
        return None, 'stale'
    return {key: profile[key] for key in ('schema_version', 'fingerprint', 'updated_at', 'title_patterns',
            'dialog_samples', 'statusbar_samples', 'note') if key in profile}, 'stale'


def _fingerprint(executable, version, language, locale):
    return {'executable': str(Path(executable).resolve()) if executable else None,
            'software_version': version or None, 'native_ui_language': language, **locale}


def matching_live_editor_profile(session, language):
    """Bind existing diagnostics only when the actual installation fingerprint matches."""
    profile, _ = _read_profile(_profile_path())
    if profile is None:
        return None
    fingerprint = _fingerprint(session.executable, session.software_version, language, host_locale())
    return profile if fingerprint == profile['fingerprint'] else None


def _known_desktop_fingerprint(profile, executable, version, locale, *, title=None):
    # An installation-only query cannot observe the running UI language. Carry
    # forward its last observed value only while the other fingerprint fields match.
    current = _fingerprint(executable, version, language_from_title(title) if title else None, locale)
    if title is None and profile is not None:
        previous = profile['fingerprint']
        if all(previous.get(key) == value for key, value in current.items() if key != 'native_ui_language'):
            current['native_ui_language'] = previous.get('native_ui_language')
    return current


def _target(finder, *, original_session, process_id):
    candidates = finder.list_running(process_id=process_id)
    if original_session is not None:
        candidates = [item for item in candidates if session_identity(item) == session_identity(original_session)]
        if not candidates:
            raise ToolPreconditionError('STALE_NATIVE_SESSION', '原生窗口身份已改变。', next_actions=_NEXT)
    if len(candidates) > 1:
        raise ToolPreconditionError('AMBIGUOUS_NATIVE_TARGET', '发现多个 GX Works2 窗口，请明确选择目标。',
                                    next_actions=_NEXT)
    target = candidates[0] if candidates else None
    if process_id is not None and target is None:
        raise ToolPreconditionError('NATIVE_NOT_RUNNING', '没有找到指定的 GX Works2 可见窗口。', next_actions=_NEXT)
    if target is not None and (not all(session_identity(target))
                               or Path(target.executable).name.casefold() != 'gd2.exe'):
        raise ToolPreconditionError('NATIVE_IDENTITY_UNAVAILABLE', '未确认 GX Works2 窗口身份。', next_actions=_NEXT)
    return target


def inspect_gxworks2_ui(*, mode='auto', original_session=None, process_id=None,
                       include_controls=True, include_uia_statusbar=True):
    if (mode not in ('auto', 'cache', 'live') or original_session is not None and process_id is not None
            or process_id is not None and (type(process_id) is not int or process_id <= 0)
            or type(include_controls) is not bool or type(include_uia_statusbar) is not bool):
        raise ToolPreconditionError('INVALID_ARGUMENTS', 'GX Works2 UI 查询参数无效。')
    locale = host_locale()
    profile, cache_status = _read_profile(_profile_path())
    finder = GXWorks2Finder()
    target = None if mode == 'cache' else _target(finder, original_session=original_session, process_id=process_id)
    if mode == 'live' and target is None:
        raise ToolPreconditionError('NATIVE_NOT_RUNNING', '没有找到 GX Works2 可见窗口。', next_actions=_NEXT)

    if target is None:
        executable = finder.find_executable(sessions=(), remember=False)
        version = finder._file_version(str(executable)) if executable else None
        fingerprint = _known_desktop_fingerprint(profile, executable, version, locale)
    else:
        fingerprint = _known_desktop_fingerprint(profile, target.executable, target.software_version,
                                                 locale, title=target.title)
    hit = profile is not None and fingerprint == profile['fingerprint'] and bool(fingerprint['native_ui_language'])
    live = None
    if target is not None and (mode == 'live' or process_id is not None or original_session is not None or not hit):
        try:
            live = read_live_ui(target, include_controls=include_controls,
                                include_uia_statusbar=include_uia_statusbar)
        except (OSError, RuntimeError) as error:
            raise ToolPreconditionError('NATIVE_READ_FAILED', str(error)[:512], next_actions=_NEXT) from error
        rebound = _target(finder, original_session=target, process_id=target.process_id)
        if rebound.project_open != target.project_open or rebound.project_name != target.project_name:
            raise ToolPreconditionError('STALE_NATIVE_SESSION', '工程在 UI 采集期间切换。', next_actions=_NEXT)
        fingerprint['native_ui_language'] = live['session']['native_ui_language']
        hit = profile is not None and fingerprint == profile['fingerprint'] and bool(fingerprint['native_ui_language'])
    return {'mode_used': 'live' if live is not None else 'cache', 'host_locale': locale,
            'cache_status': 'hit' if hit else cache_status, 'fingerprint': fingerprint,
            'native_ui_language_observed_live': live is not None and bool(fingerprint['native_ui_language']),
            'cached_profile': profile, 'live_snapshot': live, 'read_only': True, 'diagnostics_only': True}


def _stable_text(text):
    text = re.sub(r'(?i)(?:[A-Z]:[\\/]|\\\\)[^\r\n]+', '<path>', text or '')
    text = re.sub(r'(?i)[^\s<>:"/\\]+\.gxw\b', '<project>', text)
    return re.sub(r'\b[0-9]+\s*%', '<progress>', text).strip()[:160]


def _merge(previous, observed):
    result = list(previous)
    for item in observed:
        if item in result:
            result.remove(item)
        result.append(item)
    return result[-_SAMPLE_LIMIT:]


def save_gxworks2_ui_profile(*, original_session=None, process_id=None, note=None, reset=False):
    if (type(reset) is not bool or note is not None and
            (not isinstance(note, str) or len(note) > 160 or any(ord(char) < 32 for char in note))):
        raise ToolPreconditionError('INVALID_ARGUMENTS', '备注最多 160 个字符，且不能包含控制字符。')
    result = inspect_gxworks2_ui(mode='live', original_session=original_session, process_id=process_id)
    snapshot, fingerprint = result['live_snapshot'], result['fingerprint']
    language = fingerprint['native_ui_language']
    if not all(fingerprint.values()):
        raise ToolPreconditionError('NATIVE_IDENTITY_UNAVAILABLE', '无法确认完整 UI 环境指纹。', next_actions=_NEXT)

    title = ui_text('application', language)
    title_patterns = ([title + ' <project>'] if snapshot['session']['project_open']
                      else [title] if snapshot['session']['title'] == title else [])
    dialogs = [{'title': _stable_text(row['title']),
                'static_text': [_stable_text(item) for item in row['static_text'][:_SAMPLE_FIELDS]],
                'buttons': [{'control_id': control['control_id'], 'text': _stable_text(control['text'])}
                            for control in row['controls'] if control['class_name'] == 'Button'][:_SAMPLE_FIELDS]}
               for row in snapshot['dialogs']]
    status = snapshot['statusbar']
    statuses = []
    if status is not None and status['status'] == 'observed':
        statuses.append({'texts': [_stable_text(text) for text in status['texts'][:_SAMPLE_FIELDS]],
                         'cpu_candidates': status['cpu_candidates'],
                         'codepage_candidates': status['codepage_candidates']})
    path = _profile_path().resolve()
    if path.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ToolPreconditionError('INVALID_ARGUMENTS', 'UI 画像只能保存在仓库之外的用户数据目录。')
    with settings_lock(path):
        previous, _ = _read_profile(path)
        if reset or previous is None or previous['fingerprint'] != fingerprint:
            previous = {}
        profile = {'schema_version': 1, 'fingerprint': fingerprint,
                   'updated_at': datetime.now(timezone.utc).isoformat(),
                   'title_patterns': _merge(previous.get('title_patterns', []), title_patterns),
                   'dialog_samples': _merge(previous.get('dialog_samples', []), dialogs),
                   'statusbar_samples': _merge(previous.get('statusbar_samples', []), statuses)}
        if note is not None:
            profile['note'] = note
        elif 'note' in previous:
            profile['note'] = previous['note']
        SessionStore._write_json(path, profile)
    return {'profile_path': str(path), 'fingerprint': fingerprint, 'updated_at': profile['updated_at'],
            'sample_counts': {key: len(profile[key]) for key in
                              ('title_patterns', 'dialog_samples', 'statusbar_samples')},
            'read_only': False, 'diagnostics_only': True}
