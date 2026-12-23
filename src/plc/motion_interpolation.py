# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""A movement occupies the same position number in every participating axis."""

from struct import pack_into, unpack_from

from .motion_fields import AXIS, MAX, MIN, integer, values
from .motion_positioning import (ARC, CONTROL, DECODE, HELIX, block, check_address, check_speed,
                                 partner_ids, position, read_condition, read_position, read_step, write_position)

FLOW = CONTROL.keys() - {"address_change"}


def _next_moves(rows, links, starts):
    """Follow both JUMP outcomes and LOOP edges without unrolling repetitions."""
    pending = list(starts)
    seen = set()
    while pending:
        n = pending.pop()
        if n in seen or n not in rows:
            continue
        seen.add(n)
        if rows[n]["method"] in FLOW:
            pending.extend(links[n])
        else:
            yield n


def _partner_fields(method, index):
    if method in ("forward", "reverse"):
        return {"speed"}
    if method in HELIX and index == 1:
        return {"address", "pitches"}
    if method in ARC or method in HELIX:
        return {"address", "arc_address"}
    return {"address"}


def _read_partner(data, method, index, axis):
    _, number, _, _, speed, address, arc = unpack_from("<4HIii", data)
    fields = dict(address=address, arc_address=arc, speed=speed, pitches=number)
    return dict(axis=axis, **{k: v for k, v in fields.items() if k in _partner_fields(method, index)})


def _write_partner(data, method, index, item):
    fields = _partner_fields(method, index)
    if item.keys() != fields | {"axis"}:
        raise ValueError(f"{method} partner {index + 1} needs axis and {sorted(fields)}")
    if "speed" in fields:
        pack_into("<I", data, 8, integer(item["speed"], "partner speed", 1, MAX))
    if "address" in fields:
        pack_into("<i", data, 12, integer(item["address"], "partner address", MIN, MAX))
    if "arc_address" in fields:
        pack_into("<i", data, 16, integer(item["arc_address"], "partner arc_address", MIN, MAX))
    if "pitches" in fields:
        pack_into("<H", data, 2, integer(item["pitches"], "pitches", 0, 999))


