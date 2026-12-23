# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Source-bound instruction/text projection of explicit token grammars.

Binary arities come from the controlled samples and native CSV alignments.
PLC execution semantics remain in plc; this module does not simulate code or
infer the role of unknown operands. Unsupported pieces survive as raw gaps.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from decimal import Decimal
import io

from .models import GXWFormatError
from .token_pou import LadderToken, TokenProgram, parse_token_pou, frame_token_pou, observed_native_arity


# Counts describe the observed binary spellings, including OUT_T_C. They are
# not a second semantic instruction registry or an application-opcode formula.
_ARITY = {
    **dict.fromkeys(("LD", "LDI", "LDP", "LDF", "AND", "ANDI", "ANDP", "OR", "ORI",
                     "OUT", "SET", "RST", "PLF", "INC", "DEC"), 1),
    **dict.fromkeys(("ORB", "ANB", "MPS", "MRD", "MPP", "END", "NOP", "FEND", "SRET", "EI", "IRET"), 0),
    **dict.fromkeys(("OUT_T_C", "MOV", "DMOV", "LD=", "LD<>", "LD>=", "AND>",
                     "AND>=", "AND<", "AND<="), 2),
    **dict.fromkeys(("ADD", "SUB", "MUL", "DIV", "DADD", "DSUB", "DDIV", "BMOV"), 3),
    **dict.fromkeys(("DSZR", "DRVI", "RS", "SFTL"), 4),
}


def fx_operand_text(token: LadderToken, *, text_encoding: str | None = None) -> str:
    """Display the decoded numeric value in the observed FX3U spelling."""
    item = token.annotation()
    if item["kind"] != "operand":
        raise GXWFormatError("operand is opaque")
    if item.get("role") == "label":
        if not text_encoding:
            raise GXWFormatError("FX label requires the project text encoding")
        try:
            text = token.raw[2:-1].decode(text_encoding)
        except (UnicodeError, LookupError) as exc:
            raise GXWFormatError("undecodable FX label") from exc
        if not text.isprintable() or not text.strip():
            raise GXWFormatError("invalid FX label text")
        # Same lexical distinction as Q/L: a label named D0 is not device D0.
        return "'" + text
    if item.get("constant_type") == "string":
        if text_encoding is None:
            raise GXWFormatError("string operand requires an explicit text encoding")
        try:
            text = bytes.fromhex(item["payload_hex"]).decode(text_encoding)
        except UnicodeError as exc:
            raise GXWFormatError("string operand has undecodable bytes") from exc
        if any(c in text for c in ('\0', '"', '\r', '\n')):
            raise GXWFormatError("unsupported string operand quoting/control bytes")
        return '"' + text + '"'
    value = item["numeric_value"]
    if "device_type" in item:
        prefix = item["device_type"]
        return prefix + (format(value, "o") if prefix in ("X", "Y") else str(value))
    if item["constant_type"] == "H":
        digits = format(value, "X")
        return "H" + ("0" if digits[0] in "ABCDEF" else "") + digits
    if item["constant_type"] == "E":
        # Converter 15.31 RVA 0x3D331: seven significant digits, except the
        # exponent -10..-5 branch uses %.10f. Display is not a byte roundtrip.
        mantissa, exponent = format(value, ".6e").split("e")
        exponent = int(exponent)
        if item["notation"] == "decimal":
            if not -10 <= exponent <= 11:
                raise GXWFormatError("decimal float is outside the observed native display range")
            if exponent < -4:
                return "E" + format(value, ".10f").rstrip("0").rstrip(".")
            return "E" + format(Decimal(format(value, ".7g")), "f")
        mantissa = mantissa.rstrip("0").rstrip(".")
        if "." not in mantissa:
            mantissa += ".0"
        return "E" + mantissa + (format(exponent, "+d") if exponent else "")
    return "K" + str(value)


