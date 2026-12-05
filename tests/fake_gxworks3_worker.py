# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Process-level stand-in for the GX Works3 adapter's file protocol."""

import json
import os
from pathlib import Path, PureWindowsPath
import sys
import time


def local_path(value):
    path = PureWindowsPath(value)
    assert path.is_absolute() and "/" not in value, value
    return Path(value) if os.name == "nt" else Path("/", *path.parts[1:])


def main():
    request, result = map(local_path, sys.argv[1:])
    data = json.loads(request.read_text(encoding="utf-8"))
    operation = data["operation"]
    assert request.parent == result.parent == Path.cwd()
    assert data["protocol"] == 1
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
            write("worker_complete", data={"protocol": 1, "status": "error" if code else "ok", "code": code})
            return 1 if code else 0

        def compiled(phase, value):
            call("IsProjectCompiled", phase=phase, compiled=value)

        def describe():
            call("GetPlcTypeString", name="FX5U")
            names = ["Unexpected"] if mode == "wrong_pou" and operation == "inspect_cold" else ["ProgPou", "FB"]
            call("GetPOUNames", filter=0, count=len(names), names=names)

        def export():
            if data.get("xml_path"):
                path = local_path(data["xml_path"])
                xml = "<project><pou/>" if mode == "invalid_xml" and operation == "compile_and_verify" else "<project><pou/></project>"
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
            if operation == "compile_and_verify":
                assert opened == b"uncompiled"
                compiled("open", False)
                check_program = data.get("check_program", True)
                observed = {} if mode == "legacy_check_receipt" else {"check_program": int(check_program)}
                call("RebuildProject", errors=0, warnings=1, checkWarnings=2 if check_program else 0, **observed)
                compiled("after_rebuild", True)
                describe()
                saved = local_path(data["save_path"])
                assert saved.parent == project.parent and saved != project
                saved.write_bytes(b"compiled")
                call("SaveAsProject", path=str(saved))
                export()
            elif operation == "inspect_cold":
                assert opened == b"compiled"
                compiled("open", mode != "cold_uncompiled")
                describe()
                export()
                for device in data.get("devices") or ():
                    text = "visible" if device == "M0" else None
                    call("GetLabelDeviceComment", device=device, context=data["comment_context"], text=text)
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
                values = {"D20": 100, "K4M0": 5120, "K4Y0": 5, "K4SM400": 46601}
                call("ReadDeviceRandom", values=[values.get(address, 0) for address in data["devices"]],
                     devices=data["devices"])
                call("StopSimulator")
            else:
                raise AssertionError(operation)
        call("CloseProject")
        return finish()


if __name__ == "__main__":
    sys.exit(main())
