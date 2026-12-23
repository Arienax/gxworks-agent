# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Simple Motion positioning and block start tables, with one-based row numbers."""

from struct import pack_into, unpack_from

from .motion_fields import MAX, MIN, integer

# Da.2 encodes both the operation and the number of participating axes.
LINEAR = {"absolute": (1, 10, 21, 26), "incremental": (2, 11, 22, 27), "feed": (3, 12, 23, 28),
          "forward": (4, 19, 24, 29), "reverse": (5, 20, 25, 30)}
SWITCH = {"speed_position_forward": 6, "speed_position_reverse": 7,
          "position_speed_forward": 8, "position_speed_reverse": 9}
ARC = {"arc_absolute_via": 13, "arc_incremental_via": 14, "arc_absolute_cw": 15, "arc_absolute_ccw": 16,
       "arc_incremental_cw": 17, "arc_incremental_ccw": 18}
HELIX = {k.replace("arc_", "helical_"): v + 19 for k, v in ARC.items()}
CONTROL = {"nop": 128, "address_change": 129, "jump": 130, "loop": 131, "lend": 132}
METHODS = {**{k: v[0] for k, v in LINEAR.items()}, **SWITCH, **ARC, **HELIX, **CONTROL}
COMMAND_METHODS = ("absolute", "incremental", "forward", "reverse", "speed_position_forward", "speed_position_reverse")
DECODE = {v: (k, 2 if k in HELIX else 1 if k in ARC else 0) for k, v in METHODS.items()}
DECODE.update({code: (k, n) for k, codes in LINEAR.items() for n, code in enumerate(codes)})
PATTERNS = {"end": 0, "continue": 1, "continuous_path": 3}
STARTS = {"normal": 0, "condition": 1, "wait": 2, "simultaneous": 3, "for": 4, "for_condition": 5, "next": 6}
COMMAND_FIELDS = {"method", "pattern", "acceleration", "deceleration", "address", "speed", "dwell_ms", "m_code"}
# RD77 Da.27..29 occupy consecutive two-bit fields in the fourth word.
OPTIONS = {"m_code_timing": (0, 2), "degree_direction": (2, 3), "interpolation_speed": (4, 2)}
POSITION_FIELDS = COMMAND_FIELDS | {"partners", "arc_address", "jump_to", "condition", "repetitions"} | OPTIONS.keys()


def _name(names, value):
    return next((k for k, v in names.items() if v == value), value)


def _code(names, value, label):
    if not isinstance(value, str) or value not in names:
        raise ValueError(f"{label} must be one of {list(names)}")
    return names[value]


def position(data, number, slots=600):
    stride = len(data) // slots
    start = (number - 1) * stride
    return data[start:start + stride]


def read_position(data, *, rd=False):
    flags, m, dwell, opt, speed, address, arc = unpack_from("<4HIii", data)
    method = DECODE.get(flags >> 8, (flags >> 8, 0))[0]
    pattern = _name(PATTERNS, flags & 3)
    if method in ("nop", "lend"):
        return dict(method=method)
    if method == "loop":
        return dict(method=method, repetitions=m)
    if method == "jump":
        return dict(method=method, pattern=pattern, condition=m, jump_to=dwell)
    row = dict(method=method, pattern=pattern, address=address, m_code=m)
    if method != "address_change":
        row.update(acceleration=(flags >> 4) & 3, deceleration=(flags >> 6) & 3,
                   speed=-1 if speed == 0xffffffff else speed, dwell_ms=dwell)
    if method in ARC or method in HELIX:
        row["arc_address"] = arc
    if rd:
        for key, (shift, _) in OPTIONS.items():
            if value := (opt >> shift) & 3:
                row[key] = value
    return row


def partner_ids(data, axis, count, rd):
    size = DECODE.get(data[1], (None, 0))[1]
    if not size:
        return ()
    if rd:
        return tuple(data[20 + i] + 1 for i in range(size))
    if count == 16:
        word = unpack_from("<H", data, 6)[0]
        return tuple(((word >> (4 * i)) & 15) + 1 for i in range(size))
    if size == 1:
        return ((data[0] >> 2 & 3) + 1,)
    # QD77MS4 has fixed cyclic axis order for three and four axes.
    return tuple((axis + i) % 4 + 1 for i in range(size))


