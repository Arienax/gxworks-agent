# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Native CSV exchange for an active ordinary GX Works3 ladder program."""
from __future__ import annotations

from contextlib import suppress
import csv
import io
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory, mkdtemp

from .live import GX3LiveError
from .live_commands import LiveCommands
from .live_windows import GxWorks3Window


_CSV_LIMIT = 8 * 1024 * 1024
_OPERAND_COUNTS = {
    mnemonic: (count,)
    for count, names in (
        (0, "NOP END ANB ORB MPS MRD MPP INV MEF MEP"),
        (1, "LD LDI LDP LDF AND ANI ANDP ANDF OR ORI ORP ORF SET RST INC INCP DEC DECP"),
        (2, "OUTH OUTHS MOV MOVP DMOV DMOVP"),
        (3, "ADD ADDP DADD DADDP SUB SUBP DSUB DSUBP MUL MULP DMUL DMULP DIV DIVP DDIV DDIVP"),
    )
    for mnemonic in names.split()
}
_OPERAND_COUNTS["OUT"] = (1, 2)
_OPERAND = re.compile(r"(?:[A-Z]{1,3}[0-9A-F]+(?:\.[0-9A-F])?|K[+-]?[0-9]+)")


def _read_csv(path):
    with path.open("rb") as file:
        raw = file.read(_CSV_LIMIT + 1)
    if not raw.startswith(b"\xff\xfe") or len(raw) > _CSV_LIMIT:
        raise GX3LiveError("GX3_LD_CSV_FORMAT_UNSUPPORTED", "梯形图交换文件须为 GX Works3 UTF-16LE CSV。")
    try:
        rows = tuple(tuple(row) for row in csv.reader(io.StringIO(raw.decode("utf-16")), delimiter="\t", strict=True))
    except (UnicodeError, csv.Error) as exc:
        raise GX3LiveError("GX3_LD_CSV_FORMAT_UNSUPPORTED", "无法解析 GX Works3 的梯形图 CSV。") from exc
    if len(rows) < 4 or len(rows[0]) != 1 or len(rows[1]) != 2 or len(rows[2]) != 7:
        raise GX3LiveError("GX3_LD_CSV_FORMAT_UNSUPPORTED", "CSV 缺少普通梯形图表头或程序行。")
    if any(len(row) != 7 for row in rows[3:]):
        raise GX3LiveError("GX3_LD_CSV_EXTRA_COLUMNS", "梯形图程序含额外列，导入可能丢弃现有数据。")
    return rows


def _ordinary(rows):
    previous = None
    for number, (step, statement, mnemonic, operand, blank, pi, note) in enumerate(rows[3:], start=4):
        # GX Works3 can export several operands in one I/O field. Compatibility
        # listings can also use following rows carrying only the remaining operands.
        operands = re.split(" +", operand) if operand else ()
        if (blank or pi or any(mark in statement + note for mark in ("\x00", "\r", "\n"))
                or (step and not step.isascii()) or (step and not step.isdecimal())
                or (mnemonic and mnemonic not in _OPERAND_COUNTS)
                or any(not _OPERAND.fullmatch(value) for value in operands)
                or (not mnemonic and not operand and not statement and not note)):
            raise GX3LiveError("GX3_LD_CSV_NON_ORDINARY", f"CSV 第 {number} 行含未支持的梯形图字段。")
        if not mnemonic and operand:
            if previous is None or step or statement or note:
                raise GX3LiveError("GX3_LD_CSV_NON_ORDINARY", f"CSV 第 {number} 行的续行操作数没有对应指令。")
            original_row, op, count = previous
            previous = original_row, op, count + len(operands)
            continue
        if previous is not None:
            _assert_operand_count(*previous)
        previous = (number, mnemonic, len(operands)) if mnemonic else None
    if previous is not None:
        _assert_operand_count(*previous)


def _assert_operand_count(row, mnemonic, count):
    if count not in _OPERAND_COUNTS[mnemonic]:
        raise GX3LiveError("GX3_LD_CSV_NON_ORDINARY", f"CSV 第 {row} 行的 {mnemonic} 操作数个数不受支持。")


def _check_page(window):
    if window.assert_target().kind != "PRG":
        raise GX3LiveError("GX3_LD_CSV_PROGRAM_REQUIRED", "CSV 整程序交换要求活动普通程序页。")


def _export(window, commands, path):
    _check_page(window)
    if path.exists():
        raise GX3LiveError("GX3_LD_CSV_OUTPUT_EXISTS", "导出 CSV 目标已存在。")
    commands.file_dialog(path, export=True)
    commands.wait(lambda: path.is_file() and path.stat().st_size > 0, "GX3_LD_EXPORT_UNAVAILABLE",
                  "GX Works3 未导出活动梯形图。带未转换梯级的程序无法导出。")
    window.assert_target()
    return _read_csv(path)


