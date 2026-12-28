# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Advisory scan checks over sampled ladder guards and physical operand spans."""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
import json
import re

from plc.ir import build_scan_view
from plc.instruction_binding import integer_operand
from plc.scan_flow import ScanStep, StorageRegion, implies, incremented_device
from plc.validation import device_address_radix, parse_device_address, SUPPORTED_PLC_MODELS

SNAPSHOT = 'STATE_SNAPSHOT_DISCONNECTED'
OVERLAP = 'PERSISTENT_STORAGE_OVERLAP'
REPEAT = 'REPEATED_EVENT_ACCOUNTING'
STEP = 'SINGLE_STEP_PERMIT_BYPASS'
COUNTER_DIRECTION = 'COUNTER_DIRECTION_BIT_MISMATCH'
SCAN_RULES = (SNAPSHOT, OVERLAP, REPEAT, STEP, COUNTER_DIRECTION)
_MOVES = {'MOV', 'DMOV', 'MOVP', 'DMOVP'}
_WORD = re.compile(r'(?:D|R|ZR|W|SD|SW)[0-9A-F]+$')
_SINGLE = re.compile(r'单步|步进按钮|single[-_ ]?step|step[ _-]?(?:button|mode)|寸動|ステップ運転', re.I)
_AUTO = re.compile(r'自动模式|自动运行|auto(?:matic)?[ _-]?(?:mode|run)|自動運転', re.I)


def scan_warnings(findings):
    """Bound the advisory subset independently of audit and normalization data."""
    rows = []
    total = used = 0
    truncated = False
    for item in findings:
        if not isinstance(item, Mapping) or item.get('code') not in SCAN_RULES or item.get('severity') != 'warning':
            continue
        total += 1
        if len(rows) >= 8 or used >= 4000:
            continue
        row = {'code': item['code'], 'severity': 'warning'}
        for field in ('message', 'suggestion'):
            text = item.get(field)
            if isinstance(text, str):
                row[field] = text[:240]
                truncated |= len(text) > 240
        for field in ('addresses', 'network_refs', 'rung_ids', 'evidence'):
            values = item.get(field, ())
            if not isinstance(values, (list, tuple)):
                continue
            limit, width = (6, 160) if field == 'evidence' else (12, 48)
            if field == 'rung_ids':
                selected = [v for v in values[:limit] if type(v) is int]
            else:
                selected = [v[:width] for v in values[:limit] if isinstance(v, str)]
            truncated |= len(values) != len(selected) or list(values[:limit]) != selected
            row[field] = selected
        # Keep the first location even for a long multibyte witness. GX3
        # reserves 2400 bytes including its own rung index and path.
        size = len(json.dumps(row, ensure_ascii=False).encode('utf-8'))
        for field in ('evidence', 'network_refs', 'addresses', 'rung_ids'):
            while len(row.get(field, ())) > 1 and size > 2200:
                truncated = True
                size -= len(json.dumps(row[field].pop(), ensure_ascii=False).encode('utf-8')) + 2
        used += size + 2
        if used <= 4000:
            rows.append(row)
    return {'items': rows, 'total_count': total, 'truncated': truncated or total > len(rows)}


def _terms(step, relation):
    return {t.device for path in step.guard or () for t in path if t.device and t.relation == relation}


def _mandatory(step, relation='on'):
    return {device for device in _terms(step, relation) if step.requires(device, relation)}


def _enable_examples(steps):
    """Keep two sampled alternatives as witnesses, never the entire trace."""
    seen = set()
    for step in steps:
        if not step.writes:
            continue
        for path in step.guard or ():
            terms = tuple(t.key for t in path)
            if not terms or terms in seen:
                continue
            seen.add(terms)
            text = '&'.join(f'{d}{op}{v}' if v is not None else f'{op}({d})' for d, op, v in terms[:6])
            yield f'enable[{step.network}:{step.instruction_index}]={text}' + ('&…' if len(terms) > 6 else '')
            if len(seen) == 2:
                return


def _diagnostic(code, steps, devices, message, suggestion, *, trigger, unknown, evidence=(), high=False):
    from plc.static_analysis import _finding
    ordered = sorted({s.position: s for s in steps}.values(), key=lambda s: s.position)
    return _finding(code, 'warning', message, suggestion, addresses=devices,
                    networks=[s.network for s in ordered], rung_ids=[s.rung_id for s in ordered],
                    paths=[s.path for s in ordered],
                    evidence=[f'trigger={trigger}', 'unknown=' + ','.join(unknown),
                              'risk=high' if high else 'risk=possible', *evidence, *_enable_examples(ordered)],
                    confidence='high' if high else 'medium')