def _write_partners(target, axis, count, rd, peers):
    if rd:
        target[20:23] = bytes(p - 1 for p in peers).ljust(3, b"\0")
    elif count == 16:
        pack_into("<H", target, 6, sum((p - 1) << (4 * i) for i, p in enumerate(peers)))
    elif len(peers) == 1:
        target[0] |= (peers[0] - 1) << 2
    elif peers and tuple(peers) != partner_ids(target, axis, count, rd):
        raise ValueError("QD77MS4 requires consecutive cyclic interpolation axes")


def check_speed(value, params, label):
    if type(value) is not int or value != -1:
        integer(value, f"{label} speed (Pr.8 limit)", 1, params["speed_limit"])
        if value < params["bias_speed"]:
            raise ValueError(f"{label} below Pr.7 bias speed")


def check_address(method, address, params, label):
    integer(address, "address", 0 if method in SWITCH else MIN, MAX)
    absolute = method in ("absolute", "address_change") or "_absolute_" in method
    if absolute and params["unit_code"] == 2:
        integer(address, f"{label} degree address", 0, 35999999)
    if absolute and method != "address_change" and params["lower_limit"] < params["upper_limit"]:
        integer(address, label, params["lower_limit"], params["upper_limit"])


def write_position(data, row, axis, *, slots=600, rd=False, count=1, peers=()):
    number = row["number"]
    target = position(data, number, slots)
    if row.get("clear") is True:
        if set(row) != {"axis", "number", "clear"}:
            raise ValueError("clear must be used without position fields")
        target[:] = bytes(len(target))
        return
    if "clear" in row or not POSITION_FIELDS.intersection(row):
        raise ValueError("Provide position fields or clear=true")
    prior = read_position(target, rd=rd)
    if any(target) and prior["method"] not in METHODS:
        raise ValueError("Clear the unrecognized positioning instruction before replacing it")
    method = row.get("method", prior["method"])
    code = _code(METHODS, method, "method")
    if slots == 100 and method not in COMMAND_METHODS:
        raise ValueError("Invalid command generation control method")
    if method in HELIX and not rd:
        raise ValueError("Helical interpolation requires RD77GF4")
    if method not in LINEAR and len(peers) != DECODE[code][1]:
        raise ValueError(f"Incorrect number of interpolation partners for {method}")
    if method in LINEAR:
        code = LINEAR[method][len(peers)]
    # Da.9 and Da.10 have different meanings across control methods.
    old = prior["method"]
    changed = method != old
    if not any(target) or (changed and (old in CONTROL or method in CONTROL)):
        prior = {}
    if changed:
        target[:20] = bytes(20)
        if rd:
            target[20:23] = bytes(3)
    p = {**prior, **row}
    allowed = {"axis", "number", "method", "partners"}
    if method in CONTROL:
        allowed |= {"nop": set(), "lend": set(), "loop": {"repetitions"},
                    "jump": {"pattern", "jump_to", "condition"},
                    "address_change": {"pattern", "address", "m_code"}}[method]
    else:
        allowed |= COMMAND_FIELDS
        if method in ARC or method in HELIX:
            allowed.add("arc_address")
    if rd and (method not in CONTROL or method == "address_change"):
        allowed.add("m_code_timing")
        if method not in CONTROL and method not in SWITCH:
            allowed.add("degree_direction")
            if peers:
                allowed.add("interpolation_speed")
    if row.keys() - allowed:
        raise ValueError(f"Invalid fields for {method}: {sorted(row.keys() - allowed)}")
    pattern = _code(PATTERNS, p.get("pattern", "continue" if method == "jump" else "end"), "pattern")
    if number == slots and (pattern or method in ("nop", "loop", "lend")):
        raise ValueError(f"Position {slots} must end")
    if (pattern and method in ("forward", "reverse", "position_speed_forward", "position_speed_reverse")
            or pattern == 3 and (method in SWITCH or method in ("feed", "address_change"))
            or method == "jump" and not pattern):
        raise ValueError(f"Incompatible pattern for {method}")
    flags = code << 8 | pattern
    if method in ("nop", "lend", "loop", "jump"):
        m = dwell = 0
        if method == "loop":
            m = integer(p.get("repetitions"), "repetitions", 1, 65535)
        if method == "jump":
            m = integer(p.get("condition", 0), "condition", 0, 10)
            dwell = integer(p.get("jump_to"), "jump_to", 1, slots)
        pack_into("<HHH", target, 0, flags, m, dwell)
        return
    label = f"Axis {row['axis']} position {number}"
    velocity = method in ("forward", "reverse")
    address = row.get("address", 0) if velocity else p.get("address")
    if velocity and address:
        raise ValueError("Velocity control has no positioning address")
    check_address(method, address, axis, label)
    m = integer(p.get("m_code", 0), "m_code", 0, 65535)
    if method != "address_change":
        flags |= integer(p.get("acceleration", 0), "acceleration", 0, 3) << 4
        flags |= integer(p.get("deceleration", 0), "deceleration", 0, 3) << 6
        speed = p.get("speed")
        if speed == -1 and (slots == 100 or velocity or method in SWITCH):
            raise ValueError(f"Specify a positive speed for {method}")
        check_speed(speed, axis, label)
        pack_into("<H", target, 4, integer(p.get("dwell_ms", 0), "dwell_ms", 0, 65535))
        pack_into("<I", target, 8, speed & 0xffffffff)
    pack_into("<HH", target, 0, flags, m)
    pack_into("<i", target, 12, address)
    if method in ARC or method in HELIX:
        pack_into("<i", target, 16, integer(p.get("arc_address"), "arc_address", MIN, MAX))
    if rd:
        options = unpack_from("<H", target, 6)[0]
        for key, (shift, maximum) in OPTIONS.items():
            if key in allowed and key in p:
                value = integer(p[key], key, 0, maximum)
                options = (options & ~(3 << shift)) | value << shift
            elif key == "interpolation_speed" and not peers:
                options &= ~(3 << shift)
        pack_into("<H", target, 6, options)
    if slots != 100 and (peers or "partners" in row):
        _write_partners(target, row["axis"], count, rd, peers)