class PositionTable:
    """Index by reference axis, including peers whose target is exactly zero."""

    def __init__(self, module):
        self.module = module
        self.count = module.count
        self.rd = module.rd
        self.tables = {a: module.positions(a) for a in range(1, self.count + 1)}
        self.owners = {}
        self.partners = {}
        self.invalid = {}
        for a, table in self.tables.items():
            for n in range(1, 601):
                data = position(table, n)
                if data[1] in DECODE and DECODE[data[1]][1]:
                    peers = partner_ids(data, a, self.count, self.rd)
                    if (len(set(peers) | {a}) != len(peers) + 1 or max(peers) > self.count
                            or (not self.rd and DECODE[data[1]][0] in HELIX)):
                        self.invalid[a, n] = f"Invalid interpolation axes {peers} at axis {a} position {n}"
                        continue
                    self.partners[a, n] = peers
                    for peer in peers:
                        if (peer, n) in self.owners or self.cell(peer, n)[1]:
                            self.invalid[a, n] = f"Conflicting interpolation position {n} on axis {peer}"
                        self.owners[peer, n] = a

    def cell(self, axis, number):
        return position(self.tables[axis], number)

    def params(self, axis):
        return values(self.module.parameters(axis), AXIS)

    def startable(self, axis, number):
        return (axis, number) not in self.owners and bool(self.cell(axis, number)[1])

    def read(self, a, n):
        data = self.cell(a, n)
        owner = self.owners.get((a, n))
        if owner and not data[1]:
            index = self.partners[owner, n].index(a)
            method = DECODE[self.cell(owner, n)[1]][0]
            peer = _read_partner(data, method, index, a)
            return dict(**peer, number=n, method="interpolation_axis", reference_axis=owner)
        if not any(data):
            return None
        row = read_position(data, rd=self.rd)
        if (a, n) in self.partners:
            row["partners"] = [_read_partner(self.cell(peer, n), row["method"], i, peer)
                               for i, peer in enumerate(self.partners[a, n])]
        return dict(axis=a, number=n, **row)

    def edit(self, row, explicit):
        a, n = row["axis"], row["number"]
        if (a, n) in self.owners:
            raise ValueError(f"Edit position {n} through reference axis {self.owners[a, n]}")
        if (a, n) in self.invalid:
            raise ValueError(self.invalid[a, n])
        old = self.partners.get((a, n), ())
        current = read_position(self.cell(a, n), rd=self.rd)["method"]
        method = row.get("method", current)
        if not isinstance(method, str) and row.get("clear") is not True:
            raise ValueError("Provide a known positioning method")
        items = row.get("partners")
        if "partners" in row and (not isinstance(items, list) or len(items) > 3):
            raise ValueError("Provide an ordered list of at most three interpolation partners")
        if items is None and old and method != current and not row.get("clear"):
            raise ValueError("Specify partners when changing an interpolation method, or [] to detach")
        peers = [] if row.get("clear") or items is not None else list(old)
        for item in items or ():
            if not isinstance(item, dict):
                raise ValueError("Invalid interpolation partner")
            peer = integer(item.get("axis"), "interpolation partner", 1, self.count)
            if a == peer or peer in peers:
                raise ValueError("Duplicate interpolation axis or reference to self")
            if (peer, n) in explicit or (peer not in old and (
                    (peer, n) in self.owners or any(self.cell(peer, n)))):
                raise ValueError(f"Interpolation would overwrite axis {peer} position {n}")
            peers.append(peer)
        if row.get("clear") and items is not None:
            raise ValueError("Use clear without partners")
        write_position(self.tables[a], row, self.params(a), rd=self.rd, count=self.count, peers=peers)
        if items is None and not row.get("clear"):
            return
        for i, peer in enumerate(old):
            cell = self.cell(peer, n)
            if cell[1]:
                raise ValueError("Cannot detach a partner that has its own positioning method")
            # Release only fields that belonged to the old group.
            fields = _partner_fields(current, i)
            for k, offset, fmt in (("speed", 8, "<I"), ("address", 12, "<i"),
                                   ("arc_address", 16, "<i"), ("pitches", 2, "<H")):
                if k in fields:
                    pack_into(fmt, cell, offset, 0)
            del self.owners[peer, n]
        self.partners.pop((a, n), None)
        if peers:
            self.partners[a, n] = tuple(peers)
        for i, item in enumerate(items or ()):
            peer = item["axis"]
            _write_partner(self.cell(peer, n), method, i, item)
            self.owners[peer, n] = a

    def check_group(self, row, params):
        a, n, method = row["axis"], row["number"], row["method"]
        peers = row["partners"]
        # Da.29 = 0 inherits Pr.20, 1 is composite and 2 is reference speed.
        mode = row.get("interpolation_speed", 0) or params["interpolation_speed"] + 1
        velocity = method in ("forward", "reverse")
        if (len(peers) == 3 or velocity) and mode != 2:
            raise ValueError(f"Axis {a} position {n} requires reference speed (Pr.20=1 or RD Da.29=2)")
        if (method in ARC or method in HELIX) and mode != 1:
            raise ValueError(f"Axis {a} position {n} requires composite speed for circular interpolation")
        for i, peer in enumerate(peers):
            p = self.params(peer["axis"])
            label = f"Axis {peer['axis']} interpolation position {n}"
            if velocity:
                check_speed(peer["speed"], p, label)
            else:
                check_address(method, peer["address"], p, label)
            # The module converts mm and inch. A helical Z axis has its own unit.
            units = {params["unit_code"], p["unit_code"]}
            if i == 0 and (method in ARC or method in HELIX) and 2 in units:
                raise ValueError("Circular axes require non-degree units")
            if mode == 1 and "pitches" not in peer and len(units) > 1 and units != {0, 1}:
                raise ValueError(f"{label} requires compatible units for composite speed")
            if "pitches" in peer:
                integer(peer["pitches"], "pitches", 0, 999)
        if method in ARC or method in HELIX:
            end = row["address"], peers[0]["address"]
            arc = row["arc_address"], peers[0]["arc_address"]
            if end == arc:
                raise ValueError(f"Axis {a} position {n} has identical end and arc points")
            # The start of an absolute arc is a runtime position.
            if "_incremental_" in method:
                if method.endswith("_via") and end[0] * arc[1] == end[1] * arc[0]:
                    raise ValueError(f"Axis {a} position {n} has collinear start, via and end points")
                if arc == (0, 0):
                    raise ValueError(f"Axis {a} position {n} has zero arc radius")

    def check_axis(self, a):
        params = self.params(a)
        rows = {}
        for n in range(1, 601):
            if (a, n) in self.invalid:
                raise ValueError(self.invalid[a, n])
            if self.startable(a, n):
                rows[n] = self.read(a, n)
        loop = None
        jumps = {}
        links = {n: [] for n in rows}
        for n, row in rows.items():
            method = row["method"]
            label = f"Axis {a} position {n}"
            following = row.get("pattern") in ("continue", "continuous_path")
            if method in ("loop", "lend", "nop"):
                following = True
            if method == "jump":
                target = row["jump_to"]
                if target not in rows or rows[target]["method"] in ("jump", "nop"):
                    raise ValueError(f"{label} has invalid jump target {target}")
                links[n].append(target)
                following = bool(row["condition"])
                if following:
                    jumps[n] = integer(row["condition"], "JUMP condition", 1, 10)
            if following and n + 1 not in rows:
                raise ValueError(f"{label} requires following position {n + 1}")
            if following:
                links[n].append(n + 1)
            if method == "loop":
                integer(row["repetitions"], "repetitions", 1, 65535)
                if loop is not None:
                    raise ValueError(f"{label} nested LOOP")
                loop = n
            elif method == "lend":
                if loop is None or n == loop + 1:
                    raise ValueError(f"{label} needs a nonempty LOOP before LEND")
                if rows[loop]["repetitions"] > 1:
                    links[n].append(loop + 1)
                loop = None
            elif loop is not None and not following and method != "jump":
                raise ValueError(f"{label} ends before LEND")
            if not isinstance(method, str) or method in FLOW:
                continue
            if "speed" in row and row["speed"] != 0xfffffffe:
                check_speed(row["speed"], params, label)
            check_address(method, row["address"], params, label)
            if "partners" in row:
                self.check_group(row, params)
        if loop is not None:
            raise ValueError(f"Axis {a} LOOP at position {loop} needs LEND")
        self.check_transitions(a, rows, links)
        if jumps:
            self.check_jumps(a, links, jumps)
        return rows.keys()

    def check_transitions(self, a, rows, links):
        inherited = {n for n, r in rows.items() if r.get("speed") == -1}
        needs_speed = set(inherited)
        feeds = {}
        for n, row in rows.items():
            if row["method"] in FLOW:
                continue
            for dest in _next_moves(rows, links, links[n]):
                if self.partners.get((a, n)) != self.partners.get((a, dest)):
                    raise ValueError(f"Axis {a} position {n} changes interpolation axes during continuous positioning")
                if row.get("pattern") == "continuous_path" and rows[dest]["method"] == "address_change":
                    raise ValueError(f"Axis {a} position {dest} cannot change current value during continuous path control")
                if dest in inherited and "speed" in row:
                    feeds.setdefault(n, []).append(dest)
        if inherited:
            # A cycle of -1 rows cannot supply its own initial speed.
            todo = list(feeds.keys() - inherited)
            while todo:
                for dest in feeds.get(todo.pop(), ()):
                    if dest in needs_speed:
                        needs_speed.remove(dest)
                        todo.append(dest)
            if needs_speed:
                raise ValueError(f"Axis {a} position {min(needs_speed)} needs a previous command speed")
            for b in range(5):
                data = block(self.module.blocks(a), b)
                starts = [read_step(data, i)["position"] for i in range(1, 51)]
                if any(rows[n].get("speed") == -1 for n in _next_moves(rows, links, starts)):
                    raise ValueError(f"Axis {a} block {b} must start with an explicit speed")

    def check_jumps(self, a, links, jumps):
        # Direct positioning uses block 0. A block start selects its own conditions.
        reached = set()

        def check_condition(b, n):
            c = jumps[n]
            item = read_condition(block(self.module.blocks(a), b), c, self.count, self.rd)
            if item.get("target") not in range(1, 5) and item.get("target", 0) < 17:
                raise ValueError(f"Axis {a} position {n} needs JUMP condition {c} in block {b}")

        for b in range(5):
            data = block(self.module.blocks(a), b)
            todo = [read_step(data, i)["position"] for i in range(1, 51)]
            seen = set()
            while todo:
                n = todo.pop()
                if n not in links or n in seen:
                    continue
                seen.add(n)
                if n in jumps:
                    reached.add(n)
                    check_condition(b, n)
                todo.extend(links[n])
        for n in jumps.keys() - reached:
            check_condition(0, n)
