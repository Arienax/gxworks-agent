# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Local file workflows for communication and electronic cams."""
from dataclasses import asdict
from pathlib import Path

from gx3 import communication as gx3
from gx3.offline_project import read_gx3_project
from gxw import communication as gxw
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
            raise ValueError("FX5U rewriting accepts an Ethernet IP address")
        result = gx3.rewrite_ethernet(raw, ip=ip)
    before = driver.read_communication(raw)
    after = driver.read_communication(result)
    publish_new_file(result, output)
    return dict(output_path=str(output), changed=result != raw, before=asdict(before), after=asdict(after),
                validation="offline_readback")


def _motion(motor, sync):
    return cam.Motor(**motor) if motor is not None else None, tuple(cam.Sync(**window) for window in sync)


def _cam_input(path):
    source = _file(path, (".csv",))
    return cam.parse_csv(_read(source, _MAX_CAM))


def diagnose_cam_curve(*, path, motor=None, sync=(), cycle_advance=0, include_svg=False):
    table = _cam_input(path)
    model, windows = _motion(motor, sync)
    segments = cam.linear_segments(table)
    report = cam.analyze(segments, motor=model, sync=windows, cycle_advance=cycle_advance)
    result = dict(point_count=len(table.points), interpolation="linear_coordinate_table", diagnostics=report)
    if include_svg:
        result["svg"] = cam.diagnostic_svg(segments, motor=model)
    return result


def adjust_cam_curve(*, path, output_path, motor=None, sync=(), cycle_advance=0, subdivisions=None,
                     point_count=None, include_svg=False):
    table = _cam_input(path)
    output = _new_path(output_path, ".csv")
    model, windows = _motion(motor, sync)
    adjusted, design = cam.adjust(table, sync=windows, cycle_advance=cycle_advance,
                                  subdivisions=subdivisions, point_count=point_count)
    raw = adjusted.export()
    readback = cam.parse_csv(raw)
    design_report = cam.analyze(design, motor=model, sync=windows, cycle_advance=cycle_advance)
    table_report = cam.analyze(cam.linear_segments(readback), motor=model, sync=windows, cycle_advance=cycle_advance)
    result = dict(output_path=str(output), point_count=len(readback.points), design=design_report,
                  exported_linear_table=table_report, sampled_dynamics=cam.sampled_dynamics(readback, motor=model),
                  validation="offline_readback")
    if include_svg:
        result["svg"] = cam.diagnostic_svg(design, motor=model)
    publish_new_file(raw, output)
    return result
