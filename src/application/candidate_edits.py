# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Short-lived edits to rejected, unsaved compact Ladder requests."""
from collections import OrderedDict
from copy import deepcopy
import json
import re
from threading import Lock
from uuid import uuid4

from agent_runtime.tool_errors import ToolPreconditionError


REPAIR_GUIDANCE = (
    '收到 repair_id 后，局部修复的顶层业务参数只传 ladder。'
    '示例 {"ladder":{"repair_id":"…","repairs":[{"index":0,"rung":{"b":[{"i":["NO X0"],"o":["COIL Y0"]}]}}]}}。'
    '使用回执中的 repair_id 和 allowed_indexes，index 是原 r 数组从 0 开始的下标，rung 是修正后的完整梯级。'
    '不要重传 program_name、其他设置或 implementation_review。'
)


def require_repair_task(args, receipt):
    if args.get('generation_context_id', receipt) != receipt:
        raise ToolPreconditionError('CANDIDATE_REPAIR_CONFLICT', '修复需沿用原生成任务。' + REPAIR_GUIDANCE)


def candidate_arguments(args):
    """Recover only unambiguous transport envelopes, before schema checks."""
    if 'ladder' not in args:
        keys = args.keys() & {'r', 'rungs', 'result', 'program', 'decisions', 'open_items', 'device_comments'}
        if len(keys & {'r', 'rungs', 'result', 'program'}) == 1:
            args = {**{k: v for k, v in args.items() if k not in keys},
                    'ladder': {k: v for k, v in args.items() if k in keys}}
    ladder = args.get('ladder')
    if isinstance(ladder, str):
        from application.compact_protocol import decode_compact, CompactProtocolError
        try:
            ladder = decode_compact(ladder)
        except CompactProtocolError:
            return args
    return {**args, 'ladder': ladder} if isinstance(ladder, dict) else args


def _rows(ladder):
    if not isinstance(ladder, dict):
        return None
    program = ladder.get('result', ladder)
    if isinstance(program, dict):
        program = program.get('program', program)
    if not isinstance(program, dict) or set(program) - {'r', 'device_comments', 'decisions', 'open_items'}:
        return None
    rows = program.get('r')
    if (isinstance(rows, list) and rows
            and all(isinstance(row, dict) and set(row) <= {'h', 's', 'c', 'b', 'i', 'o'} for row in rows)
            and not re.search(r'"\s*FRAG\b', json.dumps(rows, ensure_ascii=False), re.I)):
        return rows
    return None


def _devices(value):
    from plc.device_identity import canonical_reference_device, reference_device_tokens
    text = json.dumps(value, ensure_ascii=False)
    return {canonical_reference_device(device) for device in reference_device_tokens(text)}


def check_edit_devices(added, requirement, specification):
    """Permit already submitted devices and explicit task addresses."""
    if not added:
        return
    allowed = _devices([requirement, (specification or {}).get('io_bindings', ()),
                        (specification or {}).get('io_table', ())])
    if added - allowed:
        raise ToolPreconditionError('CANDIDATE_REPAIR_SCOPE',
            '局部修复不能引入原程序和需求之外的地址。需要重新分配时，请提交完整候选。',
            details={'added_addresses': sorted(added - allowed)[:16]})


