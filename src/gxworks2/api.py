# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

from pathlib import Path

from shared.paths import APP_DIR, LEGACY_LOCAL_APP_DIR

from .baseline_store import ImportBaselineStore
from .csv_manager import CSVManager
from .finder import GXWorks2Finder
from .import_service import ImportService
from .models import ImportErrorCode, ImportResult
from .sync_service import GXWorks2SyncService
from .ui_automation import (
    PywinautoGXWorks2UIAutomation,
    UnavailableGXWorks2UIAutomation,
)


_service = None
_sync_service = None
_current_csv_path = None


def _default_backup_root():
    return Path.home() / "Documents" / APP_DIR / "GX Works2 Backups"


def configure(*, current_csv_path=None, service=None):
    """Configure the application-owned current artifact and optional driver."""
    global _current_csv_path, _service, _sync_service
    if current_csv_path is not None:
        _current_csv_path = Path(current_csv_path).expanduser().resolve()
    if service is not None:
        _service = service
        _sync_service = None


def _get_service():
    global _service
    if _service is None:
        automation = (
            PywinautoGXWorks2UIAutomation()
            if PywinautoGXWorks2UIAutomation.available()
            else UnavailableGXWorks2UIAutomation()
        )
        backup_root = _default_backup_root()
        _service = ImportService(
            finder=GXWorks2Finder(),
            automation=automation,
            csv_manager=CSVManager(),
            backup_root=backup_root,
            baseline_store=ImportBaselineStore(backup_root, legacy_backup_root=
                backup_root.parent.with_name(LEGACY_LOCAL_APP_DIR) / backup_root.name),
        )
    return _service


def _get_sync_service():
    global _sync_service
    if _sync_service is None:
        import_service = _get_service()
        _sync_service = GXWorks2SyncService(
            finder=import_service.finder,
            automation=import_service.automation,
            csv_manager=import_service.csv_manager,
            backup_root=import_service.backup_root,
            baseline_store=import_service.baseline_store,
        )
    return _sync_service


def import_current_program(
    csv_path=None,
    *,
    comment_csv_path=None,
    start_if_needed=False,
    progress=None,
    import_context=None,
    project_identity=None,
    rollback_expected_current_sha256=None,
    expected_current_comment_sha256=None,
    synchronize_comments=False,
    verify_roundtrip=False,
    save_project=False,
    pre_import_policy="project_file",
    create_project_path=None,
    project_path=None,
):
    """Validate CSV, back up an existing GXW, and import without CSV exports.

    This is the only public import operation. UI click/key primitives remain
    internal to an injected automation driver.
    """
    selected = Path(csv_path).expanduser().resolve() if csv_path else _current_csv_path
    if selected is None:
        return ImportResult(
            False,
            "resolve_csv",
            "尚未配置当前生成版本的程序CSV。",
            ImportErrorCode.INVALID_REQUEST,
        )
    return _get_service().import_current_program(
        selected,
        comment_csv_path=(
            Path(comment_csv_path).expanduser().resolve()
            if comment_csv_path is not None
            else None
        ),
        start_if_needed=start_if_needed,
        progress=progress,
        import_context=import_context,
        project_identity=project_identity,
        rollback_expected_current_sha256=rollback_expected_current_sha256,
        expected_current_comment_sha256=expected_current_comment_sha256,
        synchronize_comments=synchronize_comments,
        verify_roundtrip=verify_roundtrip,
        save_project=save_project,
        pre_import_policy=pre_import_policy,
        create_project_path=create_project_path,
        project_path=project_path,
    )



def read_current_snapshot(
    *,
    progress=None,
    import_context=None,
    project_identity=None,
    save_project=True,
    target_session=None,
    identity_observer=None,
):
    """Read GX Works2 MAIN/comments without requiring a local application version."""
    return _get_sync_service().read_current_snapshot(
        progress=progress,
        import_context=import_context,
        project_identity=project_identity,
        save_project=save_project,
        target_session=target_session,
        identity_observer=identity_observer,
    )


def read_live_ladder(target_session, *, project_path, program_name):
    """Read the active simple ladder and its neighboring instruction signatures."""
    from .live_ladder import LiveLadderDiff
    from .live_ladder_ui import LiveLadderWindow

    finder = GXWorks2Finder()
    return LiveLadderDiff(finder, LiveLadderWindow(finder, program=program_name)).read(
        target_session, project_path=project_path, program_name=program_name,
    )


def apply_live_ladder_diff(target_session, *, project_path, program_name, edits, write_mode="auto"):
    """Apply one batch of source-bound ladder changes and read back the program.

    Use the instruction rows from `read_live_ladder` with the same session.
    Each edit supplies its integer `step`, `expected` and `replacement`
    instructions, and `before` and `after` for the adjacent instructions.
    An instruction is `{"op": "LD", "args": ["X0"]}`. Use None at an edge.

    A batch of rung edits instead uses `operation="insert_rung"` or
    `operation="delete_rung"`. Pass the rung's first step, or the END step
    when appending. The neighboring rungs and `replacement` (insertion)
    or `expected` (deletion) are complete lists of instructions in native order.
    For insertion, `after` is the rung currently at the specified step.
    For deletion, `after` is the rung following the one being deleted.
    `replace_rung` uses the deletion anchors and adds `replacement`. For
    `insert_instruction`, insert before the anchored instruction at `step`.
    `delete_instruction` uses the instruction anchors without `replacement`.
    `write_mode` selects automatic routing, physical local only, or CSV.
    """
    from .live_ladder import LiveLadderDiff
    from .live_ladder_ui import LiveLadderWindow

    finder = GXWorks2Finder()
    return LiveLadderDiff(finder, LiveLadderWindow(finder, program=program_name)).apply(
        target_session, project_path=project_path, program_name=program_name, edits=edits, write_mode=write_mode,
    )


def edit_st_selection(process_id, project_path, cpu, owner, expected, replacement, *, prefix, suffix, kind="program",
                      target_session=None, expected_sha256=None, syntax_check=False):
    """Replace a source-bound selection in the active native ST document."""
    from .live_st import edit_st_selection as apply_selection

    return apply_selection(process_id, project_path, cpu, owner, expected, replacement,
                           prefix=prefix, suffix=suffix, kind=kind, target_session=target_session,
                           expected_sha256=expected_sha256, syntax_check=syntax_check)


def inspect_current_sync(
    program_csv_path,
    comment_csv_path,
    *,
    progress=None,
    import_context=None,
    project_identity=None,
    save_project=True,
    persist_baseline=True,
):
    return _get_sync_service().inspect(
        program_csv_path,
        comment_csv_path,
        progress=progress,
        import_context=import_context,
        project_identity=project_identity,
        save_project=save_project,
        persist_baseline=persist_baseline,
    )


def record_sync_snapshot(
    identity,
    *,
    app_program_path,
    app_comment_path,
    gx_program_path,
    gx_comment_path,
    import_context=None,
):
    return _get_sync_service().record_snapshot(
        identity,
        app_program_path=app_program_path,
        app_comment_path=app_comment_path,
        gx_program_path=gx_program_path,
        gx_comment_path=gx_comment_path,
        import_context=import_context,
    )
