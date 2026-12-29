# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).


"""Exact applied instruction spellings for classic FX native ladder programs.

A chapter name need not be a mnemonic. For example, FNC 120 (EADD)
is entered as DEADD or DEADDP. Structured calls have separate names.
"""
from __future__ import annotations

# JY992D59101-C p.5 has an FX1 column. The English book's "FX" column
# refers to a different controller.
_FX1_FNC = (
    ('CJ', 0, 131), ('CALL', 1, 134), ('SRET', 2, 134), ('IRET', 3, 135),
    ('EI', 4, 135), ('DI', 5, 135), ('FEND', 6, 139), ('WDT', 7, 140),
    ('FOR', 8, 141), ('NEXT', 9, 141), ('CMP', 10, 143), ('ZCP', 11, 144),
    ('MOV', 12, 145), ('BCD', 18, 152), ('BIN', 19, 153), ('ADD', 20, 155),
    ('SUB', 21, 156), ('MUL', 22, 157), ('DIV', 23, 158), ('INC', 24, 159),
    ('DEC', 25, 159), ('WAND', 26, 160), ('WOR', 27, 160), ('WXOR', 28, 160),
    ('SFTR', 34, 167), ('SFTL', 35, 167), ('ZRST', 40, 175), ('DECO', 41, 176),
    ('ENCO', 42, 177), ('REF', 50, 187), ('REFF', 51, 188), ('HSCS', 53, 191),
    ('HSCR', 54, 193), ('IST', 60, 205), ('VRRD', 85, 255),
)


def fx1_fnc_forms():
    """Mnemonic, FNC, programming page and independent FX1 reference card."""
    # JY992D58801-B pp.88–96. The D in DAND replaces W. HSCS/HSCR have
    # only a 32-bit form, and controller operations such as SRET have neither suffix.
    for i, (op, fnc, page) in enumerate(_FX1_FNC):
        if fnc in {53, 54}:
            forms = ['D' + op]
        elif fnc in {10, 11, 12} or 18 <= fnc <= 28:
            double = 'D' + op.removeprefix('W')
            forms = [op, op + 'P', double, double + 'P']
        elif fnc in {0, 1, 7, 34, 35, 40, 41, 42, 50, 51, 85}:
            forms = [op, op + 'P']
        else:
            forms = [op]
        for form in forms:
            # Page 95 ends after FNC 51. The next four sections share p.96.
            yield form, fnc, page, 96 if fnc >= 53 else 88 + i // 4


# JY997D16601-R pp.75–85 and the corresponding instruction format tables.
# Forms are grouped by the modifiers accepted by the native diagrams.
_R = 'JY997D16601-R'
_J = 'JY992D48301-J'
_C = 'JY992D59101-C'
_LEGACY = 'SH080468ENG-P'
_PULSE = (
    'CJ CALL WDT SMOV BMOV SFTR SFTL WSFR WSFL SFWR SFRD ZRST DECO ENCO ANR REF REFF ALT SEGD '
    'ASCI HEX CCD VRRD VRSC ZPUSH ZPOP WTOB BTOW UNI DIS TCMP TZCP TADD TSUB TRD TWR RD3A WR3A '
    'COMRD RND CRC $+ LEN RIGHT LEFT MIDR MIDW INSTR $MOV FDEL FINS POP SFR SFL LOADR INITR LOGR RWER INITER'
)
_NO_MODIFIER = (
    'SRET IRET EI DI FEND FOR NEXT ANS MTR PWM IST INCD TTMR STMR RAMP ROTC SORT DSW SEGL ARWS ASC '
    'PR RS RS2 PID DSZR DUTY IVCK IVDR IVRD IVWR IVBWR IVMC ADPRW RBFM WBFM SAVER FLCRT FLDEL FLWR FLRD '
    'FLCMD FLSTRD'
)
_BOTH = (
    'CMP ZCP MOV CML FMOV XCH BCD BIN ADD SUB MUL DIV INC DEC WAND WOR WXOR NEG ROR ROL RCR RCL SUM BON '
    'MEAN SQR FLT SER FROM TO PRUN INT WSUM SWAP HTOS STOH GRY GBIN BK+ BK- STR VAL LIMIT BAND ZONE SCL '
    'DABIN BINDA SCL2'
)
_WIDTH = 'SPD PLSY PLSR ABSD TKY HKY DVIT ZRN PLSV DRVI DRVA HOUR'
_LONG = 'HSCS HSCR HSZ TBL ABS HCMOV HSCT'
_LONG_PULSE = 'ECMP EZCP EMOV ESTR EVAL EBCD EBIN EADD ESUB EMUL EDIV EXP LOGE LOG10 ESQR ENEG SIN COS TAN ASIN ACOS ATAN RAD DEG'
_SYMBOLS = ('=', '<>', '<', '>', '<=', '>=')