def _copy_source(step):
    if step.op in {'MOV', 'DMOV'} and len(step.args) == 2:
        return step.args[0]
    if step.op in {'ADD', '+', 'SUB', '-'} and len(step.args) == 3 and integer_operand(step.args[1]) == 0:
        return step.args[0]
    return None


def _stable(x, y, writers):
    lo, hi = sorted((x.position, y.position))
    return not any(lo < s.position < hi for s in writers.get(x.device, ()))


def _covers(guard, required, writers, always_on=()):
    """Implication for sampled contacts, including intervening coil changes."""
    if not implies(guard, required, always_on):
        return False
    return all(any(all((x.device in always_on and x.relation == 'on') or
                       any(x.key == y.key and _stable(x, y, writers) for y in path)
                       for x in needed) for needed in required) for path in guard)


def _same_enable(a, b, writers):
    return bool(a.guard) and (a.guard == b.guard or
                              _covers(a.guard, b.guard, writers) and _covers(b.guard, a.guard, writers))


def _sync_path(view, writers, source, dest, before, path):
    """Walk reaching definitions backwards. A later change of the owner
    does not invalidate an already sampled snapshot. A clobbered copy does.
    """
    while dest != source:
        if dest in view.external_writes:
            return False
        writer = next((s for s in reversed(writers.get(dest, ())) if s.position < before
                       and not any(s.requires(d) for d in view.first_scan)), None)
        if not writer or writer.trigger != 'level' or writer.args[-1:] != (dest,):
            return False
        cyclic = tuple(tuple(t for t in p if not (t.device in view.first_scan and t.relation == 'off'))
                       for p in writer.guard or ())
        if not _covers((path,), cyclic, writers, view.always_on):
            return False
        dest, before = _copy_source(writer), writer.position
        if not dest:
            return False
    return True


def _snapshots(view, writers):
    transfers, samples = defaultdict(list), defaultdict(list)
    by_pos = {s.position: s for s in view.steps}
    for step in view.steps:
        if not step.writes or not step.guard:
            continue
        target = step.args[-1] if step.op in _MOVES and step.constant is not None else ''
        for path in step.guard:
            for t in path:
                if (t.relation == '=' and isinstance(t.value, int) and _WORD.fullmatch(t.device)
                        and t.device != target and t.device not in view.external_writes):
                    samples[t.device].append((t, step, path))
                    if target in step.writes and _WORD.fullmatch(target):
                        transfers[t.device, target].append((t, step, path))
    for (sample, owner), rows in transfers.items():
        states = {t.value for t, _, _ in rows}
        next_states = {s.constant for _, s, _ in rows}
        # A result/grade selected by several states is not itself a state
        # register. Require evidence that a written value can feed a test.
        if (len(states) < 2 or len(next_states) < 2 or not states.intersection(next_states)
                or owner in view.external_writes):
            continue
        reads = samples[sample]
        first = min(t.position for t, _, _ in reads)
        # An unconditional commit after all next-state writes is also a
        # legitimate double buffer, provided no sample reader follows it.
        last_read = max(s.position for s in view.steps if sample in s.reads)
        last_write = max(s.position for s in writers[owner])
        initialized = any(s.position < first and
                          (s.constant is not None and any(s.requires(d) for d in view.first_scan)
                           or _copy_source(s) == sample and owner in s.writes)
                          for s in (*writers.get(sample, ()), *writers[owner]))
        if initialized and any(s.position > max(last_read, last_write) and _copy_source(s) == owner
                               and s.trigger == 'level' and implies(((),), s.guard, view.always_on)
                               and s is writers[sample][-1] for s in writers.get(sample, ())):
            continue
        failed = [(t, s) for t, s, path in reads
                  if not any(c.device in view.first_scan and c.relation == 'on' for c in path)
                  and not _sync_path(view, writers, owner, sample, t.position, path)]
        if not failed:
            continue
        definitions = writers.get(sample, ())
        cold = bool(definitions) and all(any(s.requires(d) for d in view.first_scan) for s in definitions)
        reason = '仅找到首扫初始化' if cold else '未找到循环赋值' if not definitions else '同步位置或使能未覆盖读取'
        affected = [s for t, s in failed] + [by_pos[t.position] for t, s in failed] + [s for _, s, _ in rows]
        yield _diagnostic(SNAPSHOT, [*definitions, *affected], [sample, owner],
                          f'{sample} 的比较控制多个状态写入 {owner}，但读前{reason}，快照可能失联。',
                          f'核对每扫描 {owner} → {sample} 的同步和复位顺序，或明确外部更新来源。',
                          trigger=f'{sample} in {sorted(states)[:16]}',
                          unknown=['external_update', 'indirect_or_encoded_copy'],
                          evidence=[f'flow={owner}->{sample}', f'first_read={failed[0][0].position}',
                                    f'first_scan_only={cold}'], high=cold or not definitions)


