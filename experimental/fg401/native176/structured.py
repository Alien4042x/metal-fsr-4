"""Reconstruct the natural loops of the pinned pass 176 Metal control flow."""
import re

PREAMBLE = """    uint pc = 0u;
    uint predecessor = 0xffffffffu;
    bool running = true;
    while (running) {
      switch (pc) {
"""
END = """      default: running = false; break;
      }
    }
}
"""


def split_blocks(source):
    if source.count(PREAMBLE) != 1 or not source.endswith(END):
        raise ValueError("unexpected dispatch loop")
    prefix, cases = source[:-len(END)].split(PREAMBLE)
    pieces = re.split(r"^      case (\d+)u: \{\n", cases, flags=re.M)
    if pieces[0]:
        raise ValueError("missing first case")
    blocks = {}
    for key, code in zip(pieces[1::2], pieces[2::2]):
        index = int(key)
        if index in blocks or not code.endswith("      }\n"):
            raise ValueError(f"duplicate or incomplete block {key}")
        body, _, end = code[:-8].rstrip("\n").rpartition("\n")
        if re.search(r"\b(pc|running|break|continue|return)\b", body):
            raise ValueError(f"unexpected control flow inside {key}")
        if end == "        running = false; break;":
            blocks[index] = (body, None, ())
            continue
        m = re.fullmatch(rf"        predecessor = {key}u; pc = (?:(v\d+) \? (\d+)u : )?(\d+)u; break;", end)
        if not m:
            raise ValueError(f"unexpected terminator at {key}")
        blocks[index] = (body, m[1], tuple(int(x) for x in m.groups()[1:] if x))
    return prefix, blocks


def convert(source):
    prefix, blocks = split_blocks(source)
    lines = [prefix.rstrip("\n"), "    uint predecessor = 0xffffffffu;"]

    def emit(text):
        lines.append("    " + text)

    def visit(index, *targets):
        if index not in blocks or blocks[index][2] != targets:
            raise ValueError(f"unexpected edge or missing block {index}")
        body, predicate, _ = blocks.pop(index)
        emit(f"{{ // block {index}")
        if body:
            lines.append(body)
        # Phi expressions at the top of the next block still see the correct
        # incoming edge. Branch predicates are kernel-scope SSA variables.
        emit(f"    predecessor = {index}u;" if targets else "    return;")
        emit("}")
        return predicate

    def head_loop(head, body, exit_block, next_head):
        emit("while (true) {")
        cond = visit(head, body, exit_block)
        emit(f"if (!{cond}) break;")
        visit(body, head)
        emit("}")
        visit(exit_block, next_head)

    def latch(index, yes, no, back):
        cond = visit(index, yes, no)
        if back not in (yes, no):
            raise ValueError("missing back edge")
        test = cond if back == yes else "!" + cond
        emit(f"}} while ({test});")

    visit(0, 6139)
    emit("do {")
    latch(6139, 3382, 6139, 6139)
    visit(3382, 6226)
    heads = [6226, 6263, 6300, 6337, 6374, 6411, 6448, 6485, 7856, 7899, 7942, 7985, 10594]
    exits = [6522, 6536, 6550, 6564, 6578, 6592, 6606, 6620, 8028, 8068, 8110, 8152]
    for head, after, end in zip(heads[:-1], heads[1:], exits, strict=True):
        head_loop(head, head + 14, end, after)

    emit("do {")
    visit(10594, 10600)
    emit("do {")
    visit(10600, 10606)
    emit("do {")
    latch(10606, 10606, 10603, 10606)
    latch(10603, 10596, 10600, 10600)
    latch(10596, 10599, 10594, 10594)
    visit(10599, 10706)

    emit("do {")
    visit(10706, 10711)
    emit("do {")
    visit(10711, 10716)
    emit("do {")
    cond = visit(10716, 10960, 11003)
    emit(f"if ({cond}) {{")
    visit(10960, 10961)
    head_loop(10961, 10974, 11002, 11003)
    emit("}")
    latch(11003, 10716, 10713, 10716)
    latch(10713, 10708, 10711, 10711)
    latch(10708, 10705, 10706, 10706)
    visit(10705)
    if blocks:
        raise ValueError(f"unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"
