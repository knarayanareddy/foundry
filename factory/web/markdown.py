"""A very small, very safe markdown reader.

The library screens show files that were written by humans (rules, playbooks,
gate contracts). They deserve to be read, not dumped — but this repo has no
dependencies, so this is a deliberate subset: headings, lists, fenced code,
blockquotes, rules, tables and four inline forms. Everything is escaped before
any tag is added, so a document cannot inject HTML.

Anything this does not understand is passed through as text. That is the correct
failure mode for a reader: show the line, do not guess.
"""
from __future__ import annotations

import html
import re

_INLINE_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC = re.compile(r"(?<![\*\w])\*([^*\n]+)\*(?![\*\w])")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _inline(text: str) -> str:
    out = html.escape(text)
    out = _INLINE_CODE.sub(lambda m: f"<code>{m.group(1)}</code>", out)
    out = _BOLD.sub(lambda m: f"<strong>{m.group(1)}</strong>", out)
    out = _ITALIC.sub(lambda m: f"<em>{m.group(1)}</em>", out)

    def link(match: re.Match[str]) -> str:
        label, url = match.group(1), match.group(2)
        if not re.match(r"^(https?://|/|#|\.{0,2}/)", url):
            return label                      # relative nonsense: keep the words
        rel = ' rel="noreferrer noopener"' if url.startswith("http") else ""
        return f'<a href="{url}"{rel}>{label}</a>'

    return _LINK.sub(link, out)


def inline(text: str) -> str:
    """One escaped line with `code` and **bold**. For copy we wrote ourselves
    (a next step, a caption) rather than a document read off disk."""
    return _inline(str(text))


def render(text: str) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    paragraph: list[str] = []
    list_tag = ""

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{_inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    def close_list() -> None:
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = ""

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("```"):
            flush_paragraph(); close_list()
            i += 1
            code = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
            continue

        if not stripped:
            flush_paragraph(); close_list()
            i += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_paragraph(); close_list()
            level = min(len(heading.group(1)), 3)
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            i += 1
            continue

        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            flush_paragraph(); close_list()
            out.append("<hr>")
            i += 1
            continue

        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        ordered = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if bullet or ordered:
            flush_paragraph()
            want = "ul" if bullet else "ol"
            if list_tag != want:
                close_list()
                out.append(f"<{want}>")
                list_tag = want
            out.append(f"<li>{_inline((bullet or ordered).group(1))}</li>")
            i += 1
            continue

        if stripped.startswith(">"):
            flush_paragraph(); close_list()
            quoted = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quoted.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append(f"<blockquote>{_inline(' '.join(quoted))}</blockquote>")
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            flush_paragraph(); close_list()
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            out.append(_table(table_lines))
            continue

        paragraph.append(stripped)
        i += 1

    flush_paragraph(); close_list()
    return "\n".join(out)


def _table(lines: list[str]) -> str:
    def cells(line: str) -> list[str]:
        return [c.strip() for c in line.strip("|").split("|")]

    rows = [cells(line) for line in lines]
    if len(rows) >= 2 and set(rows[1][0]) <= set("-: "):
        head, body = rows[0], rows[2:]
    else:
        head, body = None, rows
    html_rows = []
    if head:
        html_rows.append("<tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr>")
    for row in body:
        html_rows.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in row) + "</tr>")
    return "<table>" + "".join(html_rows) + "</table>"