def _coalesce(intervals):
    merged = []
    for first, last in sorted(intervals):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(last, merged[-1][1]))
        else:
            merged.append((first, last))
    return merged


def _exclusive(a, b, writers):
    """Disjoint enables are useful for scratch space, not retained histories."""
    def disjoint(p, q):
        return any(x.device == y.device and _stable(x, y, writers) and (
            {x.relation, y.relation} == {'on', 'off'} or
            x.relation == y.relation == '=' and isinstance(x.value, int)
            and isinstance(y.value, int) and x.value != y.value)
            for x in p for y in q)
    return bool(a.guard and b.guard) and all(disjoint(p, q) for p in a.guard for q in b.guard)


def _pointer(step, region, writers):
    device = region.index
    before = step.position
    for _ in range(6):
        source = next((s for s in reversed(writers.get(device, ())) if s.position < before), None)
        if not source:
            return device
        if source.op not in {'MOV', 'MUL', '*', 'ADD', '+'} or len(source.reads) != 1:
            return device
        device, = source.reads
        before = source.position
    return device


def _persistent_groups(view, writers, config, model):
    groups = defaultdict(list)
    for step in view.steps:
        for region in step.regions:
            if region.access != 'write' or region.unit != 'words' or not region.index:
                continue
            ptr = _pointer(step, region, writers)
            groups[region.space, region.index, ptr, region.offsets].append((step, region))
    for (_, index, ptr, offsets), records in groups.items():
        retained = any(incremented_device(w) == ptr for w in writers.get(ptr, ()))
        yield records, retained, [index, ptr]
    if model in SUPPORTED_PLC_MODELS:
        for first, last in config.get('persistent_ranges', ()):
            a, b = parse_device_address(first, model), parse_device_address(last, model)
            if a and b and a[0] == b[0] and a[1] <= b[1]:
                region = StorageRegion('write', a[0], device_address_radix(a[0], model),
                                       a[1], b[1] - a[1] + 1, 'words')
                yield [(None, region)], True, [first, last]


