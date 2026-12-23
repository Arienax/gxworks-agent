# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Edit one offline Simple Motion module and check its cross-record references."""

from functools import cached_property
from struct import pack_into, unpack_from

from .iut import _directory, read_motion_iut
from .motion_fields import (AXIS, CLUTCH, COMMAND, ENCODER, OUTPUT, QD_MARK, RD_AXIS, RD_MARK, RESOLUTION,
                            SERVO, check_axis, integer, update, values)
from .motion_interpolation import PositionTable
from .motion_positioning import (COMMAND_FIELDS, POSITION_FIELDS, block, position, read_condition, read_position, read_step,
                                 write_conditions, write_position, write_steps)

PREFIX = "99999\\9000\\"
SECTIONS = ("system", "marks", "axis_parameters", "servo_inputs", "encoder_inputs", "command_axes",
            "command_positions", "synchronous_axes", "positions", "blocks", "cams")
READ_SECTIONS = (*SECTIONS, "plc_interface", "findings")
GROUPS = {
    "axis_parameters": (AXIS.keys(), None),
    "servo_inputs": (SERVO.keys(), None),
    "encoder_inputs": (ENCODER.keys() | {"resolution"}, None),
    "command_axes": (COMMAND.keys(), None),
    "command_positions": (COMMAND_FIELDS | {"clear"}, (1, 100)),
    "synchronous_axes": (OUTPUT.keys() | CLUTCH.keys(), None),
    "positions": (POSITION_FIELDS | {"clear"}, (1, 600)),
    "blocks": ({"steps", "conditions"}, (0, 4)),
    "amplifiers": ({"virtual"}, None),
}
# Import a whole, matching hardware profile, including dependent drive settings.
# An axis's movement parameters and its position/cam data are independent.
SYSTEM_RECORDS = {1100, 1200, 1300, 1400, 1470, 1500, 1700, 1900}