def block(data, number):
    return data[number * 400:(number + 1) * 400]


def read_step(data, step):
    index = (step - 1) * 2
    first = unpack_from("<H", data, index)[0]
    second = unpack_from("<H", data, 100 + index)[0]
    return dict(step=step, position=first & 0x7fff, more=bool(first & 0x8000),
                start=_name(STARTS, second >> 8), parameter=second & 255)


def write_steps(data, row):
    # Replacing a sequence is explicit. Keep the block's separate condition table.
    if "steps" not in row:
        return
    steps = row["steps"]
    if not isinstance(steps, list) or len(steps) > 50:
        raise ValueError("Provide at most 50 block steps")
    data[:200] = bytes(200)
    depth = 0
    for i, step in enumerate(steps):
        if type(step) is int:
            step = {"position": step}
        if not isinstance(step, dict) or step.keys() - {"position", "start", "parameter", "more"}:
            raise ValueError("Invalid block step")
        pos = integer(step.get("position"), "position", 1, 600)
        start = _code(STARTS, step.get("start", "normal"), "start")
        more = step.get("more", i + 1 < len(steps))
        if type(more) is not bool or (more and i + 1 == len(steps)):
            raise ValueError("Last block step must end")
        if start in (1, 2, 3, 5):
            param = integer(step.get("parameter"), "condition number", 1, 10)
            target = data[200 + (param - 1) * 20]
            if target not in range(1, 6) or (start == 3) != (target == 5):
                raise ValueError(f"Missing or incompatible block condition {param}")
        else:
            # FOR count zero means endless repetition. Never infer it from omission.
            param = integer(step.get("parameter", None if start == 4 else 0), "parameter", 0, 255 if start == 4 else 0)
        if start in (4, 5):
            depth += 1
        elif start == 6:
            depth -= 1
        if depth < 0 or depth > 1 or (depth and not more):
            raise ValueError("Require a paired FOR and NEXT within one block sequence")
        pack_into("<H", data, i * 2, pos | int(more) << 15)
        pack_into("<H", data, 100 + i * 2, start << 8 | param)