def _overlaps(view, writers, config, model, reuse):
    fixed, multi_reads = [], set()
    for step in view.steps:
        for region in step.regions:
            if region.index or region.unit != 'words' or not region.intervals:
                continue
            if region.access == 'write':
                fixed.append((step, region))
            elif 1 < region.length <= 8:
                multi_reads.update(region.address(i) for i in range(region.start, region.start + region.length))
        if step.op in {'BMOV', 'BMOVP'} and step.reads & step.writes:
            # Unknown M8024 puts both buffers in both access sets. Test
            # one direction, since actual internal overlap is symmetric.
            reads, writes = step.reads, step.writes
            if 'bmov_direction' in step.unknown:
                from plc.ir import analyze_instruction_access
                reads, writes = analyze_instruction_access(step.op, step.args, plc_model=model,
                                                            device_state={'M8024': False})
            if set(reads).intersection(writes):
                reuse.append(dict(network=step.network, reason='block_copy_internal_overlap'))
    for records, retained, devices in _persistent_groups(view, writers, config, model):
        sample = records[0][1]
        slots = _coalesce(interval for _, region in records for interval in region.intervals)
        hits, candidates = [], []
        for step, region in fixed:
            if region.space != sample.space or any(step is s for s, _ in records):
                continue
            if region.length == 1 and region.address(region.start) not in multi_reads:
                continue
            if step.op in {'ZRST', 'FMOV', 'FMOVP', 'DFMOV', 'DFMOVP'} and any(
                    step.requires(d) for d in view.first_scan):
                continue
            start, end = region.intervals[0]
            parts = [(max(a, start), min(b, end)) for a, b in slots if a <= end and start <= b]
            if not parts and (slots or end < min(r.start for _, r in records)):
                continue
            if not retained and all(_exclusive(step, s, writers) for s, _ in records):
                reuse.append(dict(network=step.network, reason='exclusive_scratch_enables'))
                continue
            hits.extend(parts)
            candidates.append(step)
        if not candidates:
            continue
        indexed = [s for s, _ in records if s]
        spans = [(sample.address(a), sample.address(b)) for a, b in _coalesce(hits)]
        unknown = ['storage_lifetime'] if not retained else ['external_invalidation']
        if spans:
            text = ', '.join(a + ('–' + b if a != b else '') for a, b in spans[:8])
            evidence = ['intersection=' + text, f'points={sum(b-a+1 for a,b in _coalesce(hits))}']
            if sample.index and sample.offsets:
                evidence.append(f'{sample.index}={sample.offsets[0]}..{sample.offsets[-1]} stride={sample.stride}')
            devices = [*devices, *(addr for span in spans for addr in span)]
        else:
            text = sample.address(sample.start) + sample.index + '（索引范围未知）'
            unknown.append(sample.unknown or 'index_domain')
            evidence = ['intersection=unknown']
            devices = [*devices, sample.address(sample.start)]
        yield _diagnostic(OVERLAP, [*candidates, *indexed], devices,
                          f'运算写区可能覆盖{"持久" if retained else "索引"}数据区 {text}。',
                          '核对完整结果字数和记录存活期，分开分配仍在使用的存储区。',
                          trigger='writes=' + ','.join(sorted({s.op for s in candidates})),
                          unknown=unknown, evidence=evidence, high=bool(retained and spans))


def _held_flag(bit, writers, always_on):
    # Reset on departure or on a different event is normal. A flag that is
    # cleared every scan cannot debounce a held recording step.
    return not any(s.op == 'RST' and implies(((),), s.guard, always_on)
                   for s in writers.get(bit, ()))


def _one_shot(step, writers, always_on):
    if step.trigger in {'rising', 'falling'}:
        return True
    for bit in _mandatory(step, 'off'):
        for flag in writers.get(bit, ()):
            if (flag.op == 'SET' and flag.trigger == 'level' and _held_flag(bit, writers, always_on)
                    and _covers(step.guard, flag.guard, writers)):
                # An NC contact sampled before SET protects every tap of the
                # saved accumulator. A later reread can lose part of the group.
                if all(t.position < flag.position for p in step.guard for t in p if t.device == bit):
                    return True
    for bit in _mandatory(step):
        owners = writers.get(bit, ())
        if len(owners) != 1 or owners[0].position >= step.position:
            continue
        permit = owners[0]
        if permit.op in {'PLS', 'PLF'} or permit.op == 'OUT' and permit.trigger in {'rising', 'falling'}:
            return True
        if permit.op == 'OUT' and any(
                flag.op == 'SET' and flag.requires(bit) and flag.position > permit.position
                and flag.trigger == 'level' and _held_flag(guard, writers, always_on)
                and _covers(step.guard, flag.guard, writers)
                for guard in _mandatory(permit, 'off') for flag in writers.get(guard, ())):
            return True
    return False


def _may_alias(step, address):
    """An indirect or partial write need not appear in the scalar writer map."""
    for region in step.regions:
        if region.access != 'write' or not address.startswith(region.space):
            continue
        try:
            point = int(address[len(region.space):], region.radix)
        except ValueError:
            continue
        spans = region.intervals
        if not spans or any(lo <= point <= hi for lo, hi in spans):
            return True
    return False


def _decoded_states(view, writers):
    """A single OUT samples a single 16-bit equality, not a live alias."""
    tests = {s.position for s in view.steps if s.op in {'LD=', 'AND=', 'OR='}}
    indirect = [s for s in view.steps if any(r.access == 'write' and (r.index or r.unknown or r.bit_offset is not None)
                                           for r in s.regions)]
    decoded = {}
    for coil in view.steps:
        if (coil.op != 'OUT' or len(coil.args) != 1 or not coil.guard or coil.unknown
                or coil.trigger != 'level'):
            continue
        bit, = coil.args
        if (not re.fullmatch(r'(?:M|L|B|Y)[0-9A-F]+', bit) or bit in view.external_writes
                or len(writers.get(bit, ())) != 1 or any(_may_alias(w, bit) for w in indirect)):
            continue
        terms = {t for path in coil.guard for t in path
                 if t.relation != 'on' or t.device not in view.always_on}
        if len(terms) != 1:
            continue
        test, = terms
        if (test.position not in tests or test.relation != '=' or type(test.value) is not int
                or not _WORD.fullmatch(test.device) or test.device in view.external_writes
                or not all(test in path for path in coil.guard)
                or any(test.position < w.position < coil.position for w in writers.get(test.device, ()))):
            continue
        decoded[bit] = test
    return decoded