def _forms():
    result = {}
    for words, width, pulse in ((_PULSE, 'W', True), (_NO_MODIFIER, 'W', False), (_BOTH, 'WD', True),
                                (_WIDTH, 'WD', False), (_LONG, 'D', False), (_LONG_PULSE, 'D', True)):
        for name in words.split():
            double = 'D' + (name[1:] if name in ('WAND', 'WOR', 'WXOR') else name)
            for token, kind in ((name, 'W'), (double, 'D')):
                if kind in width:
                    result[token] = name
                    if pulse:
                        result[token + 'P'] = name
    for sign in _SYMBOLS:
        for connector in ('LD', 'AND', 'OR'):
            result[connector + sign] = result[connector + 'D' + sign] = 'comparison'
        for prefix in ('', 'D'):
            for suffix in ('', 'P'):
                result[prefix + 'BKCMP' + sign + suffix] = 'BKCMP'
    result['SORT2'] = result['DSORT2'] = 'SORT2'
    return result


_BASE = _forms()
_CHAPTER_ONLY = {name + suffix for name in (_LONG_PULSE + ' ' + _LONG).split() for suffix in ('', 'P')}
_BASIC = set('LD LDI AND ANI OR ORI ANB ORB MPS MRD MPP MC MCR OUT PLS PLF SET RST NOP END STL RET'.split())
_EDGE = set('LDP LDF ANDP ANDF ORP ORF INV'.split())
# FNC availability for the first generation precedes the FX3 manual.
# SH080468ENG-P pp.249-255, CPU columns only. Simulator support is a separate column.
_FX0 = set(('CJ IRET EI DI FEND WDT FOR NEXT CMP ZCP MOV BCD BIN ADD SUB MUL DIV INC DEC WAND WOR WXOR '
            'SFTR SFTL ZRST DECO ENCO REF HSCS HSCR IST PLSY PWM ALT RAMP').split())
_FX0N = _FX0 | set('BMOV RS ASCI HEX CCD FROM TO'.split())
_FXU = _FX0N | set(('CALL SRET VRRD SMOV CML FMOV ROR ROL WSFR WSFL SUM BON MEAN ANS ANR HSZ SER XCH NEG RCR '
                    'RCL SQR FLT TTMR STMR ROTC SORT TKY HKY SEGD ARWS ASC PR SFWR SFRD MTR SPD ABSD INCD DSW '
                    'SEGL PRUN VRSC PID REFF').split())
_SERIAL = {'RS': 239, 'ASCI': 249, 'HEX': 251, 'CCD': 253}
_FXU_307 = {**_SERIAL, 'SQR': 182, 'FLT': 183, 'SER': 211, 'SORT': 221}
# Older CPUs still execute the word form. C pp.150,179,212 and the
# revision history on p.326 distinguish the double-word additions.
_DOUBLE_307 = {'FMOV': 150, 'MEAN': 179, 'ABSD': 212}
_RETIRED = {'MNET': 269, 'ANRD': 271, 'ANWR': 272, 'BLK': 279, 'MCDE': 280}
_FX1_CALLS = _BASIC | {form for form, *_ in fx1_fnc_forms()}
_NO_FX1N = set('SMOV CML FMOV ROR ROL WSFR WSFL SUM BON MEAN FLT HSZ SER ECMP EADD ESUB EMUL EDIV ESQR INT GRY GBIN'.split())
_U_OR_2N = set(('XCH NEG RCR RCL SQR REFF TTMR STMR ROTC SORT TKY HKY SEGD ARWS ASC PR EZCP EBCD EBIN '
                'SIN COS TAN SWAP').split())
_THREE = set('RS2 EMOV DSZR IVCK IVDR IVRD IVWR IVMC ADPRW'.split())
_U_ONLY = set(('ZPUSH ZPOP ESTR EVAL EXP LOGE LOG10 ENEG ASIN ACOS ATAN RAD DEG WSUM WTOB BTOW UNI DIS '
               'SORT2 DVIT HTOS STOH COMRD RND DUTY CRC HCMOV BK+ BK- BKCMP STR VAL $+ LEN RIGHT LEFT MIDR '
               'MIDW INSTR $MOV FDEL FINS POP SFR SFL LIMIT BAND ZONE SCL DABIN BINDA SCL2 IVBWR RBFM WBFM '
               'HSCT SAVER INITR LOGR INITER FLCRT FLDEL FLWR FLRD FLCMD FLSTRD').split())
