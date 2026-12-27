# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""CPU limits on native Mitsubishi LD spellings, separate from storage and ST functions.

Only explicit exclusions are used. Falling through is not evidence of a supported call.
Page numbers refer to the indicated PDF editions.
"""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
import re
from typing import NamedTuple


class Environment(NamedTuple):
    firmware: int | None = None
    software: str | None = None
    process_mode: str | None = None
    production_digits_3_4: int | None = None


class Limit(NamedTuple):
    manual: str
    pages: tuple[int, ...]
    unavailable: bool = False
    ineffective: bool = False
    serial: int | None = None
    version: str | None = None
    before: str | None = None
    earlier: tuple[str, str, tuple[int, ...]] | None = None
    function_version: str | None = None
    environment: Environment | None = None

    @property
    def source(self):
        result = _source(self.manual, *dict.fromkeys(self.pages))
        if self.earlier:
            threshold, book, pages = self.earlier
            result['alternative'] = dict(_source(book, *pages), minimum=threshold)
        if self.environment and self.environment.production_digits_3_4 is not None:
            result['production'] = _source('SH081264ENG-AR', 1147, 1149)
        return result


def _p(*entries):
    """(Page, base forms) to exact normal and pulse forms."""
    return {token + suffix: page for page, words in entries for token in words.split() for suffix in ('', 'P')}


def _fixed(*entries):
    return {token: page for page, words in entries for token in words.split()}


def _source(book, *pages):
    name, revision = book.rsplit('-', 1)
    return {'manual_number': name, 'revision': revision, 'pdf_pages': list(pages)}


# SH080809ENG-X. "Universal" with a Ver. badge is not a model name.
# The footnotes under each diagram identify the actual models and serial limits.
_X = 'SH080809ENG-X'
_VL = {
    **_p((209, 'CMP'), (211, 'DCMP'), (212, 'ZCP'), (214, 'DZCP'), (323, 'SMOV'),
         (216, 'ECMP'), (218, 'EDCMP'), (220, 'EZCP'), (222, 'EDZCP'),
         (408, 'SFTR'), (410, 'SFTL'), (412, 'WSFR'), (414, 'WSFL'),
         (456, 'CCD'), (459, 'CRC'), (713, 'TCMP'), (715, 'TZCP')),
    **_fixed((703, 'HOURM'), (704, 'DHOURM'), (737, 'PID')),
}
_V_ONLY = _p((699, 'DATE2SEC'), (701, 'SEC2DATE'))
_Q_LATER = {
    **_fixed((139, 'LDPI LDFI ANDPI ANDFI ORPI ORFI')),
    **_p((263, 'DBK+ DBK-'), (316, 'DFMOV'), (400, 'SFTBR SFTBL'), (405, 'SFTWR SFTWL'),
         (454, 'MEAN DMEAN'), (496, 'CCOM'), (590, 'STRINS'), (592, 'STRDEL'),
         (630, 'POW'), (632, 'POWD'), (646, 'LOG10'), (648, 'LOG10D'),
         (674, 'SCL DSCL'), (678, 'SCL2 DSCL2')),
}
for _prefix, _page in [('DBKCMP', 206), ('LDDT', 705), ('ANDDT', 705), ('ORDT', 705),
                       ('LDTM', 709), ('ANDTM', 709), ('ORTM', 709)]:
    for _sign in ('=', '<>', '<', '>', '<=', '>='):
        _Q_LATER[_prefix + _sign] = _page
        if _prefix == 'DBKCMP':
            _Q_LATER[_prefix + _sign + 'P'] = _page
_UL = {
    **_p((252, 'ED+ ED-'), (258, 'ED* ED/'), (279, 'FLTD DFLTD'), (283, 'INTD DINTD'),
         (294, 'EDNEG'), (299, 'ECON'), (300, 'EDCON'), (305, 'EDMOV'), (600, 'SIND'),
         (604, 'COSD'), (608, 'TAND'), (612, 'ASIND'), (616, 'ACOSD'), (620, 'ATAND'),
         (624, 'RADD'), (628, 'DEGD'), (636, 'SQRD'), (640, 'EXPD'), (644, 'LOGD'),
         (781, 'TYPERD')),
    **_fixed((809, 'SP.DEVST'), (811, 'S.DEVLD SP.DEVLD')),
}
_BASIC_REDUNDANT = _fixed((338, 'UDCNT1'), (340, 'UDCNT2'), (342, 'TTMR'), (344, 'STMR'),
                          (347, 'ROTC'), (349, 'RAMP'), (351, 'SPD'), (353, 'PLSY'),
                          (355, 'PWM'), (357, 'MTR'))
_BASIC_ONLY_EXCLUSIONS = {
    **_p((266, '$+'), (476, 'ECALL'), (481, 'EFCALL'), (532, 'BINDA DBINDA'),
         (535, 'BINHA DBINHA'), (538, 'BCDDA DBCDDA'), (541, 'DABIN DDABIN'),
         (544, 'HABIN DHABIN'), (547, 'DABCD DDABCD'), (550, 'COMRD'), (553, 'LEN'),
         (576, 'ASC'), (578, 'HEX'), (580, 'RIGHT LEFT'), (583, 'MIDR MIDW'), (588, 'INSTR'),
         (594, 'EMOD'), (596, 'EREXP'), (610, 'ASIN'), (614, 'ACOS'), (618, 'ATAN'), (651, 'BSQR BDSQR'), (654, 'BSIN'), (656, 'BCOS'),
         (658, 'BTAN'), (660, 'BASIN'), (662, 'BACOS'), (664, 'BATAN'), (685, 'QCDSET'),
         (727, 'PSTOP'), (728, 'POFF'), (730, 'PSCAN')),
    **_fixed((522, 'LEDR')),
}
_X_FILE = _fixed((787, 'SP.FWRITE'), (797, 'SP.FREAD'))
_BASIC_04122 = {
    **_p((248, 'E+ E-'), (256, 'E* E/'), (277, 'FLT DFLT'), (281, 'INT DINT'),
         (293, 'ENEG'), (303, 'EMOV'), (555, 'STR DSTR'), (560, 'VAL DVAL'),
         (565, 'ESTR'), (572, 'EVAL'), (598, 'SIN'), (602, 'COS'), (606, 'TAN'),
         (622, 'RAD'), (626, 'DEG'), (634, 'SQR'), (638, 'EXP'), (642, 'LOG'),
         (650, 'RND SRND')),
    **_fixed((485, 'XCALL'), (764, 'TIMCHK')),
    **{prefix + sign: 195 for prefix in ('LDE', 'ANDE', 'ORE')
       for sign in ('=', '<>', '<', '>', '<=', '>=')},
}
_EXTENDED_CLOCK = _fixed((717, 'S.DATERD SP.DATERD'), (720, 'S.DATE+ SP.DATE+'),
                         (723, 'S.DATE- SP.DATE-'))
_ROUTING = _fixed((834, 'S.RTREAD SP.RTREAD'), (836, 'S.RTWRITE SP.RTWRITE'))
_X_REMOTE = _fixed((838, 'S.REFDVWRB SP.REFDVWRB'), (842, 'S.REFDVWRW SP.REFDVWRW'),
                   (847, 'S.REFDVRDB SP.REFDVRDB'), (851, 'S.REFDVRDW SP.REFDVRDW'))
_SMALL_U = {'Q00UJ', 'Q00U', 'Q01U'}

# These FX spellings cannot be selected from the general Q/L native instruction
# list. A nearby Q instruction can have different operands and preconditions.
_OTHER_SERIES = {
    **_p((224, 'ADD SUB'), (228, 'DADD DSUB'), (232, 'MUL DIV'), (234, 'DMUL DDIV'),
         (303, 'DEMOV')),
    **_fixed((471, 'SRET'), (510, 'DFROM DFROMP'), (216, 'DECMP DECMPP'),
             (220, 'DEZCP DEZCPP'), (248, 'EADD EADDP DEADD DEADDP ESUB ESUBP DESUB DESUBP'),
             (256, 'EMUL EMULP DEMUL DEMULP EDIV EDIVP DEDIV DEDIVP'),
             (349, 'DRAMP'), (353, 'PLSR DPLSR DPLSY PLSV DPLSV')),
    **_fixed((50, 'ADPRW RS2'), (510, 'RD3A RD3AP WR3A WR3AP'),
             (25, 'DRVA DDRVA DRVI DDRVI DSZR DVIT HSCS HSCR HSCT HSZ DHSCS DHSCR DHSCT DHSZ')),
}

_ONLY_HP_PROCESS = _fixed((516, 'PR'), (519, 'PRC'), (732, 'PLOW PLOWP'), (770, 'KEY'),
                          (813, 'PLOADP'), (816, 'PUNLOADP'), (818, 'PSWAPP'))
_FILE_TRACE = {**_p((681, 'RSET'), (683, 'QDRSET'), (820, 'RBMOV')), **_fixed((785, 'TRACE TRACER'))}


def _ql(op, model):
    from plc.gx2_scan_facts import _BASIC, _L, _QH, _QU, _QV
    basic, qh, u, v, line = model in _BASIC, model in _QH, model in _QU, model in _QV, model in _L
    if not (basic or qh or u or line):
        return None
    redundant = model.endswith('PRH')
    if op in _OTHER_SERIES:
        return Limit(_X, (4, 25, _OTHER_SERIES[op]), unavailable=True)
    if op in _VL:
        page = _VL[op]
        if not (v or line):
            return Limit(_X, (page,), unavailable=True)
        serial = (16042 if line else 16043) if page in (209, 211, 212, 214, 323) else 16112
        return Limit(_X, (page,), serial=serial)
    if op in _V_ONLY:
        return Limit(_X, (_V_ONLY[op],), serial=19042) if v else Limit(_X, (_V_ONLY[op],), unavailable=True)
    if op in _Q_LATER:
        if not (u or line):
            return Limit(_X, (_Q_LATER[op],), unavailable=True)
        if u and not v and model not in _SMALL_U:
            return Limit(_X, (_Q_LATER[op],), serial=10102)
    if op in _UL:
        if not (u or line):
            return Limit(_X, (_UL[op],), unavailable=True)
        if _UL[op] == 781 and u:
            return Limit(_X, (781,), serial=11043)
    if not (u or line) and re.fullmatch(r'(LD|AND|OR)ED(=|<>|<=?|>=?)', op):
        return Limit(_X, (197,), unavailable=True)
    if (basic or redundant) and op in _BASIC_REDUNDANT:
        return Limit(_X, (_BASIC_REDUNDANT[op],), unavailable=True)
    if op in _ONLY_HP_PROCESS and (not qh or redundant):
        return Limit(_X, (_ONLY_HP_PROCESS[op],), unavailable=True)
    if basic:
        if op in _BASIC_04122:
            return Limit(_X, (_BASIC_04122[op],), serial=4122)
        if op in _BASIC_ONLY_EXCLUSIONS:
            return Limit(_X, (_BASIC_ONLY_EXCLUSIONS[op],), unavailable=True)
        if re.fullmatch(r'(LD|AND|OR)\$(=|<>|<=?|>=?)', op):
            return Limit(_X, (200,), unavailable=True)
    if op in _FILE_TRACE:
        page = _FILE_TRACE[op]
        if (line and page in (683, 820)) or model in ('Q00J', 'Q00UJ') or (basic and page != 681):
            return Limit(_X, (page,), unavailable=True)
    if op in _ROUTING:
        if basic:
            return Limit(_X, (_ROUTING[op],), unavailable=True)
        if line:
            return Limit(_X, (_ROUTING[op],), serial=13012)
    if op in _EXTENDED_CLOCK:
        if basic:
            return Limit(_X, (_EXTENDED_CLOCK[op],), unavailable=True)
        if qh:
            return Limit(_X, (_EXTENDED_CLOCK[op],), serial=7032)
    if op in _X_FILE and (basic or model in _SMALL_U or model.startswith('L02S')):
        return Limit(_X, (_X_FILE[op],), unavailable=True)
    if op in _X_REMOTE:
        page = _X_REMOTE[op]
        if not (u or line) or model in _SMALL_U or model == 'Q02U' or model.startswith('L02S'):
            return Limit(_X, (page,), unavailable=True)
        if u:
            return Limit(_X, (page,), serial=16043 if v else 14072)
    if op == 'UMSG' and (not line or model.startswith('L02S')):
        return Limit(_X, (825,), unavailable=True)
    if op in ('CHK', 'CHKST', 'CHKEND', 'CHKCIR', 'LDPCHK', 'ANDPCHK', 'ORPCHK') and (basic or u or line):
        page = 733 if op.endswith('PCHK') else 528 if op in ('CHKCIR', 'CHKEND') else 524
        return Limit(_X, (page,), unavailable=True)
    if op in ('IX', 'IXEND', 'IXSET', 'IXDEV') and (u or line):
        return Limit(_X, (497 if op in ('IX', 'IXEND') else 500,), unavailable=True)
    if op in ('S.TO', 'SP.TO'):
        if redundant or line or model in ('Q00J', 'Q00UJ'):
            return Limit(_X, (855, 857), unavailable=True)
        if basic:
            return Limit(_X, (857,), serial=4122)
        if qh and not model.endswith('PH'):
            return Limit(_X, (857,), function_version='B')
    if op == 'SP.CONTSW' and not redundant:
        return Limit(_X, (889,), unavailable=True)
    if op in ('D.DDWR', 'DP.DDWR', 'D.DDRD', 'DP.DDRD'):
        page = 881 if op.endswith('WR') else 885
        if not u or model in _SMALL_U or model == 'Q02U':
            return Limit(_X, (page,), unavailable=True)
        return Limit(_X, (page,), serial=10012)
    return None


# These are raw ladder spellings. An editor may lower a structured
# arithmetic request to a different mnemonic before emitting its LD text.
_REAL_NAMES = set('EADD ESUB EMUL EDIV EBCD EBIN'.split())
_FX5_NEAR = _REAL_NAMES | set('ECMP EZCP EDCMP EDZCP EREXP EDMOV ED+ ED- ED* ED/'.split())
_OTHERS_NEAR = _REAL_NAMES | set('DEMOV DEADD DESUB DEMUL DEDIV DEBCD DEBIN DECMP DEZCP'.split())
_GX3_ARITHMETIC = {
    'iqf': ('JY997D55801-AC', (80, 81, 82), ()),
    'iqr': ('SH081266ENG-AF', (111, 112, 113, 114), (78, 79)),
    'lh': ('SH082172CHN-C', (102, 103, 104, 105), (68, 69)),
    'mx_r': ('SH082644ENG-E', (162, 163, 164), (131, 132)),
    'mx_f': ('SH082691ENG-F', (162, 163, 164), (133, 134)),
}


def arithmetic_limit(op, model):
    """For an exact mnemonic, check the native instruction symbol column."""
    from plc.native_storage import _family
    if not model or not op.startswith(('E', 'D', 'A', 'M', 'S', 'C', 'Z', 'T')):
        return None
    key = _family(model)
    if key not in _GX3_ARITHMETIC:
        return None
    book, real, binary = _GX3_ARITHMETIC[key]
    if binary and re.fullmatch(r'D?(ADD|SUB|MUL|DIV)P?(_U)?', op):
        return Limit(book, binary, unavailable=True)
    near = _FX5_NEAR if key == 'iqf' else _OTHERS_NEAR
    if op in near or op.removesuffix('P') in near:
        return Limit(book, real, unavailable=True)
    if key in ('mx_r', 'mx_f'):
        # MX has comparison contacts, BKCMP and TCMP. Neither the
        # 3-output binary compare forms nor TZCP occur in the LD list.
        if re.fullmatch(r'ED?(CMP|ZCP)P?', op):
            return Limit(book, real, unavailable=True)
        if re.fullmatch(r'D?(CMP|ZCP)P?(_U)?', op):
            return Limit(book, (130, 131) if key == 'mx_r' else (131, 132), unavailable=True)
        if op in ('TZCP', 'TZCPP'):
            return Limit(book, (174,) if key == 'mx_r' else (176,), unavailable=True)
    return None


_FX5_NO_S = {
    **_p((936, 'FROM DFROM'), (940, 'TO DTO'), (943, 'FROMD DFROMD'), (946, 'TOD DTOD')),
    **_fixed((485, 'S.DEVLD SP.DEVLD'), (487, 'SP.DEVST')),
}


def _fx5(op, model):
    model = model.removesuffix('CPU')
    if model == 'FX5S' and op.startswith(('G.', 'GP.')):
        from plc.fx5_modules import module_requirements
        requirements = module_requirements(op, model)
        if requirements and not requirements['module_possible']:
            return Limit('SH082452ENG-M', tuple(requirements['hardware_pages']), unavailable=True)
    if model == 'FX5S' and op in _FX5_NO_S:
        return Limit('JY997D55801-AB', (_FX5_NO_S[op],), unavailable=True)
    if model in ('FX5S', 'FX5UJ') and op in ('RBFM', 'WBFM'):
        return Limit('JY997D55801-AB', (949 if op == 'RBFM' else 953,), unavailable=True)
    return None


@lru_cache(maxsize=32768)
def _limit(op, model):
    from plc.gx2_scan_facts import _FX
    if model in _FX:
        from plc.fx_native import fx_limit
        return fx_limit(op, model)
    if rule := arithmetic_limit(op, model):
        return rule
    if model.startswith('FX5'):
        return _fx5(op, model)
    if model.startswith('R'):
        from plc.iqr_scope import iqr_limit
        return iqr_limit(op, model)
    return _ql(op, model)


_READ = {'FROM', 'FROMP', 'DFRO', 'DFROP'}
_WRITE = {'TO', 'TOP', 'DTO', 'DTOP'}


def shared_memory_target(op, model, operands):
    """Decode the upper three hex digits of the I/O number, never a device's contents."""
    if (op not in _READ and op not in _WRITE) or not isinstance(operands, (list, tuple)) or not operands:
        return None
    from plc.gx2_scan_facts import _QL
    if model not in _QL or not isinstance(operands[0], str):
        return None
    token = operands[0].strip().upper()
    if re.fullmatch(r'H[0-9A-F]{1,8}', token):
        head = int(token[1:], 16)
    elif re.fullmatch(r'K\+?[0-9]{1,10}', token):
        head = int(token[1:])
    else:
        return None
    return head


