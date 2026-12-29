# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Native iQ-R ladder. SH-081266ENG-AF, standard code unless stated.

Read the eight CPU marks separately: Rn, RnEN, process, redundant,
SIL2 standard and safety, safety CPU standard and safety. A mark can
exclude a CPU even where the version note describes only other CPUs.
The PAUSE/TRAN family and SFC operand variants have separate evidence.
"""
from __future__ import annotations

from functools import lru_cache

from plc.native_scope import Environment, Limit, _fixed, _p


_BOOK = 'SH081266ENG-AF'
_SMALL = {'R00CPU', 'R01CPU', 'R02CPU'}


@lru_cache(maxsize=1)
def _models():
    from plc.runtime_semantics import gx3_scan_groups
    return frozenset(next(g['models'] for g in gx3_scan_groups() if g['id'] == 'iqr'))


def _signed_and_unsigned(*entries):
    ordinary = _p(*entries)
    return {**ordinary, **{op + '_U': page for op, page in ordinary.items()}}


# Only the spellings listed in the instruction directory. A P is not a
# general suffix on these CPUs (e.g. PID, HOURM, PHASE, SORTTBL).
_R17 = {
    **_signed_and_unsigned((224, 'CMP'), (226, 'DCMP'), (228, 'ZCP'), (230, 'DZCP')),
    **_p((377, 'SFTR'), (381, 'SFTL'), (385, 'WSFR'), (389, 'WSFL'), (536, 'SMOV'),
         (561, 'DSWAP'), (733, 'SERMM'), (735, 'DSERMM'), (741, 'BON'), (743, 'DBON'),
         (777, 'SQRT'), (779, 'DSQRT'), (780, 'CRC'), (782, 'CCD'), (872, 'ECMP'),
         (874, 'EDCMP'), (876, 'EZCP'), (878, 'EDZCP'), (1128, 'TCMP'), (1130, 'TZCP')),
    **_fixed((1142, 'HOURM'), (1144, 'DHOURM'), (1260, 'PID')),
}
_PHASE = _fixed((208, 'PHASE'), (210, 'PHASECHG'), (212, 'PHASEEND'))
_EXTENDED_SHIFT = _p(
    (363, 'DDSFR'), (365, 'DDSFL'), (367, 'ESFR'), (369, 'ESFL'), (371, 'EDSFR'), (373, 'EDSFL'),
    (391, 'SFTDWR'), (393, 'DWSFTR'), (395, 'SFTDWL'), (397, 'DWSFTL'), (399, 'SFTER'),
    (401, 'ESFTR'), (403, 'SFTEL'), (405, 'ESFTL'), (407, 'SFTEDR'), (409, 'EDSFTR'),
    (411, 'SFTEDL'), (413, 'EDSFTL'))
_FILE = _fixed((684, 'SP.FDELETE'), (688, 'SP.FCOPY'), (693, 'SP.FMOVE'),
               (698, 'SP.FRENAME'), (702, 'SP.FSTATUS'))
_SORT = _fixed((757, 'SORTTBL SORTTBL_U'), (761, 'SORTTBL2 SORTTBL2_U'), (765, 'DSORTTBL2 DSORTTBL2_U'))
_DB = _p((1060, 'DBIMPORT'), (1063, 'DBEXPORT'), (1066, 'DBOPEN'), (1068, 'DBCLOSE'), (1070, 'DBINSERT'),
         (1077, 'DBUPDATE'), (1083, 'DBSELECT'), (1091, 'DBDELETE'), (1095, 'DBTRANS'),
         (1097, 'DBCOMMIT'), (1099, 'DBROLBAK'))
_CALENDAR = _signed_and_unsigned((1117, 'DATE2SEC'), (1119, 'SEC2DATE'))
_NETWORK = _fixed((1221, 'SP.SLMPSND'), (1228, 'SP.FTPPUT'), (1238, 'SP.FTPGET'))
_EVENT = _fixed((1035, 'UDCNT1'), (1038, 'UDCNT2'), (1040, 'TTMR'), (1042, 'STMR'),
                (1045, 'SPD'), (1047, 'PLSY'), (1049, 'PWM'), (1051, 'ROTC'), (1054, 'RAMPQ'), (1057, 'MTR'))
_DISTRIBUTED = _fixed((1300, 'D.DDRD DP.DDRD M.DDRD MP.DDRD'), (1303, 'D.DDWR DP.DDWR M.DDWR MP.DDWR'))
_LOG = _fixed((1183, 'LOGTRG'), (1185, 'LOGTRGR'))
_ALARM = _fixed((787, 'PALERT PALERTP'), (789, 'PABORT'))
_SWAP = _fixed((1335, 'SP.CONTSW'), (1339, 'DCONTSW ECONTSW'), (1341, 'CONTWR CONTWRP'))
_PAGES = {
    **_R17, **_PHASE, **_EXTENDED_SHIFT, **_FILE, **_SORT, **_DB, **_CALENDAR, **_NETWORK,
    **_EVENT, **_DISTRIBUTED, **_LOG, **_ALARM, **_SWAP,
    **_fixed((647, 'SP.FREAD'), (666, 'SP.FWRITE'), (1030, 'COMRD COMRDP'), (1187, 'DATATRG'),
             (1346, 'SP.SIDRD')),
}
# SH-081264ENG-AR pp.1147, 1149, note *18. CPU production information,
# digits 3 and 4 from the left, independent of the firmware version.
_DATA_PRODUCTION = {
    'R04CPU': 19, 'R08CPU': 20, 'R16CPU': 20, 'R32CPU': 17, 'R120CPU': 17,
    'R04ENCPU': 32, 'R08ENCPU': 30, 'R16ENCPU': 27, 'R32ENCPU': 30, 'R120ENCPU': 22,
}


def iqr_limit(opcode, model):
    page = _PAGES.get(opcode)
    if not page or model not in _models():
        return None
    small = model in _SMALL
    process = model.endswith('PCPU')
    sil2 = model.endswith('PSFCPU')
    safety = not sil2 and model.endswith('SFCPU')
    regular = not (process or sil2 or safety)
    excluded = Limit(_BOOK, (page,), unavailable=True)

    def needs(firmware=None, tool=None, *, mode=None, production=None):
        return Limit(_BOOK, (page,), environment=Environment(firmware, tool, mode, production))

    if opcode in _R17:
        return (None if small else needs(17, '1.020W')) if regular else excluded
    if opcode in _PHASE:
        return needs(24 if small else 57, '1.075D') if regular else excluded
    if opcode in _EXTENDED_SHIFT or opcode in _CALENDAR:
        if process and opcode in _CALENDAR:
            return needs(21, '1.040S')
        if regular:
            return needs(6, '1.047Z') if small else needs(31, '1.040S')
        return excluded
    if opcode in _FILE or opcode in _SORT:
        if not regular or (model == 'R00CPU' and opcode in _FILE):
            return excluded
        return needs(8 if small else 40, '1.050C')
    if opcode in _DB:
        return None if regular and not small else excluded
    if opcode in _NETWORK:
        if process:
            return needs(13, '1.040S')
        if not regular:
            return excluded
        if small:
            return None
        return needs(17, '1.020W') if page == 1221 else needs(22, '1.025B')
    if opcode in _DISTRIBUTED or opcode in _EVENT:
        if process:
            return needs(mode='process')
        if sil2:
            return excluded
        if opcode in _DISTRIBUTED:
            if model.endswith('ENCPU'):
                return needs(25, '1.032J')
            # Each of pp.1300 and 1303 has two separate CPU rows.
            if safety and opcode.startswith(('D.', 'DP.')):
                return needs(17, '1.055H') if page == 1300 else excluded
        return None
    if opcode in _LOG:
        return excluded if sil2 or model == 'R00CPU' else None
    if opcode in _ALARM:
        return None if process or sil2 else excluded
    if opcode in _SWAP:
        if process:
            return needs(18, '1.050C', mode='redundant') if page == 1341 else needs(mode='redundant')
        return None if sil2 and page != 1341 else excluded
    if opcode == 'SP.SIDRD':
        return needs(15, '1.050C') if safety else excluded
    if opcode == 'DATATRG':
        if safety:
            return needs(23, '1.070Y')
        if regular and not small:
            return needs(50, '1.065T', production=_DATA_PRODUCTION[model])
        return excluded
    if opcode in ('SP.FREAD', 'SP.FWRITE'):
        return excluded if model == 'R00CPU' else None
    if opcode in ('COMRD', 'COMRDP'):
        return None if regular else excluded
    raise ValueError('Missing iQ-R restrictions for ' + opcode)