class _Module:
    def __init__(self, raw):
        self.motion = read_motion_iut(raw)
        self.rd = self.motion.model == "RD77GF4"
        self.count = len(self.motion.axes)
        self.axis_fields = dict(RD_AXIS if self.rd else AXIS)
        if self.count != 16:
            self.axis_fields.pop("external_signal", None)
        self.raw = bytearray(raw)
        self.disabled = set()
        self.records = _directory(raw)[2]
        self.commands = min(self.count, 8) if not self.rd and PREFIX + "5004" in self.records else 0

    def record(self, axis, kind, size=None):
        key = PREFIX + (f"{axis * 10000}\\" if axis else "") + str(kind)
        record = self.records.get(key)
        if not record or (size is not None and record.end - record.payload != size):
            raise ValueError(f"Missing or incompatible {self.motion.model} record {key}")
        return memoryview(self.raw)[record.payload:record.end]

    def parameters(self, axis):
        return self.record(axis, 1000, 300)

    def positions(self, axis):
        return self.record(axis, 2000, 24000 if self.rd else 12000)

    @cached_property
    def position_table(self):
        return PositionTable(self)

    def blocks(self, axis):
        return self.record(axis, 3000, 2000)

    def servo(self, axis):
        data = self.record(0, 5003, 1344) if self.count == 16 else self.record(0, 5000, 320)
        return data[(axis - 1) * 80:axis * 80]

    def resolution(self, axis):
        # Older module files can have the encoder settings without a Pr.329 table.
        if PREFIX + "5002" in self.records:
            return self.record(0, 5002, 16)[(axis - 1) * 4:axis * 4]
        return None

    def encoder(self, axis):
        row = values(self.servo(axis), ENCODER)
        data = self.resolution(axis)
        if data is not None:
            row["resolution"] = RESOLUTION.read(data)
        return row

    def edit_encoder(self, axis, row):
        data = self.servo(axis)
        old_type = ENCODER["encoder_type"].read(data)
        update(data, ENCODER, row)
        kind = ENCODER["encoder_type"].read(data)
        if not (kind in (0, 201) or 101 <= kind <= 100 + self.count
                or (not self.rd and kind == 1) or (self.rd and kind == old_type == 301)):
            raise ValueError(f"Invalid or unconfigured Pr.320 encoder type for {self.motion.model}")
        if "resolution" in row:
            target = self.resolution(axis)
            if target is None or kind != 201:
                raise ValueError("Pr.329 requires a CPU encoder and an existing resolution table")
            RESOLUTION.write(target, row["resolution"])
        if kind and not all(ENCODER[k].read(data) for k in ("denominator", "cycle_length")):
            raise ValueError("Set encoder conversion denominator and cycle length")

    def command(self, axis):
        integer(axis, "command generation axis", 1, self.commands)
        data = self.record(0, 5004, 5120)
        return data[(axis - 1) * 320:axis * 320]

    def command_positions(self, axis):
        return self.record(200 + axis, 2000, 4000)

    def input_unit(self, source):
        if 801 <= source <= 804:
            p = self.encoder(source - 800)
            if not p["encoder_type"]:
                raise ValueError(f"Disabled synchronous encoder {source}")
            if not p["denominator"] or not p["cycle_length"]:
                raise ValueError(f"Invalid synchronous encoder conversion {source}")
            return p["unit_code"]
        if 201 <= source <= 200 + self.commands:
            p = values(self.command(source - 200), COMMAND)
            if not p["enabled"]:
                raise ValueError(f"Disabled command generation axis {source}")
            return p["unit_code"]
        integer(source, "servo input axis", 1, self.count)
        if not SERVO["input_type"].read(self.servo(source)):
            raise ValueError(f"Input {source} uses a disabled servo input")
        return AXIS["unit_code"].read(self.parameters(source))

    def output(self, axis):
        return self.record(axis, 5000, 54), self.record(axis, 5001, 102)

    def drive(self, axis):
        data = self.record(axis, 1300 if self.rd else 1100)
        if len(data) not in ((64,) if self.rd else (962, 970)):
            raise ValueError("Unrecognized amplifier layout")
        return data

    def marks(self):
        name = "99999\\6000\\200"
        record = self.records.get(name)
        size = 28 if self.rd else 22
        count = 16 if self.rd or self.count == 16 else 4
        if record is None or record.end - record.payload != count * size:
            raise ValueError("Missing or incompatible mark detection table")
        raw = memoryview(self.raw)[record.payload:record.end]
        return [raw[i:i + size] for i in range(0, len(raw), size)]

    def edit_marks(self, rows):
        fields = RD_MARK if self.rd else QD_MARK
        table = self.marks()
        if not isinstance(rows, list) or not 1 <= len(rows) <= len(table):
            raise ValueError(f"Provide 1..{len(table)} mark detection entries")
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or row.keys() - fields.keys() - {"number", "clear"}:
                raise ValueError(f"Invalid mark detection settings for {self.motion.model}")
            n = integer(row.get("number"), "mark number", 1, len(table))
            if n in seen:
                raise ValueError("Duplicate mark number")
            seen.add(n)
            data = table[n - 1]
            if "clear" in row:
                if row.keys() != {"number", "clear"} or row["clear"] is not True:
                    raise ValueError("Clear one mark with number and clear=true")
                data[:] = bytes(len(data))
                continue
            if not fields.keys() & row.keys():
                raise ValueError("Provide mark detection fields")
            update(data, fields, row)
            p = values(data, fields)
            # A lower limit above the upper limit selects a wrapping range.
            if self.rd and p["link_type"] in (17, 18) and row.get("link_bit"):
                raise ValueError("Pr.810 link_bit applies to RWr and RWw")
            if p.get("signal", 0) > self.count:
                raise ValueError(f"Mark {n} signal exceeds module axis count")
            if (p.get("signal") or p.get("link_type")) and p["data_type"] >= 0 and not p["source_axis"]:
                raise ValueError(f"Specify source_axis for active mark {n}")
            axis = p["source_axis"]
            if not (0 <= axis <= self.count or 801 <= axis <= 804
                    or (not self.rd and 201 <= axis <= 200 + min(8, self.count))):
                raise ValueError(f"Invalid mark {n} source axis")

    def system(self, axis):
        code, option = unpack_from("<HH", self.drive(axis))
        if self.rd:
            return dict(axis=axis, module_setting=code, option=option)
        row = dict(axis=axis, drive_code=code & 0xfff, virtual=bool(code & 0x1000), option=option)
        if row["drive_code"] == 32:
            row["series"] = "MR-J4(W)-B(-RJ)"
        return row

    def import_system(self, source):
        other = _Module(source)
        if self.motion.model != other.motion.model:
            raise ValueError("system_path requires the same Simple Motion model")
        for a in range(1, self.count + 1):
            self.drive(a)
            other.drive(a)
            for kind in sorted(SYSTEM_RECORDS):
                key = f"{PREFIX}{a * 10000}\\{kind}"
                if key in self.records or key in other.records:
                    target = self.record(a, kind)
                    target[:] = other.record(a, kind, len(target))
            if not self.rd:
                # The Q editor updates this per-axis servo value on assignment.
                self.parameters(a)[182:184] = other.parameters(a)[182:184]

    def edit(self, section, row):
        a = row["axis"]
        if section == "amplifiers":
            if self.rd or self.system(a)["drive_code"] != 32 or type(row["virtual"]) is not bool:
                raise ValueError("virtual requires an assigned QD77MS MR-J4(W)-B(-RJ) drive and a boolean")
            drive = self.drive(a)
            code = unpack_from("<H", drive)[0]
            pack_into("<H", drive, 0, (code & ~0x1000) | (int(row["virtual"]) << 12))
        elif section == "axis_parameters":
            params = self.parameters(a)
            invalid = row.keys() - self.axis_fields.keys() - {"axis"}
            if invalid:
                raise ValueError(f"{self.motion.model} does not use {sorted(invalid)}")
            update(params, self.axis_fields, row)
            check_axis(params, row.keys(), self.rd)
        elif section == "servo_inputs":
            update(self.servo(a), SERVO, row)
        elif section == "encoder_inputs":
            self.edit_encoder(a, row)
        elif section == "command_axes":
            data = self.command(a)
            update(data, COMMAND, row)
            if COMMAND["unit_code"].read(data) == 3:
                integer(COMMAND["speed_limit"].read(data), "command generation Pr.8", 1, 1_000_000_000)
        elif section == "command_positions":
            write_position(self.command_positions(a), row, values(self.command(a), AXIS), slots=100)
        elif section == "blocks":
            target = block(self.blocks(a), row["number"])
            write_conditions(target, row, self.count, self.rd)
            write_steps(target, row)
        elif section == "synchronous_axes":
            output, clutch = self.output(a)
            update(output, OUTPUT, row)
            update(clutch, CLUTCH, row)
            for field, key, data in (("main_composite", "secondary_axis", output),
                                     ("auxiliary_composite", "auxiliary_axis", clutch)):
                if key in row and field not in row:
                    spec = (OUTPUT if field == "main_composite" else CLUTCH)[field]
                    old = spec.read(data)
                    # Preserve a chosen subtraction. New inputs default to addition.
                    spec.write(data, (old & 15) | (((old >> 4) or 1) << 4 if row[key] else 0))
            if row.get("cam_number"):
                cam = self.motion.select_cam(row["cam_number"])
                if cam.method_code == 3:
                    for k, v in (("cycle_length", cam.cycle_length), ("stroke", cam.stroke)):
                        if k not in row:
                            if not v.is_integer() or (cam.master_unit_code, cam.output_unit_code) != (3, 3):
                                raise ValueError(f"Specify {k} in raw axis units for this cam")
                            OUTPUT[k].write(output, int(v))
                elif not {"cycle_length", "stroke"} <= row.keys():
                    raise ValueError("Specify cycle_length and stroke when assigning a stroke cam")
            for k in ("main_axis", "secondary_axis", "auxiliary_axis"):
                if k in row:
                    source = row[k]
                    if source > self.count:
                        self.input_unit(source)
                        continue
                    if source and not SERVO["input_type"].read(self.servo(source)):
                        # An explicit disable must not be overridden by automatic binding.
                        if source in self.disabled:
                            raise ValueError(f"Servo input {source} explicitly disabled")
                        SERVO["input_type"].write(self.servo(source), 1)

    def check_links(self):
        graph = {}
        cams = {cam.number: cam for cam in self.motion.cams}
        for a in range(1, self.count + 1):
            output, clutch = self.output(a)
            p = {**values(output, OUTPUT), **values(clutch, CLUTCH)}
            graph[a] = set()
            units = {AXIS["unit_code"].read(self.parameters(a))}
            for key in ("main_axis", "secondary_axis", "auxiliary_axis"):
                source = p[key]
                if source == 0:
                    continue
                units.add(self.input_unit(source))
                if source <= self.count:
                    graph[a].add(source)
            if not p["cam_number"]:
                continue
            cam = cams.get(p["cam_number"])
            if cam is None:
                raise ValueError(f"Axis {a} references missing cam {p['cam_number']}")
            if not (p["main_axis"] or p["secondary_axis"] or p["auxiliary_axis"]):
                raise ValueError(f"Axis {a} needs a synchronous input")
            if min(p["cycle_length"], p["gear_denominator"], p["auxiliary_denominator"],
                   p["speed_change_denominator"]) < 1:
                raise ValueError(f"Invalid cycle length or gear denominator on axis {a}")
            main = (p["main_axis"] and p["main_composite"] & 15) or (p["secondary_axis"] and p["main_composite"] >> 4)
            auxiliary = p["auxiliary_axis"] and p["auxiliary_composite"] >> 4
            if not ((main and p["auxiliary_composite"] & 15) or auxiliary):
                raise ValueError(f"Axis {a} has no active input through its composite gears")
            if cam.method_code == 3 and cam.master_unit_code == cam.output_unit_code == 3:
                if p["cycle_length"] != cam.cycle_length:
                    raise ValueError(f"Axis {a} cycle length differs from coordinate cam {cam.number}")
                if units != {3}:
                    raise ValueError("A pulse/pulse coordinate cam needs pulse axes")

        def visit(a, path):
            if a in path:
                raise ValueError(f"Circular synchronous axis link {path + (a,)}")
            if a not in done:
                for s in graph[a]:
                    visit(s, path + (a,))
                done.add(a)

        done = set()
        for a in graph:
            visit(a, ())

    def plc_interface(self, a):
        """Project data for PLC integration. Addresses are module-relative words."""
        n = a - 1
        start = (1500 if self.motion.model in ("QD77MS2", "QD77MS4") else 4300) + 100 * n
        blocks = self.blocks(a)
        positions = [i for i in range(1, 601) if self.position_table.startable(a, i)]
        sequences = []
        for b in range(5):
            data = block(blocks, b)
            steps = [i for i in range(1, 51) if read_step(data, i)["position"]]
            if steps:
                sequences.append(dict(block=b, cd3_value=7000 + b, cd4_points=steps))
        output, clutch = self.output(a)
        main = OUTPUT["main_axis"].read(output)
        cam = OUTPUT["cam_number"].read(output)
        return dict(axis=a, cd3_word=start, cd4_word=start + 1, positioning_numbers=positions,
                    blocks=sequences, cd380_word=36320, cd380_bit=n,
                    cd400_word=44080 + 20 * n, cd403_word=44083 + 20 * n,
                    main_axis=main, cam_number=cam, clutch_mode=CLUTCH["clutch_mode"].read(clutch))

    def findings(self):
        issues = []
        for a in range(1, self.count + 1):
            try:
                self.check_sequences(a)
            except ValueError as exc:
                issues.append(dict(section="positions_or_blocks", axis=a, message=str(exc)))
        for a in range(1, self.commands + 1):
            try:
                self.check_command_positions(a)
            except ValueError as exc:
                issues.append(dict(section="command_positions", axis=a, message=str(exc)))
        try:
            self.check_links()
        except ValueError as exc:
            issues.append(dict(section="synchronous_axes", message=str(exc)))
        return issues

    def check_command_positions(self, a):
        slots = 100
        table = self.command_positions(a)
        params = values(self.command(a), AXIS)
        used = {n for n in range(1, slots + 1) if any(position(table, n, slots))}
        for n in sorted(used):
            row = read_position(position(table, n, slots))
            if row.get("pattern") in ("continue", "continuous_path") and n + 1 not in used:
                raise ValueError(f"Axis {a} position {n} requires following position {n + 1}")
            if isinstance(row["method"], str) and "speed" in row and row["speed"] not in (0xfffffffe, -1):
                if row["speed"] > params["speed_limit"]:
                    raise ValueError(f"Axis {a} position {n} exceeds Pr.8")
                if row["speed"] < params["bias_speed"]:
                    raise ValueError(f"Axis {a} position {n} below Pr.7 bias speed")
                if row["method"] == "absolute" and params["unit_code"] == 2:
                    integer(row["address"], f"Axis {a} degree position {n}", 0, 35999999)
                if row["method"] == "absolute" and params["lower_limit"] < params["upper_limit"]:
                    integer(row["address"], f"Axis {a} position {n}", params["lower_limit"], params["upper_limit"])
        return used

    def simultaneous_references(self, a):
        blocks = self.blocks(a)
        for b in range(5):
            data = block(blocks, b)
            for step in range(1, 51):
                ref = read_step(data, step)
                if ref["start"] == "simultaneous" and 1 <= ref["parameter"] <= 10:
                    item = read_condition(data, ref["parameter"], self.count, self.rd)
                    for pair in item.get("simultaneous", ()):
                        yield pair["axis"], pair["position"]

    def check_sequences(self, a):
        used = self.position_table.check_axis(a)
        blocks = self.blocks(a)
        for b in range(5):
            data = block(blocks, b)
            for step in range(1, 51):
                p = read_step(data, step)
                if p["position"] and p["position"] not in used:
                    raise ValueError(f"Axis {a} block {b} step {step} references missing position {p['position']}")
                if p["more"] and (step == 50 or not read_step(data, step + 1)["position"]):
                    raise ValueError(f"Axis {a} block {b} step {step} has no following step")
                if p["start"] in ("wait", "condition", "for_condition", "simultaneous"):
                    c = integer(p["parameter"], "condition number", 1, 10)
                    condition = read_condition(data, c, self.count, self.rd)
                    if p["start"] != "simultaneous":
                        if condition.get("target") not in range(1, 5) and condition.get("target", 0) < 17:
                            raise ValueError(f"Axis {a} block {b} missing condition {c}")
                    elif not condition.get("simultaneous"):
                        raise ValueError(f"Axis {a} block {b} missing simultaneous condition {c}")
                    else:
                        active = {a, *self.position_table.partners.get((a, p["position"]), ())}
                        for pair in condition["simultaneous"]:
                            peer = integer(pair["axis"], "simultaneous axis", 1, self.count)
                            pos = integer(pair["position"], "simultaneous position", 1, 600)
                            if peer == a or not self.position_table.startable(peer, pos):
                                raise ValueError(f"Invalid simultaneous reference to axis {peer} position {pos}")
                            group = {peer, *self.position_table.partners.get((peer, pos), ())}
                            if active & group:
                                raise ValueError(f"Simultaneous movements share axes {sorted(active & group)}")
                            active.update(group)