def _transfer_limit(op, model, operands):
    head = shared_memory_target(op, model, operands)
    if head is None or not 0x3E0 <= head <= 0x3E3:
        return None
    from plc.gx2_scan_facts import _BASIC, _L, _QH
    writing = op in _WRITE
    pages = (855, 860) if writing else (864, 865, 868)
    if model in ('Q00J', 'Q00UJ'):
        return Limit('SH080485ENG-V', (17, 34, 162), unavailable=True)
    if model in _L or model.endswith('PRH'):
        return Limit(_X, pages, unavailable=True)
    if model in _BASIC:
        if head > (0x3E0 if writing else 0x3E2):
            return Limit(_X, pages, unavailable=True)
        return Limit(_X, pages, serial=4122)
    if model in _QH:
        if writing or op in ('DFRO', 'DFROP'):
            # SH080809ENG-X pp.865/868 and SH080783ENG-P pp.841/845.
            # Only FROM(P) is listed for this shared CPU memory panel.
            return Limit(_X, pages, unavailable=True)
        if not model.endswith('PH'):
            return Limit(_X, pages, function_version='B')
    return None


def native_limit(opcode, model, *, operands=None):
    """Get the strictest documented limit across a selected menu's members."""
    if not isinstance(model, str) or not isinstance(opcode, str):
        return None
    op, cpu = opcode.upper().strip(), model.upper().strip()
    if (op in ('S.ZCOM', 'SP.ZCOM') and isinstance(operands, (list, tuple)) and len(operands) == 1
            and re.fullmatch(r'J[0-9]+', str(operands[0]).strip().upper())):
        from plc.gx2_scan_facts import _L
        if cpu in _L:
            return Limit(_X, (829, 830, 833), serial=13012)
    if (op == 'DHCMOV' and cpu == 'FX3UC' and isinstance(operands, (list, tuple))
            and operands and str(operands[0]).upper().strip() in ('D8099', 'D8398')):
        # FNC 189 already exists with C235..C255. Only the two ring
        # counters have this later minimum (JY997D16601-R pp.75,82,598).
        return Limit('JY997D16601-R', (75, 82, 598), version='2.20')
    if '/' not in cpu:
        return _limit(op, cpu) or _transfer_limit(op, cpu, operands)
    from plc.target_identity import target_identity_state
    members, reason = target_identity_state(cpu)
    if not members or reason:
        return None
    limits = (item for m in members if (item := native_limit(op, m, operands=operands)))
    from plc.instruction_constraints import documented_version_parts
    return max(limits, key=lambda r: (r.unavailable, r.ineffective, r.serial or 0,
                                      documented_version_parts(r.version) if r.version else ()), default=None)


