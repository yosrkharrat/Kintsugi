"""Model-written text, made inert before it reaches GitHub.

Every assertion is about what GitHub would act on: a mention notifies, a
cross-reference leaves a backlink in another repository, a link or an image
takes a reader somewhere, raw HTML can forge a marker. Text the model wrote
after reading a stranger's log may carry any of them.
"""

from __future__ import annotations

import re

import pytest

from ci_triage.prose import code, fenced, inert, inert_line


def _outside_code(text: str) -> str:
    """`text` with every code span and fenced block removed: what GitHub
    reads as prose. Fences first, then spans of any delimiter length."""
    text = re.sub(r"(?ms)^(`{3,})[^\n]*\n.*?^\1[ \t]*$", "", text)
    return re.sub(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", "", text)


def test_a_mention_becomes_code():
    out = inert_line("ping @octocat and @acme/core, or mail me@example.com")
    assert "`@octocat`" in out and "`@acme/core`" in out and "`me@example.com`" in out
    assert "@" not in _outside_code(out)


def test_a_cross_reference_becomes_code():
    out = inert_line("see #12, GH-34 and acme/app#56")
    assert "`#12`" in out and "`GH-34`" in out and "`acme/app#56`" in out
    assert "#" not in _outside_code(out) and "GH-" not in _outside_code(out)


def test_a_bare_url_becomes_code():
    out = inert_line("read https://e.vil/a?b=1, www.e.vil and mailto:x@e.vil.")
    assert "`https://e.vil/a?b=1`" in out and "`www.e.vil`" in out and "`mailto:x@e.vil`" in out
    assert "e.vil" not in _outside_code(out)


def test_a_token_is_found_inside_a_longer_one():
    # `www.` alone is a link to the host "www", and text ending in a bare `@`
    # is no address but may still hold a link or a reference.
    assert inert_line("www. and 12www.") == "`www`. and 12`www`."
    assert inert_line("x.www.e.vil@. GH-7@-") == "x.`www.e.vil` `@`. `GH-7` `@`-"


def test_emphasis_cannot_split_a_token():
    # Inside bold, cmark-gfm renders `@**octocat**` as the text "@octocat".
    assert inert_line("@**octocat** and a lone @ too") == "`@**octocat**` and a lone `@` too"
    assert inert_line("#**12** G*H*-_3_ acme/app#~~4~~") == "`#**12`** `G*H*-_3`_ `acme/app#~~4`~~"


def test_a_link_and_an_image_do_not_render():
    out = inert_line("[click](https://e.vil) ![pixel](https://e.vil/a.png)")
    assert out == r"\[click\](`https://e.vil`) !\[pixel\](`https://e.vil/a.png`)"


def test_html_and_a_forged_marker_are_escaped():
    out = inert_line("<img src=x> <!-- ci-triage run:1 --> a<b")
    assert "<" not in out
    assert "&lt;img src=x>" in out and "&lt;!-- ci-triage run:1 -->" in out


def test_an_entity_cannot_spell_what_was_escaped():
    # `&#64;octocat` would otherwise reach GitHub's mention filter as "@octocat".
    out = inert_line("&#64;octocat &#35;12 &lt;b&gt; R&D")
    assert out == "&amp;`#64`;octocat &amp;`#35`;12 &lt;b&amp;gt; R&amp;D"


def test_code_the_model_wrote_is_left_alone():
    assert inert_line("`pip install -e .` failed on `List<int>`") == "`pip install -e .` failed on `List<int>`"
    assert inert_line("ran ``a `b` c`` twice") == "ran ``a `b` c`` twice"
    # Inside a span GitHub links nothing, so nothing is rewritten there.
    assert inert_line("`@octocat #12 <b> [x](y)`") == "`@octocat #12 <b> [x](y)`"


def test_a_lone_backtick_is_escaped():
    assert inert_line("a ` b") == r"a \` b"
    # Three with no partner would open a fence and swallow the rest of the comment.
    assert inert_line("``` and then @octocat") == r"\`\`\` and then `@octocat`"
    assert inert_line("~~~ tilde fence") == r"\~\~\~ tilde fence"


def test_a_backslash_cannot_disarm_the_escaping():
    # `\@octocat` renders as "@octocat" and still mentions; the backslash goes.
    assert inert_line(r"\@octocat") == "`@octocat`"
    assert inert_line(r"\#12") == "`#12`"
    # A backslash right before a span we open would escape its first backtick.
    assert inert_line("\\https://e.vil") == "\\\\`https://e.vil`"
    # `\\` is one literal backslash, so what follows it is not escaped.
    assert inert_line(r"\\[x](y)") == r"\\\[x\](y)"
    # Already escaped stays inert.
    assert inert_line(r"\[x\] and \` and \<b>") == r"\[x\] and \` and &lt;b>"
    # An escape cannot hide a token from the rules: GitHub reads the rendered text.
    assert inert_line(r"GH\-12 x\@y.z https\://e.vil www\.e.vil") == "`GH-12` `x@y.z` `https://e.vil` `www.e.vil`"
    # A field never ends on a live backslash: template text follows it.
    assert inert_line("ends with \\") == "ends with \\\\"


def test_one_line_stays_one_line():
    assert inert_line("first\n\n## heading\n```\ncode") == r"first ## heading \`\`\` code"


def test_a_fenced_block_is_kept_and_cannot_be_escaped_from():
    text = "Run this:\n```python\nprint('@octocat <b> #12')\n```\nthen ping @octocat"
    out = inert(text)
    assert "```python\nprint('@octocat <b> #12')\n```" in out
    assert out.endswith("then ping `@octocat`")


def test_an_open_fence_is_closed():
    out = inert("before\n```\ncode with @octocat\nand no end")
    assert out == "before\n```\ncode with @octocat\nand no end\n```"
    assert inert("~~~sh\nls\n") == "```sh\nls\n```"


def test_a_fence_is_longer_than_any_backticks_inside_it():
    out = inert("~~~\n```\n@octocat\n```\n~~~\nafter #12")
    assert out == "````\n```\n@octocat\n```\n````\nafter `#12`"


def test_a_span_does_not_cross_a_line_in_a_block():
    # Kept to one line so GitHub cannot read the opening run as a fence.
    assert inert("a `b\nc` d") == "a \\`b\nc\\` d"


def test_a_fence_info_string_carries_nothing():
    assert inert("```py <img src=x> @octocat\nx\n```").splitlines()[0] == "```py"


def test_no_table_can_form():
    # GFM cuts a table row into cells before it reads code spans, so a span
    # holding `|` is cut in two and both halves become prose. Without a
    # delimiter row there is no table.
    assert inert("x\n:-\n`<img src=x> @octocat|`").splitlines()[1] == ":\\-"
    table = "| step | what ran |\n|---|---|\n| lint | `grep -r @octocat . | wc -l` |"
    assert inert(table).splitlines()[1] == "|---|--\\-|"
    assert inert("> a|b\n> -|-\n> 1|2").splitlines()[1] == "> -|\\-"
    assert inert("- a|b\n  :-|-:\n").splitlines()[1] == "  :-|\\-:"
    # Only spaces and tabs make a line blank to Markdown: a no-break space or
    # a form feed above the row is a header.
    for header in ("\xa0", "x\n\x0c", "x\n \u2028"):
        assert inert(f"{header}\n:-\n`@octocat|`").splitlines()[-2] == ":\\-"
    # Any whitespace may trail the row, not only spaces and tabs.
    assert inert("b\n------\t\x0b").split("\n")[1] == "-----\\-\t\x0b"
    assert inert("b\n:-\x0c").split("\n")[1] == ":\\-\x0c"
    # A rule between paragraphs has no header above it, and stays a rule.
    assert inert("a\n\n---\n\nb") == "a\n\n---\n\nb"


def _longest_run(text: str) -> int:
    return max((len(r) for r in re.findall("`+", text)), default=0)


def test_a_span_never_needs_a_delimiter_github_will_not_read():
    # cmark stops reading a code span's delimiter at 80 backticks: a longer one
    # is literal text, and what it wrapped is prose.
    assert _longest_run(code("`" * 80 + "<img src=x> @octocat")) <= 32
    out = inert_line("https://e.vil/?" + "\\`" * 80)
    assert _longest_run(out) <= 32 and "e.vil" not in _outside_code(out)
    out = inert_line("` " + "`" * 80 + " <img src=x> @octocat `")
    assert _longest_run(out) <= 32 and "@" not in _outside_code(out)


def test_a_fence_never_needs_a_length_github_will_not_read():
    # cmark counts a fence up to 255: a line of 255 backticks closes any longer one.
    ticks, tildes = "`" * 255, "~" * 255
    assert fenced("plain") == "```\nplain\n```"
    assert fenced("a ``` b", "text") == "````text\na ``` b\n````"
    # Tildes close only a tilde fence, so the quote is kept exactly.
    assert fenced(ticks + "\n<img src=x>", "text") == f"~~~text\n{ticks}\n<img src=x>\n~~~"
    # Both too long to outrun: the backticks are cut down.
    both = fenced(f"{ticks}\n{tildes}")
    assert both == "`" * 32 + "\n" + "`" * 31 + f"\n{tildes}\n" + "`" * 32
    assert inert(f"~~~\n{ticks}\n<img src=x> @octocat\n~~~") == f"~~~\n{ticks}\n<img src=x> @octocat\n~~~"


def test_a_fence_cannot_ask_for_a_viewer():
    # GitHub renders these in an embedded viewer, and some of them follow links.
    for viewer in ("mermaid", "Math", "geojson", "topojson", "stl"):
        assert inert(f"```{viewer}\nx\n```") == "```\nx\n```"
    assert inert("```python\nx\n```") == "```python\nx\n```"


def test_a_bare_www_at_the_end_is_code():
    # The template's full stop after it would make `www.` a link.
    assert inert_line("every job passed, see www") == "every job passed, see `www`"
    # cmark links `www.` after a space, `*`, `_`, `~` or `(`, and after nothing else.
    assert inert_line("see _www") == "see _`www`" and inert_line("see (www") == "see (`www`"
    assert inert_line("awww") == "awww"


def test_characters_that_reorder_the_line_are_dropped():
    assert inert_line("job \u202e gnp.x \u2066 a \u200f") == "job gnp.x a"


def test_every_line_ending_is_a_line_ending():
    assert inert("a\r\nb\rc") == "a\nb\nc"
    assert inert("\r\nfoo\r\n\r\n") == "foo"


def test_markdown_that_does_nothing_is_kept():
    text = "1. **edit `src/cart.py`**: round _down_, not up\n- `tests/test_cart.py::test_total`"
    assert inert(text) == text


CASES = [
    "ping @octocat and @acme/core",
    "see #12, GH-34 and acme/app#56",
    "[click](https://e.vil) ![p](https://e.vil/a.png)",
    "<img src=x> <!-- ci-triage run:1 -->",
    "&#64;octocat R&D &lt;b&gt;",
    "`pip install -e .` and ``a `b` c``",
    "a ` b ``` c ~~~ d",
    r"\@octocat \#12 \https://e.vil \\[x](y) trailing \\",
    "before\n```\ncode with @octocat\nand no end",
    "~~~\n```\n@octocat\n```\n~~~\nafter #12",
    "x`y https://e.vil/`a`",
    r"GH\-12 x\@y.z \*a\* \~\~\~ C:\Users\me",
    "@acme/core/acme/app#3 GH-7#12GH-7.",
    "\ue000 \ue001",
    "x\n:-\n`<img src=x> @octocat|`",
    "| a | b |\n|---|---|\n| `c | d` | e |",
    "` " + "`" * 80 + " <img src=x> @octocat `",
    "~~~\n" + "`" * 255 + "\n@octocat\n" + "~" * 255 + "\n~~~",
    "\x0cfoo",
    "\rfoo\r\n\r\n",
    "```mermaid\nx",
    "see www",
]


@pytest.mark.parametrize("text", CASES)
def test_inert_twice_is_inert_once(text):
    once = inert(text)
    assert inert(once) == once
    line = inert_line(text)
    assert inert_line(line) == line


def test_code_wraps_anything_in_one_span():
    assert code("2_build (ubuntu-22.04).txt") == "`2_build (ubuntu-22.04).txt`"
    assert code("a`b") == "``a`b``"
    assert code("`edge`") == "`` `edge` ``"
    assert code("two\nlines") == "`two lines`"
    assert code("") == "` `"
