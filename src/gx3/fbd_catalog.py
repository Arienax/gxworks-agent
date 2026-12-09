# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""CPU/version-bound FBD call forms supported by the worksheet writer."""

FBD_VERSION = "1.128.0.1"


def _form(name, inputs, outputs, *, negatable=(), instance=False, hidden=(), extensible=False, image=False,
          library="standard", input_variants=None):
    return dict(name=name, inputs=tuple(inputs), outputs=tuple(outputs), negatable=tuple(negatable),
                requires_instance=instance, width=13, hidden_outputs=tuple(hidden), extensible=extensible,
                image=image, library=library, input_variants=input_variants or {})


def _binary(name, result, *, extensible):
    return _form(name, (("IN1", "INT"), ("IN2", "INT")), ((name, result),),
                 negatable=(name,) if result == "BOOL" else (), hidden=(name,), extensible=extensible)


def _mux_inputs(choices):
    return (("K", "INT"), *((f"IN{i}", "INT") for i in range(choices)))


_FORMS = (
    _form("MOV", (("EN", "BOOL"), ("s", "INT")), (("ENO", "BOOL"), ("d", "INT")),
          negatable=("EN", "ENO"), library="mitsubishi"),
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
    _form("TP", (("IN", "BOOL"), ("PT", "TIME")), (("Q", "BOOL"), ("ET", "TIME")),
          negatable=("IN", "Q"), instance=True),
    _form("CTD", (("CD", "BOOL"), ("LD", "BOOL"), ("PV", "INT")), (("Q", "BOOL"), ("CV", "INT")),
          negatable=("CD", "LD", "Q"), instance=True),
    _form("CTUD", (("CU", "BOOL"), ("CD", "BOOL"), ("R", "BOOL"), ("LD", "BOOL"), ("PV", "INT")),
          (("QU", "BOOL"), ("QD", "BOOL"), ("CV", "INT")),
          negatable=("CU", "CD", "R", "LD", "QU", "QD"), instance=True),
    *(_form(name, (("CLK", "BOOL"),), (("Q", "BOOL"),), negatable=("CLK", "Q"), instance=True)
      for name in ("R_TRIG", "F_TRIG")),
    *(_binary(name, "BOOL", extensible=name != "NE") for name in ("EQ", "NE", "GT", "LE", "LT")),
    *(_binary(name, "INT", extensible=name not in {"SUB", "DIV"})
      for name in ("ADD", "SUB", "MUL", "DIV", "MAX", "MIN")),
    _form("MUX", _mux_inputs(2), (("MUX", "INT"),), hidden=("MUX",), extensible=True, image=True,
          input_variants={str(count): _mux_inputs(count) for count in range(2, 29)}),
)

_ADMITTED = {
    (cpu, FBD_VERSION): tuple(form["name"] for form in _FORMS)
    for cpu in ("FX5U", "R04CPU")
}


def fbd_forms(cpu, version):
    names = _ADMITTED.get((cpu, version), ())
    forms = {}
    for row in _FORMS:
        if row["name"] in names:
            forms[row["name"]] = {**row, "input_variants": dict(row["input_variants"])}
    return forms


def instance_types(cpu, version):
    return {name for name, row in fbd_forms(cpu, version).items() if row["requires_instance"]}