_G_OR_U = {'TBL', 'LOADR', 'RWER'}
_ADAPTER = {'FROM', 'TO', 'RD3A', 'WR3A'}
_NO_RESISTOR = {'FX1NC', 'FX2NC', 'FX3GC'}

# The table distinguishes changed behavior (*2, *4) from an instruction
# introduced in the stated version. A change alone is not an exclusion.
_V220 = set(('ZPUSH ZPOP WSUM WTOB BTOW UNI DIS SORT2 TBL COMRD DUTY BK+ BK- BKCMP STR VAL '
             'INSTR FDEL FINS DABIN BINDA RBFM WBFM').split())
_V110G = set('FLT ECMP EADD ESUB EMUL EDIV ESQR INT VRRD VRSC EMOV IVCK IVDR IVRD IVWR'.split())
_FILES = set('FLCRT FLDEL FLWR FLRD FLCMD FLSTRD'.split())
_REVIEWED = set(_BASE) | _CHAPTER_ONLY | _EDGE | {'DSORT', 'DRAMP', 'MODBUS'}

# The FNC table names chapters. For unavailable spellings cite the native
# instruction diagram as well, including both the pulse and width markers.
_HEADINGS = {
    'HSCS': 352, 'HSCR': 358, 'HSZ': 361, 'ECMP': 489, 'EZCP': 490, 'EMOV': 492,
    'ESTR': 493, 'EVAL': 499, 'EBCD': 504, 'EBIN': 505, 'EADD': 507, 'ESUB': 508,
    'EMUL': 509, 'EDIV': 510, 'EXP': 511, 'LOGE': 513, 'LOG10': 515, 'ESQR': 517,
    'ENEG': 518, 'SIN': 521, 'COS': 522, 'TAN': 523, 'ASIN': 524, 'ACOS': 526,
    'ATAN': 528, 'RAD': 530, 'DEG': 532, 'TBL': 554, 'ABS': 555, 'HCMOV': 598,
    'HSCT': 711, 'DSORT': 420, 'DRAMP': 415,
}
_FNC_PAGE = {
    name: page for page, group in (
        (76, 'SMOV CML FMOV XCH NEG ROR ROL RCR RCL'),
        (77, 'WSFR WSFL SUM BON MEAN ANS ANR SQR FLT REFF HSCS HSCR'),
        (78, 'HSZ SER TTMR STMR ROTC SORT TKY HKY SEGD'),
        (79, 'ARWS ASC PR FROM TO VRRD VRSC RS2 ZPUSH ZPOP ECMP EZCP EMOV ESTR EVAL'),
        (80, 'EBCD EBIN EADD ESUB EMUL EDIV EXP LOGE LOG10 ESQR ENEG INT SIN COS TAN ASIN ACOS ATAN RAD DEG WSUM WTOB'),
        (81, 'BTOW UNI DIS SWAP SORT2 DSZR DVIT TBL ABS ZRN PLSV DRVI DRVA HTOS STOH HOUR'),
        (82, 'GRY GBIN RD3A WR3A COMRD RND DUTY CRC HCMOV BK+ BK- BKCMP STR VAL'),
        (83, '$+ LEN RIGHT LEFT MIDR MIDW INSTR $MOV FDEL FINS POP SFR SFL'),
        (84, 'LIMIT BAND ZONE SCL DABIN BINDA SCL2 IVCK'),
        (85, 'IVDR IVRD IVWR IVBWR IVMC ADPRW RBFM WBFM HSCT LOADR SAVER INITR LOGR RWER INITER '
             'FLCRT FLDEL FLWR FLRD FLCMD FLSTRD'),
    ) for name in group.split()
}


def _minimum(model, base):
    if model == 'FX3G':
        if base in _V110G:
            return '1.10'
        return {'IVMC': '1.40', 'ADPRW': '1.30'}.get(base)
    if model in ('FX3U', 'FX3UC'):
        if base in ('VRRD', 'VRSC', 'IVMC'):
            return '2.70'
        if base in _FILES:
            return '2.61'
        if base == 'ADPRW':
            return '2.40'
        if model == 'FX3UC':
            if base in ('SCL2', 'RWER', 'INITER'):
                return '1.30'
            if base in _V220:
                return '2.20'
    if model in ('FX2N', 'FX2NC') and base in ('ABS', 'HOUR', 'RD3A', 'WR3A'):
        return '3.00'
    return None


