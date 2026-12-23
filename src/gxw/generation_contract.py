# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Parameter-only FBD generation; gxw owns interface expansion and geometry."""


# The preserve-only explanation is additive read-only metadata. The legacy
# ``preserve_blocks`` offset list stays the authoritative control input.
_PRESERVED_BLOCK_DETAIL_SCHEMA = {
    'type': 'object', 'properties': {
        'source_block': {'type': 'integer'}, 'source_offset': {'type': 'integer'},
        'index': {'type': 'integer'}, 'title': {'type': 'string'},
        'comment': {'type': 'string'}, 'label': {'type': 'string'},
        'parameterizable': {'type': 'boolean', 'const': False},
        'reasons': {'type': 'array', 'items': {
            'type': 'object', 'properties': {
                'code': {'type': 'string'}, 'message': {'type': 'string'}},
            'required': ['code', 'message'], 'additionalProperties': False}},
        'readable': {'type': 'array', 'items': {'type': 'string'}},
        'editable': {'type': 'array', 'items': {'type': 'string'}},
        'preserve_scope': {'type': 'array', 'items': {'type': 'string'}},
        'dependencies': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': True}},
        'counts': {'type': 'object', 'additionalProperties': {'type': 'integer'}}},
    'required': ['source_block', 'reasons', 'readable', 'editable'],
    'additionalProperties': False}


FBD_PARAMETER_MODEL_SCHEMA = {
    'type': 'object',
    'properties': {
        'schema_version': {'const': 2}, 'program': {'type': 'string'},
        'declaration_edits': {'type': 'object'},
        'preserve_blocks': {'type': 'array', 'items': {'type': 'integer'}},
        'preserve_block_details': {'type': 'array', 'items': _PRESERVED_BLOCK_DETAIL_SCHEMA},
        'networks': {'type': 'array', 'items': {
            'type': 'object', 'properties': {
                'name': {'type': 'string'}, 'comment': {'type': 'string'},
                'title': {'type': 'string'}, 'block_comment': {'type': 'string'},
                'source_block': {'type': 'integer'},
                'execution_order': {'type': 'array', 'items': {'type': 'string'}, 'uniqueItems': True},
                'calls': {'type': 'array', 'items': {
                    'type': 'object', 'properties': {
                        'id': {'type': 'string'}, 'type': {'type': 'string'}, 'instance': {'type': 'string'},
                        'arguments': {'type': 'object', 'additionalProperties': {'type': 'string'}}},
                    'required': ['id', 'type', 'instance'], 'additionalProperties': False}},
                'nodes': {'type': 'array', 'items': {'oneOf': [
                    {'type': 'object', 'properties': {
                        'id': {'type': 'string'}, 'template': {'type': 'string'}, 'symbol': {'type': 'string'},
                        'arguments': {'type': 'object', 'additionalProperties': {'type': 'string'}},
                        'port_edits': {'type': 'object'}},
                     'required': ['id', 'template'], 'additionalProperties': False},
                    {'type': 'object', 'properties': {
                        'id': {'type': 'string'}, 'kind': {'const': 'left_rail'}},
                     'required': ['id', 'kind'], 'additionalProperties': False}]}},
                'wires': {'type': 'array', 'items': {
                    'type': 'object', 'properties': {'from': {'type': 'string'}, 'to': {'type': 'string'}},
                    'required': ['from', 'to'], 'additionalProperties': False}}},
            'additionalProperties': False}}},
    'required': ['networks'], 'additionalProperties': False}


