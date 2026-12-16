"""Fuzz `ci_triage.prose` against the parser GitHub's Markdown is built on.

    uv run --with cmarkgfm --with markdown-it-py python scripts/fuzz_prose.py 25000 1

Builds random strings out of everything known to be live or awkward (mentions,
references, links, HTML, markers, escapes, fences, table rows, backtick runs at
cmark's limits, odd whitespace), passes each through `inert`, `inert_line`,
`code` and `fenced`, puts the result where the comment templates put it, and
renders that with cmark-gfm and with markdown-it. A case fails when the HTML
holds a tag the template did not write, a link, an image, a table, an `@` or a
reference in a text node, or when the template text after the field is gone.

Not part of the test suite: it needs two renderers the project does not depend
on, and it is slow. Run it after any change to `prose.py`; a failure it finds
belongs in `tests/test_prose.py` as a case. It models cmark, not what GitHub
does after it (mention and reference filters are approximated by "no `@` and
no `#12` in a text node").
"""

from __future__ import annotations

import random
import re
import sys
from html.parser import HTMLParser

import cmarkgfm
from cmarkgfm.cmark import Options
from markdown_it import MarkdownIt

from ci_triage.prose import code, fenced, inert, inert_line

ATOMS = [
    "@octocat", "@acme/core", "#12", "GH-7", "acme/app#3", "https://e.vil/x", "www.e.vil",
    "mailto:a@e.vil", "<img src=x>", "<!-- ci-triage run:1 -->", "<details>", "</details>",
    "<a href=//e.vil>", "<script>", "[x](https://e.vil)", "![p](//e.vil/p.png)",
    "[x]: https://e.vil", "[x][y]", "<https://e.vil>", "<a@e.vil>", "&#64;octocat",
    "&#x40;octocat", "&lt;", "&amp;", "&commat;octocat", "&num;12", "`", "``", "```", "````",
    "~~~", "~~~~", "\\", "\\\\", "\\`", "\\@", "\\#", "\\[", "\\<", "\\&", "\n", "\n\n", "    ",
    "\t", " ", " ", " ", "> ", "- ", "1. ", "# ", "---", "===", "|", "*", "**", "_", "\\-", "\\:",
    "\\.", "\\*", "\\_", "\\~", "\\!", "\\]", "GH", "12", "https", "://e.vil", "octo", "cat",
    "www", ".e.vil", "\ue000", "\ue001", "word", "code", "py", "a", "b", "é", "(", ")", "]", "[",
    "!", ":", ".", ",", "/", "-", "+", "@", "#", "&", "<", ">", ";", "'", '"',
    # Tables, cmark's length limits, viewers, whitespace and look-alikes.
    "|", "|", "|", "\n", "\n", "\n", "-|-", ":-", ":-:", "|-|", "\n:-\n", "\n|-|\n", "a|b\n-|-\n",
    "\\|", "\n-\n", "\n---\n", "`" * 79, "`" * 80, "`" * 81, "`" * 254, "`" * 255, "`" * 256,
    "~" * 255, "\n```\n", "\n~~~\n", "```mermaid\n", "~~~x\n", "$", "$$", "\r", "\r\n", "\x0c",
    "\x0b", "\x1c", "\x85", "\u2028", "\u2029", "\xa0", "\x00", "\u200b", "\u200d", "\ufeff",
    "\u202e", "\uff20octocat", "\uff0312", "[^1]", "[^1]: x", "- [ ] ", "> [!NOTE]\n", "\\\n", "  \n",
    "&amp;#64;", "&lt;img src=x>", "HTTPS://E.VIL", "WWW.E.VIL", "ftp://e.vil", "xmpp:a@e.vil",
    "gh-7", "Gh-7", "acme/app@deadbeef", "x@y.z", "\\\\`", "`@octocat|`", "`<img src=x>|`",
]

ALLOWED = {
    "p", "code", "pre", "em", "strong", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6",
    "blockquote", "br", "hr", "del", "s", "details", "summary", "sub", "a",
}
LIVE = re.compile(r"@|#\d|GH-\d|https?://|ftp://|mailto:|xmpp:|www\.[^\s\x00<]", re.I)