def native_exclusion(opcode, model, *, stored=False, operands=None):
    rule = native_limit(opcode, model, operands=operands)
    if not rule or not (rule.unavailable or rule.ineffective):
        return None
    issue = {'target': opcode, 'cpu': model, 'dimension': 'constraints.cpu_availability',
             'fact_id': 'native_ld:' + str(opcode), 'source': rule.source, 'status': 'failed',
             'code': 'PLC_NATIVE_CPU_UNAVAILABLE', 'severity': 'error',
             'message': f'{opcode} is not supported by {model} in native ladder'}
    if operands and rule.manual in {_X, 'SH080485ENG-V'} and opcode.upper() in _READ | _WRITE:
        issue.update(operand_index=0, code='PLC_CPU_SHARED_MEMORY_TARGET',
                     message=f'{opcode} cannot use CPU shared memory target {operands[0]} on {model}')
    if rule.manual == 'SH082452ENG-M':
        from plc.fx5_modules import module_requirements
        if required := module_requirements(opcode, model):
            issue['source']['instruction'] = _source('JY997D55801-AC', 101,
                                                       *(b['pdf_page'] for b in required['branches']))
            issue['message'] = f'{model} cannot connect the intelligent module required by {opcode}'
    if rule.ineffective:
        issue.update(code='PLC_NATIVE_DEVICE_INEFFECTIVE', severity='warning' if stored else 'error',
                     message=f'{opcode} has no effect on {model} because the variable resistor is absent')
    return issue