FBD_GENERATION_PROMPT = """Generate GX Works2 FBD/structured ladder parameters. Return JSON only:
{"summary":"human-readable summary","model":{"schema_version":2,"program":"supplied program","networks":[...]}}.
Use the supplied parameter_schema. This is a candidate, not a compiled or executed program.
Write summary and network comments in the user's language. Keep the summary concise and leave exact
program symbols, addresses and formal names in the model fields that bind them.
Honor the confirmed specification and explicit I/O. Never invent stop/emergency addresses.
Build new control logic from the current CPU's standard functions, standard FBs and native relay
elements. Use contacts and coils for discrete conditions and interlocks, and choose the corresponding
standard blocks for moves, arithmetic, comparisons, timers, counters, selection, limits and edges.
Use the exact template and ports provided by the current catalog, including its move and EN/ENO variants.
Keep sequences, ordinary timers/counters, alarms and output interlocks visible in small functional
networks with named steps, intermediate signals and short connections. Avoid long Boolean gate chains
and custom blocks that conceal one-off ordinary machine logic.
Write each physical output through one path. For a seal-in rung use a normal output coil and put
the stop and protection contacts after the start/hold branches merge. For a requested latch with
SET and RESET, combine each action's conditions before its one coil and keep guards mutually exclusive.
Create a custom ST FB only when the current project needs at least two independent instances of
that FB, or when the block implements a complex pure algorithm.
Use separate instances for independent state and create each complete implementation through the
project-definition workflow before assembling its callers. Preserve existing bound blocks during edits.
When the requirement specifies reuse, use the saved project FB interface and one named instance per
device. Keep the required protection contacts, standard timers and output paths connected in the main graph.
For each device prefer one connected network in this order: saved FB result -> official timer (when required)
-> external protection contact -> physical output. Bind a directly wired formal only through the wire.
For a handoff through a named BOOL, put its single writer in an earlier network and its reader and output
in later networks. Disconnected diagrams within one network can be saved as separate native blocks, so
never use their node list order to implement a producer/consumer dependency. New networks omit source_block
even when an existing empty main graph is being edited.
Use descriptive ST interface names such as StopRequest. GX Works2 rejects Stop as an FX3U label (C5054).
Declare retained and intermediate state in the FB's private VAR section. Assign each externally mapped
output once from that state to avoid C9300.
Writing an output from several ST branches can trigger a double-coil check when bound to a bit device.
Inspect validation.fbd_lint and error.findings after preview or submission. Use network_numbers,
locations and suggestion to repair the affected networks, then submit the corrected graph.
Core creates blocks, current interfaces, dimensions, IN_OUT positions and orthogonal wires.
Do not return coordinates, dimensions, ports, canvas_height, source_offset or wire bend points.
Each network accepts calls, nodes, wires and its saved block text. Networks execute in supplied order;
Core separates disconnected diagrams into native blocks while retaining that order.
A network's title is the native network title, which is also the label a Jump addresses; it MUST be empty
"" unless this network is a Jump target formatted as "<identifier>:" (with trailing colon, otherwise native
compile rejects with 0x500c2032). Put human-readable network headings in block_comment. Keep both unchanged
unless the request edits that text. comment stays the text of the graphical comment records drawn inside
the block; it is not the network comment.
Keep source_block on every existing network you did not delete, and keep the supplied network order, so
each block keeps its own title, label and comment instead of being recreated without them.
Use each saved source_block at most once. New networks omit source_block. Diagnostic network numbers
identify locations in a candidate and cannot serve as saved source_block values.
For an energized relay rung, declare an explicit virtual left rail node {"id":"rail","kind":"left_rail"}
inside the network's nodes and wire rail.OUT to the IN of each leading contact or relay branch. Use
one left_rail per network. Keep it separate from the CPU catalog's template nodes. Wire data and actual
Boolean values from their variables, devices or constants through the provided terminal and block ports.
Every nodes[].id and calls[].id is unique across the whole model, including rail IDs. For example,
use rail1 and rail2 in separate networks and reference rail1.OUT and rail2.OUT respectively.
Never assign explicit M/D/T/C/S/R/W/B devices inside project_options.reserved_auto_allocation_ranges
(system_variable_ranges, e.g. FX3U M3840..M7679 and D512..D999), which are reserved for compiler auto-allocation
(native error 0x500f1028). Omit device on internal labels or choose addresses outside those reserved pools.
In global declarations, omit iec_address for X/Y/M/D so Core derives the CPU-radix IEC address automatically
(X/Y use flat decimal index %IX<n>/%QX<n> without .bit, e.g. FX3U octal X10 -> %IX8, Q hex X10 -> %IX16).
For generic numeric comparisons and arithmetic, declare the operand's intended IEC type. When a word
register has a fixed address, bind a global label of the chosen type to that address and use the label
on the graph. Match signedness and width to the process and both ends of the connection. GX Works2
can infer signed INT for a bare word device in a comparison (C9215).
For a normal FB call use {"id":"power","type":"SourceFb","instance":"Power1",
"arguments":{"Enable":"Enable1","Axis":"Axis1","Status":"Status1"}} inside calls.
Argument keys are current source formal names; values are variable/device/GX Works2 FBD constant strings.
Use supplied FBD literal rules (e.g. K0 or 0, T#1s); IEC typed prefixes such as INT#0 are not admitted here.
A single IN_OUT argument binds its input and output to that same actual variable. Explicit
in.NAME/out.NAME endpoint bindings remain available when separate actuals are intentional.
An IN_OUT constant binds only the input half, and needs a current callee language/output-use rule.
Omit execution_order unless the sequence needs an explicit override. If present, list every callable
ID once, including functions in nodes and FBs in calls, and exclude contacts, coils and terminals.
Data/EN dependencies also constrain layout.
Reusing an FB instance shares its state. EN disabled, IN false and reset are different operations.
Existing feedback blocks may be preserved; a stateful block alone does not establish valid feedback timing.
Source definitions and actual symbols must exist or be explicitly declared. Do not invent
FB interfaces, copy a name into an empty implementation, or approximate unsupported behavior.
For contacts, coils, input/output terminals and functions use nodes=[{id,template,symbol}].
Optional arguments on callable nodes use the same source formal mapping as calls.
Connect nodes with wires=[{"from":"node_id.port","to":"node_id.port"}]. Use exact supplied
endpoint names, including in.STATE/out.STATE for IN_OUT. Only output-to-input connections are valid.
Use the current CPU's supplied templates. Unsupported ABI or absent implementation must be
reported as {"unsupported":"specific missing capability"}, not guessed geometry or placeholder code.
FB instance declarations are synchronized by Core. Other variables require explicit
declaration_edits keyed by an actual name from declaration_tables, for example
{"Global1.gh":{"upserts":[{"name":"PartCount","data_type":"INT","class_name":"VAR_GLOBAL","device":"D20"}]}}
when Global1.gh is listed as global. For scalar labels omit kind, or use "variable".
Global and local are table scopes, never values of kind. renames and remove are optional table edits.
For edits keep unrelated networks and source_block identities in the supplied parameter_model.
Keep preserve_blocks unchanged: these source blocks cannot be safely regenerated from parameters.
To freeze an additional existing network explicitly, add its source_block offset to preserve_blocks
and omit that network from networks. An offset must not appear in both lists.
preserve_block_details explains each of them read-only (reasons, what stays readable and editable);
it is not an input and never authorizes rewriting those blocks.
Changing declarations or callee implementations requires a fresh source context.
Compilation, complete checking, GUI opening, cold read and execution are distinct results.
"""
