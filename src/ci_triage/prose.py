"""Model-written text, made inert before it is posted on GitHub.

A log quote reaches a comment inside a code fence, where GitHub renders
nothing. The sentences around it do not: the summary, the reasoning, each
citation's `why`, a plan's steps. The model writes those after reading a log,
and on a pull request from a fork the log, the job names and the diff are
written by a stranger. Posted as they come, a sentence can carry things GitHub
acts on:

* `@name` notifies a person, `@org/team` a whole team;
* `#12` and `owner/repo#12` leave a backlink on another issue, possibly in
  someone else's repository;
* a link or an image takes a reader, or their browser, somewhere;
* raw HTML can hide text, and `<!-- ci-triage run:N -->` is the marker the
  service finds its own comments by.

The citation check does not cover this. It proves a quote is in the log, and
says nothing about the prose beside it.

`inert` and `inert_line` return the same text with none of that left live.
Everything GitHub would act on is either escaped or moved into a code span,
where it is shown and not followed. Formatting that does nothing (bold, lists,
headings) is left alone.

How it stays true to what GitHub parses
---------------------------------------

The risk in escaping Markdown is a difference of opinion: this code decides a
stretch is code and leaves it raw, and GitHub decides it is prose. So nothing
is left raw on this code's reading alone. A line is first read the way
Markdown reads it (code spans, backslash escapes), then written out again from
nothing: each code span and fenced block with delimiters chosen here, longer
than any backtick run inside it, and every other backtick, backslash and `~~~`
escaped. The only code regions GitHub can find in the result are the ones
written here, and the only backslashes are the escapes written here.

`tests/test_prose.py` holds the cases. They came from two rounds of fuzzing
against cmark-gfm, the parser GitHub's is built on, and from an independent
review that broke the first version three ways: a table row cutting a code
span at `|`, and cmark's limits on how long a delimiter (80) and a fence (255)
may be. The last 375,000 random hostile strings rendered with no live mention,
reference, link or tag. What GitHub does after cmark (its mention and
reference filters, its diagram viewers) is reasoned about here, not tested: no
test posts to GitHub.
"""

from __future__ import annotations

import re

#: Stand-ins, while a line is being worked on, for a backtick and a backslash
#: that are plain characters and not syntax. Private-use code points, removed
#: from the input first, so nothing in it can pose as one.
_TICK, _SLASH = "\ue000", "\ue001"

#: Markdown's own syntax for "this is code" and "this character is literal".
_SYNTAX = re.compile(r"\\([!-/:-@\[-`{-~])?|`+")

#: What GitHub acts on in prose, leftmost first.
#:
#: GitHub looks for mentions and references in the rendered text, and emphasis
#: markers can render to nothing: inside bold, `@**name**` comes out as the
#: text "@name". So no `@` is ever left outside a code span, with or without a
#: name after it, and a reference is matched through any `*`, `_` or `~`
#: standing between its characters.
_LIVE = re.compile(
    r"""
      (?P<url>(?i:https?://|ftp://|mailto:|xmpp:)\S+|(?i:www\.)\S*)
    | (?P<at>(?:(?<![\w.+/-])[\w.+/-]+)?@[\w.+/*~-]*)     # mention, team, email
    | (?P<ref>(?:(?<![\w.-])[\w.-]+/[\w.-]+)?\#[*_~]*\d+|(?i:G[*_~]*H[*_~]*-[*_~]*\d+))
    | (?P<lt><)
    | (?P<amp>&(?!(?:amp|lt);))
    | (?P<bracket>[\[\]])
    | (?P<tildes>~{3,})
    | (?P<tick>\ue000)
    | (?P<slash>\ue001)
    """,
    re.VERBOSE,
)

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_INFO = re.compile(r"[\w+.-]*")
_TICKS = re.compile(r"`+")
_TILDES = re.compile(r"~+")

#: Fence languages GitHub hands to an embedded viewer instead of showing as
#: code. A diagram or a formula can carry links of its own.
_VIEWERS = frozenset({"mermaid", "math", "geojson", "topojson", "stl"})

