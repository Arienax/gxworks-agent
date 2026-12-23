# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Local file workflows for communication and electronic cams."""
from dataclasses import asdict
from pathlib import Path

from gx3 import communication as gx3
from gx3.motion import create_rd77_cams, rd77_iut, read_rd77_motion, rewrite_rd77_axis, rewrite_rd77_cam
from gx3.offline_project import read_gx3_project
from gxw import communication as gxw
from gxw.pcw import create_pcw, pcw_iut, read_pcw, rewrite_pcw_axis, rewrite_pcw_cam
from gxw.offline_project import read_offline_project
from gxworks3.adapter import publish_new_gx3 as publish_new_file
from plc import cam
from plc.communication import Location, Refresh, audit_network, audit_project
from plc.iut import validate_new_numbers
from plc.motion_settings import inspect_iut
from shared.paths import local_data_dir

from .cam_adjustment import evaluate_table, motion_check, sample, sampling_options
from .cam_creation import prepare_cam, project_check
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
    table = None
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
        if interpolation == "linear_coordinate_table":
            try:
                table = selected.coordinate_table()
            except ValueError:
                # Fractional project coordinates remain readable as linear segments.
                pass
    report = cam.analyze(segments, motor=model, sync=windows, cycle_advance=cycle_advance)
    result.update(point_count=point_count, interpolation=interpolation, diagnostics=report)
    if table is not None:
        metrics = cam.sampled_dynamics(table, motor=model)
        result.update(sampled_dynamics=metrics,
                      motion_check=motion_check(motor=model, limits={}, linear=report, metrics=metrics))
    if include_svg:
        result["svg"] = cam.diagnostic_svg(segments, motor=model)
    return result


def adjust_cam_curve(*, path, output_path=None, motor=None, sync=(), cycle_advance=0, subdivisions=None,
                     point_count=None, include_svg=False, cam_number=None, module_member=None,
                     output_policy=None, sampling=None, cancelled=None):
    source = _file(path, (".csv", ".pcw", ".gx3"))
    suffix = source.suffix.casefold()
    model, windows = _motion(motor, sync)
    limits, search = sampling_options(sampling, model, point_count, subdivisions)
    if output_policy is None:
        output_policy = "checked" if limits or (model and model.limits) else "draft"
    if output_policy not in ("checked", "preview", "draft"):
        raise ValueError("output_policy must be checked, preview or draft")
    if output_policy != "preview" and output_path is None:
        raise ValueError("output_path is required unless output_policy is preview")
    output = None if output_policy == "preview" else _new_path(output_path, suffix)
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
    adjusted, design, info = sample(table, motor=model, windows=windows, advance=cycle_advance,
                                    point_count=point_count, subdivisions=subdivisions, search=search,
                                    cancelled=cancelled)
    result = dict(output_policy=output_policy, output_path=None, published=False, sampling=info,
                  point_count=0, validation="not_run")
    if cam_number is not None:
        result["cam_number"] = cam_number
    if module_member is not None:
        result["module_member"] = module_member
    if design:
        result["design"] = cam.analyze(design, motor=model, sync=windows, cycle_advance=cycle_advance)
    if adjusted is None:
        result["motion_check"] = motion_check(motor=model, limits=limits, design=result.get("design"),
                                               stopped=info["status"])
        return result
    if suffix == ".gx3":
        raw = rewrite_rd77_cam(original, adjusted, number=cam_number, module_member=module_member)
        readback = read_rd77_motion(raw)[module_member].select_cam(cam_number).coordinate_table()
    elif suffix == ".pcw":
        raw = rewrite_pcw_cam(original, adjusted, number=cam_number)
        readback = read_pcw(raw).select_cam(cam_number).coordinate_table()
    else:
        raw = adjusted.export()
        readback = cam.parse_csv(raw)
    if readback.points != adjusted.points:
        raise ValueError("Offline readback changed cam coordinates")
    table_report, metrics, check = evaluate_table(readback, design, motor=model, windows=windows,
                                                  advance=cycle_advance, limits=limits, design_report=result["design"])
    result.update(point_count=len(readback.points), exported_linear_table=table_report,
                  sampled_dynamics=metrics, motion_check=check, validation="offline_readback")
    if include_svg:
        result["svg"] = cam.diagnostic_svg(design, motor=model)
    if cancelled and cancelled():
        check["status"] = "cancelled"
    elif output is not None and (output_policy == "draft" or check["status"] == "passed"):
        publish_new_file(raw, output)
        result.update(published=True, output_path=str(output))
    return result


