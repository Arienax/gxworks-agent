# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Rank bounded search hints and recheck them against the selected owners."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import sqlite3

from knowledge.effect_index import indexed_effects
from knowledge.instruction_effects import verified_effects
from knowledge.motion_intent import MOTION_TERMS
from knowledge.query_vocabulary import ProcessIntent, ROLE_ALIASES, ROLE_TERMS, process_intents
from plc.target_identity import reference_target_identity, target_members


# A hint index can have several port orders per opcode. Keep the limit
# on distinct catalogue and publication lookups separate from that count.
_MAX_FORMS = 24


def _profiles(records, members):
    from knowledge.structured_facts import authored_packet
    grouped = defaultdict(set)
    for record in records:
        opcode = record.get("instruction_opcode")
        if not opcode:
            continue
        owner = authored_packet(record).get("value") or {}
        for member in members:
            for effect in verified_effects(owner, member, opcode):
                grouped[effect].add(member)
    return [effect for effect, present in grouped.items() if present == set(members)]


def _rank(effect, intent, model):
    """Hard conflicts remove an option. Unknowns can neither prove nor veto it."""
    if effect.role not in intent.roles:
        return None
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    from plc.validation import parse_device_reference, is_bit_device

    form = registry.resolve_catalog_form(effect.opcode, cpu=model)
    if form is None or not form.spec.supports_cpu(model):
        return None
    trigger = effect.trigger or ("pulse" if form.pulse else "level" if form.spec.execution_form == "continuous" else "")
    for required, actual in ((intent.bits, effect.bits), (intent.direction, effect.direction),
                             (intent.trigger, trigger), (intent.encoding, effect.encoding)):
        if required and actual and required != actual:
            return None
    if intent.target and (ref := parse_device_reference(intent.target, model)):
        bit = is_bit_device(intent.target, model)
        if effect.role == "range_shift" and effect.bits and bit != (effect.bits == 1):
            return None
        if form.spec.write_indexes:
            dest = form.spec.write_indexes[0]
            if dest < len(form.spec.operands):
                operand = form.spec.operands[dest]
                if ref["prefix"] not in {"T", "C"} and operand.data_type in {"word", "bit"}:
                    if bit != (operand.data_type == "bit"):
                        return None
                allowed = operand.allowed_devices
                if allowed and ref["prefix"] not in allowed:
                    return None
    # Missing operand detail stays a candidate. Prefer ordinary binary data
    # and cyclic execution in a tie, without inferring a required form.
    return (effect.encoding == (intent.encoding or "binary"),
            effect.bits == (intent.bits or intent.preferred), trigger == (intent.trigger or "level"),
            bool(effect.direction) if intent.direction else False,
            effect.role == intent.role,
            len(effect.ports) == 3 if effect.role in {"addition", "subtraction"} else False)


def _ordered(effects, intent, model, excluded):
    ranked = []
    for effect in effects:
        if effect.opcode in excluded:
            continue
        score = _rank(effect, intent, model)
        if score is not None:
            ranked.append((score, effect))
    # Retain lexical rank for equally suitable forms. A second operand table
    # for the same literal form does not consume another candidate slot.
    distinct = {}
    for _, effect in sorted(ranked, key=lambda pair: pair[0], reverse=True):
        distinct.setdefault(effect.opcode, effect)
    return distinct


def _preferred_forms(hints, comparison):
    """Try different operand choices before hydrating pulse twins."""
    variants = {}
    for opcode, effect in hints.items():
        key = (effect.role, effect.bits, effect.direction, effect.encoding,
               effect.trigger if comparison else None)
        variants.setdefault(key, opcode)
    return tuple(variants.values())


def _lexical_hints(intent, model):
    """Surface forms only. Even a catalogue alias must have the requested
    effect and checked operand table in each member's selected publication.
    """
    from knowledge.core import owner_lexical_forms
    from knowledge.fact_corpus import runtime_connection
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry

    terms = ROLE_ALIASES.get(intent.role, ())
    aliases = {}
    if terms:
        db = runtime_connection("function")
        if db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='fact_aliases'").fetchone():
            sql = "SELECT DISTINCT opcode FROM fact_aliases WHERE alias_type='zh_alias' AND alias IN ("
            for (name,) in db.execute(sql + ",".join("?" for _ in terms) + ") ORDER BY opcode LIMIT 12", terms):
                form = registry.resolve_catalog_form(name, cpu=model)
                if form:
                    spec = form.base_spec
                    for token in (name, spec.double_mnemonic, spec.mnemonic + "P" if spec.supports_pulse else None,
                                  spec.double_pulse_mnemonic):
                        if token:
                            aliases[token] = None
    if aliases:
        return tuple(aliases)[:_MAX_FORMS]
    return owner_lexical_forms(ROLE_TERMS[intent.role], model)


