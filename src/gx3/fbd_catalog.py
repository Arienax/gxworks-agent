# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""CPU/version-bound FBD call forms supported by the worksheet writer."""

FBD_VERSION = "1.128.0.1"


def _form(name, inputs, outputs, *, negatable=(), instance=False, hidden=(), extensible=False, image=False):
    return dict(name=name, inputs=tuple(inputs), outputs=tuple(outputs), negatable=tuple(negatable),
                requires_instance=instance, width=13, hidden_outputs=tuple(hidden), extensible=extensible,
                image=image)


_FORMS = (
    _form("MOV", (("EN", "BOOL"), ("s", "INT")), (("ENO", "BOOL"), ("d", "INT")),
          negatable=("EN", "ENO")),
    _form("TON", (("IN", "BOOL"), ("PT", "TIME")), (("Q", "BOOL"), ("ET", "TIME")),
          negatable=("IN", "Q"), instance=True),
    _form("TOF", (("IN", "BOOL"), ("PT", "TIME")), (("Q", "BOOL"), ("ET", "TIME")),
          negatable=("IN", "Q"), instance=True),
    _form("CTU", (("CU", "BOOL"), ("R", "BOOL"), ("PV", "INT")), (("Q", "BOOL"), ("CV", "INT")),
          negatable=("CU", "R", "Q"), instance=True),
    _form("GE", (("IN1", "INT"), ("IN2", "INT")), (("GE", "BOOL"),),
          negatable=("GE",), hidden=("GE",), extensible=True),
    _form("SEL", (("G", "BOOL"), ("IN0", "INT"), ("IN1", "INT")), (("SEL", "INT"),),
          negatable=("G",), hidden=("SEL",), image=True),
    _form("LIMIT", (("MN", "INT"), ("IN", "INT"), ("MX", "INT")), (("LIMIT", "INT"),),
          hidden=("LIMIT",), image=True),
)

_ADMITTED = {
    (cpu, FBD_VERSION): ("MOV", "TON", "TOF", "CTU", "GE", "SEL", "LIMIT")
    for cpu in ("FX5U", "R04CPU")
}


def fbd_forms(cpu, version):
    names = _ADMITTED.get((cpu, version), ())
    return {row["name"]: row.copy() for row in _FORMS if row["name"] in names}


def instance_types(cpu, version):
    return {name for name, row in fbd_forms(cpu, version).items() if row["requires_instance"]}
