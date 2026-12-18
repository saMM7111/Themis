import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from heapq import heappop, heappush
from itertools import pairwise

import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Parser

INDEX_PROFILE = "treesitter-lexical-v1"
MAX_CHUNK_LINES = 36
MAX_CHUNK_CHARS = 3_500
WORD = re.compile(r"[A-Za-z0-9]+")
IDENTIFIER = re.compile(r"[a-z_][a-z_0-9]*")
CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
DEFINITIONS = {
    "class_definition": "class",
    "function_definition": "function",
    "class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "abstract_class_declaration": "class",
    "method_definition": "method",
    "method_signature": "method",
}


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    first: int
    last: int


@dataclass(frozen=True)
class Chunk:
    start_line: int
    end_line: int
    content: str
    symbol: str | None
    kind: str | None


@lru_cache
def grammar(key: str) -> Language:
    match key:
        case "python":
            return Language(tree_sitter_python.language())
        case "tsx":
            return Language(tree_sitter_typescript.language_tsx())
        case _:
            return Language(tree_sitter_typescript.language_typescript())


def code_symbols(path: str, language: str, source: str) -> list[Symbol]:
    key = "python" if language == "Python" else "tsx" if path.endswith(".tsx") else "typescript"
    root = Parser(grammar(key)).parse(source.encode()).root_node
    if root.has_error:
        return []

    result = []
    stack = [(root, None)]
    while stack:
        node, parent = stack.pop()
        kind = DEFINITIONS.get(node.type)
        name = node.child_by_field_name("name") if kind else None
        if name is not None:
            local = name.text.decode()
            if kind == "function" and parent and parent.kind == "class":
                kind = "method"
            outer = node.parent
            start = outer if outer and outer.type in {"decorated_definition", "export_statement"} else node
            parent = Symbol(
                f"{parent.name}.{local}" if parent else local, kind,
                start.start_point.row, node.end_point.row + int(node.end_point.column > 0),
            )
            result.append(parent)
        stack.extend((child, parent) for child in reversed(node.named_children))
    return result


def markdown_symbols(lines: list[str]) -> list[Symbol]:
    headings = []
    fence = None
    for index, line in enumerate(lines):
        marker = re.match(r" {0,3}(\x60{3,}|~{3,})(.*)", line)
        if marker:
            run, suffix = marker.groups()
            if fence is None:
                fence = run
            elif run.startswith(fence) and not suffix.strip():
                fence = None
        elif fence is None:
            match = re.match(r" {0,3}#{1,6}\s+(.+?)\s*$", line)
            if match:
                headings.append((index, match[1].rstrip("#").rstrip()))
    headings.append((len(lines), ""))
    return [Symbol(title, "heading", start, end) for (start, title), (end, _) in pairwise(headings)]


def ranges(symbols: list[Symbol], line_count: int):
    starts: dict[int, list[tuple[int, int, int, Symbol]]] = defaultdict(list)
    edges = {0, line_count}
    for index, symbol in enumerate(symbols):
        if symbol.first < symbol.last <= line_count:
            starts[symbol.first].append((-symbol.first, symbol.last, -index, symbol))
            edges.update((symbol.first, symbol.last))

    active = []
    for start, end in pairwise(sorted(edges)):
        for item in starts.get(start, ()):
            heappush(active, item)
        while active and active[0][1] <= start:
            heappop(active)
        yield start, end, active[0][3] if active else None


def source_chunks(path: str, language: str, content: str):
    lines = content.split("\n")
    if lines[-1] == "":
        lines.pop()
    if language in {"Python", "TypeScript"}:
        symbols = code_symbols(path, language, content)
    elif language == "Markdown":
        symbols = markdown_symbols(lines)
    else:
        symbols = []

    for start, end, symbol in ranges(symbols, len(lines)):
        name, kind = (symbol.name[:500], symbol.kind) if symbol else (None, None)
        cursor = start
        while cursor < end:
            line = lines[cursor]
            if not line.strip():
                cursor += 1
                continue
            if len(line) > MAX_CHUNK_CHARS:
                for offset in range(0, len(line), MAX_CHUNK_CHARS):
                    segment = line[offset:offset + MAX_CHUNK_CHARS]
                    if segment.strip():
                        yield Chunk(cursor + 1, cursor + 1, segment, name, kind)
                cursor += 1
                continue
            last = cursor + 1
            chars = len(line)
            while last < min(end, cursor + MAX_CHUNK_LINES):
                chars += len(lines[last]) + 1
                if chars > MAX_CHUNK_CHARS:
                    break
                last += 1
            yield Chunk(cursor + 1, last, "\n".join(lines[cursor:last]), name, kind)
            cursor = last


def search_terms(value: str) -> list[str]:
    terms = {}
    for word in WORD.findall(value):
        if len(word) > 64:
            continue
        terms[word.lower()] = None
        terms.update((part.lower(), None) for part in CAMEL_BOUNDARY.split(word) if len(part) > 1)
    return list(terms)


def identifier_terms(value: str) -> list[str]:
    return IDENTIFIER.findall(value.lower())


def search_text(path: str, chunk: Chunk) -> str:
    return " ".join(search_terms(f"{path} {chunk.symbol or ''} {chunk.content}"))