def export_active_ladder(*, process_id, project_path, program, output_csv):
    output = Path(output_csv)
    if not output.is_absolute() or output.suffix.casefold() != ".csv" or not output.parent.is_dir():
        raise GX3LiveError("GX3_LD_CSV_OUTPUT_REQUIRED", "须指定已存在目录下的 CSV 绝对输出路径。")
    with GxWorks3Window(process_id, project_path, program, "LD") as window:
        rows = _export(window, LiveCommands(window), output)
        return dict(status="exported", csv_path=str(output), row_count=len(rows) - 3, **window.receipt())


def import_active_ladder(*, process_id, project_path, program, expected_csv, replacement_csv):
    """Replace one ordinary LD program, preserving a truthful post-import status."""
    expected_path, replacement_path = (Path(value).resolve(strict=True) for value in (expected_csv, replacement_csv))
    expected, replacement = map(_read_csv, (expected_path, replacement_path))
    if expected[:3] != replacement[:3]:
        raise GX3LiveError("GX3_LD_CSV_HEADER_CHANGED", "当前程序与替换 CSV 的标题、CPU 信息或表头不同。")
    _ordinary(expected)
    _ordinary(replacement)
    with (GxWorks3Window(process_id, project_path, program, "LD") as window,
          TemporaryDirectory(prefix="gx3-live-", ignore_cleanup_errors=True) as scratch):
        commands = LiveCommands(window)
        directory = Path(scratch)
        if _export(window, commands, directory / "before.csv") != expected:
            raise GX3LiveError("GX3_LD_CSV_SOURCE_CHANGED", "写入前导出的活动梯形图与指定原文不同。")
        if expected == replacement:
            return dict(status="unchanged", edit_dispatched=False, **window.receipt())
        commands.assert_ld_offline()
        evidence = Path(mkdtemp(prefix="gx3-live-ld-"))
        before, sent, after = (evidence / name for name in ("native-before.csv", "submitted.csv", "native-after.csv"))
        dispatched = False
        file_operation_started = False
        # Stage exactly the parsed replacement, immune to later edits of the input file.
        try:
            shutil.copyfile(directory / "before.csv", before)
            with sent.open("w", encoding="utf-16", newline="") as stream:
                csv.writer(stream, delimiter="\t", quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows(replacement)
            # GX Works3 disables this menu command during monitoring or simulation.
            import win32con
            import win32file

            handle = win32file.CreateFile(str(sent), win32con.GENERIC_READ, win32con.FILE_SHARE_READ, None,
                                         win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
            try:
                file_operation_started = True
                commands.file_dialog(sent, export=False)
                commands.import_confirm()
                dispatched = True
                # GX Works3 owns the import after Yes and can read the same
                # staged bytes until its result dialog has closed.
                commands.wait(lambda: not commands._owned_windows(), "GX3_LD_IMPORT_PENDING",
                              "原生导入尚未关闭结果对话框。")
            finally:
                handle.Close()
        except Exception as exc:
            if not dispatched:
                if file_operation_started:
                    exc.work_directory = str(evidence)
                else:
                    with suppress(OSError):
                        sent.unlink(missing_ok=True)
                        before.unlink(missing_ok=True)
                        evidence.rmdir()
                raise
            pending = exc
        else:
            pending = None
        artifacts = dict(native_before_csv=str(before), submitted_csv=str(sent))
        try:
            if pending is not None:
                raise pending
            state = window.receipt()
            observed = _export(window, commands, after)
        except Exception as exc:
            code = getattr(exc, "code", "GX3_LD_READBACK_UNAVAILABLE")
            reason = ("导入确认已发送。原则上未转换的梯形图无法导出，需在离线状态转换后重新导出核对。"
                      if code in {"GX3_LIVE_MENU_DISABLED", "GX3_LD_EXPORT_UNAVAILABLE"}
                      else "导入确认已发送，原生结果未能完成回读。")
            return dict(status="unconfirmed", code=code, reason=reason,
                        edit_dispatched=True, process_id=process_id, project_path=str(window.path), program=program,
                        project_saved=False, plc_downloaded=False, **artifacts)
        return dict(status="verified" if observed == replacement else "unconfirmed",
                    code=None if observed == replacement else "GX3_LD_READBACK_MISMATCH",
                    edit_dispatched=True, native_after_csv=str(after), **artifacts, **state)
