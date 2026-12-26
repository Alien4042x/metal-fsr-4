"""Native FG401 Metal baseline from the project's September 2026 tail generator.

Keep the lexical and numeric layout identical to the validated reference.
The driver pins the DXIL, disassembly and output before running either kernel.
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ags_lowering"))
from inspect_ags import inspect

def name(value: str) -> str:
    value = value.strip()
    if value.startswith("%"):
        return "v" + value[1:].replace(".", "_")
    if value == "true":
        return "true"
    if value == "false":
        return "false"
    return value


def strip_type(value: str) -> str:
    value = value.strip()
    value = re.sub(r"^(?:i1|i8|i16|i32|i64|float)\s+", "", value)
    return name(value)


def llvm_float(token: str) -> str:
    token = token.strip()
    if token.startswith("0xH"):
        return f"as_type<half>(ushort(0x{token[3:]}u))"
    if token.startswith("0x"):
        bits = int(token[2:], 16)
        value = struct.unpack(">d", bits.to_bytes(8, "big"))[0]
        packed = struct.unpack("<I", struct.pack("<f", value))[0]
        return f"as_type<float>(0x{packed:08x}u)"
    if token in ("nan", "NaN"):
        return "NAN"
    if token in ("inf", "+inf"):
        return "INFINITY"
    if token == "-inf":
        return "-INFINITY"
    return token if any(c in token for c in ".eE") else token + ".0"


class TailGenerator:
    def __init__(self, text: str, pass_id: int):
        text = text.rstrip("\0")
        report = inspect(text)
        if report["errors"]:
            raise ValueError(report["errors"])
        self.lines = text.splitlines()
        self.sequences = {g["lines"][0]: g for g in report["sequences"]}
        self.sequence_lines = {i for g in report["sequences"] for i in range(g["lines"][0], g["lines"][1]+1)}
        self.definitions = {}
        definitions_at = {}
        for no, line in enumerate(self.lines, 1):
            m = re.match(r"\s*(%[\w.]+) = (.*)", line)
            if m:
                self.definitions[m[1]] = m[2]
                definitions_at[m[1]] = no
        self.hook_lines = set()
        for g in report["sequences"]:
            if g["operation"] not in ("load","store"):
                continue
            hook = g["calls"][1 if g["operation"] == "load" else -1]["arg0"]
            raw = re.search(r"extractvalue %dx.types.ResRet.i32 (%[\w.]+)", self.definitions[hook])
            if not raw:
                raise ValueError(f"unresolved resource hook {hook}")
            self.hook_lines.update((definitions_at[hook], definitions_at[raw[1]]))
        self.temp = 0
        self.pass_id = pass_id
        self.report = report
        self.function = f"mlfi_4k_pass{pass_id}"
        self.kernel = f"fg401_pass{pass_id}_native"
        self.block_for_line: dict[int, int] = {}
        self.blocks: dict[int, list[tuple[int, str]]] = {}
        self.definition_block: dict[str, int] = {}
        self.cross_values: set[str] = set()
        self.value_types: dict[str, str] = {}
        self.pointer: dict[str, tuple[str, str]] = {}
        self.cbuffer: dict[str, str] = {}
        self.raw_result: dict[str, tuple[str, str]] = {}
        self.local_arrays: dict[str, int] = {}
        self.lds_arrays: dict[str, int] = {}
        self.current_block = 0
        self._parse_function()
        self._analyse_values()

    def emit(self, line: str = "") -> None:
        self.out.append(line)

    def temporary(self, prefix: str = "t") -> str:
        self.temp += 1
        return f"{prefix}{self.temp}"

    def address(self, slot: int, code: int, offset: str, stride: str) -> str:
        fmt = code & 15
        if code & ~0xFF or ((code >> 4) & 7) > 2 or fmt not in (4, 6, 10):
            raise ValueError(f"unsupported matrix type {code:#x}")
        idx = f"(waveLane + {slot * 32}u)"
        row, col = f"({idx} >> 4)", f"({idx} & 15u)"
        if code & 128:
            row, col = col, row
        size = {4: 2, 6: 4, 10: 1}[fmt]
        return f"({name(offset)} + {row} * {name(stride)} + {col} * {size}u)"

    @staticmethod
    def packed_row_major(slot: int) -> str:
        packed = f"({slot * 32}u + waveLane)"
        row = f"(({packed} >> 5) * 2u + (({packed} & 31u) >> 4))"
        col = f"({packed} & 15u)"
        return f"({row} * 16u + {col})"

    def emit_sequence(self, group: dict) -> None:
        operation = group["operation"]
        getattr(self, f"emit_{operation}")(group)

    @staticmethod
    def value(token: str) -> str:
        token = token.strip()
        token = re.sub(r"^(?:i1|i8|i16|i32|i64|float|half)\s+", "", token)
        if token.startswith("%"):
            return name(token)
        if token == "true":
            return "true"
        if token == "false":
            return "false"
        if token in ("undef", "zeroinitializer"):
            return "0u"
        if token.startswith("0x") or any(c in token for c in ".eE"):
            return llvm_float(token)
        if re.fullmatch(r"-?\d+", token):
            return f"uint({token})" if token.startswith("-") else token + "u"
        return token

    def _parse_function(self) -> None:
        start = next(i for i, line in enumerate(self.lines, 1)
                     if line.startswith(f"define void @{self.function}"))
        block = 0
        self.blocks[0] = []
        for no in range(start + 1, len(self.lines) + 1):
            line = self.lines[no - 1]
            if line == "}":
                break
            label = re.match(r"; <label>:(\d+)", line.strip())
            if label:
                block = int(label.group(1))
                self.blocks.setdefault(block, [])
                continue
            if not line.strip() or line.lstrip().startswith(";"):
                continue
            self.blocks[block].append((no, line))
            self.block_for_line[no] = block

        for line in self.lines:
            m = re.match(r'@"([^\"]+)" = (?:external )?addrspace\(3\) global \[(\d+) x i32\]', line)
            if m:
                self.lds_arrays[m.group(1)] = int(m.group(2))
        for rows in self.blocks.values():
            for _, line in rows:
                m = re.match(r"\s*(%[\w.]+) = alloca \[(\d+) x i32\]", line)
                if m:
                    self.local_arrays[m.group(1)] = int(m.group(2))

    def _type_of_rhs(self, rhs: str) -> str | None:
        if rhs.startswith("phi "):
            return {"i1": "bool", "i32": "uint", "float": "float", "half": "half"}.get(rhs.split()[1])
        if rhs.startswith("icmp "):
            return "bool"
        if rhs.startswith("select "):
            m = re.search(r",\s*(i32|float|half)\s", rhs)
            return {"i32": "uint", "float": "float", "half": "half"}.get(m.group(1)) if m else None
        if re.match(r"(?:add|sub|mul|sdiv|udiv|shl|lshr|ashr|and|or|xor)(?:\s+[\w]+)*\s+i32", rhs):
            return "uint"
        if re.match(r"(?:and|or|xor) i1", rhs):
            return "bool"
        if re.match(r"(?:fadd|fsub|fmul|fdiv)(?:\s+fast)?\s+float", rhs):
            return "float"
        if re.match(r"(?:fadd|fsub|fmul|fdiv)(?:\s+fast)?\s+half", rhs):
            return "half"
        if rhs.startswith("fptrunc "):
            return "half"
        if rhs.startswith("fpext "):
            return "float"
        if rhs.startswith("bitcast i32"):
            return "float"
        if rhs.startswith("bitcast float"):
            return "uint"
        if rhs.startswith("call i32 ") or rhs.startswith("extractvalue %dx.types.ResRet.i32") or rhs.startswith("extractvalue %dx.types.CBufRet.i32"):
            return "uint"
        if rhs.startswith("call float "):
            return "float"
        if rhs.startswith("call half "):
            return "half"
        if rhs.startswith("load i32"):
            return "uint"
        return None

    def _analyse_values(self) -> None:
        for block, rows in self.blocks.items():
            for _, line in rows:
                m = re.match(r"\s*(%[\w.]+) = (.*)", line)
                if not m:
                    continue
                ident, rhs = m.groups()
                self.definition_block[ident] = block
                typ = self._type_of_rhs(rhs)
                if typ:
                    self.value_types[ident] = typ
        for block, rows in self.blocks.items():
            for _, line in rows:
                lhs = None
                m = re.match(r"\s*(%[\w.]+) = ", line)
                if m:
                    lhs = m.group(1)
                for used in re.findall(r"%[\w.]+", line):
                    if used == lhs:
                        continue
                    owner = self.definition_block.get(used)
                    if owner is not None and owner != block and used in self.value_types:
                        self.cross_values.add(used)
        for block, rows in self.blocks.items():
            for _, line in rows:
                m = re.match(r"\s*(%[\w.]+) = phi ", line)
                if m:
                    self.cross_values.add(m.group(1))
        # The state-machine representation revisits a case for LLVM loop
        # backedges.  Keep every scalar SSA value at kernel scope so a value
        # defined later in the same LLVM block remains available to its phi on
        # the next visit.  Metal's optimizer can recover the original liveness;
        # block-local declarations would be semantically wrong for backedges.
        self.cross_values.update(self.value_types)

    def assignment(self, target: str, expr: str, typ: str = "uint", indent: str = "        ") -> None:
        llvm_name = "%" + target[1:].replace("_", ".") if target.startswith("v") else target
        declaration = "" if llvm_name in self.cross_values else typ + " "
        self.emit(f"{indent}{declaration}{target} = {expr};")

    def resource(self, handle: str) -> str:
        seen = set()
        while handle not in seen:
            seen.add(handle)
            if handle == "%2":
                return "scratch"
            if handle == "%3":
                return "initializer"
            expression = self.definitions.get(handle, "")
            source = re.search(r"%dx.types.Handle (%[\w.]+)", expression)
            if not source:
                break
            handle = source.group(1)
        raise ValueError(f"unresolved resource handle {handle}")

    def emit_load(self, group: dict) -> None:
        code = group["type_code"]
        fmt = code & 15
        buffer = self.resource(group["resource_handle"])
        outputs = [call for call in group["calls"] if call["phase"] == 2]
        for slot, call in enumerate(outputs):
            address = self.address(slot, code, group["offset"], group["stride"])
            word = f"{buffer}[(({address}) & ~3u) >> 2]"
            target = name(call["result"])
            if fmt == 6:
                expression = word
            elif fmt == 4:
                shift = f"(({address}) & 2u) * 8u"
                expression = f"as_type<uint>(float(as_type<half>(ushort(({word} >> {shift}) & 0xffffu))))"
            elif fmt == 10:
                shift = f"(({address}) & 3u) * 8u"
                expression = f"as_type<uint>(fg401_decode_fp8(({word} >> {shift}) & 0xffu))"
            else:
                raise ValueError(f"unsupported load format {fmt}")
            self.assignment(target, expression)

    def emit_copy(self, group: dict) -> None:
        calls = group["calls"]
        config = next(call for call in calls if call["phase"] == 1)
        source_fmt = config["data"] & 15
        if not config["arg0"].isdecimal():
            raise ValueError("dynamic copy destination")
        target_fmt = int(config["arg0"]) & 15
        if source_fmt not in (4, 6, 10) or target_fmt not in (4, 6, 10):
            raise ValueError(f"unsupported copy {source_fmt}->{target_fmt}")
        inputs = [strip_type(call[arg]) for call in calls[:4] for arg in ("arg0", "arg1")]
        outputs = [call for call in calls if call["phase"] == 2]
        saturating = config["arg1"] == "1"
        for source, call in zip(inputs, outputs):
            expression = source
            if target_fmt == 4 and source_fmt != 4:
                expression = f"as_type<uint>(float(half(as_type<float>({source}))))"
            elif target_fmt == 10 and source_fmt != 10:
                expression = ("as_type<uint>(fg401_decode_fp8(fg401_encode_fp8(" +
                              f"as_type<float>({source}), {'true' if saturating else 'false'})))")
            self.assignment(name(call["result"]), expression)

    def emit_length(self, group: dict) -> None:
        call = group["calls"][0]
        fmt = call["data"] & 15
        if fmt not in (4, 6, 10):
            raise ValueError(f"unsupported length format {fmt}")
        self.assignment(name(call["result"]), "2u" if fmt == 10 else "8u")

    def emit_extract(self, group: dict) -> None:
        calls = group["calls"]
        config = calls[-1]
        if config["data"] & 15 != 6:
            raise ValueError("extract currently requires F32 virtual matrix")
        inputs = [strip_type(call[arg]) for call in calls[:4] for arg in ("arg0", "arg1")]
        index = name(config["arg0"])
        expression = "0u"
        for position, source in enumerate(inputs):
            expression = f"({index} == {position}u ? {source} : {expression})"
        self.assignment(name(config["result"]), expression)

    def emit_element_fill(self, group: dict) -> None:
        calls = group["calls"]
        config = next(call for call in calls if call["phase"] == 1)
        fmt = config["data"] & 15
        inputs = [strip_type(call[arg]) for call in calls[:4] for arg in ("arg0", "arg1")]
        outputs = [call for call in calls if call["phase"] == 2]
        index = name(config["arg0"])
        for position, (source, call) in enumerate(zip(inputs, outputs)):
            if fmt == 6:
                fill = self.value(config["arg1"])
                selected = str(position)
            elif fmt == 10:
                packed = self.value(config["arg1"])
                fill = f"as_type<uint>(fg401_decode_fp8(({packed} >> {(position % 4) * 8}u) & 0xffu))"
                selected = str(position // 4)
            else:
                raise ValueError(f"unsupported element-fill format {fmt}")
            self.assignment(name(call["result"]),
                            f"({index} == {selected}u ? {fill} : {source})")

    def emit_elementwise(self, group: dict) -> None:
        calls = group["calls"]
        config = next(call for call in calls if call["phase"] == 1)
        if config["data"] != 0x26 or config["arg0"] != "1" or config["arg1"] != "0":
            raise ValueError("unsupported elementwise operation")
        inputs = [strip_type(call[arg]) for call in calls[:8] for arg in ("arg0", "arg1")]
        outputs = [call for call in calls if call["phase"] == 2]
        for position, call in enumerate(outputs):
            expression = (f"as_type<uint>(as_type<float>({inputs[position]}) + "
                          f"as_type<float>({inputs[position + 8]}))")
            self.assignment(name(call["result"]), expression)

    def _atomic_store(self, address: str, source: str, fmt: int, slot: int) -> None:
        if fmt == 6:
            self.emit(f"        scratch[({address}) >> 2] = {source};")
            return
        if fmt == 4:
            shift = f"(({address}) & 2u) * 8u"
            mask = f"0xffffu << {shift}"
            packed = f"uint(as_type<ushort>(half(as_type<float>({source}))))"
        elif fmt == 10:
            shift = f"(({address}) & 3u) * 8u"
            mask = f"0xffu << {shift}"
            packed = f"fg401_encode_fp8(as_type<float>({source}), false)"
        else:
            raise ValueError(f"unsupported store format {fmt}")
        word = f"(({address}) & ~3u) >> 2"
        self.emit(f"        uint storeMask{self.temp}_{slot} = {mask};")
        self.emit(f"        uint storeExpected{self.temp}_{slot} = atomic_load_explicit(scratchAtomic + ({word}), memory_order_relaxed);")
        self.emit(f"        uint storeDesired{self.temp}_{slot};")
        self.emit("        do {")
        self.emit(f"            storeDesired{self.temp}_{slot} = (storeExpected{self.temp}_{slot} & ~storeMask{self.temp}_{slot}) | (({packed} << {shift}) & storeMask{self.temp}_{slot});")
        self.emit(f"        }} while (!atomic_compare_exchange_weak_explicit(scratchAtomic + ({word}), &storeExpected{self.temp}_{slot}, storeDesired{self.temp}_{slot}, memory_order_relaxed, memory_order_relaxed));")

    def emit_store(self, group: dict) -> None:
        code = group["type_code"]
        if self.resource(group["resource_handle"]) != "scratch":
            raise ValueError("matrix store target is not scratch")
        calls = group["calls"]
        inputs = [strip_type(call[arg]) for call in calls[1:-1] for arg in ("arg0", "arg1")]
        self.temp += 1
        for slot, source in enumerate(inputs):
            self._atomic_store(self.address(slot, code, group["offset"], group["stride"]),
                               source, code & 15, slot)

    def emit_lds_store(self, group: dict) -> None:
        if group["type_code"] & 15 != 6:
            raise ValueError("LDS store currently supports F32")
        calls = group["calls"]
        inputs = [strip_type(call[arg]) for call in calls[1:-1] for arg in ("arg0", "arg1")]
        code = group["type_code"]
        for slot, source in enumerate(inputs):
            idx = f"(waveLane + {slot * 32}u)"
            row, col = f"({idx} >> 4)", f"({idx} & 15u)"
            if code & 128:
                row, col = col, row
            self.emit(f"        ldsStore[{row} * {group['stride']}u + {col}] = {source};")
        # The AGS LDS-store sequence terminates with an atomicrmw add 0.  Its
        # value is only a hook operand, but its seq_cst ordering is observable:
        # every lane must finish the cooperative store before any lane reads
        # the transposed rows below.  The sequence matcher consumes that LLVM
        # instruction, so reproduce the ordering explicitly in Metal.
        self.emit("        simdgroup_barrier(mem_flags::mem_threadgroup);")

    def emit_matmul(self, group: dict) -> None:
        if group["matrix_opcode"] not in (5, 7):
            raise ValueError("unsupported matrix opcode")
        calls = group["calls"]
        identity = self.temporary("matrix")
        inputs = [strip_type(call[arg]) for call in calls[:12] for arg in ("arg0", "arg1")]
        left_values, right_values, accum_values = inputs[0:8], inputs[8:16], inputs[16:24]
        for slot in range(8):
            index = self.packed_row_major(slot)
            self.emit(f"        mmaA[{index}] = half(as_type<float>({left_values[slot]}));")
            self.emit(f"        mmaB[{index}] = half(as_type<float>({right_values[slot]}));")
            self.emit(f"        mmaC[{index}] = as_type<float>({accum_values[slot]});")
        self.emit("        simdgroup_barrier(mem_flags::mem_threadgroup);")
        self.emit("        for (uint matrixRow = 0u; matrixRow < 16u; matrixRow += 8u) {")
        self.emit("            for (uint matrixCol = 0u; matrixCol < 16u; matrixCol += 8u) {")
        self.emit(f"                simdgroup_float8x8 {identity}Accumulator;")
        self.emit(f"                simdgroup_load({identity}Accumulator, mmaC + matrixRow * 16u + matrixCol, 16);")
        self.emit("                for (uint matrixK = 0u; matrixK < 16u; matrixK += 8u) {")
        self.emit(f"                    simdgroup_half8x8 {identity}Left, {identity}Right;")
        self.emit(f"                    simdgroup_load({identity}Left, mmaA + matrixRow * 16u + matrixK, 16);")
        self.emit(f"                    simdgroup_load({identity}Right, mmaB + matrixK * 16u + matrixCol, 16);")
        self.emit(f"                    simdgroup_multiply_accumulate({identity}Accumulator, {identity}Left, {identity}Right, {identity}Accumulator);")
        self.emit("                }")
        self.emit(f"                simdgroup_store({identity}Accumulator, mmaResult + matrixRow * 16u + matrixCol, 16);")
        self.emit("            }")
        self.emit("        }")
        self.emit("        simdgroup_barrier(mem_flags::mem_threadgroup);")
        outputs = [call for call in calls if call["phase"] == 2]
        for slot, call in enumerate(outputs):
            self.assignment(name(call["result"]),
                            f"as_type<uint>(mmaResult[{self.packed_row_major(slot)}])")
        self.emit("        simdgroup_barrier(mem_flags::mem_threadgroup);")

    def _emit_phi(self, target: str, rhs: str) -> None:
        typ_token = rhs.split()[1]
        incoming = re.findall(r"\[\s*([^,]+),\s*%(\d+)\s*\]", rhs)
        if not incoming:
            raise ValueError(f"unparsed phi: {rhs}")
        expression = self.value(incoming[-1][0])
        for value, predecessor in reversed(incoming[:-1]):
            expression = f"(predecessor == {predecessor}u ? {self.value(value)} : {expression})"
        self.emit(f"        {name(target)} = {expression};")

    def _emit_scalar(self, no: int, line: str) -> None:
        raw = line.strip()
        if not raw or raw.startswith(";"):
            return
        if "@dx.op.createHandleFromBinding" in raw or "@dx.op.annotateHandle" in raw:
            return
        if "@llvm.lifetime." in raw or re.search(r"bitcast \[\d+ x i32\]\* .* to i8\*", raw):
            return
        if re.match(r"%[\w.]+ = alloca \[\d+ x i32\]", raw):
            return
        assignment = re.match(r"(%[\w.]+) = (.*)", raw)
        target_llvm = assignment.group(1) if assignment else None
        target = name(target_llvm) if target_llvm else None
        rhs = assignment.group(2) if assignment else raw

        if rhs.startswith("phi "):
            self._emit_phi(target_llvm, rhs)
            return
        m = re.match(r"call i32 @dx\.op\.groupId\.i32\(i32 94, i32 (\d)\)", rhs)
        if m:
            self.assignment(target, f"gid.{'xyz'[int(m.group(1))]}")
            return
        if rhs.startswith("call i32 @dx.op.threadIdInGroup.i32"):
            self.assignment(target, "waveLane")
            return
        m = re.match(r"call i32 @dx\.op\.tertiary\.i32\(i32 49, i32 ([^,]+), i32 ([^,]+), i32 ([^)]+)\)", rhs)
        if m:
            a, b, c = map(self.value, m.groups())
            self.assignment(target, f"{a} * {b} + {c}")
            return
        m = re.match(r"(add|sub|mul|sdiv|udiv|shl|lshr|ashr|and|or|xor)(?: [a-z]+)* i32 ([^,]+), (.+)", rhs)
        if m:
            operation, a, b = m.groups()
            a, b = self.value(a), self.value(b.split(", !", 1)[0])
            symbol = {"add":"+", "sub":"-", "mul":"*", "sdiv":"/", "udiv":"/",
                      "shl":"<<", "lshr":">>", "ashr":">>", "and":"&", "or":"|", "xor":"^"}[operation]
            expression = f"{a} {symbol} {b}"
            if operation in ("sdiv", "ashr"):
                expression = f"uint(int({a}) {symbol} int({b}))"
            self.assignment(target, expression)
            return
        m = re.match(r"(and|or|xor) i1 ([^,]+), (.+)", rhs)
        if m:
            operation, a, b = m.groups()
            symbol = {"and":"&&", "or":"||", "xor":"!="}[operation]
            self.assignment(target, f"{self.value(a)} {symbol} {self.value(b)}", "bool")
            return
        m = re.match(r"(fadd|fsub|fmul|fdiv)(?: fast)? (float|half) ([^,]+), (.+)", rhs)
        if m:
            operation, typ, a, b = m.groups()
            symbol = {"fadd":"+", "fsub":"-", "fmul":"*", "fdiv":"/"}[operation]
            self.assignment(target, f"{self.value(a)} {symbol} {self.value(b)}", typ)
            return
        m = re.match(r"icmp (\w+) i32 ([^,]+), (.+)", rhs)
        if m:
            predicate, a, b = m.groups()
            symbol = {"eq":"==", "ne":"!=", "ult":"<", "ule":"<=", "ugt":">", "uge":">=",
                      "slt":"<", "sle":"<=", "sgt":">", "sge":">="}[predicate]
            a, b = self.value(a), self.value(b)
            if predicate.startswith("s"):
                a, b = f"int({a})", f"int({b})"
            self.assignment(target, f"{a} {symbol} {b}", "bool")
            return
        m = re.match(r"select i1 ([^,]+), (i32|float|half) ([^,]+), \2 (.+)", rhs)
        if m:
            condition, typ, yes, no = m.groups()
            self.assignment(target, f"{self.value(condition)} ? {self.value(yes)} : {self.value(no)}",
                            {"i32":"uint", "float":"float", "half":"half"}[typ])
            return
        m = re.match(r"bitcast (i32|float) ([^ ]+) to (i32|float)", rhs)
        if m:
            source_type, source, target_type = m.groups()
            self.assignment(target, f"as_type<{target_type.replace('i32','uint')}>({self.value(source)})",
                            target_type.replace("i32", "uint"))
            return
        m = re.match(r"fptrunc float ([^ ]+) to half", rhs)
        if m:
            self.assignment(target, f"half({self.value(m.group(1))})", "half")
            return
        m = re.match(r"fpext half ([^ ]+) to float", rhs)
        if m:
            self.assignment(target, f"float({self.value(m.group(1))})", "float")
            return
        m = re.match(r"getelementptr \[(\d+) x i32\], \[\d+ x i32\](?: addrspace\(3\))?\* (.+), i32 0, i32 (.+)", rhs)
        if m:
            _, base, index = m.groups()
            if base.startswith("%"):
                array = f"local_{base[1:].replace('.', '_')}"
            else:
                array = "ldsStore"
            self.pointer[target_llvm] = (array, self.value(index))
            return
        m = re.match(r"load i32, i32(?: addrspace\(3\))?\* (%[\w.]+)", rhs)
        if m:
            array, index = self.pointer[m.group(1)]
            self.assignment(target, f"{array}[{index}]")
            return
        m = re.match(r"store i32 ([^,]+), i32(?: addrspace\(3\))?\* (%[\w.]+)", rhs)
        if m:
            array, index = self.pointer[m.group(2)]
            self.emit(f"        {array}[{index}] = {self.value(m.group(1))};")
            return
        m = re.match(r"call %dx\.types\.CBufRet\.i32 @dx\.op\.cbufferLoadLegacy\.i32\(i32 59, %dx\.types\.Handle [^,]+, i32 ([^)]+)\)", rhs)
        if m:
            self.cbuffer[target_llvm] = self.value(m.group(1))
            return
        m = re.match(r"extractvalue %dx\.types\.CBufRet\.i32 (%[\w.]+), (\d+)", rhs)
        if m:
            self.assignment(target, f"constants[{self.cbuffer[m.group(1)]}][{m.group(2)}]")
            return
        m = re.match(r"call %dx\.types\.ResRet\.i32 @dx\.op\.rawBufferLoad\.i32\(i32 139, %dx\.types\.Handle (%[\w.]+), i32 ([^,]+),", rhs)
        if m:
            self.raw_result[target_llvm] = (self.resource(m.group(1)), self.value(m.group(2)))
            return
        m = re.match(r"extractvalue %dx\.types\.ResRet\.i32 (%[\w.]+), (\d+)", rhs)
        if m:
            buffer, address = self.raw_result[m.group(1)]
            self.assignment(target, f"{buffer}[(({address}) >> 2) + {m.group(2)}u]")
            return
        m = re.match(r"call void @dx\.op\.rawBufferStore\.i32\(i32 140, %dx\.types\.Handle (%[\w.]+), i32 ([^,]+), i32 undef, i32 ([^,]+), i32 ([^,]+), i32 ([^,]+), i32 ([^,]+), i8 (\d+),", rhs)
        if m:
            handle, address, *rest = m.groups()
            values, mask = rest[:4], int(rest[4])
            buffer = self.resource(handle)
            for component, value in enumerate(values):
                if mask & (1 << component):
                    self.emit(f"        {buffer}[(({self.value(address)}) >> 2) + {component}u] = {self.value(value)};")
            return
        m = re.match(r"call (float|half) @dx\.op\.binary\.f(?:32|16)\(i32 (\d+), (?:float|half) ([^,]+), (?:float|half) ([^)]+)\)", rhs)
        if m:
            typ, opcode, a, b = m.groups()
            function = {"35":"max", "36":"min"}.get(opcode)
            if not function:
                raise ValueError(f"unsupported DXIL binary opcode {opcode}")
            self.assignment(target, f"{function}({self.value(a)}, {self.value(b)})", typ)
            return
        m = re.match(r"call float @dx\.op\.unary\.f32\(i32 (\d+), float ([^)]+)\)", rhs)
        if m:
            # DXIL unary opcode 21 is the base-2 exponential.  FSR's softmax
            # scales by log2(e) before this instruction, so mapping it to
            # Metal exp() would apply that conversion twice.
            function = {"21":"exp2"}.get(m.group(1))
            if not function:
                raise ValueError(f"unsupported DXIL unary opcode {m.group(1)}")
            self.assignment(target, f"{function}({self.value(m.group(2))})", "float")
            return
        m = re.match(r"call i32 @dx\.op\.legacyF32ToF16\(i32 130, float ([^)]+)\)", rhs)
        if m:
            self.assignment(target, f"uint(as_type<ushort>(half({self.value(m.group(1))})))")
            return
        raise ValueError(f"pass {self.pass_id} line {no}: unsupported scalar instruction: {raw}")

    def _emit_branch(self, block: int, raw: str) -> None:
        m = re.match(r"br label %(\d+)", raw)
        if m:
            self.emit(f"        predecessor = {block}u; pc = {m.group(1)}u; break;")
            return
        m = re.match(r"br i1 ([^,]+), label %(\d+), label %(\d+)", raw)
        if m:
            self.emit(f"        predecessor = {block}u; pc = {self.value(m.group(1))} ? {m.group(2)}u : {m.group(3)}u; break;")
            return
        if raw == "ret void":
            self.emit("        running = false; break;")
            return
        raise ValueError(f"unsupported terminator in block {block}: {raw}")

    def _emit_helpers(self) -> None:
        self.emit("static inline float fg401_decode_fp8(uint bits) {")
        self.emit("    uint sign = (bits & 0x80u) << 24u;")
        self.emit("    uint exponent = (bits >> 3u) & 0xfu;")
        self.emit("    uint mantissa = bits & 7u;")
        self.emit("    float normal = as_type<float>(sign | ((exponent + 120u) << 23u) | (mantissa << 20u));")
        self.emit("    float subnormal = as_type<float>(sign | as_type<uint>(float(mantissa) * 0.001953125f));")
        self.emit("    if ((bits & 0x7fu) == 0x7fu) return NAN;")
        self.emit("    return exponent == 0u ? subnormal : normal;")
        self.emit("}")
        self.emit("static inline uint fg401_encode_fp8(float value, bool saturating) {")
        self.emit("    uint bits = as_type<uint>(value);")
        self.emit("    uint sign = (bits >> 24u) & 0x80u;")
        self.emit("    uint magnitude = bits & 0x7fffffffu;")
        self.emit("    uint exponent = (magnitude >> 23u) & 0xffu;")
        self.emit("    uint mantissa = magnitude & 0x7fffffu;")
        self.emit("    uint rounded = magnitude + 0x7ffffu + ((magnitude >> 20u) & 1u);")
        self.emit("    uint normal = (rounded >> 20u) - 960u;")
        self.emit("    if (normal > 126u) normal = saturating ? 126u : 127u;")
        self.emit("    uint shift = clamp(141u - min(exponent, 141u), 1u, 24u);")
        self.emit("    uint significand = mantissa | 0x800000u;")
        self.emit("    uint quotient = significand >> shift;")
        self.emit("    uint mask = (1u << shift) - 1u;")
        self.emit("    uint remainder = significand & mask;")
        self.emit("    uint halfway = 1u << (shift - 1u);")
        self.emit("    uint subnormal = quotient + uint(remainder > halfway || (remainder == halfway && (quotient & 1u)));")
        self.emit("    if (exponent < 117u) subnormal = 0u;")
        self.emit("    uint packed = exponent >= 121u ? normal : subnormal;")
        self.emit("    if (magnitude >= 0x7f800000u) packed = 127u;")
        self.emit("    return sign | packed;")
        self.emit("}")

    def generate(self) -> str:
        self.out = []
        self.emit(f"// Generated from pinned AMD FG 4.0.1 pass {self.pass_id}. Experimental only.")
        self.emit("#include <metal_stdlib>")
        self.emit("#include <metal_simdgroup_matrix>")
        self.emit("using namespace metal;")
        self.emit("")
        self._emit_helpers()
        self.emit("")
        self.emit(f"kernel void {self.kernel}(")
        self.emit("    device uint *scratch [[buffer(0)]],")
        self.emit("    device const uint *initializer [[buffer(1)]],")
        self.emit("    device const uint4 *constants [[buffer(2)]],")
        self.emit("    uint3 gid [[threadgroup_position_in_grid]],")
        self.emit("    uint tid [[thread_index_in_threadgroup]]) {")
        self.emit("    threadgroup half mmaA[256];")
        self.emit("    threadgroup half mmaB[256];")
        self.emit("    threadgroup float mmaC[256];")
        self.emit("    threadgroup float mmaResult[256];")
        if self.lds_arrays:
            sizes = set(self.lds_arrays.values())
            if sizes != {256}:
                raise ValueError(f"unsupported LDS globals {self.lds_arrays}")
            self.emit("    threadgroup uint ldsStore[256];")
        self.emit("    device atomic_uint *scratchAtomic = reinterpret_cast<device atomic_uint *>(scratch);")
        self.emit("    uint waveLane = tid & 31u;")
        for ident, size in sorted(self.local_arrays.items(), key=lambda row: int(re.sub(r'\D', '', row[0]))):
            self.emit(f"    uint local_{ident[1:].replace('.', '_')}[{size}];")
        for ident in sorted(self.cross_values, key=lambda item: int(re.sub(r"\D", "", item))):
            self.emit(f"    {self.value_types[ident]} {name(ident)};")
        self.emit("    uint pc = 0u;")
        self.emit("    uint predecessor = 0xffffffffu;")
        self.emit("    bool running = true;")
        self.emit("    while (running) {")
        self.emit("      switch (pc) {")
        for block, rows in self.blocks.items():
            self.current_block = block
            self.emit(f"      case {block}u: {{")
            index = 0
            terminated = False
            while index < len(rows):
                no, line = rows[index]
                raw = line.strip()
                if no in self.sequences:
                    group = self.sequences[no]
                    self.emit_sequence(group)
                    end = group["lines"][1]
                    while index < len(rows) and rows[index][0] <= end:
                        index += 1
                    continue
                if no in self.sequence_lines or no in self.hook_lines:
                    index += 1
                    continue
                if raw.startswith("br ") or raw == "ret void":
                    self._emit_branch(block, raw)
                    terminated = True
                else:
                    self._emit_scalar(no, line)
                index += 1
            if not terminated:
                raise ValueError(f"block {block} has no terminator")
            self.emit("      }")
        self.emit("      default: running = false; break;")
        self.emit("      }")
        self.emit("    }")
        self.emit("}")
        return "\n".join(self.out) + "\n"
