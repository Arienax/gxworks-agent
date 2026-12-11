# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Local file workflows for communication and electronic cams."""
from dataclasses import asdict
from pathlib import Path

from gx3 import communication as gx3
from gx3.motion import read_rd77_motion, rewrite_rd77_axis, rewrite_rd77_cam
from gx3.offline_project import read_gx3_project
from gxw import communication as gxw
from gxw.pcw import read_pcw, rewrite_pcw_axis, rewrite_pcw_cam
from gxw.offline_project import read_offline_project
from gxworks3.adapter import publish_new_gx3 as publish_new_file
from plc import cam
from plc.communication import Location, Refresh, audit_network, audit_project

from .communication_sources import gx3_references, gxw_references

_PROJECT_TYPES = {".gxw": gxw, ".gx3": gx3}
_MAX_PROJECT = 40 * 1024 * 1024
_MAX_CAM = 4 * 1024 * 1024


def _file(value, suffixes):
    path = Path(value).expanduser()
    if not path.is_absolute() or path.suffix.casefold() not in suffixes:
        raise ValueError(f"Expected a local absolute path with extension {', '.join(sorted(suffixes))}")
    return path


def _read(path, limit):
    if not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Expected a nonempty regular file of at most {limit} bytes")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError(f"Expected a nonempty file of at most {limit} bytes")
    return raw


def _new_path(path, suffix):
    output = _file(path, (suffix,))
    if output.exists() or output.is_symlink():
        raise FileExistsError("Output already exists")
    return output


def _inventory(path, *, include_sources):
    raw = _read(path, _MAX_PROJECT)
    if path.suffix.casefold() == ".gxw":
        project = read_offline_project(raw)
        config = gxw.project_communication(project)
        refs, notes = gxw_references(project) if include_sources else ((), ())
    else:
        config = gx3.read_communication(raw)
        refs, notes = gx3_references(read_gx3_project(raw)) if include_sources else ((), ())
    return config, refs, notes


def audit_plc_communication(*, projects, include_sources=True):
    """Audit named local projects and caller-declared shared network domains."""
    if not 1 <= len(projects) <= 32:
        raise ValueError("Select between one and 32 projects")
    configs, reports, domains, station_domains = {}, {}, {}, {}
    for project in projects:
        name = project["id"]
        if not name or name in configs:
            raise ValueError("Each project must have a unique nonempty id")
        path = _file(project["path"], _PROJECT_TYPES)
        config, references, notes = _inventory(path, include_sources=include_sources)
        configs[name] = config
        domains[name] = project.get("ethernet_domain", "")
        for network, domain in project.get("station_domains", {}).items():
            station_domains[name, network] = domain
        windows = tuple(Refresh(**row, direction="reserved", location=Location("bus_windows", field=str(index)))
                        for index, row in enumerate(project.get("bus_windows", ())))
        findings = audit_project(config, references, bus_windows=windows)
        reports[name] = dict(configuration=asdict(config), reference_count=len(references),
                             source_coverage="partial" if notes else "checked" if include_sources else "skipped",
                             source_notes=notes, findings=[asdict(item) for item in findings])
    findings = audit_network(configs, ethernet_domains=domains, station_domains=station_domains)
    return dict(projects=reports, network_findings=[asdict(item) for item in findings])


def rewrite_plc_ethernet(*, path, output_path, ip=None, tcp_port=None, slot=None):
    """Write a verified offline copy to an unused path, with before/after readback."""
    source = _file(path, _PROJECT_TYPES)
    suffix = source.suffix.casefold()
    output = _new_path(output_path, suffix)
    raw = _read(source, _MAX_PROJECT)
    driver = _PROJECT_TYPES[suffix]
    if suffix == ".gxw":
        result = gxw.rewrite_ethernet(raw, ip=ip, tcp_port=tcp_port, slot=slot)
    else:
        if ip is None or tcp_port is not None or slot is not None:
            raise ValueError("GX3 rewriting accepts an Ethernet IP address")
        result = gx3.rewrite_ethernet(raw, ip=ip)
    before = driver.read_communication(raw)
    after = driver.read_communication(result)
    publish_new_file(result, output)
    return dict(output_path=str(output), changed=result != raw, before=asdict(before), after=asdict(after),
                validation="offline_readback")


def _motion(motor, sync):
    return cam.Motor(**motor) if motor is not None else None, tuple(cam.Sync(**window) for window in sync)


def _module(raw, suffix, module_member):
    modules = read_rd77_motion(raw) if suffix == ".gx3" else {None: read_pcw(raw)}
    if module_member is None and len(modules) == 1:
        module_member, = modules
    if module_member not in modules:
        raise ValueError(f"Select module_member from {list(modules)}")
    return module_member, modules[module_member]


def _project_cam(raw, suffix, cam_number, module_member):
    module_member, motion = _module(raw, suffix, module_member)
    result = dict(model=motion.model, module_member=module_member,
                  axes=[asdict(axis) for axis in motion.axes],
                  cams=[dict(number=item.number, method_code=item.method_code, resolution=item.resolution)
                        for item in motion.cams])
    if cam_number is None and len(motion.cams) != 1:
        return result, None
    selected = motion.select_cam(cam_number)
    result["cam"] = asdict(selected)
    return result, selected


