# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Authorize exact GX3 snapshots without exposing any POU or project payload."""
from collections import OrderedDict
from contextlib import contextmanager
from hashlib import sha256
from threading import RLock


_lock = RLock()
_decisions: OrderedDict[bytes, bool] = OrderedDict()
_METHOD = "GetPOUsLockedByBlockPassword"
_CHECK_SEQUENCE = ("VendorAuthenticode", "Project.CoCreateInstance", "Project.InitializeEX",
                   "OpenProject", _METHOD, "CloseProject")


@contextmanager
def native_operation():
    """Serialize with authoring, including checks of intermediate copies in the same thread."""
    from filelock import FileLock
    from shared.paths import local_data_dir

    with _lock:
        directory = local_data_dir() / "gxworks3-adapter"
        directory.mkdir(parents=True, exist_ok=True)
        with FileLock(str(directory / "authoring.lock"), timeout=180, is_singleton=True):
            yield


def _query(raw):
    from gxworks3.adapter import GxWorks3Adapter

    with native_operation():
        return GxWorks3Adapter().check_protection(raw)


def _locked(worker):
    """Accept only a complete open/query/close receipt from the dedicated operation."""
    if worker.operation != "check_protection":
        return None
    calls = worker.calls
    if tuple(call.method for call in calls) != _CHECK_SEQUENCE:
        return None
    if any(call.hresult != 0 or call.return_code not in (0, None) for call in calls):
        return None
    if any(call.return_code != 0 for call in calls[-3:]):
        return None
    opened, query = calls[-3].data, calls[-2].data
    if opened.get("read_only") is not True or opened.get("user_interface_mode") != 2:
        return None
    count = query.get("count")
    if type(count) is not int or count < 0 or type(query.get("filter")) is not int or query["filter"] != 0:
        return None
    if count > 0 and worker.code == "GX3_BLOCK_PASSWORD_PROTECTED" and worker.exit_code == 1:
        return True
    if count == 0 and worker.code is None and worker.exit_code == 0:
        return False
    return None


def locked_pous(raw: bytes) -> bool | None:
    """Cache only definite decisions in process. Never retain the file or cache outages."""
    key = sha256(raw).digest()
    with _lock:
        if key in _decisions:
            _decisions.move_to_end(key)
            return _decisions[key]
        try:
            locked = _locked(_query(raw))
        except (ImportError, OSError, RuntimeError, TypeError, ValueError, AttributeError):
            return None
        if locked is not None:
            _decisions[key] = locked
            if len(_decisions) > 64:
                _decisions.popitem(last=False)
        return locked