def _decoded_exit(event, test, effects, view, writers):
    """Prove departure before the next sample for every exposed side effect."""
    coil, = writers[event]
    if any(t.position <= coil.position for s in effects for p in s.guard for t in p if t.device == event):
        return False
    word = test.device
    changes = writers.get(word, ())
    # Include writes early in the following scan. The same numeric value in
    # another literal spelling is not proof of departure.
    def leaves(step):
        return (step.op == 'MOV' and step.args[-1] == word and step.constant is not None
                and step.constant % 65536 != test.value % 65536)

    for move in reversed(changes):
        if move.position <= effects[-1].position:
            break
        if (leaves(move) and move.trigger == 'level' and move.requires(event)
                and all(_covers(s.guard, move.guard, writers, view.always_on) for s in effects)
                and all(leaves(s) for s in view.steps if (s.position > move.position or s.position < test.position)
                        and (word in s.writes or _may_alias(s, word)))):
            return True
    return False


def _repeated_events(view, writers, decoded):
    counters = [s for s in view.steps if incremented_device(s)]
    records = [s for s in view.steps if any(r.index and r.access == 'write' for r in s.regions)]
    if not counters:
        return
    grouped = defaultdict(list)
    for record in records:
        options = _mandatory(record) - view.always_on - view.first_scan
        # Prefer the latched recording step over a general RUN enable.
        options = [d for d in options if any(s.requires(d) for s in counters)]
        if options:
            event = max(sorted(options), key=lambda d: (
                any(s.op == 'SET' for s in writers.get(d, ())),
                d in decoded,
                -sum(s.requires(d) for s in counters)))
            grouped[event].append(record)
    for event, stores in grouped.items():
        counts = [s for s in counters if s.requires(event) and (event in decoded or any(
            implies(s.guard, record.guard) or implies(record.guard, s.guard) for record in stores))]
        effects = sorted([*counts, *stores], key=lambda s: s.position)
        unguarded = [s for s in effects if not _one_shot(s, writers, view.always_on)]
        if not unguarded:
            continue
        if event in decoded and _decoded_exit(event, decoded[event], unguarded, view, writers):
            continue
        entries = [s for s in writers.get(event, ()) if s.op == 'SET']
        exits = [s for s in writers.get(event, ()) if s.op == 'RST' and s.requires(event)]
        if event not in decoded and not entries and not exits and any(
                t.relation == '=' for s in stores for p in s.guard for t in p):
            # A word-state comparison can limit the lifetime independently
            # of a shared RUN relay. Do not treat the RUN relay as an event.
            continue
        marks = [s for s in view.steps if s.op == 'SET' and s.requires(event) and s.args
                 and any(r.requires(s.args[0]) for r in exits)]
        if len({incremented_device(s) for s in counts}) < 2 and not marks:
            continue
        locks = {bit for release in exits for bit in _mandatory(release, 'off')
                 if any(lock.op == 'SET' and _same_enable(lock, entry, writers)
                        and entry.position < effects[0].position and lock.position < release.position
                        for entry in entries for lock in writers.get(bit, ()))}
        # An exit that necessarily runs after the effects ends the event.
        def guaranteed_exit(release):
            if release.position <= effects[-1].position or release.trigger != 'level':
                return False
            flags = {m.args[0] for m in marks if m.position < release.position
                     and implies(stores[0].guard, m.guard, view.always_on)}
            return implies(stores[0].guard, release.guard, view.always_on | flags)

        if not locks and any(guaranteed_exit(s) for s in exits):
            continue
        unguarded_refs = list(dict.fromkeys(s.network for s in unguarded))
        facts = ['unguarded=' + ','.join(unguarded_refs[:16]) + (',…' if len(unguarded_refs) > 16 else '')]
        reread = {t.device for s in unguarded for p in s.guard for t in p if t.relation == 'off'
                  and any(w.op == 'SET' and w.requires(event) and effects[0].position < w.position < t.position
                          for w in writers.get(t.device, ()))}
        if reread:
            facts.append('reread_after_set=' + ','.join(sorted(reread)))
        if locks:
            facts.append('exit_delayed_by=' + ','.join(sorted(locks)))
        if marks:
            facts.append('completion_read_on_exit=' + ','.join(m.args[0] for m in marks))
        yield _diagnostic(REPEAT, [*entries, *effects, *marks, *exits],
                          [event, *locks, *(s.args[0] for s in marks),
                           *(incremented_device(s) for s in counts), *(s.args[-1] for s in stores)],
                          f'{event} 持续有效时，计数、写指针或历史槽位可能在下一扫描重复入账。'
                          + ('同扫描互锁推迟了记录步退出。' if locks else ''),
                          '写入前冻结本次事件许可，所有副作用共用该许可，完成后再确认。',
                          trigger=f'level({event})', unknown=['event_duration', 'external_reset'],
                          evidence=facts, high=bool(locks and marks))


