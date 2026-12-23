# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-bound maintainability findings for FBD networks."""
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations
import re

from .models import COIL_NODE_KINDS, GRAPH_CONTACT_NODE_KINDS, GXWFormatError, NodeKind
from .structured_pou import structured_block_text


_CALLS = {NodeKind.FUNCTION, NodeKind.FUNCTION_BLOCK}
_READS = GRAPH_CONTACT_NODE_KINDS | {NodeKind.INPUT, NodeKind.INOUT}
_WRITES = COIL_NODE_KINDS | {NodeKind.OUTPUT, NodeKind.INOUT}
_STANDARD_STREAMS = {'iec.lif', 'iecfunction.lif', 'melsec.lif', 'melsecfunction.lif'}
_STATE_NAMES = {'s', 's1', 'set', 'r', 'r1', 'rst', 'reset'}
_STANDARD_STATE = re.compile(r'(?:TON|TOF|TP|CTU|CTD|CTUD)(?:_E|_10|_10_E)?$', re.I)
_BUSINESS_TITLES = re.compile(r'(?:network|net|block|logic|fbd|网络|程序段|逻辑)\s*[_ -]?\s*\d*$', re.I)
_INTERLOCK_NAMES = tuple(re.compile(f'(?P<first>{first})|(?P<second>{second})', re.I) for first, second in (
    ('forward|fwd|正转', 'reverse|rev|反转'),
    ('extend|伸出', 'retract|缩回'),
    ('open|打开', 'close|关闭'),
))


class FBDReuseError(GXWFormatError):
    """An explicitly requested reuse constraint failed on the bound graph."""


def _block_text(block):
    try:
        return structured_block_text(block.raw_header)
    except GXWFormatError:
        return '', ''


def _block_keys(program):
    from .structured_pou_writer import serialize_structured_node, serialize_structured_wire
    from .models import StructuredNode, StructuredWire

    for block, records in program.block_records():
        yield (block.canvas_height, block.raw_header[4:-8], tuple(
            serialize_structured_node(item) if isinstance(item, StructuredNode) else
            serialize_structured_wire(item) if isinstance(item, StructuredWire) else item.raw
            for item in records))


def changed_networks(before, after):
    """Compare block content while ignoring offsets shifted by previous edits."""
    if before is None:
        return set(range(len(after.blocks)))
    unchanged = Counter(_block_keys(before))
    changed = set()
    for index, key in enumerate(_block_keys(after)):
        if unchanged[key]:
            unchanged[key] -= 1
        else:
            changed.add(index)
    return changed


def _simple_st_expression(expression, inputs):
    kind = expression[0]
    if kind == 'atom':
        return (expression[1].casefold() in inputs or expression[1].upper() in {'TRUE', 'FALSE'}
                or re.fullmatch(r'\d+(?:\.\d+)?(?:E[+-]?\d+)?|(?:T|TIME)#\d[\dA-Z_.]*', expression[1], re.I) is not None)
    if kind == 'unary':
        return expression[1] in {'NOT', '+', '-'} and _simple_st_expression(expression[2], inputs)
    if kind == 'binary':
        return (expression[1] in {'AND', 'OR', 'XOR', '+', '-', '*', '/', '=', '<>', '>', '<', '>=', '<='}
                and all(_simple_st_expression(child, inputs) for child in expression[2:4]))
    return False