def configure_iut(raw, settings, *, system=None):
    if not isinstance(settings, dict) or settings.keys() - GROUPS.keys() - {"marks"} or (not settings and system is None):
        raise ValueError("Provide named motion settings")
    module = _Module(raw)
    sequences = set()
    command_sequences = set()
    if system is not None:
        module.import_system(system)
    if "marks" in settings:
        module.edit_marks(settings["marks"])
    for section, (fields, bounds) in GROUPS.items():
        if section not in settings:
            continue
        rows = settings[section]
        count = module.count
        if section == "encoder_inputs":
            count = 4
        if section in ("command_axes", "command_positions"):
            count = module.commands
            if not count:
                raise ValueError("Command generation requires a QD77MS project with command axis records")
        maximum = count * (bounds[1] - bounds[0] + 1 if bounds else 1)
        if not isinstance(rows, list) or not 1 <= len(rows) <= maximum:
            raise ValueError(f"Provide 1..{maximum} {section} entries")
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or row.keys() - fields - ({"axis", "number"} if bounds else {"axis"}):
                raise ValueError(f"Unknown {section} fields")
            a = integer(row.get("axis"), "axis", 1, count)
            n = integer(row.get("number"), "number", *bounds) if bounds else None
            if (a, n) in seen or not fields & row.keys():
                raise ValueError(f"Duplicate or empty {section} entry for axis {a}, number {n}")
            seen.add((a, n))
            if section == "servo_inputs" and row.get("input_type") == 0:
                module.disabled.add(a)
            if section in ("command_axes", "command_positions"):
                command_sequences.add(a)
            if section in ("positions", "blocks") or (section == "axis_parameters" and
                                                      {"bias_speed", "speed_limit", "upper_limit", "lower_limit",
                                                       "unit_code", "interpolation_speed"} & row.keys()):
                sequences.add(a)
            if section != "positions":
                module.edit(section, row)
        if section == "positions":
            for row in rows:
                module.position_table.edit(row, seen)
    if sequences:
        # Parameter edits on a partner affect movements on its reference axis.
        sequences.update({a for (peer, _), a in module.position_table.owners.items() if peer in sequences})
    # Other axes may reference a deleted row or start an overlapping group.
    changed_groups = {(row["axis"], row["number"]) for row in settings.get("positions", ())
                      if row.get("clear") or "partners" in row}
    if changed_groups:
        for a in set(range(1, module.count + 1)) - sequences:
            if not changed_groups.isdisjoint(module.simultaneous_references(a)):
                sequences.add(a)
    for a in sorted(sequences):
        module.check_sequences(a)
    for a in sorted(command_sequences):
        module.check_command_positions(a)
    if ({"synchronous_axes", "servo_inputs", "encoder_inputs", "command_axes"} & settings.keys()
            or any("unit_code" in r for r in settings.get("axis_parameters", ()))):
        module.check_links()
    return bytes(module.raw)