@dataclass(frozen=True)
class _Transition:
    source: str
    target: str
    step: ScanStep
    read: int


def _transitions(view, writers, decoded):
    for s in view.steps:
        if not s.guard or not s.args:
            continue
        if s.op in _MOVES and s.constant is not None:
            target = s.args[-1]
            for path in s.guard:
                states = {decoded[t.device].value for t in path if t.relation == 'on'
                          and t.device in decoded and decoded[t.device].device == target}
                states.update(t.value for t in path if t.device == target and t.relation == '=')
                for t in path:
                    if (t.relation == 'on' and t.device in decoded and s.op == 'MOV'
                            and len(states) == 1 and writers[t.device][0].position < t.position
                            and s.requires(t.device)):
                        # The state was sampled at the comparator, not at the
                        # later contact. Adjacent coils may share a snapshot.
                        t = decoded[t.device]
                        if t.value % 65536 == s.constant % 65536:
                            continue
                    if t.device == target and t.relation == '=' and type(t.value) is int and t.value != s.constant:
                        yield _Transition(f'{target}={t.value}', f'{target}={s.constant}', s, t.position)
        if s.op != 'SET' or s.requires(s.args[0], 'off'):
            continue
        for old in sorted(_mandatory(s)):
            if old == s.args[0]:
                continue
            if any(r.op == 'RST' and _same_enable(r, s, writers) for r in writers.get(old, ())):
                read = min(t.position for p in s.guard for t in p if t.device == old)
                yield _Transition(old, s.args[0], s, read)


def _permits(path, writers, auto, external, *, legacy=False):
    """Trace positive contacts to one edge, retaining the latch across OUTs."""
    pending = deque((t, (), None) for t in path)
    budget = len(path) + 64
    while pending and budget:
        term, chain, latch = pending.popleft()
        budget -= 1
        if term.relation == 'rising' and term.device:
            yield term.device, latch, chain
        if (term.relation != 'on' or term.device in chain or len(chain) >= 4
                or (not legacy and term.device in external)):
            continue
        sources = [w for w in writers.get(term.device, ()) if w.op != 'RST']
        if len(sources) != 1:
            continue
        source, = sources
        if source.op not in {'OUT', 'PLS', 'SET'} or not source.guard:
            continue
        if source.op == 'SET':
            if latch is not None:
                continue  # clearing one latch need not consume the other
            latch = term
        via = (term.device, *chain)
        if source.trigger == 'rising':
            if not legacy and all(any(t.relation == 'on' and t.device in auto for t in branch)
                                  for branch in source.guard):
                continue
            for button in sorted(_terms(source, 'rising') or _mandatory(source)):
                yield button, latch, via
        elif not legacy and source.trigger == 'level' and source.position < term.position:
            for branch in source.guard:
                if any(t.relation == 'on' and t.device in auto for t in branch):
                    continue
                for t in branch:
                    if len(pending) >= budget:
                        break
                    if t.relation in ('on', 'rising'):
                        pending.append((t, via, latch))


def _consumed(latch, previous, writers, view):
    # An OUT may have sampled the pending bit before the state transition.
    # A later RST consumes it for next scan, not for that saved accumulator.
    return any(w.op == 'RST' and w.trigger == 'level'
               and (implies(((),), w.guard, view.always_on)
                    or w.position > latch.position and _covers(previous.step.guard, w.guard, writers, view.always_on))
               for w in writers.get(latch.device, ()))