def simple_st_fb(text, declarations, *, is_standard_state=None):
    """Recognize short expressions and direct wrappers for source-bound timer/counter blocks."""
    from plc.st_frontend import parse_body

    if not isinstance(text, str) or len(text) > 400:
        return False
    inputs, outputs, state = set(), set(), set()
    for row in declarations:
        if isinstance(row, dict):
            name = row.get('name', '')
            cls = str(row.get('class_name') or row.get('class') or '').upper()
            initial = row.get('initial_value')
            data_type = row.get('data_type', '')
        else:
            name, initial, data_type = row.name, row.initial_value, row.data_type
            cls = {1: 'VAR', 3: 'VAR_INPUT', 4: 'VAR_OUTPUT'}.get(row.class_code, '')
        # GX Works2 can materialize a type's zero initializer in the saved
        # declaration. It carries no additional behavior for this wrapper.
        scalar = str(data_type).upper()
        if (scalar == 'BOOL' and str(initial).upper() == 'FALSE'
                or scalar in {'INT', 'DINT', 'UINT', 'UDINT', 'WORD', 'DWORD', 'REAL', 'LREAL'}
                and re.fullmatch(r'0(?:\.0+)?', str(initial))):
            initial = None
        if (cls == 'VAR' and not initial and _STANDARD_STATE.fullmatch(str(data_type))
                and (is_standard_state is None or is_standard_state(data_type))):
            state.add(name.casefold())
            continue
        if str(data_type).upper() not in {'BOOL', 'INT', 'DINT', 'UINT', 'UDINT', 'REAL', 'LREAL', 'WORD', 'DWORD', 'TIME'}:
            return False
        if cls == 'VAR_INPUT' and not initial:
            inputs.add(name.casefold())
        elif cls == 'VAR_OUTPUT' and not initial:
            outputs.add(name.casefold())
        else:
            return False
    if not outputs or len(outputs) > 4 or len(state) > 2:
        return False
    try:
        unit = parse_body(text, gx3=False)
    except (ValueError, RecursionError):
        return False
    if unit.declarations:
        return False

    def assigns_outputs(body, directly_bound=()):
        written = set(directly_bound)
        for statement in body:
            if statement[0] != 'assign' or statement[1][0] != 'atom':
                return False
            target = statement[1][1].casefold()
            if target not in outputs or target in written or not _simple_st_expression(statement[2], inputs):
                return False
            written.add(target)
        return written == outputs

    body = unit.body
    if state:
        invoked, directly_bound = set(), set()
        for statement in body[:len(state)]:
            if statement[0] != 'invoke' or statement[1][0] != 'call':
                return False
            _, name, arguments, _ = statement[1]
            target = name.casefold()
            if target not in state or target in invoked:
                return False
            for argument in arguments:
                if argument[0] == 'named':
                    if argument[2] == '=>':
                        value = argument[3]
                        output = value[1].casefold() if value[0] == 'atom' else None
                        if output not in outputs or output in directly_bound:
                            return False
                        directly_bound.add(output)
                        continue
                    argument = argument[3]
                if not _simple_st_expression(argument, inputs):
                    return False
            invoked.add(target)
            inputs.update(f'{target}.{member.lower()}' for member in ('Q', 'QU', 'QD', 'ET', 'CV'))
        return invoked == state and assigns_outputs(body[len(state):], directly_bound)
    if len(outputs) > 2:
        return False
    if len(body) == 1 and body[0][0] == 'if':
        _, arms, otherwise = body[0]
        return len(arms) == 1 and _simple_st_expression(arms[0][0], inputs) and all(
            assigns_outputs(branch) for branch in (arms[0][1], otherwise))
    return assigns_outputs(body)


def _other_callers(program, sources, type_name):
    """Only block a one-off wrapper when other source owners have no instance use."""
    from .source_header import source_payload_offset
    from .structured_pou import parse_structured_pou

    streams = getattr(sources, 'source_streams', {})
    groups = getattr(sources, 'source_groups', None) or {}
    global_instances = [row.name for doc in getattr(sources, 'declarations', {}).values()
                        if doc.scope == 'global' for row in doc.rows if str(row.data_type).casefold() == type_name.casefold()]
    for name in groups:
        raw = streams.get(name)
        if not raw or name == program.logical_name:
            continue
        try:
            kind = raw[source_payload_offset(raw)]
            if kind != 208:
                document = sources.declarations.get(groups[name]['labels'])
                local_instances = [row.name for row in document.rows
                                   if str(row.data_type).casefold() == type_name.casefold()] if document else []
                if kind == 193:
                    from .text_pou import parse_st_pou
                    body = parse_st_pou(raw).text
                    # A lexical match is sufficient to withhold a hard single-use finding.
                    for instance in (*global_instances, *local_instances):
                        if body is None or re.search(r'(?<!\w)' + re.escape(instance) + r'\s*[(.]', body, re.I):
                            return True
                elif local_instances or global_instances:
                    return True
                continue
            caller = parse_structured_pou(raw, logical_name=name, preserve_unsupported_records=True)
        except GXWFormatError:
            return True  # This caller's uses could not be counted.
        if any(node.kind is NodeKind.FUNCTION_BLOCK and node.type_name.casefold() == type_name.casefold()
               for node in caller.nodes):
            return True
    return False