class CandidateEdits:
    """Keep model submissions private. Every edit runs through ordinary review again."""
    def __init__(self):
        self._items = OrderedDict()
        self._lock = Lock()

    def offer(self, args, error):
        receipt = args.get('generation_context_id')
        if not receipt:
            return
        rows = _rows(args.get('ladder'))
        if not rows:
            return
        indexes = set()
        if error.code == 'CANDIDATE_BEHAVIOR_MISMATCH':
            indexes.update(error.details['behavior_result'].get('network_indexes', ()))
        elif error.code == 'INSTRUCTION_BINDING_FAILED':
            for issue in error.details['binding_issues']:
                match = re.match(r'^\$\.rungs\[(\d+)\]', issue['path'])
                if match:
                    indexes.add(int(match[1]))
        elif error.code == 'INVALID_COMPACT_LADDER':
            match = re.match(r'^content\.r\.(\d+)(?:\.|$)', error.details['path'])
            if match:
                indexes.add(int(match[1]))
        if not indexes or not all(type(i) is int and 0 <= i < len(rows) for i in indexes):
            return
        saved = {k: v for k, v in args.items() if not k.startswith('_')}
        if len(json.dumps(saved, ensure_ascii=False).encode()) > 512000:
            return
        identity = uuid4().hex
        with self._lock:
            self._items[identity] = (deepcopy(saved), indexes)
            if len(self._items) > 8:
                self._items.popitem(last=False)
        indexes = sorted(indexes)
        snippets = [{'index': i, 'rung': rows[i]} for i in indexes[:3]]
        if len(json.dumps(snippets, ensure_ascii=False).encode()) <= 1600:
            error.details['rejected_rungs'] = deepcopy(snippets)
        error.details.update(repair_id=identity, allowed_indexes=indexes,
                             repair_instruction=REPAIR_GUIDANCE)

    def expand(self, args):
        value = args['ladder']
        if 'repair_id' not in value:
            return args
        identity = value['repair_id']
        with self._lock:
            record = self._items.get(identity) if isinstance(identity, str) else None
            if not record:
                raise ToolPreconditionError('CANDIDATE_REPAIR_EXPIRED', '未找到本次临时候选，请按当前工程上下文提交。')
            saved, indexes = record
            require_repair_task(args, saved['generation_context_id'])
            extra = set(args) - {'ladder', 'generation_context_id', 'implementation_review'}
            # A repeated name is redundant only against this live submission.
            # Never infer a default, trim, case-fold or change the caller's args.
            if isinstance(saved.get('program_name'), str) and args.get('program_name') == saved['program_name']:
                extra.discard('program_name')
            if extra:
                raise ToolPreconditionError('CANDIDATE_REPAIR_CONFLICT', '修复需沿用原程序设置。' + REPAIR_GUIDANCE)
        edits = value.get('repairs')
        if set(value) != {'repair_id', 'repairs'} or not isinstance(edits, list) or not edits:
            raise ToolPreconditionError('INVALID_ARGUMENTS', 'ladder 需要 repair_id 和非空 repairs 数组。' + REPAIR_GUIDANCE)
        restored = deepcopy(saved)
        rows = _rows(restored['ladder'])
        seen = set()
        for edit in edits:
            if (not isinstance(edit, dict) or set(edit) != {'index', 'rung'} or not isinstance(edit['rung'], dict)
                    or type(edit['index']) is not int or edit['index'] not in indexes or edit['index'] in seen):
                raise ToolPreconditionError('CANDIDATE_REPAIR_SCOPE', '每个修复项需提供唯一的允许位置和完整梯级。',
                                            details={'allowed_indexes': sorted(indexes)})
            rows[edit['index']] = edit['rung']
            seen.add(edit['index'])
        prior = _rows(saved['ladder'])
        if rows == prior:
            raise ToolPreconditionError('REPAIR_NO_PROGRESS', '梯级没有变化，请根据原诊断重新判断。')
        if _rows(restored['ladder']) is None:
            raise ToolPreconditionError('CANDIDATE_REPAIR_SCOPE', '局部修复只接受普通梯级，不能扩展为多梯级结构。')
        if 'implementation_review' in args and args['implementation_review'] != restored.get('implementation_review'):
            raise ToolPreconditionError('CANDIDATE_REPAIR_CONFLICT', '局部修复需沿用原实现审阅记录。' + REPAIR_GUIDANCE)
        restored['_added_devices'] = _devices([rows[i] for i in seen]) - _devices(prior)
        # Registry checks the original receipt against current project, CPU,
        # specification, source, version and Direct inputs before executing.
        return restored

    def discard(self, identity):
        if isinstance(identity, str):
            with self._lock:
                self._items.pop(identity, None)
