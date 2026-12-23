# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Command line entry for operations on the visible GX Works3 editor."""
import argparse
import json
from pathlib import Path

from .live import GX3LiveError, read_active_st, replace_active_st


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--program", required=True)
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("read-st")
    replace = commands.add_parser("replace-st")
    replace.add_argument("--old", required=True)
    replace.add_argument("--new", required=True)
    replace.add_argument("--expected-source-file", type=Path)
    export = commands.add_parser("export-ld")
    export.add_argument("--output-csv", type=Path, required=True)
    import_ld = commands.add_parser("import-ld")
    import_ld.add_argument("--expected-csv", type=Path, required=True)
    import_ld.add_argument("--replacement-csv", type=Path, required=True)
    jump = commands.add_parser("jump-fbd")
    jump.add_argument("--network", type=int, required=True)
    replace_fbd = commands.add_parser("replace-fbd")
    replace_fbd.add_argument("--network", type=int, required=True)
    replace_fbd.add_argument("--old", required=True)
    replace_fbd.add_argument("--new", required=True)
    args = parser.parse_args()

    target = dict(process_id=args.pid, project_path=args.project, program=args.program)
    try:
        if args.operation == "read-st":
            result = read_active_st(**target)
        elif args.operation == "replace-st":
            expected = args.expected_source_file
            result = replace_active_st(**target, old=args.old, new=args.new,
                                       expected_source=expected.read_text(encoding="utf-8-sig") if expected else None)
        elif args.operation == "export-ld":
            from .live_ladder import export_active_ladder

            result = export_active_ladder(**target, output_csv=args.output_csv)
        elif args.operation == "import-ld":
            from .live_ladder import import_active_ladder

            result = import_active_ladder(**target, expected_csv=args.expected_csv, replacement_csv=args.replacement_csv)
        elif args.operation == "jump-fbd":
            from .live_fbd import jump_active_fbd

            result = jump_active_fbd(**target, network=args.network)
        else:
            from .live_fbd import replace_active_fbd_value

            result = replace_active_fbd_value(**target, network=args.network, old=args.old, new=args.new)
    except GX3LiveError as exc:
        result = dict(status="unconfirmed" if exc.edit_dispatched else "rejected", code=exc.code,
                      message=str(exc), edit_dispatched=exc.edit_dispatched,
                      project_saved=False, plc_downloaded=False)
        if evidence := getattr(exc, "work_directory", None):
            result["work_directory"] = evidence
        exit_code = 2
    except Exception as exc:
        result = dict(status="unconfirmed", code="GX3_LIVE_NATIVE_ERROR", message=str(exc),
                      error_type=type(exc).__name__, edit_dispatched=None,
                      project_saved=False, plc_downloaded=False)
        exit_code = 2
    else:
        exit_code = 2 if result["status"] in {"unconfirmed", "dispatched"} else 0
    print(json.dumps(result, ensure_ascii=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