@dataclass(frozen=True)
class TokenOperand:
    """One lexical operand can span modifiers plus its base token."""
    tokens: tuple[LadderToken, ...]
    text: str

    def storage_form(self) -> dict:
        """Keep lexical text and token identities separate for an edit.

        Several Q/L source forms have the same display spelling. The codes
        select an existing grammar form; callers never supply replacement
        bytes or override an instruction's role/width checks.
        """
        return {'text': self.text, 'token_codes': [f'{token.raw[1]:02x}' for token in self.tokens]}

    def components(self, *, profile: str) -> list[dict]:
        """Expose existing lexical roles without making UI interpret codes."""
        if profile.startswith('fx'):
            return [token.annotation() for token in self.tokens]
        from .token_q import _catalog
        catalog = _catalog(profile)['operands']
        roles = {0xf0: 'index_z', 0xf6: 'double_index_z', 0xf1: 'digit_group',
                 0xf2: 'bit_select', 0xf3: 'indirect', 0xf8: 'module_prefix',
                 0xf9: 'network_prefix', 0xfc: 'block_prefix',
                 0xfd: 'extended_prefix', 0xfe: 'extended_prefix', 0xff: 'extended_prefix'}
        result = []
        for token in self.tokens:
            code = token.raw[1]
            if code in roles:
                result.append({'kind': 'operand-modifier', 'role': roles[code],
                               'numeric_value': int.from_bytes(token.raw[2:-1], 'little')})
            elif code in (0xdf, 0xee):
                result.append({'kind': 'operand', 'role': 'label' if code == 0xdf else 'string'})
            else:
                descriptor = catalog.get(f'{code:02x}')
                if descriptor is None:
                    result.append({'kind': 'opaque'})
                elif code < 0xe3:
                    result.append({'kind': 'operand', 'device_type': descriptor[0],
                                   'numeric_value': int.from_bytes(token.raw[2:-1], 'little')})
                else:
                    result.append({'kind': 'operand', 'constant_type': descriptor[0]})
        return result


def _operand_groups(tokens: tuple[LadderToken, ...], text_encoding: str | None, *,
                    allow_indexed_call_pointer: bool = False) -> tuple[TokenOperand, ...]:
    groups, start = [], 0
    for end, token in enumerate(tokens):
        item = token.annotation()
        if item["kind"] == "operand-modifier":
            continue
        if item["kind"] != "operand":
            raise GXWFormatError("unknown operand group boundary")
        modifiers = [t.annotation() for t in tokens[start:end]]
        roles = tuple(m["role"] for m in modifiers)
        prefix = item.get("device_type")
        if roles not in ((), ("index_z",), ("index_v",), ("digit_group",),
                         ("digit_group", "index_z"), ("digit_group", "index_v"), ("bit_select",),
                         ("module_prefix",), ("module_prefix", "index_z"), ("module_prefix", "index_v")):
            raise GXWFormatError("unobserved operand modifier sequence")
        if (any(r.startswith("index_") for r in roles)
                and prefix not in ("M", "X", "Y", "S", "D", "R", "T", "C", "G")
                and item.get('constant_type') not in ('K', 'H')
                and not (allow_indexed_call_pointer and prefix == 'P'
                         and roles in (("index_z",), ("index_v",)))):
            raise GXWFormatError("unobserved indexed base type")
        if 'module_prefix' in roles and prefix != 'G':
            raise GXWFormatError('FX module prefix requires its buffer-memory operand')
        if "digit_group" in roles and prefix not in ("M", "X", "Y", "S"):
            raise GXWFormatError("unobserved digit group base type")
        if "bit_select" in roles and prefix != "D":
            raise GXWFormatError("unobserved bit selection base type")
        text = fx_operand_text(token, text_encoding=text_encoding)
        for modifier in modifiers:
            role, value = modifier["role"], modifier["numeric_value"]
            if role == "digit_group":
                text = "K" + str(value) + text
            elif role == "bit_select":
                text += "." + format(value, "X")
            elif role == 'module_prefix':
                text = 'U' + str(value) + '\\' + text
            else:
                text += ("Z" if role == "index_z" else "V") + str(value)
        groups.append(TokenOperand(tokens[start:end + 1], text))
        start = end + 1
    if start != len(tokens):
        raise GXWFormatError("operand modifier lacks a base token")
    return tuple(groups)


@dataclass(frozen=True)
class TokenInstruction:
    tokens: tuple[LadderToken, ...]
    mnemonic: str
    step: int | None
    step_width: int
    operands: tuple[TokenOperand, ...]

    @property
    def args(self) -> tuple[str, ...]:
        return tuple(operand.text for operand in self.operands)


@dataclass(frozen=True)
class TokenText:
    tokens: tuple[LadderToken, ...]
    role: str
    text: str | None
    step: int | None