def _standard_state(sources, name):
    try:
        stream, _ = sources.definition(name, 'FUNCTION_BLOCK')
    except GXWFormatError:
        return False
    return str(stream).casefold() in _STANDARD_STREAMS


def definition_advisory(definition):
    if (definition.get('kind') != 'function_block' or not definition.get('name')
            or not simple_st_fb(definition.get('st_text'), definition.get('declarations', ()))):
        return None
    name = definition.get('program') or definition['name']
    return dict(code='fbd_lint_simple_st_definition', severity='advisory', scope='edited',
        source_name=name, definition=name, symbol=definition['name'], network_indices=[], network_numbers=[], locations=[],
        message='新定义仅包含简单运算或标准定时、计数块的直接封装。',
        suggestion='如果该块只供一个 FBD 网络使用，将表达式展开为已验证的 FBD 节点和端子。')


def inspect_quality(program, sources, *, calls, endpoints, net_ports, actuals, rail_inputs=()):
    """Report evidence available from graph connectivity and bound source definitions."""
    from plc.fbd_semantics import storage_keys
    from .topology import layout_metrics

    findings, business = [], []
    nodes = {node.offset: node for node in program.nodes}
    blocks = list(program.block_views())
    membership = {node.offset: index for index, block in enumerate(blocks) for node in block.nodes}
    metrics = layout_metrics(program, sources=sources)

    def add(code, severity, message, suggestion, *, networks=(), offsets=(), **details):
        network_indices = sorted(set(networks) | {membership[offset] for offset in offsets})
        locations = [dict(node_offset=offset, symbol=nodes[offset].symbol, fb_type=nodes[offset].type_name,
                          network_index=membership[offset], network_number=membership[offset] + 1)
                     for offset in offsets]
        findings.append(dict(code='fbd_' + code, severity=severity, message=message,
                             suggestion=suggestion, source_name=program.logical_name,
                             network_indices=network_indices, network_numbers=[i + 1 for i in network_indices],
                             locations=locations, **details))

    st_types = defaultdict(list)
    for index, block in enumerate(blocks):
        visible = [node for node in block.nodes if node.kind is not NodeKind.UNKNOWN]
        call_nodes = [node for node in visible if node.kind in _CALLS]
        if not visible:
            continue
        official = any(calls.get(node.offset, {}).get('binding') in {'source_instruction_block', 'serialized_operator'}
                       or str(calls.get(node.offset, {}).get('source_stream')).casefold() in _STANDARD_STREAMS
                       for node in call_nodes)
        custom = []
        for node in call_nodes:
            stream = calls.get(node.offset, {}).get('source_stream')
            if not stream or str(stream).casefold() in _STANDARD_STREAMS:
                continue
            custom.append(node.offset)
            if node.kind is NodeKind.FUNCTION_BLOCK and hasattr(sources, 'callee_context'):
                try:
                    callee = sources.callee_context(node)
                except GXWFormatError:
                    continue
                if callee['language'] == 'st':
                    st_types[callee['source_name']].append((node, callee))
        # An opaque network cannot prove that no official operation is present.
        if (any(node.kind not in {NodeKind.JUMP, NodeKind.RETURN} for node in visible) and not block.unknown_records
                and not any(node.kind is NodeKind.UNKNOWN and node.kind_code != 0x10 for node in block.nodes)):
            relay = any(node.kind in GRAPH_CONTACT_NODE_KINDS | COIL_NODE_KINDS for node in visible)
            business.append((index, official or relay, custom, call_nodes))
        title, block_comment = _block_text(block.blocks[0])
        heading = block_comment.strip()
        if not heading or _BUSINESS_TITLES.fullmatch(heading):
            add('missing_block_comment', 'warning', '网络缺少能说明用途的业务标题。',
                '在网络注释写明控制对象和职责。Jump 目标名称保留在 title。', networks=(index,), title=title)
        if len(visible) > 18 or len(call_nodes) > 5:
            add('network_overloaded', 'warning', '单个网络包含过多节点或调用。',
                '按条件、动作和状态更新拆分为职责清晰的网络，并保持原有扫描顺序。',
                networks=(index,), offsets=[node.offset for node in call_nodes],
                node_count=len(visible), call_count=len(call_nodes))
        boolean = [node.offset for node in visible if node.kind is NodeKind.FUNCTION
                   and re.match(r'^@?(AND|OR|XOR|NOT)(?:[-_]|$)', node.symbol, re.I)]
        if len(boolean) >= 7:
            add('boolean_soup', 'warning', '一个网络集中处理了多条布尔条件。',
                '按业务含义为组合条件命名，并分成可以单独检查的许可、互锁和动作网络。', offsets=boolean)

    custom_only = [offset for _, _, custom, _ in business for offset in custom]
    if len(business) >= 3 and custom_only and all(not official and len(custom) == len(call_nodes)
                                                 for _, official, custom, call_nodes in business):
        add('no_official_blocks', 'warning', '至少三个业务网络中的调用全为自定义块，且没有官方块或继电器逻辑。',
            '用选定 CPU 已验证的官方功能块、指令块和原生图形表达可直接展示的逻辑。',
            networks=[index for index, _, _, _ in business], offsets=custom_only)

    from .text_pou import parse_st_pou
    for definition, references in st_types.items():
        if len(references) != 1:
            continue
        node, callee = references[0]
        document = callee['definition'].get('declarations')
        if not document:
            continue
        try:
            raw = callee['raw']
            text = parse_st_pou(raw).text if raw else None
        except GXWFormatError:
            continue
        if (simple_st_fb(text, document.rows, is_standard_state=lambda name: _standard_state(sources, name))
                and not _other_callers(program, sources, node.type_name)):
            add('opaque_single_use_st_fb', 'error', '此 ST FB 在当前 FBD 源码中只调用一次，定义仅包含简单运算或标准定时、计数块封装。',
                '使用当前 CPU 已验证的 FBD 运算或标准块，将原输入、输出和状态实例直接表达在图中。',
                offsets=(node.offset,), definition=definition)

    for row in metrics:
        index = row['network_index']
        collision = row['node_collisions'] or row['text_collisions']
        routing = row['crossings'] or row['bottom_bus_fallbacks'] or row['max_wire_length'] > 65 or row['max_bends'] > 4
        if collision or routing:
            add('layout_spaghetti', 'warning' if collision else 'advisory', '图中存在重叠、交叉、底部折返或较长绕线。',
                '拉开拥挤节点并靠近相互连接的端口，必要时拆分分支较多的网络。保存后核对图形与电气连接。',
                networks=(index,), metrics=row)

    _check_execution(add, sources, nodes, membership, calls, endpoints, net_ports, actuals, rail_inputs, storage_keys)
    return dict(findings=findings, layout_metrics=metrics)


