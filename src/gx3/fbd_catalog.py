# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""CPU-specific FBD call forms supported by the worksheet writer."""

from plc.gx3_support import gx3_previously_verified

from .native_support import DECLARATION_CPUS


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


def _conditional(form):
    name = form["name"] + "_E"
    outputs = tuple((name if pin == form["name"] else pin, dtype) for pin, dtype in form["outputs"])
    negatable = tuple(name if pin == form["name"] else pin for pin in form["negatable"])
    return _form(name, (("EN", "BOOL"), *form["inputs"]), (("ENO", "BOOL"), *outputs),
                 negatable=("EN", "ENO", *negatable), hidden=(name,), extensible=form["extensible"], image=form["image"])


def _conversion(source, target):
    name = f"{source}_TO_{target}"
    return _form(name, (("IN", source),), ((name, target),), hidden=(name,))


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

_CONDITIONAL = {"ADD", "SUB", "MUL", "DIV", "EQ", "NE", "GT", "GE", "LT", "LE",
                "MAX", "MIN", "SEL", "LIMIT", "MUX"}
_FORMS += (
    *(_conditional(form) for form in _FORMS if form["name"] in _CONDITIONAL),
    *(_conversion(source, target) for source, target in (
        ("INT", "REAL"), ("REAL", "INT"), ("INT", "DINT"), ("DINT", "INT"), ("DINT", "REAL"), ("REAL", "DINT"),
    )),
)

# The numeric overloads retain exactly the same canvas pin names.
_NUMERIC = _CONDITIONAL | {name + "_E" for name in _CONDITIONAL}
_FORMS = tuple(dict(form, value_types=("INT", "DINT", "REAL")) if form["name"] in _NUMERIC else form
               for form in _FORMS)


# The two batch-2 targets reuse the pin descriptions of their witnessed family
# source. Only the shapes and numeric widths rebuilt on the target are exposed.
_BASELINE_CPUS = frozenset({"FX5U", "R04CPU"})
_VERIFIED_MAPPING = {"FX5UJ": "FX5U", "R04ENCPU": "R04CPU"}
_MAPPING_TYPES = {
    "NE": ("INT",), "DIV_E": ("INT",), "INT_TO_REAL": (),
    "MUL": ("INT", "REAL"), "LIMIT": ("INT", "REAL"), "LT": ("INT",),
}


def fbd_capability(cpu, version=None):
    """Return one policy decision for the catalog, planner and authoring entry."""
    result = dict(cpu=cpu, version=version, available=False, previously_verified=False)
    if cpu not in DECLARATION_CPUS:
        return dict(result, strategy="cpu_out_of_scope",
                    message=f"{cpu} 不属于当前自由画布 FBD/LD 的 21 款非安全 CPU。可用离线检查入口读取工程。")
    if cpu not in _BASELINE_CPUS and cpu not in _VERIFIED_MAPPING:
        return dict(result, strategy="target_validation_pending",
                    message=f"{cpu} 尚无本型号自由画布 FBD/LD 写入、原生编译和冷读的实证。"
                            "此入口拒绝编辑。可用离线检查入口读取已有工程。")
    verified = gx3_previously_verified(version, "fbd")
    result.update(available=True, previously_verified=verified)
    if cpu in _VERIFIED_MAPPING:
        result.update(reference_cpu=_VERIFIED_MAPPING[cpu],
                      strategy="verified_family_mapping" if verified else "family_mapping")
    else:
        result.update(strategy="native_verified" if verified else "native_catalog")
    result["message"] = (f"{cpu} 已在 GX Works3 {version} 上通过原生编译和冷读。"
                         if verified else f"{cpu} 可按型号目录编写，交付前须通过本机原生编译和冷读。")
    return result


def fbd_forms(cpu, version=None):
    policy = fbd_capability(cpu, version)
    if not policy["available"]:
        return {}
    mapped = cpu in _VERIFIED_MAPPING
    forms = {}
    for row in _FORMS:
        name = row["name"]
        if mapped and name not in _MAPPING_TYPES:
            continue
        form = {**row, "input_variants": dict(row["input_variants"])}
        if mapped and "value_types" in form:
            form["value_types"] = _MAPPING_TYPES[name]
        forms[name] = form
    return forms


def instance_types(cpu, version=None):
    return {name for name, row in fbd_forms(cpu, version).items() if row["requires_instance"]}