@dataclass(frozen=True)
class TokenLabel:
    tokens: tuple[LadderToken, ...]
    text: str
    step: int | None

    @property
    def step_width(self) -> int:
        # GX Works2 control-flow CSV: P0/I1 occupy one step; P256 two.
        return 1 if len(self.tokens[0].raw) == 3 else self.tokens[0].raw[2]


@dataclass(frozen=True)
class TokenGap:
    tokens: tuple[LadderToken, ...]
    reason: str


@dataclass(frozen=True)
class TokenListing:
    source: TokenProgram
    records: tuple[TokenInstruction | TokenText | TokenLabel | TokenGap, ...]
    profile: str = "fx"

    @property
    def instructions(self) -> tuple[TokenInstruction, ...]:
        return tuple(r for r in self.records if isinstance(r, TokenInstruction))

    @property
    def gaps(self) -> tuple[TokenGap, ...]:
        return tuple(r for r in self.records if isinstance(r, TokenGap))

    def reconstruct(self) -> bytes:
        tokens = tuple(t for record in self.records for t in record.tokens)
        if tokens != self.source.tokens:
            raise GXWFormatError("listing is not a complete source token partition")
        return self.source.reconstruct()

    def instruction_ir(self) -> list[dict]:
        """Return lexical strings for inspection, not a lossless writer IR.

        Native floating displays can round the value or hide a zero sign while
        compilation retains the original bits. Mutations and reconstruction
        must use the bound raw tokens rather than re-encoding these strings.
        """
        if self.gaps:
            raise GXWFormatError("opaque tokens prevent a complete instruction sequence")
        if any(isinstance(r, TokenLabel) for r in self.records):
            raise GXWFormatError("flat instruction IR cannot discard labels; inspect the full records")
        return [{"op": r.mnemonic, "args": list(r.args)} for r in self.instructions]

    def csv_bytes(self, *, title="MAIN", plc_model: str | None = None) -> bytes:
        """Export an inspection listing in the observed native CSV column format.

        Refuse a lossy export: opaque instructions and undecoded text must be
        resolved or retained in the listing, and absolute steps need every stored
        width. The PLC-info line comes from the project CPU, never from a
        hardcoded FX3U header. Does not write a GXW or a PLC.
        """
        from .token_profiles import FX_CODEC_PROFILES, source_token_profile
        if self.profile not in FX_CODEC_PROFILES:
            raise GXWFormatError("native CSV export is only established for an FX profile, not "
                                 + str(self.profile))
        if self.gaps or any(isinstance(r, TokenText) and r.text is None for r in self.records):
            raise GXWFormatError("cannot export a complete CSV with opaque instructions/text")
        if any(getattr(record, "step", "") is None for record in self.records):
            raise GXWFormatError("cannot export absolute steps across an unknown instruction width")
        from gxworks2.project_profiles import native_plc_info, native_project_profile
        identity = str(plc_model or "").strip().upper()
        if not identity:
            raise GXWFormatError("native CSV export needs the project CPU identity")
        # The listing was decoded with one codec; the target CPU's own profile is
        # what decides whether this column format can carry it.
        try:
            target_codec = source_token_profile(identity)
        except GXWFormatError:
            target_codec = None
        if target_codec not in FX_CODEC_PROFILES:
            raise GXWFormatError("native CSV export is only established for an FX CPU, not "
                                 + identity)
        export_profile = native_project_profile(identity)
        if export_profile is None or not export_profile.series[0].startswith("FX"):
            # The column format is the FX statement list and the header names the
            # saved CPU, so a target outside that family must not borrow it.
            raise GXWFormatError("native CSV export is only established for an FX CPU, not "
                                 + identity)
        plc_info = native_plc_info(identity)
        out = io.StringIO(newline="")
        writer = csv.writer(out, delimiter="\t", quoting=csv.QUOTE_ALL, lineterminator="\r\n")
        writer.writerows([[title], ["PLC信息:", plc_info],
                          ["步号", "行间声明", "指令", "I/O(软元件)", "空白栏", "PI声明", "注解"]])
        for record in self.records:
            if isinstance(record, TokenInstruction):
                args = record.args
                writer.writerow([str(record.step), "", record.mnemonic, args[0] if args else "", "", "", ""])
                for arg in args[1:]:
                    writer.writerow(["", "", "", arg, "", "", ""])
            elif isinstance(record, TokenLabel):
                writer.writerow([str(record.step), "", record.text, "", "", "", ""])
            elif record.role == "statement":
                writer.writerow([str(record.step), record.text, "", "", "", "", ""])
            else:
                writer.writerow(["", "", "", "", "", "", record.text])
        return out.getvalue().encode("utf-16")


