# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).
"""Exercise the real Workbench tool bridge without a model or a Web server."""
import json
from threading import Event
from types import SimpleNamespace
from urllib.request import ProxyHandler, Request, build_opener

from application.read_delivery import assemble_read_pages


class FakeDshRuntime:
    def __init__(self, url, token, handler, instances, call_ids):
        self.url, self.token, self.handler = url, token, handler
        self.started = False
        self.resumed = None
        self.closed = Event()
        self.call_ids = call_ids
        self.reused_units = set()
        self.opener = build_opener(ProxyHandler({}))
        instances.append(self)

    def start(self):
        self.started = True

    def resume(self, session_id):
        assert self.started
        self.resumed = session_id

    def close(self):
        self.closed.set()

    def request(self, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.url + path, data=data,
                          headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        with self.opener.open(request, timeout=10) as response:
            return json.load(response)

    def invoke(self, name, **args):
        return self.request('/invoke', {'session_id': self.session_id, 'call_id': str(next(self.call_ids)),
                                        'name': name, 'arguments': args})

    def tool(self, name, **args):
        envelope = self.invoke(name, **args)
        assert envelope['ok'], envelope
        return envelope['data']

    def read(self, name, *, repeated_arguments=None, **args):
        pages, units = [], {}
        while True:
            data = self.tool(name, **args)
            entries = []
            for key, unit_id in data.get('conversation_unit_ids', {}).items():
                if data['context_schema_version'] == 4:
                    parts = key.strip('/').split('/')
                    container = data['document']
                    for part in parts[:-1]:
                        container = container[int(part) if isinstance(container, list) else part]
                    key = int(parts[-1]) if isinstance(container, list) else parts[-1]
                else:
                    container = data['objects']
                entries.append((container, key, unit_id))
            missing = list(dict.fromkeys(unit_id for container, key, unit_id in entries
                                        if '$conversation_ref' in container[key]))
            if missing:
                self.reused_units.update(missing)
                units.update(self.tool('gxworks_read_context_unit', ids=missing)['units'])
            for container, key, unit_id in entries:
                if '$conversation_ref' in container[key]:
                    container[key] = units[unit_id]
                else:
                    units[unit_id] = container[key]
            pages.append({'data': data})
            step = data['delivery']['next']
            if step is None:
                if repeated_arguments:
                    assert len(pages) > 1
                return pages[0]['data']['delivery']['document_id'], assemble_read_pages(pages), units
            if repeated_arguments:
                assert set(step['arguments']) == {'cursor'}
            name, args = step['tool'], {**step['arguments'], **(repeated_arguments or {})}

    def events(self, *frames):
        assert self.request('/event', {'session_id': self.session_id, 'frames': frames})['ok']

    def run(self, blocks, *, session_id, on_notification):
        assert self.started and not self.closed.is_set()
        self.session_id = session_id
        self.prompt = json.loads(blocks[0]['text'])
        on_notification(SimpleNamespace(method='session.event', payload={
            'sessionId': session_id, 'event': {'type': 'agent/inbox/spliced'},
        }))
        self.handler(self)
        return SimpleNamespace(final_response='Offline response')