def _check_execution(add, sources, nodes, membership, calls, endpoints, net_ports, actuals, rail_inputs, storage_keys):
    writers, readers, aliases = defaultdict(set), defaultdict(set), {}
    for offset, actual in actuals.items():
        if actual.get('kind') == 'unresolved':
            continue
        node = nodes[offset]
        keys = set(storage_keys(actual, plc_model=sources.cpu))
        aliases[offset] = keys
        if node.kind in _WRITES:
            for key in keys:
                writers[key].add(offset)
        if node.kind in _READS:
            for key in keys:
                readers[key].add(offset)

    sinks, inputs, upstream = defaultdict(set), defaultdict(set), defaultdict(set)
    for outs, ins in net_ports.values():
        for output in outs:
            for input_ in ins:
                inputs[input_].add(output)
                sinks[output].add(input_)
                upstream[input_[0]].add(output[0])
                actual = actuals.get(output[0], {})
                consumer = nodes[input_[0]]
                binding = calls.get(input_[0], {})
                if (actual.get('kind') == 'device' and actual.get('storage', {}).get('bits') == 16
                        and consumer.kind is NodeKind.FUNCTION
                        and (binding.get('binding') == 'serialized_operator'
                             or str(binding.get('source_stream')).casefold() in {'iec.lif', 'iecfunction.lif'})
                        and str(endpoints[input_].get('name')).upper() != 'EN'
                        and re.fullmatch(r'@?(EQ|NE|GT|GE|LT|LE|ADD|SUB|MUL|DIV|MOD)(?:_E)?(?:-\d+)?',
                                         consumer.symbol, re.I)):
                    add('untyped_numeric_device', 'warning', '泛型比较或算术直接读取未声明数值类型的字设备。',
                        '按工艺选择位宽与有符号性，将相应类型的全局标签绑定原地址并连接到该数值端口。',
                        offsets=(output[0], input_[0]), device=actual['storage']['device'],
                        port=endpoints[input_]['name'])

    powered = {key[0] for key in rail_inputs}

    def true_terminal(offset):
        node = nodes[offset]
        return node.kind is NodeKind.INPUT and node.symbol.strip().upper() in {'TRUE', 'BOOL#TRUE'}

    @lru_cache(maxsize=None)
    def relay_paths(offset):
        """Return the contact predicates for each bounded series/parallel path."""
        visits = 0

        def visit(target, seen):
            nonlocal visits
            visits += 1
            if target in seen or len(seen) >= 24 or visits > 256:
                return None
            origins = upstream[target]
            if target in powered or not origins or any(true_terminal(origin) for origin in origins):
                return [frozenset()]
            alternatives = []
            for origin in sorted(origins):
                kind = nodes[origin].kind
                if kind not in {NodeKind.CONTACT, NodeKind.CONTACT_NC} or not aliases.get(origin):
                    return None
                paths = visit(origin, seen | {target})
                if paths is None or len(alternatives) + len(paths) > 64:
                    return None
                guard = {(key, kind == NodeKind.CONTACT_NC) for key in aliases[origin]}
                alternatives.extend(path | guard for path in paths)
            return alternatives

        return visit(offset, set())

    def relay_guards(offset):
        paths = relay_paths(offset)
        return paths[0].intersection(*paths[1:]) if paths else frozenset()

    pairs = set()
    for offsets in writers.values():
        pairs.update(combinations(sorted(offsets), 2))
    paired_resets = set()
    for left, right in sorted(pairs):
        if {nodes[left].kind, nodes[right].kind} == {NodeKind.COIL_SET, NodeKind.COIL_RESET}:
            paired_resets.add(left if nodes[left].kind is NodeKind.COIL_RESET else right)
            left_paths, right_paths = relay_paths(left), relay_paths(right)
            # A condition written in this graph may change between the two
            # coils' scan positions and cannot prove mutual exclusion.
            exclusive = left_paths and right_paths and all(
                any(name not in writers and (name, not closed) in right_path for name, closed in left_path)
                for left_path in left_paths for right_path in right_paths)
            if not exclusive:
                add('reset_priority', 'advisory', '同一状态由不同 SET、RESET 线圈写入。',
                    '明示同时成立时的优先级，用一个可见的复位优先或置位优先网络表达状态更新。', offsets=(left, right))
        else:
            add('multiple_writers', 'warning', '多个节点写入同一个或重叠的存储位置。',
                '将状态更新收敛到一个写入点，确认各条件同时成立时的写入优先级。', offsets=(left, right))

    for offset, node in nodes.items():
        unconditional = offset in powered or any(true_terminal(origin) for origin in upstream[offset])
        storage = actuals.get(offset, {}).get('storage') or {}
        address = storage.get('device') or node.symbol
        if (node.kind in {NodeKind.COIL, NodeKind.COIL_SET, NodeKind.OUTPUT} and unconditional
                and re.fullmatch(r'Y[0-9A-F]+', address, re.I)):
            add('unguarded_output', 'advisory', '物理输出直接由左母线或恒真值驱动。',
                '核对该输出是否需要运行许可和保护条件，将必要的互锁直接画在输出前。', offsets=(offset,))
        if node.kind is NodeKind.COIL_RESET and offset not in paired_resets and unconditional:
            add('unconditional_reset', 'advisory', 'RESET 线圈由电源轨或恒真值直接驱动。',
                '接入明确的复位条件，避免在每个扫描周期清除状态。', offsets=(offset,))

    calls = {offset for offset, node in nodes.items() if node.kind in _CALLS}
    for offset in sorted(calls):
        own_ports = {key: port for key, port in endpoints.items() if key[0] == offset}
        en = next((key for key, port in own_ports.items() if str(port.get('formal_name')).upper() == 'EN'), None)
        eno = next((key for key, port in own_ports.items() if str(port.get('formal_name')).upper() == 'ENO'), None)
        if en is not None:
            en_origins = inputs[en]
            always_enabled = ((en in rail_inputs and not en_origins) or (len(en_origins) == 1 and all(
                true_terminal(key[0]) for key in en_origins)))
            if not always_enabled:
                unchecked = set()
                for key, port in own_ports.items():
                    if port.get('side') != 'out' or key == eno:
                        continue
                    for target, target_pin in sinks[key]:
                        if target == offset or nodes[target].kind in _WRITES:
                            continue
                        target_is_enable = str(endpoints[target, target_pin].get('formal_name')).upper() == 'EN'
                        guarded = any(other[0] == target and
                                      str(endpoints[other].get('formal_name')).upper() == 'EN'
                                      for other in sinks.get(eno, ()))
                        if not (target_is_enable or guarded):
                            unchecked.add(target)
                if unchecked:
                    add('eno_result', 'warning', '带 EN 的调用结果被后续节点使用，图中没有直接的 ENO 许可。',
                        '依据块契约接入 ENO 或其他明确的有效标志，并定义调用禁用时的输出状态。',
                        offsets=(offset, *sorted(unchecked)))

        state_ports = [key for key, port in own_ports.items() if port.get('side') == 'in'
                       and str(port.get('formal_name')).casefold() in _STATE_NAMES]
        if len(state_ports) >= 2:
            reset_ports = [key for key in state_ports if str(endpoints[key].get('formal_name')).casefold()
                           in {'r', 'r1', 'rst', 'reset'}]
            missing_reset = [endpoints[key]['name'] for key in reset_ports if not inputs[key] and key not in rail_inputs]
            if missing_reset:
                add('unbound_reset', 'warning', '状态块的复位输入没有可见连接。',
                    '接入明确的复位条件，并核对复位与置位同时成立时的块优先级。',
                    offsets=(offset,), ports=missing_reset)

    writes = sorted({offset for offsets in writers.values() for offset in offsets})
    for pattern in _INTERLOCK_NAMES:
        directions = defaultdict(list)
        for offset in writes:
            match = pattern.search(nodes[offset].symbol)
            if match:
                identity = pattern.sub('', nodes[offset].symbol.casefold(), count=1).strip(' _')
                if identity:
                    directions[identity].append((offset, match.lastgroup))
        for matched in directions.values():
            for (left, a), (right, b) in combinations(matched, 2):
                if a == b:
                    continue
                explicit = all(any((key, True) in relay_guards(target) for key in aliases.get(opposite, ()))
                               for target, opposite in ((left, right), (right, left)))
                if not explicit:
                    add('interlock_review', 'advisory', '命名显示两路动作可能互斥，输出端未观察到直接的双向常闭互锁。',
                        '核对两路是否属于同一个执行器，必要时在各自许可网络中显式使用对侧动作反馈或状态。',
                        offsets=(left, right))

    state_coils = {NodeKind.COIL_SET, NodeKind.COIL_RESET}
    forward_transitions = set()
    for key, offsets in writers.items():
        if not readers[key]:
            continue
        for later in writes:
            if (nodes[later].kind not in state_coils or key in aliases.get(later, ())
                    or (key, False) not in relay_guards(later)):
                continue
            forward_transitions.update((earlier, later) for earlier in offsets
                                       if nodes[earlier].kind in state_coils and membership[earlier] < membership[later])
    for earlier, later in sorted(forward_transitions):
        add('same_scan_cascade', 'advisory', '后续状态线圈以本扫描较早更新的另一状态为许可。',
            '确认是否允许一次扫描发生多步转换。需要逐扫描转换时，使用独立的当前状态和下一状态。',
            offsets=(earlier, later))