def _blocked(term, previous, writers):
    """Would the preceding transition invalidate this newly sampled contact?"""
    op = {'on': 'RST', 'off': 'SET'}.get(term.relation)
    if not op:
        return False
    last = next((w for w in reversed(writers.get(term.device, ())) if w.position < term.position), None)
    return last is not None and last.op == op and _same_enable(last, previous.step, writers)


def _step_permits(view, writers, config, devices, decoded, *, legacy=False):
    if config.get('step_mode') == 'automatic':
        return
    names = {d: str(v.get('comment') or (v.get('io') or {}).get('label') or '')
             for d, v in devices.items()}
    single = {d for d, name in names.items() if _SINGLE.search(name)}
    auto = {d for d, name in names.items() if _AUTO.search(name)} - single
    requested = set(config.get('step_buttons', ()))
    if not single and not requested and config.get('step_mode') != 'single_step':
        return

    def in_mode(edge):
        return [p for p in edge.step.guard if not any(
            t.device in auto and t.relation == 'on' or t.device in single and t.relation == 'off'
            or (not legacy and t.device in view.first_scan and t.relation == 'on')
            for t in p)]

    edges = list(_transitions(view, writers, decoded))

    def permits(path):
        return _permits(path, writers, auto, view.external_writes, legacy=legacy)

    outgoing = defaultdict(list)
    for edge in edges:
        outgoing[edge.source].append(edge)
    covered = set()
    for entry in edges:
        if entry.source in covered:
            continue
        origins = [(button, via) for p in in_mode(entry) for button, _, via in permits(p)]
        pulses = {button for button, _ in origins}
        if requested:
            pulses &= requested
        if not pulses or not requested and config.get('step_mode') != 'single_step' and not (
                (pulses | _terms(entry.step, 'on') | {d for _, via in origins for d in via}) & single):
            continue
        pending = deque([entry])
        reached = {entry.target: entry}
        problems, reasons = [], set()
        while pending:
            previous = pending.popleft()
            for nxt in outgoing[previous.target]:
                paths = in_mode(nxt)
                if not paths:
                    continue
                for path in paths:
                    # A separate edge returning to the original value (e.g.
                    # an alarm acknowledgement) is not autonomous advancement.
                    if not legacy and nxt.target == entry.source and any(
                            t.relation == 'rising' and t.device not in pulses for t in path):
                        continue
                    # A stored permission is fresh only after consumption.
                    if not any(button in pulses and (latch is None or _blocked(latch, previous, writers)
                               or not legacy and _consumed(latch, previous, writers, view))
                               for button, latch, _ in permits(path)):
                        problems.append(nxt)
                        reasons.add('next_scan')
                    if previous.step.position < nxt.read and not any(
                            _blocked(t, previous, writers) for t in path):
                        problems.append(nxt)
                        reasons.add('same_scan')
                if nxt.target != entry.source and nxt.target not in reached:
                    reached[nxt.target] = nxt
                    pending.append(nxt)
        covered.update(reached)
        if not problems:
            continue
        # Reconstruct a connected witness. Sibling branches are not a path.
        witness = [problems[-1]]
        while witness[-1].source in reached:
            witness.append(reached[witness[-1].source])
        states = [e.target for e in reversed(witness)]
        buttons = sorted(pulses)
        chains = ['permit=' + '->'.join((button, *via)) for button, via in origins
                  if button in pulses and len(via) > 1]
        yield _diagnostic(STEP, [e.step for e in (*reached.values(), *problems)],
                          [*buttons, *(e.target.split('=')[0] for e in (*reached.values(), *problems))],
                          f'单步许可 {"/".join(buttons)} 进入 {entry.target} 后，'
                          f'到 {problems[0].target} 的转移可能无需新的按键沿。',
                          '每次转移消费一次许可，同时防止本扫描重复使用和下一扫描自行推进。',
                          trigger='rising(' + ','.join(buttons) + ')',
                          unknown=['feedback_timing', 'intentional_transient_steps'],
                          evidence=['path=' + '->'.join(states[:32]), 'advance=' + ','.join(sorted(reasons)),
                                    *chains[:2]])