def _payload(raw, suffix, member):
    return rd77_iut(raw, member) if suffix == ".gx3" else pcw_iut(raw)


def _settings(motion, suffix, axes=()):
    if motion is None:
        return None, None
    if not isinstance(motion, dict) or not motion:
        raise ValueError("Provide motion settings")
    settings = dict(motion)
    if axes and "axis_parameters" in settings:
        raise ValueError("Use either axes or motion.axis_parameters for axis edits")
    system = None
    if "system_path" in settings:
        source = _file(settings.pop("system_path"), (suffix,))
        raw = _read(source, _MAX_PROJECT)
        member, _ = _module(raw, suffix, settings.pop("system_member", None))
        system = _payload(raw, suffix, member)
    return settings, system


def _settings_report(raw, suffix, member, settings, system):
    sections = set(settings)
    if "amplifiers" in sections or system is not None:
        sections.discard("amplifiers")
        sections.add("system")
    if "synchronous_axes" in sections:
        sections.update(("servo_inputs", "cams"))
        for axis in settings["synchronous_axes"]:
            sources = [axis.get(key, 0) for key in ("main_axis", "secondary_axis", "auxiliary_axis")]
            if any(i >= 801 for i in sources):
                sections.add("encoder_inputs")
            if any(201 <= i <= 208 for i in sources):
                sections.add("command_axes")
    if sections.intersection(("synchronous_axes", "positions", "blocks")):
        sections.add("plc_interface")
    report = inspect_iut(_payload(raw, suffix, member), sections=sorted(sections), count=600)
    for key in ("positions", "command_positions"):
        if key in report:
            wanted = {(p["axis"], p["number"]) for p in settings[key]}
            report[key] = [p for p in report[key] if (p["axis"], p["number"]) in wanted]
    return report


def inspect_motion_project(*, path, module_member=None, axes=None, sections=None, first=1, count=50):
    source = _file(path, (".pcw", ".gx3"))
    suffix = source.suffix.casefold()
    raw = _read(source, _MAX_PROJECT)
    member, module = _module(raw, suffix, module_member)
    data = inspect_iut(_payload(raw, suffix, member), axes=axes, sections=sections, first=first, count=count)
    limit = 600 if "positions" in data else 100 if "command_positions" in data and suffix == ".pcw" else 0
    return dict(path=str(source), model=module.model, module_member=member, motion=data,
                next_position=first + count if first + count <= limit else None)


def configure_motion_project(*, path, motion, output_path=None, module_member=None, preview=False, cancelled=None):
    if motion is None:
        raise ValueError("Provide motion settings")
    source = _file(path, (".pcw", ".gx3"))
    suffix = source.suffix.casefold()
    if type(preview) is not bool or (not preview and output_path is None):
        raise ValueError("Supply output_path or preview=true")
    output = None if preview else _new_path(output_path, suffix)
    raw = _read(source, _MAX_PROJECT)
    member, module = _module(raw, suffix, module_member)
    settings, system = _settings(motion, suffix)
    if suffix == ".gx3":
        updated = create_rd77_cams(raw, (), module_member=member, settings=settings, system=system)
    else:
        updated = create_pcw(raw, (), settings=settings, system=system)
    data = _settings_report(updated, suffix, member, settings, system)
    if cancelled and cancelled():
        raise ValueError("Motion project edit cancelled")
    if output:
        publish_new_file(updated, output)
    return dict(path=str(source), model=module.model, module_member=member, motion=data, changed=updated != raw,
                validation="offline_readback", published=bool(output), output_path=str(output) if output else None)


def create_pcw_project(*, cams, template_path=None, axes=(), output_path=None, output_policy=None,
                       append=False, cancelled=None, motion=None):
    return _create_cam_project(".pcw", cams, template_path, axes, output_path, output_policy, append, cancelled,
                               motion=motion)


def create_gx3_cam_project(*, cams, template_path=None, axes=(), output_path=None, output_policy=None,
                           module_member=None, append=False, cancelled=None, motion=None):
    return _create_cam_project(".gx3", cams, template_path, axes, output_path, output_policy, append, cancelled,
                               module_member=module_member, motion=motion)


