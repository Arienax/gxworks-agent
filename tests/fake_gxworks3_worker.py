# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Process-level stand-in for the GX Works3 adapter's file protocol."""

import json
import os
from pathlib import Path, PureWindowsPath
import sys
import time
from xml.etree import ElementTree


def local_path(value):
    path = PureWindowsPath(value)
    assert path.is_absolute() and "/" not in value, value
    return Path(value) if os.name == "nt" else Path("/", *path.parts[1:])


def export_project(path):
    """Reflect POU additions and overwrites in a complete export, with optional cold-only drift."""
    root = Path.cwd().parent
    previous = [root.parent / "referenced"] if root.name == "detached" else [
        root / phase for phase in ("retained", "detached", "referenced")]
    base = next((d / "compile" / "compiled.xml" for d in previous if d.is_dir()), os.environ["GX3_FAKE_PROJECT_XML"])
    project = ElementTree.parse(base)
    source = root / "compile" / "ladder.xml"
    if not source.exists():
        source = root / "import" / "declarations.xml"
    if source.exists():
        pous = project.find(".//{*}pous")
        for pou in ElementTree.parse(source).findall(".//{*}pou"):
            old = pous.find(f"./{{*}}pou[@name='{pou.get('name')}']")
            if old is None:
                assert source.name == "declarations.xml"
                pous.append(pou)
                continue
            if pou.find("{*}interface") is None and old.find("{*}interface") is not None:
                pou.insert(0, old.find("{*}interface"))
            pous[list(pous).index(old)] = pou
    if root.name == "referenced" and "GX3_FAKE_STAGE_CHANGE" in os.environ:
        phase, xpath, attr, value = json.loads(os.environ["GX3_FAKE_STAGE_CHANGE"])
        if Path.cwd().name == phase:
            project.find(xpath).set(attr, value)
    if (Path.cwd().name == "cold" and root.name not in {"referenced", "retained", "detached"}
            and "GX3_FAKE_COLD_CHANGE" in os.environ):
        changes = json.loads(os.environ["GX3_FAKE_COLD_CHANGE"])
        for xpath, attr, value in ([changes] if isinstance(changes[0], str) else changes):
            node = project.find(xpath)
            if attr is None:
                node.tag = node.tag.rsplit("}", 1)[0] + "}" + value
            else:
                node.set(attr, value)
    project.write(path, encoding="utf-8")