def _counter_direction(view, writers, model):
    """Flag an orphan direct relay write only with an unpaired counter coil."""
    from plc.device_definitions import counter_direction_device
    # C246..C255 report direction through read-only relays. For writable
    # pairs, counter_direction_device verifies every member of the CPU menu.
    relays = {name: rows for name, rows in writers.items()
              if re.fullmatch(r'M82(?:[0-3]\d|4[0-5])', name)}
    if not relays:
        return
    referenced, coils, possible_resets = set(), {}, set()
    for step in view.steps:
        if (set(step.unknown) & {'unbound_label', 'unresolved_storage', 'external_write_order'}
                or any(r.space in {'M', 'C'} and (r.index or r.unknown) for r in step.regions)):
            return
        referenced.update(step.args)
        referenced.update(step.reads | step.writes)
        # Some source profiles report just the endpoints. A ZRST interval
        # between them still prevents an inference of an unused C or M.
        if step.op == 'ZRST' and len(step.args) == 2 and step.args[0].startswith(('C', 'M')):
            start, end = step.args
            prefix = start[0]
            if not (start[1:].isdigit() and end.startswith(prefix) and end[1:].isdigit()):
                return
            offset = 8000 if prefix == 'M' else 0
            possible_resets.update(f'{prefix}{i}' for i in range(
                max(int(start[1:]), offset + 200), min(int(end[1:]), offset + 245) + 1))
        for region in step.regions:
            if region.space == 'C':
                for lo, hi in region.intervals:
                    referenced.update(f'C{i}' for i in range(max(lo, 200), min(hi, 245) + 1))
        if step.op == 'OUT' and len(step.args) == 2 and re.fullmatch(r'C2(?:[0-3]\d|4[0-5])', step.args[0]):
            coils[step.args[0]] = step
    missing = {name: bit for name in coils if (bit := counter_direction_device(name, model))
               and bit not in writers and bit not in possible_resets
               and not any(_may_alias(step, bit) for step in view.steps)}
    if len(missing) != 1:
        return
    counter, expected = next(iter(missing.items()))
    unmatched = []
    for relay, rows in relays.items():
        owner = 'C' + str(int(relay[1:]) - 8000)
        direct = [row for row in rows if row.op in {'OUT', 'SET', 'RST', 'PLS', 'PLF'} and row.args == (relay,)]
        if (direct and owner not in referenced and owner not in possible_resets
                and counter_direction_device(owner, model) == relay):
            unmatched.append((relay, owner, direct))
    if len(unmatched) != 1:
        return
    relay, owner, direct = unmatched[0]
    yield _diagnostic(COUNTER_DIRECTION, [*direct, coils[counter]], [relay, owner, counter, expected],
                      f'{relay} 控制 {owner} 的计数方向，程序未引用 {owner}。'
                      f'{counter} 的方向位 {expected} 未写入。',
                      f'按 C(n) ↔ M(8000+n) 核对计数目标。若要控制 {counter}，请使用 {expected}。',
                      trigger='unpaired_counter_direction', unknown=['intended_counter'],
                      evidence=[f'{owner}={relay}', f'{counter}={expected}'])


def diagnose_scan(networks, *, plc_model, devices=None, config=None):
    view = build_scan_view(networks, plc_model=plc_model, config=config)
    if view.unknown:
        return [], [], view.unknown
    scan = (config or {}).get('scan') or {}
    writers = defaultdict(list)
    for step in view.steps:
        for device in step.writes:
            writers[device].append(step)
    from plc.runtime_semantics import _scan_revision
    legacy = _scan_revision.get() in {'before_menu_facts', 'before_decoders'}
    decoded = {} if legacy else _decoded_states(view, writers)
    if not legacy:
        # Source-only plans (including GX3 validation) may carry a rung
        # comment instead of a device table. Require one unambiguous button.
        devices = dict(devices or {})
        for network in networks:
            text = str(network.get('comment') or '')
            if _SINGLE.search(text) and not _AUTO.search(text):
                keys = {i['args'][0] for i in network.get('instructions', ())
                        if i.get('op') in {'LDP', 'ANDP', 'ORP'} and len(i.get('args', ())) == 1}
                if len(keys) == 1:
                    button, = keys
                    devices.setdefault(button, {'comment': text})
    reuse = []
    findings = [*_snapshots(view, writers), *_overlaps(view, writers, scan, plc_model, reuse),
                *_repeated_events(view, writers, decoded),
                *_step_permits(view, writers, scan, devices or {}, decoded, legacy=legacy)]
    if not legacy:
        findings.extend(_counter_direction(view, writers, plc_model))
    return findings, reuse, ()