def read_condition(data, number, count, rd):
    offset = 200 + (number - 1) * 20
    flags, axes16, address, p1, p2, axes32 = unpack_from("<HHIiiI", data, offset)
    if flags & 255 != 5:
        return dict(number=number, target=flags & 255, operator=flags >> 8, address=address, p1=p1, p2=p2)
    numbers = unpack_from("<4H", data, offset + 8)
    if rd or count == 16:
        bits, encoded = (8, axes32) if rd else (4, axes16)
        size = encoded >> (3 * bits)
        if size not in (2, 3, 4):
            raise ValueError(f"Invalid simultaneous axis count for condition {number}")
        pairs = [(1 + ((encoded >> (i * bits)) & ((1 << bits) - 1)), numbers[i]) for i in range(size - 1)]
    else:
        pairs = [(i + 1, n) for i, n in enumerate(numbers) if flags & (1 << (12 + i))]
    return dict(number=number, simultaneous=[dict(axis=a, position=n) for a, n in pairs])


def _simultaneous(data, offset, item, axis, count, rd):
    targets = item["simultaneous"]
    if item.keys() != {"number", "simultaneous"} or not isinstance(targets, list) or not 1 <= len(targets) <= 3:
        raise ValueError("Supply one to three simultaneous axis/position pairs")
    bits = 8 if rd else 4
    encoded = (len(targets) + 1) << (3 * bits)
    flags, positions = 5, [0] * 4
    seen = {axis}
    for i, pair in enumerate(targets):
        if not isinstance(pair, dict) or pair.keys() != {"axis", "position"}:
            raise ValueError("Expected simultaneous axis and position")
        a = integer(pair["axis"], "simultaneous axis", 1, count)
        if a in seen:
            raise ValueError("Duplicate simultaneous axis or reference to starting axis")
        seen.add(a)
        if rd or count == 16:
            encoded |= (a - 1) << (bits * i)
        else:
            flags |= 1 << (11 + a)
            i = a - 1
        positions[i] = integer(pair["position"], "simultaneous position", 1, 600)
    pack_into("<HHI4HI", data, offset, flags, encoded if count == 16 else 0, 0, *positions, encoded if rd else 0)


def write_conditions(data, row, count, rd):
    seen = set()
    conditions = row.get("conditions", [])
    if not isinstance(conditions, list) or len(conditions) > 10:
        raise ValueError("Provide at most 10 block conditions")
    for item in conditions:
        if not isinstance(item, dict) or item.keys() - {"number", "target", "operator", "address", "p1", "p2", "simultaneous", "clear"}:
            raise ValueError("Invalid block condition")
        n = integer(item.get("number"), "condition number", 1, 10)
        if n in seen:
            raise ValueError("Duplicate block condition")
        seen.add(n)
        offset = 200 + (n - 1) * 20
        if "clear" in item:
            if item.keys() != {"number", "clear"} or item["clear"] is not True:
                raise ValueError("Clear one block condition with number and clear=true")
            data[offset:offset + 20] = bytes(20)
            continue
        if "simultaneous" in item:
            _simultaneous(data, offset, item, row["axis"], count, rd)
            continue
        target = integer(item.get("target"), "condition target", 1, 4)
        bounds = (7, 8) if target <= 2 else (1, 6)
        op = integer(item.get("operator"), "condition operator", *bounds)
        last = 4194303 if rd else 32767
        address = integer(item.get("address", 0 if target <= 2 else None), "condition address",
                          0, (0, 0, last, last - 1)[target - 1])
        p1 = integer(item.get("p1"), "p1", MIN, MAX)
        p2 = integer(item.get("p2", None if op in (5, 6) else 0), "p2", MIN, MAX)
        if target <= 2 and p1 not in (0, 1):
            lower, upper = (16, 63) if rd else (16, 31) if count == 16 else (4, 23)
            integer(p1, "X/Y bit number", lower, upper)
        if op in (5, 6) and p1 > p2:
            raise ValueError("Require p1 <= p2 for a range condition")
        pack_into("<HHIiiI", data, offset, target | op << 8, 0, address, p1, p2, 0)
