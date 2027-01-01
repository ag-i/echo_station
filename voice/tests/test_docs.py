#!/usr/bin/env python3
"""The agents' guide at /docs (dashboard/docs.py): the guide and API.md as pages and as Markdown, every bit of text
escaped, links kept safe.  Run: .venv/bin/python tests/test_docs.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dashboard import docs

ctype, page = docs.page("/docs")
assert ctype.startswith("text/html") and "<h1" in page and "a guide for AI agents" in page
assert "<table>" in page and "<pre><code>" in page and "/netplay" in page and 'href="/docs/api"' in page
ctype, md = docs.page("/docs.md")
assert ctype.startswith("text/markdown") and md.startswith("# Echo assistant")
ctype, api = docs.page("/docs/api")
assert "Music bridge" in api and "<table>" in api
assert docs.page("/docs/../../etc/passwd") is None and docs.page("/docs/x") is None
print("ok   /docs, /docs.md and /docs/api: the guide and the reference, as pages and as Markdown")

out = docs.render('# T <b>\n\nsay `<script>` and **"x" & y** [a](javascript:alert(1)) [b](API.md)\n\n'
                  '| a | b \\| c |\n|---|---|\n| <i> | `x` |\n\n```\n<raw>\n```\n- one\n  two\n')
assert "<b>" not in out and "<script>" not in out and "<i>" not in out and "<raw>" not in out, out
assert "&lt;script&gt;" in out and 'href="#"' in out and 'href="/docs/api"' in out and "<li>one two</li>" in out
assert "<td>b | c</td>" not in out and "<th>b | c</th>" in out
print("ok   text is escaped, javascript: links are dropped, API.md links stay in /docs")
print("PASS")