def main():
    request, result = map(local_path, sys.argv[1:])
    data = json.loads(request.read_text(encoding="utf-8"))
    operation = data["operation"]
    assert request.parent == result.parent == Path.cwd()
    assert data["protocol"] == 2
    local_path(data["installation"])
    with Path(os.environ["GX3_FAKE_TRACE"]).open("a", encoding="utf-8") as trace:
        trace.write(json.dumps({"pid": os.getpid(), "workspace": str(Path.cwd()), **data}) + "\n")
    mode = os.environ.get("GX3_FAKE_MODE", "")
    print("Arbitrary stdout from the worker")
    print("Arbitrary stderr from the worker", file=sys.stderr)
    with result.open("x", encoding="utf-8") as stream:
        def write(method, **fields):
            stream.write(json.dumps({"method": method, **fields}) + "\n")
            stream.flush()

        def call(method, code=0, **details):
            write(method, milliseconds=1.0, hresult=0, return_code=code, data=details)

        def menu(method, items, **details):
            call(method, count=len(items), items=[{"id": key, "name": name} for key, name in items], **details)

        def finish(code=None):
            protocol = 1 if mode == "legacy_protocol" else 2
            write("worker_complete", data={"protocol": protocol, "status": "error" if code else "ok", "code": code})
            return 1 if code else 0

        def compiled(phase, value):
            call("IsProjectCompiled", phase=phase, compiled=value)

        def describe():
            cpu = "FX5U"
            names = ["Unexpected"] if mode == "wrong_pou" and operation == "inspect_cold" else ["ProgPou", "FB"]
            if mode == "project_xml":
                source = ElementTree.parse(os.environ["GX3_FAKE_PROJECT_XML"])
                plc = source.find(".//{*}projectPlcType")
                if plc is not None:
                    cpu = plc.get("name")
                names = [p.get("name") for p in source.findall(".//{*}pou")]
                if os.environ.get("GX3_FAKE_EXTRA_POU"):
                    names.append(os.environ["GX3_FAKE_EXTRA_POU"])
            call("GetPlcTypeString", name=cpu)
            call("GetPOUNames", filter=0, count=len(names), names=names)

        def download_files():
            if data.get("include_download_files"):
                missing_fun = mode == "missing_pou_download" or (
                    mode == "refresh_pou_download" and not (Path.cwd().parent / "compile" / "functions.xml").is_file()
                )
                zero_fb = mode == "missing_fb_download" or mode.startswith("zero_fb_")
                files = [{"name": "FBFILE", "type": 16, "bytes": 0 if zero_fb else 3596},
                         {"name": "FUNFILE", "type": 36, "bytes": 0 if missing_fun else 3760}]
                if mode == "zero_fb_missing":
                    files.pop(0)
                call("GetFileListForDownload", count=12, valid=True, files=files)

        def export():
            if data.get("xml_path"):
                path = local_path(data["xml_path"])
                if mode == "project_xml":
                    export_project(path)
                    call("ExportProjectXml", path=str(path), errors=0)
                    return
                if mode.startswith("import_"):
                    root = Path.cwd().parent
                    payload = next((file for file in (root / "import" / "declarations.xml",
                                                       root / "compile" / "ladder.xml") if file.is_file()), None)
                    if payload is None:
                        xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201"><fileHeader/><contentHeader/>'
                               '<types><dataTypes/><pous><pou name="ProgPou" pouType="program"><interface/>'
                               '<body><LD/><addData><data><bodyMLD><instruction content="END"/></bodyMLD>'
                               '</data></addData></body></pou></pous></types></project>')
                    else:
                        xml = payload.read_text(encoding="utf-16").split("?>", 1)[1]
                        if mode == "import_bad_" + Path.cwd().name:
                            xml = xml.replace("OUT Y0", "OUT Y1").replace("ThresholdValue", "ChangedValue")
                        if mode == "import_bad_local":
                            xml = xml.replace("LocalCount", "ChangedCount")
                    path.write_text(xml, encoding="utf-8")
                    call("ExportProjectXml", path=str(path), errors=0)
                    return
                if mode.startswith("zero_fb_"):
                    dtype = {"zero_fb_instance": '<derived name="FB"/>', "zero_fb_bool": "<BOOL/>",
                             "zero_fb_array": '<array><baseType><derived name="fb"/></baseType></array>',
                             "zero_fb_unknown": "<vendorType/>"}.get(mode)
                    label = f'<variable name="Instance"><type>{dtype}</type></variable>' if dtype else ""
                    call_line = '<instruction content="FBCALL FB (Instance)"/>' if mode == "zero_fb_call" else ""
                    xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201"><types><dataTypes/><pous>'
                           '<pou name="ProgPou" pouType="program"><interface/><body><LD/><addData><data>'
                           f'<bodyMLD>{call_line}<instruction content="END"/></bodyMLD></data></addData></body></pou>'
                           '<pou name="FB" pouType="functionBlock"><interface/><body><ST><html>OUT_V := IN_V;</html>'
                           '</ST></body><addData><data><pouFolder name="FBFILE"/></data></addData></pou>'
                           '</pous></types><instances><configurations><configuration>'
                           f'<globalVars>{label}</globalVars></configuration></configurations></instances></project>')
                    if mode == "zero_fb_no_globals":
                        xml = xml.replace("<globalVars></globalVars>", "")
                    path.write_text(xml, encoding="utf-8")
                    partial = mode == "zero_fb_partial"
                    call("ExportProjectXml", 0x1901 if partial else 0, path=str(path), errors=int(partial))
                    return
                xml = "<project><pou/>" if mode == "invalid_xml" and operation == "compile_and_verify" else "<project><pou/></project>"
                if mode == "refresh_pou_download" and Path.cwd().name == "function-export":
                    xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201"><fileHeader/><contentHeader/>'
                           '<types><pous><pou name="Scan" pouType="program"/><pou name="MyFun" pouType="function">'
                           '<body><ST/></body><addData><data><pouFolder name="FUNFILE"/></data></addData>'
                           '</pou></pous></types></project>')
                path.write_text(xml, encoding="utf-8")
                call("ExportProjectXml", 0x1901, path=str(path), errors=1)

        if operation == "catalog":
            if data["include_cpus"]:
                menu("GetPlcSeriesList", [(11, "FX5CPU"), (10, "RCPU")])
                menu("GetPlcTypeList", [(528, "FX5U"), (540, "FX5S")], key=11)
                menu("GetPlcTypeList", [(4097, "R04"), (4145, "RJ72GF15-T2")], key=10)
            for cpu in data["language_cpus"]:
                menu("GetLanguageTypeList", [(1, "Ladder"), (2, "ST"), (3, "SFC"),
                                             (4, "FBD/LD"), (0xFFFFFFFF, "Do not Specify")], key=cpu)
            return finish()

        project = local_path(data["project_path"])
        assert project.parent == Path.cwd()
        if operation == "check_protection":
            assert project.read_bytes() == b"copy of project"
            for method in ("VendorAuthenticode", "Project.CoCreateInstance", "Project.InitializeEX"):
                call(method, None)
            call("OpenProject", read_only=True, user_interface_mode=2)
            count = int(mode == "block_password")
            if mode != "missing_method":
                call("GetPOUsLockedByBlockPassword", filter=0, count=count)
            call("CloseProject")
            return finish("GX3_BLOCK_PASSWORD_PROTECTED" if count else None)
        if operation == "create":
            project.write_bytes(b"new gx3")
            call("CreateNewProject", user_interface_mode=2)
            call("SaveProject")
        else:
            opened = project.read_bytes()
            call("OpenProject", user_interface_mode=2)
            if mode == "timeout":
                stream.write('{"method":')
                stream.flush()
                time.sleep(60)
            if operation in {"compile_and_verify", "build_and_verify"}:
                incremental = operation == "build_and_verify"
                assert opened == (b"compiled" if incremental else b"uncompiled")
                compiled("open", incremental)
                if data.get("declaration_import_path"):
                    xml_path = local_path(data["declaration_import_path"])
                    assert xml_path.parent == project.parent
                    xml = ElementTree.parse(xml_path)
                    expected = "ProgPou" if mode.startswith("import_") else "MyFun"
                    if mode != "project_xml":
                        assert [row.get("name") for row in xml.findall(".//{*}pou")] == [expected]
                    call("ImportProjectXml", errors=0)
                check_program = data.get("check_program", True)
                observed = {} if mode == "legacy_check_receipt" else {"check_program": int(check_program)}
                call("BuildProject" if incremental else "RebuildProject",
                     errors=0, warnings=1, checkWarnings=2 if check_program else 0, **observed)
                compiled("after_build" if incremental else "after_rebuild", True)
                describe()
                download_files()
                saved = local_path(data["save_path"])
                assert saved.parent == project.parent and saved != project
                saved.write_bytes(b"compiled")
                call("SaveAsProject", path=str(saved))
                export()
            elif operation == "inspect_cold":
                assert opened in (b"compiled", b"uncompiled")
                compiled("open", opened == b"compiled" and mode != "cold_uncompiled")
                describe()
                download_files()
                export()
                for device in data.get("devices") or ():
                    text = "visible" if device == "M0" else None
                    call("GetLabelDeviceComment", device=device, context=data["comment_context"], text=text)
            elif operation == "import_project_declarations":
                call("ImportProjectXml", errors=0)
                call("SaveProject")
            elif operation == "simulate_scenario":
                compiled("open", opened == b"compiled")
                call("StartSimulator", already_running=False)
                blocked = mode == "scenario_inactive"
                call("IsSimulation", active=not blocked)
                if not blocked:
                    diagnostics = ["SD0", "SD203", "K4SM0", "K4SM400"]
                    call("ReadDeviceRandom", phase="diagnostics", devices=diagnostics, values=[0, 0, 0, 9])
                    for index, step in enumerate(data["steps"]):
                        failed = mode in {"scenario_external", "scenario_cpu_error"} and index == 1
                        if step["writes"]:
                            call("IsSimulation", active=True)
                            call("IsPlcOnline", online=1, simulation=int(mode != "scenario_external"),
                                 cpu=data["expected_cpu"])
                            if mode == "scenario_external":
                                call("ScenarioStep", index=index, completed=False)
                                break
                            for name in ("DeviceWriteOpen", "DeviceWriteRun", "DeviceWriteClose"):
                                call(name)
                        call("ReadDeviceRandom", phase=f"diagnostics:{index}", devices=diagnostics,
                             values=[0x3400, 2, 1, 1] if failed else [0, 0, 0, 9])
                        if step["reads"] and not failed:
                            call("ReadDeviceRandom", phase=f"sample:{index}", devices=step["reads"],
                                 values=[{"D0": 65529, "K4X0": 2048}.get(device, 0) for device in step["reads"]])
                        call("ScenarioStep", index=index, completed=not failed)
                        if failed:
                            break
                call("StopSimulator")
                if mode in {"scenario_inactive", "scenario_external", "scenario_cpu_error"}:
                    call("CloseProject")
                    return finish("simulator_cpu_error" if mode == "scenario_cpu_error" else "simulation_inactive")
            elif operation == "simulate_read":
                compiled("open", opened == b"compiled")
                if opened != b"compiled":
                    call("CloseProject")
                    return finish("uncompiled_project")
                if mode == "already_running":
                    call("StartSimulator", 0x1026, already_running=True)
                    call("CloseProject")
                    return finish("simulator_already_running")
                call("StartSimulator", already_running=False)
                call("IsSimulation", active=True)
                diagnostics = {"cpu_error": (8608, 2, 3, 1), "stopped": (0, 2, 0, 1),
                               "paused": (0, 3, 0, 1), "sm0_error": (0, 0, 1, 9),
                               "still_starting": (0, 0, 0, 1)}
                if mode in {"first_scan", "still_starting"}:
                    call("ReadDeviceRandom", phase="diagnostics", devices=["SD0", "SD203", "K4SM0", "K4SM400"],
                         values=(0, 0, 0, 5))
                if mode != "missing_diagnostics":
                    call("ReadDeviceRandom", phase="diagnostics", devices=["SD0", "SD203", "K4SM0", "K4SM400"],
                         values=diagnostics.get(mode, (0, 0, 0, 9)))
                if mode in diagnostics:
                    call("StopSimulator")
                    call("CloseProject")
                    return finish("simulator_cpu_error" if mode in {"cpu_error", "sm0_error"} else "simulator_plc_stopped")
                values = {"D20": 100, "K4M0": 5120, "K4Y0": 5, "K4SM400": 46601}
                call("ReadDeviceRandom", phase="sample", values=[values.get(address, 0) for address in data["devices"]],
                     devices=data["devices"])
                call("StopSimulator")
            else:
                raise AssertionError(operation)
        call("CloseProject")
        return finish()


if __name__ == "__main__":
    sys.exit(main())
