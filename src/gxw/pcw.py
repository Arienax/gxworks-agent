# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Offline QD77MS Simple Motion project access."""

from plc.iut import create_coordinate_cams, read_motion_iut, replace_coordinate_cam, replace_pulse_axis
from plc.motion_settings import configure_iut

from .container import CompoundFile
from .container_writer import replace_project_stream, validate_cfb_streams
from .project_metadata import current_rows, md5_base64, project_stream_mapping, synchronize_history
from .protection import _project_permissions, assert_gxw_unprotected


def _open(raw):
    container = CompoundFile(raw)
    if not container.find_streams("Project.pmc"):
        raise ValueError("Expected a Simple Motion PCW project")
    outer = validate_cfb_streams(raw)
    if not {"_hdb", "projectdatalist.xml", "history.xml"} <= outer.keys():
        raise ValueError("PCW project is missing a required stream")
    _project_permissions(outer)
    if outer["Project.pmc"] or "Project.gd2" in outer or "_storedhdb" in outer:
        raise ValueError("Unrecognized Simple Motion container layout")
    nested = validate_cfb_streams(outer["_hdb"])
    mapping = project_stream_mapping(outer)
    if "BlockPassword.bpw" in mapping or "BlockPassword.bpw" in nested:
        assert_gxw_unprotected(outer, nested)
    modules = [name for name in mapping if name.lower().endswith(".iut")]
    if len(modules) != 1:
        raise ValueError("Expected one active motion IUT in the PCW directory")
    name = modules[0]
    stream = mapping[name]
    if stream not in nested:
        raise ValueError("PCW motion IUT stream is missing")
    motion = read_motion_iut(nested[stream])
    if not motion.model.startswith("QD77MS") or not name.startswith(motion.model + "_"):
        raise ValueError("PCW motion model differs from its directory identity")
    return outer, nested, name, stream, motion


def read_pcw(raw):
    return _open(raw)[-1]


def _replace_iut(raw, outer, nested, name, stream, new):
    old = nested[stream]
    if old == new:
        return raw
    history = outer["history.xml"]
    rows, _ = current_rows(history, "DSHISTORY", "D_History")
    matching = []
    for row in rows:
        fields = {key: value.text.strip() for key, value in row.fields().items()}
        if fields.get("iID") == stream:
            matching.append(fields)
    if (len(matching) != 1 or matching[0].get("iFileSize") != str(len(old))
            or matching[0].get("szMD5val") != md5_base64(old)):
        raise ValueError("PCW IUT does not match its active history size and digest")
    history, _, _ = synchronize_history(history, {name: (stream, old, new)})
    hdb, _ = replace_project_stream(outer["_hdb"], stream, new)
    result, _ = replace_project_stream(raw, "_hdb", hdb)
    result, _ = replace_project_stream(result, "history.xml", history)
    saved_outer, saved_nested, _, _, _ = _open(result)
    if saved_outer != dict(outer, _hdb=hdb, **{"history.xml": history}) or saved_nested != dict(nested, **{stream: new}):
        raise ValueError("PCW replacement changed an unrelated stream")
    return result


def pcw_iut(raw):
    _, nested, _, key, _ = _open(raw)
    return nested[key]


def create_pcw(template, cams, *, axes=(), append=False, settings=None, system=None):
    """Commit one motion stream with matching PCW history and nested storage."""
    outer, nested, name, stream, _ = _open(template)
    new = nested[stream]
    if cams or settings is None or axes:
        new = create_coordinate_cams(new, cams, axes=axes, append=append)
    if settings is not None:
        new = configure_iut(new, settings, system=system)
    return _replace_iut(template, outer, nested, name, stream, new)


def rewrite_pcw_cam(raw, table, *, number=None):
    outer, nested, name, stream, motion = _open(raw)
    target = motion.select_cam(number)
    new = replace_coordinate_cam(nested[stream], target.number, table)
    return _replace_iut(raw, outer, nested, name, stream, new)


def rewrite_pcw_axis(raw, number, *, pulses_per_revolution=None, travel_per_revolution=None, speed_limit=None):
    outer, nested, name, stream, _ = _open(raw)
    new = replace_pulse_axis(nested[stream], number, pulses_per_revolution=pulses_per_revolution,
                             travel_per_revolution=travel_per_revolution, speed_limit=speed_limit)
    return _replace_iut(raw, outer, nested, name, stream, new)
