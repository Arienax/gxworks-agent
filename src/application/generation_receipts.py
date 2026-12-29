# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Local observations for explicitly bound generation handoffs.

A receipt says which context this runtime returned, not which text an external
model actually read or whether its candidate implements the specification.
Callers validate explicit references against the current project binding; expired
or outdated references require a fresh context rather than a different receipt.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path


DETAIL_REF = re.compile(r'(detail-[a-f0-9]{32})\.([a-f0-9]{32})')


class ToolReceiptStore:
    """Store completed tool receipts under the workspace's application state."""

    def __init__(self, directory):
        self.directory = Path(directory)

    def _path(self, kind, identity):
        prefix = "detail-" if kind == "normalization" else "(?:read-|generation-context-)"
        if isinstance(identity, str) and re.fullmatch(prefix + r"[a-f0-9]{32}", identity):
            return self.directory / kind / (identity + ".json")
        return None

    def write(self, kind, identity, value):
        from application.workspace import atomic_json
        path = self._path(kind, identity)
        if path is not None:
            atomic_json(path, value)

    def read(self, kind, identity):
        from application.workspace import read_json
        path = self._path(kind, identity)
        if path is None or not path.is_file():
            return None
        return read_json(path)

    def remove(self, kind, identity):
        path = self._path(kind, identity)
        if path is not None:
            path.unlink(missing_ok=True)

    def remember_read_binding(self, binding, document_id, receipt):
        if isinstance(binding, str) and re.fullmatch(r'[a-f0-9]{64}', binding):
            self.write(Path('read_bindings') / binding, document_id, {'receipt': receipt})

    def generation_reads(self, binding):
        if not isinstance(binding, str) or not re.fullmatch(r'[a-f0-9]{64}', binding):
            return {}
        kind = Path('read_bindings') / binding
        return {path.stem: record['receipt'] for path in sorted((self.directory / kind).glob('read-*.json'))
                if (record := self.read(kind, path.stem)) is not None}

    def remember_fact_read(self, scope, document_id, identities):
        kind = self._fact_directory(scope)
        self.write(kind, document_id, {'fact_ids': sorted(identities)})

    def fact_reads(self, scope, identities):
        kind = self._fact_directory(scope)
        for path in sorted((self.directory / kind).glob('read-*.json')):
            record = self.read(kind, path.stem)
            if record and identities.intersection(record['fact_ids']):
                yield path.stem

    @staticmethod
    def _fact_directory(scope):
        return Path('fact_reads') / hashlib.sha256(repr(scope).encode('utf-8')).hexdigest()


class ReceiptOwnerConflict(Exception):
    """A different caller tried to claim an existing operation's receipt."""