def _tool_release(value, minimum):
    """Compare GX Works3 release numbers, leaving an ambiguous suffix unresolved."""
    pattern = r'([0-9]{1,2})\.([0-9]{3})([A-Z]?)'
    observed = re.fullmatch(pattern, str(value).strip().upper())
    expected = re.fullmatch(pattern, minimum)
    if not observed or not expected:
        return None
    current = int(observed[1]), int(observed[2])
    required = int(expected[1]), int(expected[2])
    if current != required:
        return current > required
    return True if observed[3] == expected[3] else None


def _check_environment(opcode, model, rule, context):
    """No family default or guessed version can satisfy a missing condition."""
    need = rule.environment
    hardware = context.get('hardware')
    if not isinstance(hardware, Mapping):
        hardware = {}
    checks = []

    def check(key, expected, valid, relation='minimum'):
        status = 'unverified' if valid is None else 'passed' if valid else 'failed'
        checks.append({'field': key, relation: expected, 'status': status})

    if need.firmware is not None:
        values = [v for v in (hardware.get('firmware_version'), context.get('cpu_version'))
                  if v is not None and v != '']
        actual = {int(str(v)) for v in values if re.fullmatch('[0-9]{1,3}', str(v))}
        known = len(actual) == 1 and all(re.fullmatch('[0-9]{1,3}', str(v)) for v in values)
        check('cpu_firmware', need.firmware, next(iter(actual)) >= need.firmware if known else None)
    if need.software is not None:
        check('gx_works3', need.software, _tool_release(context.get('software_version'), need.software))
    if need.process_mode:
        mode = context.get('process_mode')
        check('process_mode', need.process_mode,
              mode == need.process_mode if mode in ('process', 'redundant') else None, 'equals')
    if need.production_digits_3_4 is not None:
        digits = hardware.get('production_digits_3_4')
        check('production_digits_3_4', need.production_digits_3_4,
              int(digits) >= need.production_digits_3_4 if re.fullmatch('[0-9]{2}', str(digits)) else None)
    failures = [c for c in checks if c['status'] == 'failed']
    unknown = [c for c in checks if c['status'] == 'unverified']
    if not failures and not unknown:
        return None
    reason = (failures or unknown)[0]['field'] + ('_incompatible' if failures else '_required')
    needed = ', '.join(c['field'] + (' >= ' + str(c['minimum']) if 'minimum' in c else ' = ' + c['equals'])
                       for c in failures + unknown)
    return {'target': opcode, 'cpu': model, 'dimension': 'constraints.cpu_availability',
            'source': rule.source, 'fact_id': 'native_ld:' + opcode, 'phase': 'input',
            'code': 'PLC_NATIVE_ENVIRONMENT', 'requirements': checks, 'reason': reason,
            'message': f'{opcode} on {model} requires {needed}',
            'status': 'failed' if failures else 'unverified', 'severity': 'error' if failures else 'unverified'}