def decode_token_listing(raw: bytes, *, text_encoding: str | None = None,
                         profile: str = "fx") -> TokenListing:
    """Decode all possible records without dropping or resynchronizing bytes.

    Profile defaults to the existing strict FX reader. The explicit "fx3u",
    "fx1s", "fx3g", "q02" and "q03udv" profiles require project CPU context and also
    accept the observed legacy source frames. Shared framing is not CPU
    evidence; lexical decoding does not establish CPU instruction availability.
    Text encoding is explicit because bytes do not prove a code page.
    Unknown instruction widths make later absolute steps unknown. Known records
    following a gap remain inspectable, but complete CSV/IR export is refused.
    """
    if profile not in ("fx", "fx3u", "fx1s", "fx3g", "q02", "q03udv", "l02", "q", "l"):
        raise GXWFormatError("unsupported token profile: " + profile)
    program = parse_token_pou(raw) if profile == "fx" else frame_token_pou(raw)
    return decode_token_program(program, text_encoding=text_encoding, profile=profile)


def decode_token_program(program: TokenProgram, *, text_encoding: str | None = None,
                         profile: str = "fx") -> TokenListing:
    """Project an explicitly framed region; its caller establishes CPU context."""
    if profile in ("q02", "q03udv", "l02", "q", "l"):
        return _decode_q_token_program(program, text_encoding=text_encoding, profile=profile)
    if profile not in ("fx", "fx3u", "fx1s", "fx3g"):
        raise GXWFormatError("unsupported token profile: " + profile)
    records, cursor, step = [], 0, 0
    while cursor < len(program.tokens):
        token = program.tokens[cursor]
        item = token.annotation()
        if item["kind"] == "text":
            text = None
            if text_encoding is not None:
                try:
                    text = token.raw[3:-1].decode(text_encoding)
                except UnicodeError:
                    pass
            records.append(TokenText((token,), item["role"], text, step))
            cursor += 1
        elif item["kind"] == "label-header":
            following = program.tokens[cursor + 1] if cursor + 1 < len(program.tokens) else None
            if following and following.annotation().get("device_type") in ("P", "I"):
                label = TokenLabel((token, following), fx_operand_text(following), step)
                records.append(label)
                cursor += 2
                step = step + label.step_width if step is not None else None
            else:
                records.append(TokenGap((token,), "label header lacks an observed pointer/interrupt identifier"))
                cursor += 1
                step = None
        elif item["kind"] == "opcode" and (item["mnemonic"] in _ARITY or observed_native_arity(token.raw) is not None):
            end = cursor + 1
            while end < len(program.tokens) and program.tokens[end].annotation()["kind"] in ("operand", "operand-modifier"):
                end += 1
            tokens = program.tokens[cursor:end]
            mnemonic = item["mnemonic"]
            # Binary variants can share a printed mnemonic but not arity:
            # OUT_T_C has two operands, including variable-width indexed OUT.
            # Prefer the observed header family over the legacy name fallback.
            arity = observed_native_arity(token.raw)
            if arity is None:
                arity = _ARITY[mnemonic]
            try:
                operands = _operand_groups(tokens[1:], text_encoding,
                    allow_indexed_call_pointer=(profile == 'fx3u'
                                                and mnemonic in {'CALL', 'CALLP'} and arity == 1))
                if len(operands) != arity:
                    raise GXWFormatError(f"observed operand count {len(operands)} != {arity}")
            except GXWFormatError as exc:
                records.append(TokenGap(tokens, f"{mnemonic}: {exc}"))
                step = None
            else:
                width = 1 if len(token.raw) <= 3 else token.raw[2]
                records.append(TokenInstruction(tokens, {"OUT_T_C": "OUT", "ANDI": "ANI"}.get(mnemonic, mnemonic), step, width, operands))
                step = step + width if step is not None else None
            cursor = end
        else:
            records.append(TokenGap((token,), "unknown token or unbound operand"))
            cursor += 1
            step = None
    return TokenListing(program, tuple(records), profile)