class NormalizationReceipts:
    """One immutable normalization per operation, with opaque, read-only page handles."""

    def __init__(self, store, *, clock=time.time, ttl=86400):
        self.store = store
        self.clock, self.ttl = clock, ttl
        self._lock = threading.Lock()
        self._session = {}

    @staticmethod
    def _slot(binding):
        # A second caller replaying the same proposal must find the existing
        # owner, not create a second copy under a different principal.
        operation = {key: value for key, value in binding.items() if key != 'subject'}
        key = json.dumps(operation, sort_keys=True, separators=(',', ':')).encode()
        return 'detail-' + hashlib.sha256(key).hexdigest()[:32]

    def _read(self, slot):
        return self.store.read('normalization', slot) if self.store else self._session.get(slot)

    def remember(self, binding, normalization, *, result=None):
        """Stage before consent. Only a confirmed result can issue a reference."""
        slot = self._slot(binding)
        with self._lock:
            now = self.clock()
            record = self._read(slot)
            if record is None:
                record = {'binding': binding, 'normalization': copy.deepcopy(normalization),
                          'expires_at': now + self.ttl}
            elif record['binding']['subject'] != binding['subject']:
                raise ReceiptOwnerConflict()
            elif (record['binding'] != binding or record['normalization'] != normalization
                  or record['expires_at'] <= now or record.get('result') not in (None, result)):
                return None
            elif result == record.get('result'):
                return self._marker(slot, record) if result else None
            if result:
                count = len(normalization['skipped']) + len(normalization['changes'])
                # Every row can start a page, even when a caller changes its budget.
                # Mint these once so a read never writes or extends the lifetime.
                record = dict(record, result=result, pages=[uuid.uuid4().hex for _ in range(count)])
            if self.store is None:
                self._session[slot] = record
            else:
                self.store.write('normalization', slot, record)
            return self._marker(slot, record) if result else None

    def _marker(self, slot, record):
        pages = record['pages']
        if (not isinstance(pages, list) or not pages
                or len(pages) != sum(len(record['normalization'][key]) for key in ('skipped', 'changes'))
                or not all(re.fullmatch(r'[a-f0-9]{32}', key) for key in pages)):
            return None
        persistent = self.store and not record['result'].get('source_ref')
        return {'detail_ref': slot + '.' + record['pages'][0],
                'lifetime': 'workspace' if persistent else 'session', 'expires_at': record['expires_at']}

    def restore(self, arguments, *, subject, project_id, version_id, active_version_id=None, inspection=None,
                verify_operation=None):
        from agent_runtime.tool_errors import ToolPreconditionError
        from application.context_units import normalization_page
        from application.normalization_receipts import matches_publication, public_normalization
        unavailable = ToolPreconditionError('DETAIL_UNAVAILABLE', '明细不可用，请核对调用身份、工程、版本或文件快照。')
        match = DETAIL_REF.fullmatch(arguments.get('id', ''))
        if not match or not subject:
            raise unavailable
        slot, handle = match.groups()
        try:
            with self._lock:
                record = self._read(slot)
            if not record or not record.get('result'):
                raise unavailable
            binding = record['binding']
            result = record['result']
            if (slot != self._slot(binding) or binding['subject'] != subject
                    or (result.get('platform') != 'gx3' and binding['project_id'] != project_id)):
                raise unavailable
            offset = record['pages'].index(handle)
            if record['expires_at'] <= self.clock():
                raise ToolPreconditionError('DETAIL_EXPIRED', '明细引用已过期。')
            if result.get('platform') == 'gx3':
                if inspection is None or not matches_publication(result, inspection):
                    raise unavailable
            elif (version_id != result['version_id'] and not (
                    version_id and version_id == binding.get('base_version_id')
                    and active_version_id == result['version_id'])):
                raise unavailable
            elif verify_operation is not None and not verify_operation(binding, result):
                raise unavailable
            if not self._marker(slot, record):
                raise unavailable
            return normalization_page(arguments, public_normalization(record['normalization']),
                                      offset, slot, record['pages'])
        except ToolPreconditionError:
            raise
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
            raise unavailable from error


class GenerationReceiptCache:
    def __init__(self, capacity=32, *, store=None):
        self.capacity = max(1, int(capacity))
        self._items = OrderedDict()
        self._lock = threading.Lock()
        self._store = store

    def remember(self, binding, handoff):
        receipt_id = "generation-context-" + uuid.uuid4().hex
        with self._lock:
            self._items[receipt_id] = (binding, copy.deepcopy(handoff))
            if self._store is not None:
                self._store.write("generation", receipt_id, {"binding": binding, "handoff": handoff})
            while len(self._items) > self.capacity:
                self._items.popitem(last=False)
        return receipt_id

    def resolve(self, receipt_id, binding):
        with self._lock:
            record = self._items.get(receipt_id)
            if record is None and self._store is not None:
                saved = self._store.read("generation", receipt_id)
                if saved is not None:
                    record = saved["binding"], saved["handoff"]
            if record is None or record[0] != binding:
                return None
            if receipt_id in self._items:
                self._items.move_to_end(receipt_id)
            return copy.deepcopy(record[1])
