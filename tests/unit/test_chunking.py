from app.chunking import MAX_CHUNK_CHARS, search_terms, source_chunks


def test_python_chunks_preserve_decorators_and_class_methods():
    code = (
        "import os\r\n"
        "\r\n"
        "class Queue:\r\n"
        "    @staticmethod\r\n"
        "    def can_auto_close(days):\r\n"
        "        return days >= 7\r\n"
        "\r\n"
        "    def stats(self):\r\n"
        "        return {}\r\n"
    )
    chunks = list(source_chunks("queue.py", "Python", code))
    method = next(chunk for chunk in chunks if chunk.symbol == "Queue.can_auto_close")
    assert (method.start_line, method.end_line, method.kind) == (4, 6, "method")
    assert method.content.split("\n") == code.split("\n")[3:6]
    assert any(chunk.symbol == "Queue" and chunk.start_line == 3 for chunk in chunks)


def test_typescript_tsx_keeps_export_and_method_boundaries():
    code = "export class Widget {\n  render() { return <p>Hello</p>; }\n}\n"
    chunks = list(source_chunks("Widget.tsx", "TypeScript", code))
    assert chunks[0].symbol == "Widget"
    assert chunks[0].content == "export class Widget {"
    assert chunks[1].symbol == "Widget.render"
    assert (chunks[1].start_line, chunks[1].end_line) == (2, 2)


def test_parse_errors_fall_back_to_bounded_source_with_original_lines():
    code = "\n" + "x" * (MAX_CHUNK_CHARS + 1) + "\ndef broken:\n"
    chunks = list(source_chunks("broken.py", "Python", code))
    assert len(chunks) == 3
    assert [chunk.start_line for chunk in chunks] == [2, 2, 3]
    assert all(chunk.symbol is None and len(chunk.content) <= MAX_CHUNK_CHARS for chunk in chunks)


def test_markdown_ignores_headings_inside_code_fences():
    content = "# Setup\n\n```sh\n# Shell comment\n```\n# Usage\n"
    chunks = list(source_chunks("README.md", "Markdown", content))
    assert [chunk.symbol for chunk in chunks] == ["Setup", "Usage"]
    assert "# Shell comment" in chunks[0].content


def test_search_terms_keep_exact_names_and_split_code_identifiers():
    assert search_terms("validateAccessToken can_auto_close HTTPClient") == [
        "validateaccesstoken", "validate", "access", "token",
        "can", "auto", "close", "httpclient", "http", "client",
    ]