def quality_receipt(report, *, before=None, after=None, edited_definitions=()):
    """Mark which findings can affect this edit while retaining historical diagnostics."""
    changed = changed_networks(before, after) if after is not None else set()
    definitions = set(edited_definitions)
    findings = []
    for row in report['findings']:
        active = bool(changed.intersection(row['network_indices']) or row.get('definition') in definitions)
        findings.append(dict(row, scope='edited' if active else 'existing'))
    return dict(findings=findings, layout_metrics=report['layout_metrics'],
                edited_networks=sorted(changed), edited_definitions=sorted(definitions))


def blocking_findings(receipt):
    return [dict(row, introduced=True) for row in receipt['findings']
            if row['severity'] == 'error' and row['scope'] == 'edited']


def lint_message(row):
    networks = ', '.join(map(str, row['network_numbers']))
    symbols = ', '.join(dict.fromkeys(location['symbol'] for location in row['locations']))
    location = f"网络 {networks}" + (f"，节点 {symbols}" if symbols else '')
    return f"[{row['code']}] {location}。{row['message']} {row['suggestion']}"


def require_lint(receipt, *, save_policy):
    rejected = blocking_findings(receipt) if save_policy == 'checked' else []
    if rejected:
        error = GXWFormatError('FBD 编程质量检查：' + '；'.join(map(lint_message, rejected)))
        error.findings = rejected
        raise error