def _create_cam_project(suffix, cams, template_path, axes, output_path, output_policy, append, cancelled,
                        *, module_member=None, motion=None):
    """Validate one module's tables and axes in memory and publish the project once."""
    if output_policy not in (None, "checked", "draft", "preview"):
        raise ValueError("output_policy must be checked, preview or draft")
    if output_policy != "preview" and output_path is None:
        raise ValueError("output_path is required unless output_policy is preview")
    output = None if output_policy == "preview" else _new_path(output_path, suffix)
    if not isinstance(cams, (list, tuple)):
        raise ValueError("Provide a list of coordinate cams")
    default_model = "RD77GF4" if suffix == ".gx3" else "QD77MS2"
    use_default = template_path is None
    if use_default:
        template_path = local_data_dir() / "templates" / (default_model + suffix)
        if not template_path.is_file():
            raise ValueError(f"Provide template_path or install a zero-cam {default_model} template at {template_path}")
    source = _file(template_path, (suffix,))
    original = _read(source, _MAX_PROJECT)
    module_member, before = _module(original, suffix, module_member)
    if use_default and before.model != default_model:
        raise ValueError(f"The default template must contain {default_model}. Use template_path for other modules")
    numbers = [item.get("cam_number") if isinstance(item, dict) else None for item in cams]
    layout = validate_new_numbers(before, numbers, append=append)
    if not isinstance(axes, (list, tuple)) or len(axes) > len(before.axes):
        raise ValueError(f"Provide a list of at most {len(before.axes)} axis edits")
    specs, reports = [], []
    total = 0
    storage = before.cam_storage_bytes
    interrupted = False
    for item in cams:
        if cancelled and cancelled():
            interrupted = True
            break
        try:
            csv = _read(_file(item["csv_path"], (".csv",)), _MAX_CAM) if "csv_path" in item else None
            spec, report = prepare_cam(item, csv=csv, point_limit=layout.point_limit, cancelled=cancelled)
        except ValueError as error:
            raise ValueError(f"Cam {item['cam_number']}: {error}") from error
        reports.append(report)
        if spec is None:
            break
        specs.append(spec)
        total += report["point_count"]
        storage += layout.coordinate_bytes(spec.number, spec.table, spec.stroke)
        layout.check_storage(storage)
    if output_policy is None:
        checks = [r["motion_check"] for r in reports]
        output_policy = "checked" if any(c["motor_limits"] or c["sampling_limits"] for c in checks) else "draft"
    check = project_check(reports)
    if interrupted:
        check["status"] = "cancelled"
    result = dict(template_path=str(source), model=before.model, output_path=None, output_policy=output_policy,
                  published=False, validation="not_run", motion_check=check, point_count=total, cams=reports,
                  hardware_configuration="inherited_from_template", cam_storage_bytes=storage,
                  preserved_cam_numbers=[item.number for item in before.cams])
    if module_member is not None:
        result["module_member"] = module_member
        result["cam_storage_estimated"] = any(
            (item.method_code, item.master_unit_code, item.output_unit_code) != (3, 3, 3) for item in before.cams)
    if len(specs) != len(cams):
        return result
    settings, system = _settings(motion, suffix, axes)
    options = dict(axes=axes, append=append, settings=settings, system=system)
    if suffix == ".gx3":
        raw = create_rd77_cams(original, specs, module_member=module_member, **options)
    else:
        raw = create_pcw(original, specs, **options)
    if settings is not None:
        result["motion"] = _settings_report(raw, suffix, module_member, settings, system)
        if system is not None or "amplifiers" in settings:
            result["hardware_configuration"] = "configured"
    _, saved = _module(raw, suffix, module_member)
    if saved.cam_storage_bytes != result["cam_storage_bytes"]:
        raise ValueError("Cam storage differs from the requested tables after readback")
    result.update(axes=[asdict(axis) for axis in saved.axes], validation="offline_readback")
    if cancelled and cancelled():
        check["status"] = "cancelled"
    elif output is not None and (output_policy == "draft" or check["status"] == "passed"):
        publish_new_file(raw, output)
        result.update(published=True, output_path=str(output))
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