def _decode_q_token_program(program: TokenProgram, *, text_encoding: str | None, profile: str) -> TokenListing:
    from .token_q import q_instruction_header, q_operand_text, q_operand_groups

    records, cursor, step = [], 0, 0
    while cursor < len(program.tokens):
        end = cursor + 1
        # The native record walk groups trailing operand tokens independently
        # of their meaning. An unknown operand thus stays in its source record
        # and cannot steal the following instruction or be silently discarded.
        while (end < len(program.tokens) and len(program.tokens[end].raw) > 2
               and program.tokens[end].raw[1] >= 0x90):
            end += 1
        tokens = program.tokens[cursor:end]
        raw = tokens[0].raw
        try:
            if len(raw) >= 4 and raw[1] in (0x80, 0x82) and len(tokens) == 1:
                text = None
                if text_encoding is not None:
                    try:
                        text = raw[3:-1].decode(text_encoding)
                        if "\0" in text:
                            text = None
                    except (UnicodeError, LookupError):
                        pass
                records.append(TokenText(tokens, "statement" if raw[1] == 0x80 else "note", text, step))
            else:
                width = 1 if len(raw) <= 3 else raw[2]
                if not 1 <= width <= 127 and raw != b'\x05\x62\x00\x01\x05':
                    raise GXWFormatError("nonpositive signed Q stored step width")
                if len(raw) in (3, 4) and raw[1] == 0x3c:
                    if len(tokens) != 2 or tokens[1].raw[1] not in (0xd0, 0xd1):
                        raise GXWFormatError("Q label lacks a pointer/interrupt identifier")
                    records.append(TokenLabel(tokens, q_operand_text(tokens[1].raw, text_encoding=text_encoding, profile=profile), step))
                else:
                    name, arity = q_instruction_header(raw, profile=profile)
                    operands = tuple(TokenOperand(bound, text) for bound, text in
                                     q_operand_groups(tokens[1:], text_encoding=text_encoding, profile=profile))
                    if len(operands) != arity:
                        raise GXWFormatError(f"{name}: observed operand count {len(operands)} != {arity}")
                    records.append(TokenInstruction(tokens, name, step, width, operands))
                step = step + width if step is not None else None
        except GXWFormatError as exc:
            records.append(TokenGap(tokens, str(exc)))
            step = None
        cursor = end
    return TokenListing(program, tuple(records), profile=profile)


def native_il_projection(raw, *, encoding, preserve_opaque_text=True):
    """Read original converter IL framing independently of source token decoding.

    Opaque text retains its original output token; grammar gaps reject. These
    offsets belong to the native IL output, never to the source POU.
    """
    cursor, records, gaps, line_start = 0, [], [], True
    while cursor < len(raw):
        size = raw[cursor]
        if size == 0:  # native instruction delimiter
            cursor += 1
            line_start = True
            continue
        token = raw[cursor:cursor + size]
        if size < 3 or len(token) != size or token[-1] != 0:
            raise GXWFormatError(f"unsupported native IL framing at {cursor}")
        kind, gap = token[1], None
        try:
            text = token[2:-1].decode(encoding)
        except UnicodeDecodeError as exc:
            if not preserve_opaque_text:
                raise
            text = None
            gap = dict(native_output_offset=cursor, raw_token_hex=token.hex(),
                       text_encoding=encoding, diagnostic=str(exc), handling="opaque-preserved")
        field = "text"
        if kind >= 0x90:
            if line_start and kind in (0xD0, 0xD1):
                records.append({"kind": "label", "text": text})
            elif line_start or not records or records[-1]["kind"] != "instruction":
                raise GXWFormatError("native IL operand has no instruction")
            else:
                records[-1]["args"].append(text)
                field = "args"
        elif kind in (0x80, 0x82):
            records.append({"kind": "statement" if kind == 0x80 else "note", "text": text})
        elif kind < 0x80:
            records.append({"kind": "instruction", "op": text, "args": []})
            field = "op"
        else:
            raise GXWFormatError(f"unknown native IL class {kind}")
        if gap is not None:
            gap.update(record_index=len(records) - 1, field=field)
            if field == "args":
                gap["argument_index"] = len(records[-1]["args"]) - 1
            records[-1]["handling"] = "partially-decoded"
            gaps.append(gap)
        line_start = False
        cursor += size
    return dict(records=records, text_gaps=gaps,
                handling="partially-decoded" if gaps else "native-decoded")