class OperationRecall:
    """Per-request state. No owner payload survives the query."""

    def __init__(self, requirement, model, seeds, requested, excluded, comparison, queries):
        self.model = reference_target_identity(model)
        self.members = target_members(self.model) if self.model else ()
        self.excluded = excluded
        self.comparison = comparison
        # Motion has scoped operation and resource facts, not data-transfer
        # port profiles. Its candidates are selected by the positioning lookup.
        self.needs = {k: i for k, i in process_intents(requirement).items()
                      if i.role not in MOTION_TERMS} if self.members else {}
        self.lanes = {}
        self.gaps = []
        self.satisfied = set()
        self.index = {}
        self.owner_store = False
        if not self.members or not self.needs and not (comparison and requested):
            return
        from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY
        self.owner_store = DEFAULT_INSTRUCTION_REGISTRY.has_selected_owner_store
        if not self.owner_store:
            self.needs = {}
            return
        selected = _profiles([r for r in seeds if r.get("instruction_opcode") in requested], self.members)
        if comparison:
            # A named call alone may be the only description of this role.
            for effect in selected:
                if any(effect.role in i.roles for i in self.needs.values()):
                    continue
                intent = ProcessIntent(effect.role)
                self.needs.setdefault(intent.function, intent)
                if not any(q["function"] == intent.function for q in queries):
                    queries.append({"function": intent.function, "query": "PLC " + ROLE_TERMS[effect.role]})
        for name, intent in self.needs.items():
            # A named shift register narrows "other shift options" to forms
            # that also accept a source and a region, not scalar bit shifts.
            matching = {e.role for e in selected if e.role in intent.roles}
            if comparison and len(intent.roles) > 1 and len(matching) == 1:
                intent = self.needs[name] = replace(intent, role=next(iter(matching)))
            covered = False
            for effect in selected:
                if effect.role not in intent.roles:
                    continue
                if _rank(effect, intent, self.model) is None:
                    if any(other.function == intent.function and _rank(effect, other, self.model) is not None
                           for other in self.needs.values()):
                        continue
                    self.gaps.append({"target": effect.opcode, "function": name,
                                      "reason": "named_form_conflicts_with_request"})
                else:
                    covered = True
            if covered and not comparison:
                self.satisfied.add(name)
        roles = {role for name, intent in self.needs.items() if name not in self.satisfied for role in intent.roles}
        index = indexed_effects(self.model, roles)
        for name, intent in self.needs.items():
            hints = [e for role in intent.roles for e in index.get(role, ())]
            if hints and name not in self.satisfied:
                self.index[name] = _ordered(hints, intent, self.model, excluded)

    def handles(self, name):
        return self.owner_store and name in self.needs

    def recall(self, name, records, lookup):
        intent = self.needs[name]
        hints = self.index.get(name, {})
        # Index rows carry no authority. Fetch the actual literal forms using
        # the same scoped lookup as explicit requests before creating cards.
        primary = {r["instruction_opcode"]: r for r in records if r.get("instruction_opcode")}
        effects = _profiles(records, self.members)
        tried = self.excluded | {e.opcode for e in effects}

        def resolve(names, batch):
            missing = [op for op in names if op not in tried][:min(batch, _MAX_FORMS)]
            if not missing:
                return
            tried.update(missing)
            rows = lookup(missing)
            effects.extend(_profiles(rows, self.members))
            primary.update((r["instruction_opcode"], r) for r in rows if r.get("instruction_opcode"))

        # The delivery policy admits two options per role. Avoid loading
        # dozens of owner packets to display the same two cards. If either
        # hint fails revalidation try the rest within the same bounded pool.
        if hints:
            preferred = _preferred_forms(hints, self.comparison)
            resolve(preferred, 2)
            accepted = _ordered(effects, intent, self.model, self.excluded)
            if len(accepted.keys() & hints.keys()) < min(2, len(preferred)):
                resolve(hints, _MAX_FORMS - 2)
        ordered = _ordered(effects, intent, self.model, self.excluded)
        if ordered.keys() & hints.keys():
            self.lanes[name] = "effect_index"
        elif name in self.satisfied:
            self.lanes[name] = "selected_owner"
        else:
            self.lanes[name] = "scoped_lexical"
            try:
                lexical = _lexical_hints(intent, self.model)
            except (OSError, sqlite3.Error):
                lexical = ()
            for start in (0, 12):
                resolve(lexical[start:start + 12], 12)
                ordered = _ordered(effects, intent, self.model, self.excluded)
                # A related role (e.g. a register chain for a scalar
                # shift) may fill the first batch before the exact form.
                if any(effect.role == intent.role for effect in ordered.values()):
                    break
        return [{**primary[op], "_effect_match": effect._asdict()}
                for op, effect in list(ordered.items())[:12]]
