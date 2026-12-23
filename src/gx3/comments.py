# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Read scoped device comments and preserve their storage identities."""
from .container import read_database
from .devices import DEV_CODES, format_device

_NATIVE_SCHEMA = {
    ("table", "DEVICE_DATA"), ("table", "COMMENT_DATA"), ("table", "DEVICE_COMPINFO"),
    ("index", "COMMENT_DATA_DEVICE_IDX"), ("index", "DEVICE_DATA_ALL_IDX"),
    ("index", "DEVICE_DATA_DEVICENO_IDX"), ("index", "DEVICE_DATA_DEVICE_IDX"),
}
NON_NATIVE_COMMENT_WARNING = (
    "检测到非原生结构的 `_DC.db`（缺少 `DEVICE_COMPINFO` 或原生索引），"
    "这些注释可能未登记到工程索引、在 GX Works3 界面中不可见。"
)


def has_native_comment_schema(db):
    schema = set(map(tuple, db.execute("SELECT type, upper(name) FROM sqlite_schema")))
    return _NATIVE_SCHEMA <= schema

# GX Works3 1.128.0.1 still returns stored comment text with DelFlag=1.
DEVICE_COMMENT_ROWS = """
SELECT d.SEQ AS DeviceSEQ, d.DevCode, d.DevNoHigh, d.DevNoLow, d.BitNo,
       d.ExtCode, d.ExtNo, d.IsLocal, c.SEQ AS CommentSEQ, c.CmtNo, c.CmtData
FROM DEVICE_DATA d JOIN COMMENT_DATA c ON c.DeviceSEQ=d.SEQ
ORDER BY d.SEQ, c.CmtNo, c.SEQ
"""


def read_comments(data, member, cpu, *, non_native_members=None):
    items = []
    with read_database(data, member) as db:
        if non_native_members is not None and not has_native_comment_schema(db):
            non_native_members.append(member)
        for row in db.execute(DEVICE_COMMENT_ROWS):
            record = dict(row)
            prefix = DEV_CODES.get(row["DevCode"])
            address = None
            if prefix is None:
                address = f'unknown_devcode:{row["DevCode"]}'
            elif (isinstance(row["BitNo"], int) and 0 <= row["BitNo"] <= 16
                  and isinstance(row["DevNoLow"], int) and row["DevNoLow"] >= 0 and
                  not any(row[key] for key in ("ExtCode", "ExtNo", "IsLocal", "DevNoHigh"))):
                bit = row["BitNo"] - 1 if row["BitNo"] else None
                address = format_device(cpu, prefix, row["DevNoLow"], bit)
            items.append(dict(record, member=member, device=address, text=row["CmtData"]))
    return items