def diagnose_cam_curve(*, path, motor=None, sync=(), cycle_advance=0, include_svg=False,
                       cam_number=None, module_member=None):
    source = _file(path, (".csv", ".pcw", ".gx3"))
    suffix = source.suffix.casefold()
    model, windows = _motion(motor, sync)
    result = {}
    if suffix == ".csv":
        if cam_number is not None or module_member is not None:
            raise ValueError("Cam and module selectors apply to project files")
        table = cam.parse_csv(_read(source, _MAX_CAM))
        point_count, interpolation, segments = len(table.points), "linear_coordinate_table", cam.linear_segments(table)
    else:
        result, selected = _project_cam(_read(source, _MAX_PROJECT), suffix, cam_number, module_member)
        if selected is None:
            status = "select_cam" if result["cams"] else "no_cam"
            return dict(result, point_count=0, interpolation="none", diagnostics={"status": status})
        try:
            interpolation, segments = selected.diagnostic_segments()
        except ValueError as error:
            return dict(result, point_count=len(selected.points), interpolation="none",
                        diagnostics={"status": "unavailable", "reason": str(error)})
        point_count = len(selected.points)
    report = cam.analyze(segments, motor=model, sync=windows, cycle_advance=cycle_advance)
    result.update(point_count=point_count, interpolation=interpolation, diagnostics=report)
    if include_svg:
        result["svg"] = cam.diagnostic_svg(segments, motor=model)
    return result


def adjust_cam_curve(*, path, output_path, motor=None, sync=(), cycle_advance=0, subdivisions=None,
                     point_count=None, include_svg=False, cam_number=None, module_member=None):
    source = _file(path, (".csv", ".pcw", ".gx3"))
    suffix = source.suffix.casefold()
    output = _new_path(output_path, suffix)
    original = _read(source, _MAX_CAM if suffix == ".csv" else _MAX_PROJECT)
    if suffix != ".csv":
        module_member, motion = _module(original, suffix, module_member)
        selected = motion.select_cam(cam_number)
        cam_number = selected.number
        table = selected.coordinate_table()
    else:
        if cam_number is not None or module_member is not None:
            raise ValueError("Cam and module selectors apply to project files")
        table = cam.parse_csv(original)
    model, windows = _motion(motor, sync)
    adjusted, design = cam.adjust(table, sync=windows, cycle_advance=cycle_advance,
                                  subdivisions=subdivisions, point_count=point_count)
    if suffix == ".gx3":
        raw = rewrite_rd77_cam(original, adjusted, number=cam_number, module_member=module_member)
        readback = read_rd77_motion(raw)[module_member].select_cam(cam_number).coordinate_table()
    elif suffix == ".pcw":
        raw = rewrite_pcw_cam(original, adjusted, number=cam_number)
        readback = read_pcw(raw).select_cam(cam_number).coordinate_table()
    else:
        raw = adjusted.export()
        readback = cam.parse_csv(raw)
    design_report = cam.analyze(design, motor=model, sync=windows, cycle_advance=cycle_advance)
    table_report = cam.analyze(cam.linear_segments(readback), motor=model, sync=windows, cycle_advance=cycle_advance)
    result = dict(output_path=str(output), point_count=len(readback.points), design=design_report,
                  exported_linear_table=table_report, sampled_dynamics=cam.sampled_dynamics(readback, motor=model),
                  validation="offline_readback")
    if cam_number is not None:
        result["cam_number"] = cam_number
    if module_member is not None:
        result["module_member"] = module_member
    if include_svg:
        result["svg"] = cam.diagnostic_svg(design, motor=model)
    publish_new_file(raw, output)
    return result


def rewrite_gx3_axis_parameters(*, path, output_path, axis, module_member=None, pulses_per_revolution=None,
                                travel_per_revolution=None, speed_limit=None):
    source = _file(path, (".gx3",))
    output = _new_path(output_path, ".gx3")
    original = _read(source, _MAX_PROJECT)
    member, motion = _module(original, ".gx3", module_member)
    updated = rewrite_rd77_axis(original, axis, module_member=member, pulses_per_revolution=pulses_per_revolution,
                                travel_per_revolution=travel_per_revolution, speed_limit=speed_limit)
    before = motion.axes[axis - 1]
    after = read_rd77_motion(updated)[member].axes[axis - 1]
    publish_new_file(updated, output)
    return dict(output_path=str(output), changed=original != updated, module_member=member,
                before=asdict(before), after=asdict(after), validation="offline_readback")


def rewrite_pcw_axis_parameters(*, path, output_path, axis, pulses_per_revolution=None,
                                travel_per_revolution=None, speed_limit=None):
    source = _file(path, (".pcw",))
    output = _new_path(output_path, ".pcw")
    original = _read(source, _MAX_PROJECT)
    updated = rewrite_pcw_axis(original, axis, pulses_per_revolution=pulses_per_revolution,
                               travel_per_revolution=travel_per_revolution, speed_limit=speed_limit)
    before, after = (asdict(read_pcw(data).axes[axis - 1]) for data in (original, updated))
    publish_new_file(updated, output)
    return dict(output_path=str(output), changed=original != updated, before=before, after=after,
                validation="offline_readback")