def native_requirement(opcode, model, context, *, operands=None):
    """Evaluate a documented hardware limit separately from mechanical binding."""
    if opcode == 'RS2' and model == 'FX3G':
        from plc.native_bytes import channel_requirement
        if condition := channel_requirement(model, operands, context):
            return condition
    rule = native_limit(opcode, model, operands=operands)
    if not rule:
        return None
    if rule.environment:
        return _check_environment(opcode, model, rule, context)
    bounds = {}
    if rule.function_version:
        # SH080809ENG-X pp.857,865. Function version is not CPU serial
        # or firmware. Use the existing A=1, B=2, C=3, D=4 encoding.
        rank = context.get('cpu_function_version_rank')
        known = type(rank) is int and 1 <= rank <= 4
        if known and rank >= 2:
            return None
        bounds, code = {'minimum': rule.function_version}, 'CPU_FUNCTION_VERSION_MINIMUM'
        message = f'{opcode} requires {model} CPU function version {rule.function_version} or later'
        reason = 'cpu_function_version_below_minimum' if known else 'cpu_function_version_required'
    elif rule.serial is not None:
        observed = context.get('cpu_serial_first_five')
        if isinstance(observed, str) and re.fullmatch('[0-9]{5}', observed):
            observed = int(observed)
        known = type(observed) is int and 0 <= observed <= 99999
        if known and observed >= rule.serial:
            return None
        bounds, code = {'minimum': rule.serial}, 'CPU_SERIAL_MINIMUM'
        message = f'{opcode} requires CPU serial first five digits >= {rule.serial:05d}'
        reason = 'cpu_serial_below_minimum' if known else 'cpu_serial_required'
    elif (rule.version or rule.before) and (context.get('check_cpu_version') or context.get('cpu_version') is not None):
        from plc.instruction_constraints import documented_version_parts
        from plc.instruction_definition import UnknownInstructionSemantics
        try:
            observed = documented_version_parts(context.get('cpu_version'))
        except (UnknownInstructionSemantics, ValueError):
            observed = None
        known = observed is not None
        if rule.before:
            if known and observed < documented_version_parts(rule.before):
                return None
            bounds, code = {'maximum_exclusive': rule.before}, 'CPU_VERSION_RETIRED'
            message = f'{opcode} was removed in {model} CPU version {rule.before}'
            reason = 'cpu_version_retired' if known else 'cpu_version_required'
        else:
            if known and observed >= documented_version_parts(rule.version):
                return None
            minimum = rule.earlier[0] if rule.earlier else rule.version
            bounds, code = {'minimum': minimum}, 'CPU_VERSION_MINIMUM'
            message = f'{opcode} requires {model} CPU version >= {minimum}'
            reason = 'cpu_version_below_minimum' if known else 'cpu_version_required'
            if rule.earlier:
                bounds['other_minimum'] = rule.version
                if known and observed >= documented_version_parts(minimum):
                    known, reason, code = False, 'source_version_disagreement', 'CPU_VERSION_CONFLICT'
                    message = f'{opcode} has conflicting minimum versions {minimum} and {rule.version}'
    else:
        return None
    return {'target': opcode, 'cpu': model, 'dimension': 'constraints.cpu_availability',
            'source': rule.source, 'fact_id': 'native_ld:' + opcode, 'phase': 'input',
            'code': code, **bounds, 'message': message, 'reason': reason,
            'status': 'failed' if known else 'unverified', 'severity': 'error' if known else 'unverified'}
