"""The agents' guide at /docs: server/AGENT_GUIDE.md as a page (/docs), as Markdown (/docs.md), and API.md as a page
(/docs/api).  Open without the dashboard's password: it describes the APIs and holds no secrets.  The Markdown here is
the small part these docs use (headings, paragraphs, lists, tables, fenced code, `code`, **bold**, [links](url)); every
bit of text is escaped, so the page carries no HTML from the files."""
import html
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
GUIDE = os.path.realpath(os.path.join(HERE, "..", "..", "AGENT_GUIDE.md"))
API = os.path.realpath(os.path.join(HERE, "..", "API.md"))
PAGES = {"/docs": GUIDE, "/docs/": GUIDE, "/docs/api": API, "/docs.md": GUIDE, "/docs/api.md": API}


def _inline(text: str) -> str:
    out, parts = [], re.split(r"(`[^`]+`)", text)
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) > 1:
            out.append(f"<code>{html.escape(p[1:-1])}</code>")
            continue
        s = html.escape(p, quote=False)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{_href(m.group(2))}">{m.group(1)}</a>', s)
        out.append(s)
    return "".join(out)


def _href(url: str) -> str:
    """Links between the docs stay inside /docs; anything else is kept only when it is http(s) or relative"""
    if url in ("API.md", "voice/API.md"):
        return "/docs/api"
    if re.match(r"^(https?:|/|#|[\w.-]+$)", url):
        return html.escape(url)
    return "#"


def _cells(row: str):
    row = row.strip().strip("|")
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", row)]


def render(md: str) -> str:
    """Markdown -> HTML body"""
    lines, out, i = md.splitlines(), [], 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            body = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                body.append(lines[i]); i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(body))}</code></pre>")
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            n, text = len(m.group(1)), m.group(2)
            slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
            out.append(f'<h{n} id="{slug}">{_inline(text)}</h{n}>')
            i += 1
            continue
        if line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
            head = _cells(line)
            rows, i = [], i + 2
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(_cells(lines[i])); i += 1
            out.append("<div class=\"tbl\"><table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head)
                       + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>"
                                                         for r in rows) + "</tbody></table></div>")
            continue
        if re.match(r"^\s*[-*]\s+", line):
            items = []
            while i < len(lines) and (re.match(r"^\s*[-*]\s+", lines[i]) or (lines[i].startswith("  ") and items)):
                if re.match(r"^\s*[-*]\s+", lines[i]):
                    items.append(re.sub(r"^\s*[-*]\s+", "", lines[i]))
                else:
                    items[-1] += " " + lines[i].strip()
                i += 1
            out.append("<ul>" + "".join(f"<li>{_inline(t)}</li>" for t in items) + "</ul>")
            continue
        if not line.strip():
            i += 1
            continue
        para = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#|```|\||\s*[-*]\s)", lines[i]):
            para.append(lines[i]); i += 1
        out.append(f"<p>{_inline(' '.join(para))}</p>")
    return "\n".join(out)


def page(path: str):
    """(content type, body) for a /docs path, or None"""
    src = PAGES.get(path)
    if not src:
        return None
    with open(src, encoding="utf-8") as f:
        md = f.read()
    if path.endswith(".md"):
        return "text/markdown; charset=utf-8", md
    title = "Echo assistant: API reference" if src == API else "Echo assistant: a guide for AI agents"
    nav = ('<nav><a href="/docs">Guide</a> · <a href="/docs/api">API reference</a> · '
           f'<a href="{"/docs/api.md" if src == API else "/docs.md"}">Markdown</a> · <a href="/">Dashboard</a></nav>')
    return "text/html; charset=utf-8", (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
        f'initial-scale=1"><title>{html.escape(title)}</title><link rel="stylesheet" href="/docs.css"></head>'
        f'<body><main>{nav}{render(md)}</main></body></html>')