def fx3_form_since_release(op, model):
    """A reviewed native FNC spelling with no exclusion or later release."""
    return (model in ('FX3S', 'FX3G', 'FX3GC', 'FX3U', 'FX3UC')
            and op in _BASE and fx_limit(op, model) is None)


def fx_limit(op, model):
    from plc.native_scope import Limit
    if op in ('MEP', 'MEF'):
        # JY997D16601-R p.73 distinguishes the five FX3 models from
        # FX1S/1N(C) and FX2N(C). The FX3U(C) minimum is not common.
        if model in ('FX3U', 'FX3UC'):
            return Limit('JY997D16601-R', (73, 211, 212), version='2.30')
        if model in ('FX1N', 'FX1NC', 'FX1S', 'FX2N', 'FX2NC'):
            return Limit('JY997D16601-R', (73,), unavailable=True)
        return None
    if model in ('FXU', 'FX2C') and op.removesuffix('P') in _RETIRED:
        return Limit(_C, (_RETIRED[op.removesuffix('P')], 326), before='3.30')
    if op not in _REVIEWED:
        return None
    if model == 'FX1':
        if op not in _FX1_CALLS:
            return Limit(_C, (5, 61), unavailable=True)
        return None
    if op in _EDGE:
        if model in ('FX0', 'FX0N', 'FX0S', 'FXU', 'FX2C'):
            return Limit('JY997D34701-M', (59,) if op != 'INV' else (79,), unavailable=True)
        return None
    early = model in ('FX0', 'FX0S', 'FX0N')
    old = model in ('FXU', 'FX2C')
    base = _BASE.get(op)
    if not base:
        if early or old:
            return Limit(_LEGACY, (249, 250, 251, 252, 253, 254, 255), unavailable=True)
        if op == 'MODBUS':
            return Limit(_R, (85, 686, 699), unavailable=True)
        return Limit(_R, (_HEADINGS[op if op in _HEADINGS else op.removesuffix('P')],), unavailable=True)
    if early:
        # An instruction with a modified pulse form has a second entry in _BASE.
        support = _FX0N if model == 'FX0N' else _FX0
        if base not in support or (op.endswith('P') and _BASE.get(op[:-1]) == base):
            return Limit(_LEGACY, (249, 250, 251, 252, 253, 254, 255), unavailable=True)
        if model == 'FX0N' and base in _SERIAL:
            return Limit(_C, (_SERIAL[base],), version='1.20')
        return None
    if old:
        if base not in _FXU:
            return Limit(_LEGACY, (249, 250, 251, 252, 253, 254, 255), unavailable=True)
        if op == 'DSPD':
            return Limit(_J, (186,), unavailable=True)
        if base == 'PID':
            # Regional manuals disagree. Neither edition supports <3.11.
            return Limit(_C, (257, 326), version='3.30', earlier=('3.11', _J, (21, 228)))
        if model == 'FXU':
            page = _FXU_307.get(base) or (op.startswith('D') and _DOUBLE_307.get(base))
            if page:
                return Limit(_C, (page, 326), version='3.07')
        return None
    if model in _NO_RESISTOR and base in ('VRRD', 'VRSC'):
        # Programming is possible. No on-board potentiometer can be read.
        return Limit('JY997D34701-M', (409 if base == 'VRRD' else 412,), ineffective=True)
    one_n = model in ('FX1S', 'FX1N', 'FX1NC')
    two_n = model in ('FX2N', 'FX2NC')
    u = model in ('FX3U', 'FX3UC')
    # FNC 56 names the family. The 32-bit form has a separate version
    # table. Its input counter occupies six words, not the three of SPD.
    if op == 'DSPD':
        if one_n or two_n:
            return Limit('JY997D34701-M', (34, 296), unavailable=True)
        if model == 'FX3UC':
            return Limit(_R, (373, 375, 376), version='2.20')
    if ((base in _NO_FX1N and one_n)
            or (base in _U_OR_2N and not (two_n or u))
            or (base in _U_ONLY and not u)
            or (base in _THREE and (one_n or two_n))
            or (base in _G_OR_U and (one_n or two_n or model == 'FX3S'))
            or (base in _ADAPTER and model in ('FX1S', 'FX3S'))
            or (base in ('ANS', 'ANR') and (one_n or model == 'FX3S'))
            or (base in ('ZRN', 'PLSV', 'DRVI', 'DRVA') and two_n)):
        return Limit(_R, (_FNC_PAGE[base],), unavailable=True)
    minimum = _minimum(model, base)
    if minimum:
        return Limit(_R, (75, _FNC_PAGE[base]), version=minimum)
    return None