def check_reuse_constraints(program, sources, constraints):
    """Verify explicit reuse and visible paths in the selected saved Program."""
    from .connectivity import build_connectivity_graph
    from .fbd_validation import inspect_graph
    from plc.device_identity import canonical_reference_device
    from plc.fbd_semantics import storage_keys

    if not isinstance(constraints, list) or len(constraints) > 32:
        raise GXWFormatError('reuse_constraints 必须是最多 32 项的列表。')
    nodes = {node.offset: node for node in program.nodes}
    membership = {node.offset: index for index, block in enumerate(program.block_views(), 1)
                  for node in block.nodes}
    contracts = inspect_graph(program, sources)['contracts']
    predecessors = defaultdict(set)
    for net in build_connectivity_graph(program).nets:
        incoming, outgoing = set(), set()
        for port in net.ports:
            node = nodes[port.node_offset]
            if node.offset in contracts:
                side = contracts[node.offset][port.port_index][2]
            elif node.kind == NodeKind.INPUT:
                side = 'out'
            else:
                side = 'in' if node.ports[port.port_index].local_x == 0 else 'out'
            (outgoing if side == 'out' else incoming).add(node.offset)
        for sink in incoming:
            predecessors[sink].update(outgoing - {sink})

    # Separate native blocks can hand off a named BOOL in scan order. Only
    # follow an unambiguous earlier writer, including when labels alias a bit.
    state_keys, writers = {}, defaultdict(set)
    for node in nodes.values():
        if node.kind not in _READS | _WRITES:
            continue
        try:
            actual = sources.actual_value(node.symbol)
        except ValueError:
            continue
        if set(actual.get('types') or ()) != {'BOOL'}:
            continue
        keys = {key for key in storage_keys(actual, plc_model=sources.effective_model)
                if not key.startswith('unresolved:')}
        state_keys[node.offset] = keys
        if node.kind in _WRITES:
            for key in keys:
                writers[key].add(node.offset)
    for offset, keys in state_keys.items():
        if nodes[offset].kind not in _READS:
            continue
        for key in keys:
            owners = writers[key]
            if len(owners) == 1:
                writer, = owners
                if (nodes[writer].kind in {NodeKind.OUTPUT, NodeKind.COIL}
                        and membership[writer] < membership[offset]):
                    predecessors[offset].add(writer)

    def upstream(offset):
        visited, pending = set(), [offset]
        while pending:
            current = pending.pop()
            if current not in visited:
                visited.add(current)
                pending.extend(predecessors[current] - visited)
        return visited

    def symbol_keys(symbol):
        symbol = symbol.strip()
        keys = {symbol.casefold()}
        try:
            storage = sources.actual_value(symbol).get('storage') or {}
        except ValueError:
            storage = {}
        for device in (symbol, storage.get('device')):
            if device and (normalized := canonical_reference_device(device)):
                keys.add(normalized.casefold())
        return keys

    def official_timer(node):
        if (node.kind != NodeKind.FUNCTION_BLOCK
                or not re.fullmatch(r'(?:TON|TOF|TP)(?:_10)?(?:_E)?', node.type_name, re.I)):
            return False
        try:
            stream, definition = sources.definition(node.type_name, 'FUNCTION_BLOCK')
        except GXWFormatError:
            return False
        return stream.casefold() in {'iec.lif', 'iecfunction.lif'} and definition.get('source_kind') != 'project_labels'

    contacts = {node.offset: symbol_keys(node.symbol) for node in nodes.values()
                if node.kind in GRAPH_CONTACT_NODE_KINDS}
    outputs = {node.offset: symbol_keys(node.symbol) for node in nodes.values() if node.kind in _WRITES}
    timers = {node.offset: node.type_name.casefold() for node in nodes.values() if official_timer(node)}
    fields = {'protection_contacts', 'standard_timers', 'outputs'}
    rows, findings = [], []
    for index, rule in enumerate(constraints):
        if not isinstance(rule, dict) or set(rule) - (fields | {'fb_type', 'minimum_instances'}):
            raise GXWFormatError('reuse_constraints 仅接受 fb_type、minimum_instances、protection_contacts、standard_timers 和 outputs。')
        fb_type, minimum = rule.get('fb_type'), rule.get('minimum_instances')
        if (not isinstance(fb_type, str) or not fb_type.strip() or type(minimum) is not int or not 2 <= minimum <= 256
                or any(not isinstance(rule.get(field, []), list) or len(rule.get(field, [])) > 256
                       or any(not isinstance(value, str) or not value.strip() for value in rule.get(field, []))
                       for field in fields)):
            raise GXWFormatError('复用约束需要实际 FB 类型、2–256 个最少实例，以及可选的具名保护触点、官方定时块和输出。')
        fb_type = fb_type.strip()
        try:
            _, definition = sources.definition(fb_type, 'FUNCTION_BLOCK')
        except GXWFormatError:
            definition = {}
        project_fb = definition.get('source_kind') == 'project_labels' and not definition.get('library')
        instances = {offset: node.symbol for offset, node in nodes.items()
                     if project_fb and offset in contracts and node.kind == NodeKind.FUNCTION_BLOCK
                     and node.type_name.casefold() == fb_type.casefold()}
        instance_names = {name.casefold() for name in instances.values()}
        missing = []
        connected_instances, related_outputs = set(), set()
        protection_keys = [(value, symbol_keys(value)) for value in rule.get('protection_contacts', [])]
        if len(instance_names) < minimum:
            missing.append(f'{fb_type} 需要 {minimum} 个独立实例，现有 {len(instance_names)} 个')
        for address in rule.get('outputs', []) or ['']:
            address_keys = symbol_keys(address) if address else set()
            sinks = {offset for offset, keys in outputs.items() if address_keys & keys}
            related_outputs.update(sinks)
            path = set().union(*(upstream(offset) for offset in sinks)) if address else nodes.keys()
            connected_instances.update(instances[offset].casefold() for offset in path.intersection(instances))
            if address and (not sinks or not path.intersection(instances)):
                missing.append(f'{address} 缺少来自 {fb_type} 实例的主图信号路径')
            for protection, expected in protection_keys:
                if not any(offset in path and expected & keys for offset, keys in contacts.items()):
                    missing.append(f'{address or program.logical_name} 缺少可见的保护触点 {protection}')
            for timer in rule.get('standard_timers', []):
                if not any(offset in path and kind == timer.strip().casefold() for offset, kind in timers.items()):
                    missing.append(f'{address or program.logical_name} 缺少官方 {timer}')
        if len(instance_names) >= minimum and len(connected_instances) < minimum:
            missing.append(f'指定输出仅连接 {len(connected_instances)} 个独立 {fb_type} 实例，应至少连接 {minimum} 个')
        rows.append(dict(fb_type=fb_type, minimum_instances=minimum, instances=sorted(set(instances.values())),
                         status='failed' if missing else 'passed'))
        if missing:
            offsets = sorted(set(instances) | related_outputs)
            suggestion = ('保留已绑定的独立实例。' if len(instance_names) >= minimum else
                          f'使用保存的项目类型 {fb_type}，给每台设备一个独立实例名。')
            suggestion += ('将要求的保护触点和官方定时块连接到各自的输出。'
                           '若通过具名 BOOL 交接，确保唯一写入的网络排在读取及输出之前。')
            findings.append(dict(code='fbd_explicit_reuse_unsatisfied', severity='error', scope='requirement',
                source_name=program.logical_name, constraint_index=index, fb_type=fb_type, missing=missing,
                network_numbers=sorted({membership[offset] for offset in offsets}),
                locations=[dict(node_offset=offset, symbol=nodes[offset].symbol) for offset in offsets],
                message='；'.join(dict.fromkeys(missing)),
                suggestion=suggestion))
    return dict(status='failed' if findings else 'passed', checks=rows, findings=findings,
                runtime_semantics='not_checked')