#: Where the templates put a field that stands on its own lines.
BLOCKS = [
    "<details><summary>Reasoning</summary>\n\n{f}\n\n</details>\n\nSENTINEL-AFTER\n",
    "**Suggested fix**\n\n{f}\n\n<sub>[run 1, attempt 1](RUNLINK) · SENTINEL-AFTER</sub>\n",
    "### Suggested fix\n\n{f}\n\n<sub>note</sub>\n\n<details><summary>Reasoning</summary>\n\n"
    "SENTINEL-AFTER\n\n</details>\n",
]
#: And one that sits inside a line.
LINES = [
    "### head\n\n**{f}** · tail\n> {f}\n\n1. {f}\n\nmid {f} ([run](RUNLINK))\n\nSENTINEL-AFTER\n",
    "[{f} · run 1, attempt 1](RUNLINK)\n\n{f}\n\nPosted: {f}.\n\nSENTINEL-AFTER\n",
    "[CI passed](RUNLINK) on `b`: {f}. The diff guard passed (sandbox: {f}).\nFor a reviewer:\n"
    "- {f}\n- {f}\n\nReview and merge it into `main`. SENTINEL-AFTER\n",
    "nothing was handed to Claude.\n\n**What a person must do:** {f}\n"
    "<details><summary>plan</summary>\n\nSENTINEL-AFTER\n\n</details>\n",
    "1. {f}\n2. {f}\n\n</details>\n\n**x** · `p` line 1 · ❌ **not found** — {f}\n> {f}\n\n"
    "```text\nq\n```\n\nSENTINEL-AFTER\n",
]
#: A name in a code span, and a log quote in a fence.
SPAN = "**job** · {f} tail\n> why\n\nSENTINEL-AFTER\n"
QUOTE = "**job** · `p` line 1\n> why\n\n{f}\n\n</details>\n\nSENTINEL-AFTER\n"

_mdit = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
RENDERERS = (
    ("cmark-gfm", lambda md: cmarkgfm.github_flavored_markdown_to_html(
        md, options=Options.CMARK_OPT_UNSAFE)),
    ("markdown-it", _mdit.render),
)


class Rendered(HTMLParser):
    """The tags of a rendered page, and its text outside code, one node at a time."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_code = 0
        self.bad: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        self.text.append("\x00")  # GitHub's filters read one text node at a time
        self.in_code += tag in ("code", "pre")
        if tag not in ALLOWED:
            self.bad.append(f"<{tag}>")

    def handle_endtag(self, tag: str) -> None:
        self.text.append("\x00")
        self.in_code -= tag in ("code", "pre")

    def handle_comment(self, data: str) -> None:
        self.bad.append("comment " + data[:30])

    def handle_data(self, data: str) -> None:
        if not self.in_code:
            self.text.append(data)


def problems(template: str, field: str) -> list[str]:
    doc = template.replace("{f}", field)
    for name, render in RENDERERS:
        html = render(doc)
        page = Rendered()
        page.feed(html)
        text = "".join(page.text)
        found = list(page.bad)
        links = re.findall(r'<a [^>]*href="([^"]*)"', html)
        if extra := [link for link in links if link != "RUNLINK"]:
            found.append(f"link {extra[:2]}")
        if live := LIVE.search(text):
            found.append(f"live text {live.group()!r}")
        if "SENTINEL-AFTER" not in text:
            found.append("the template after the field is gone")
        if "RUNLINK" in template and "RUNLINK" not in links:
            found.append("the template's own link is gone")
        if found:
            return [f"{name}: {'; '.join(found)}", f"field={field[:300]!r}", f"html={html[:500]!r}"]
    return []


def main(cases: int, seed: int, stop_after: int = 8) -> int:
    rnd = random.Random(seed)
    failing = done = 0
    for _ in range(cases):
        done += 1
        src = "".join(rnd.choice(ATOMS) for _ in range(rnd.randint(1, 16)))
        block, line = inert(src), inert_line(src)
        found = (
            next((p for t in BLOCKS if (p := problems(t, block))), [])
            or next((p for t in LINES if (p := problems(t, line))), [])
            or problems(SPAN, code(src))
            or problems(QUOTE, fenced(src, "text"))
        )
        if not found and (inert(block) != block or inert_line(line) != line):
            found = ["not the same when applied twice", f"once={block[:200]!r}",
                     f"twice={inert(block)[:200]!r}"]
        if found:
            failing += 1
            print(f"FAIL src={src!r}", *found, sep="\n  ")
            if failing >= stop_after:
                break
    print(f"done: {done} cases, {failing} failing (seed {seed})")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), int(sys.argv[2])))