#: A table's delimiter row, once any `>` and indentation are off: `-|-`,
#: `:-`, `|---|:-:|`. GFM cuts a table's rows into cells at every `|` before
#: it reads code spans, so in a table a span holding a pipe is cut in two and
#: both halves are prose again. Without this row there is no table.
_DELIMITER_ROW = re.compile(r"^[>\s]*(?=[^-]*-)[|:\- \t]+$")

#: The longest backtick run this module writes. cmark, which GitHub's parser
#: is built on, stops reading a code span's delimiter at 80 backticks and a
#: fence at 255: past those, what was wrapped is prose again.
MAX_RUN = 32

#: Characters that change the direction text is drawn in, so a line can read
#: as something other than what it says.
_BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _longest(pattern: re.Pattern[str], text: str) -> int:
    return max((len(run) for run in pattern.findall(text)), default=0)


def _cap_ticks(text: str) -> str:
    """`text` with no backtick run that a delimiter of `MAX_RUN` could not wrap."""
    return _TICKS.sub(lambda m: m.group()[: MAX_RUN - 1], text)


def code(text: str) -> str:
    """`text` as one code span, whatever it contains.

    For a name that is shown as code but was not written here: a log path the
    model cited, a file a plan names. A backtick in it cannot close the span,
    because the delimiter is longer than any run inside.
    """
    text = _cap_ticks(re.sub(r"[\r\n]+", " ", text))
    if not text:
        return "` `"
    ticks = "`" * (_longest(_TICKS, text) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def fenced(text: str, info: str = "") -> str:
    """`text` as one fenced block, whatever it contains.

    The fence is longer than any backtick run in `text`. When that would take
    more backticks than GitHub reads as a fence, tildes are used instead, which
    only a line of tildes can close; `text` is shown exactly either way. Only
    when both run too long are the backticks cut down.
    """
    if _longest(_TICKS, text) < MAX_RUN:
        fence = "`" * max(3, _longest(_TICKS, text) + 1)
    elif _longest(_TILDES, text) < MAX_RUN:
        fence = "~" * max(3, _longest(_TILDES, text) + 1)
    else:
        text, fence = _cap_ticks(text), "`" * MAX_RUN
    return f"{fence}{info}\n{text}\n{fence}"


def _read(line: str) -> list[tuple[bool, str]]:
    """One line as Markdown reads it: code spans, and between them the text
    with its backslash escapes resolved.

    The escapes have to go first. GitHub finds mentions, references and bare
    links in the text *after* Markdown has rendered it, so `GH\\-12` and
    `x\\@y.z` are live although no pattern matches them as written. Resolved,
    they are matched like any other, and whatever must stay literal is escaped
    again on the way out.
    """
    parts: list[tuple[bool, str]] = []
    text: list[str] = []
    pos = 0
    while (m := _SYNTAX.search(line, pos)) is not None:
        text.append(line[pos : m.start()])
        tok = m.group()
        pos = m.end()
        if tok.startswith("\\"):
            escaped = m.group(1)
            text.append(_TICK if escaped == "`" else _SLASH if escaped in ("\\", None) else escaped)
            continue
        # A span closes on the next run of the same length. Only on this line:
        # a span GitHub would carry across lines is treated as two stray runs,
        # so its opening run can never be read as a fence.
        close = re.compile(rf"(?<!`)`{{{len(tok)}}}(?!`)").search(line, pos)
        if close is None:
            text.append(_TICK * len(tok))
        else:
            parts += [(False, "".join(text)), (True, line[pos : close.start()])]
            text = []
            pos = close.end()
    text.append(line[pos:])
    parts.append((False, "".join(text)))
    return parts


def _clean(text: str) -> str:
    """`text` without the stand-ins, should it hold any, and without the
    characters that reorder a line."""
    return _BIDI.sub("", text.replace(_TICK, "").replace(_SLASH, ""))


def _plain(text: str) -> str:
    return text.replace(_TICK, "`").replace(_SLASH, "\\")


def _prose(line: str) -> str:
    """One line with nothing live in it."""
    out: list[str] = []
    after_span = False

    def span(text: str) -> None:
        nonlocal after_span
        # Two spans back to back share their backticks: `a` then ``b`c`` reads
        # as one span "a```b" and leaves "c" outside. A space keeps them two.
        if after_span:
            out.append(" ")
        out.append(code(_plain(text)))
        after_span = True

    def say(text: str) -> None:
        nonlocal after_span
        if text:
            out.append(text)
            after_span = False

    def scan(text: str) -> None:
        pos = 0
        while (m := _LIVE.search(text, pos)) is not None:
            say(text[pos : m.start()])
            kind, tok = m.lastgroup, m.group()
            pos = m.end()
            if kind == "url":
                url = tok.rstrip(".,;:!?)]}'\"") or tok
                pos = m.start() + len(url)
                span(url)
            elif kind == "at":
                at = tok.rstrip("./+-")
                pos = m.start() + len(at)
                if at.endswith("@"):
                    # Nothing after the `@`: no address, and no mention yet.
                    # What stands before it is read again on its own, since it
                    # may hold a link or a reference.
                    scan(at[:-1])
                    span("@")
                else:
                    span(at)
            elif kind == "ref":
                span(tok)
            elif kind == "lt":
                say("&lt;")
            elif kind == "amp":
                # `&#64;name` would render as "@name". `&amp;` and `&lt;` are
                # the two entities written here, and they pass.
                say("&amp;")
            elif kind == "bracket":
                say("\\" + tok)
            elif kind == "tildes":  # three or more open a fence
                say("\\~" * len(tok))
            elif kind == "tick":
                say("\\`")
            else:
                say("\\\\")
        say(text[pos:])

    for is_code, text in _read(line):
        if is_code:
            span(text)
        else:
            scan(text)
    return "".join(out)


#: A field that ends in a bare `www`, where a link could start. The template
#: often writes a full stop straight after a field, and `www.` is a link.
_WWW_AT_END = re.compile(r"(?<![\w`])(?i:www)$")


def _seal(text: str) -> str:
    return _WWW_AT_END.sub(lambda m: code(m.group()), text)


def inert_line(text: str) -> str:
    """`text` on one line, with nothing in it that GitHub acts on.

    For a field placed inside a line of the template, or meant to be one: a
    summary, a citation's `why`, a job name, a list item. Line breaks become
    spaces, so the field cannot open a block that runs on past it.
    """
    return _seal(_prose(" ".join(_clean(text).split())))


def inert(text: str) -> str:
    """`text`, with nothing in it that GitHub acts on.

    For a field that stands on its own lines: reasoning, a suggested fix, a
    rendered plan. Fenced blocks are kept, each rewritten with a fence longer
    than any backtick run inside it, and one left open is closed, so the field
    cannot swallow what follows it. No table can form: see `_DELIMITER_ROW`.
    """
    lines = re.sub(r"\r\n?", "\n", _clean(text)).split("\n")
    while lines and not lines[0].strip(" \t"):
        lines.pop(0)
    while lines and not lines[-1].strip(" \t"):
        lines.pop()
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = _FENCE.match(lines[i])
        opens = m is not None and not (m.group(1)[0] == "`" and "`" in m.group(2))
        if not opens or m is None:
            line = _prose(lines[i])
            # A delimiter row needs a header on the line above it. Escaping
            # one hyphen leaves the line reading the same and makes it text.
            # Only spaces and tabs make that line blank, as Markdown counts it.
            if out and out[-1].strip(" \t") and _DELIMITER_ROW.match(line):
                cut = line.rindex("-")
                line = f"{line[:cut]}\\{line[cut:]}"
            out.append(line)
            i += 1
            continue
        char, length = m.group(1)[0], len(m.group(1))
        closes = re.compile(rf"^ {{0,3}}{re.escape(char)}{{{length},}}\s*$")
        info = _INFO.match(m.group(2).strip())
        body: list[str] = []
        i += 1
        while i < len(lines) and not closes.match(lines[i]):
            body.append(lines[i])
            i += 1
        i += 1  # the closing fence, when there was one
        language = info.group() if info else ""
        out.append(fenced("\n".join(body), "" if language.lower() in _VIEWERS else language))
    return _seal("\n".join(out))