def inspect_iut(raw, *, axes=None, sections=None, first=1, count=50):
    module = _Module(raw)
    if axes is None:
        axes = list(range(1, module.count + 1))
    if not isinstance(axes, list) or not axes or len(axes) > module.count:
        raise ValueError("Provide a list of existing axes")
    for a in axes:
        integer(a, "axis", 1, module.count)
    if len(axes) != len(set(axes)):
        raise ValueError("Duplicate axis")
    if sections is None:
        sections = list(READ_SECTIONS)
    if not isinstance(sections, list) or not sections or any(s not in READ_SECTIONS for s in sections):
        raise ValueError(f"Select sections from {READ_SECTIONS}")
    integer(first, "first", 1, 600)
    integer(count, "count", 1, 600)
    result = {s: [] for s in sections}
    if "findings" in result:
        result["findings"] = module.findings()
    if "encoder_inputs" in result:
        result["encoder_inputs"] = [dict(axis=i, **module.encoder(i)) for i in range(1, 5)]
    if "command_axes" in result:
        result["command_axes"] = [dict(axis=i, **values(module.command(i), COMMAND))
                                  for i in range(1, module.commands + 1)]
    if "command_positions" in result:
        for i in range(1, module.commands + 1):
            data = module.command_positions(i)
            for n in range(first, min(first + count, 101)):
                p = position(data, n, 100)
                if any(p):
                    result["command_positions"].append(dict(axis=i, number=n, **read_position(p)))
    if "marks" in result:
        fields = RD_MARK if module.rd else QD_MARK
        result["marks"] = [dict(number=i, **values(data, fields)) for i, data in enumerate(module.marks(), 1)
                           if any(data)]
    if "cams" in result:
        result["cams"] = [dict(cam_number=c.number, method=c.method_code, cycle_length=c.cycle_length,
                               stroke=c.stroke, resolution=c.resolution, master_unit=c.master_unit_code,
                               output_unit=c.output_unit_code) for c in module.motion.cams]
    for a in axes:
        if "plc_interface" in result:
            result["plc_interface"].append(module.plc_interface(a))
        if "system" in result:
            result["system"].append(module.system(a))
        if "axis_parameters" in result:
            result["axis_parameters"].append(dict(axis=a, **values(module.parameters(a), module.axis_fields)))
        if "servo_inputs" in result:
            result["servo_inputs"].append(dict(axis=a, **values(module.servo(a), SERVO)))
        if "synchronous_axes" in result:
            output, clutch = module.output(a)
            result["synchronous_axes"].append(dict(axis=a, **values(output, OUTPUT), **values(clutch, CLUTCH)))
        if "positions" in result:
            for n in range(first, min(first + count, 601)):
                p = module.position_table.read(a, n)
                if p:
                    result["positions"].append(p)
        if "blocks" in result:
            for b in range(5):
                data = block(module.blocks(a), b)
                if any(data):
                    steps = [read_step(data, n) for n in range(1, 51)]
                    conditions = [read_condition(data, n, module.count, module.rd) for n in range(1, 11)]
                    result["blocks"].append(dict(axis=a, number=b, steps=[s for s in steps if s["position"]],
                                                 conditions=[c for c in conditions if c.get("target") or c.get("simultaneous")]))
    return result
