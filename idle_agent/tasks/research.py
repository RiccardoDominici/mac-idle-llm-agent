"""Type "research": answer a question using the web, into RESEARCH.md, with the sources used.

Check (deterministic):
1. RESEARCH.md exists in the working copy;
2. first non-empty line is a Markdown title (`# …`);
3. the answer (everything outside the sources section) is WORDS_MIN–WORDS_MAX words long;
4. there is a section whose heading is exactly `## Sources` (or the Italian `## Fonti`; the last one,
   if several) with at least SOURCES_MIN distinct http(s) URLs;
5. every URL of that section is syntactically valid: http or https, a public host name with a
   dot (no localhost, no IP address: our probe runs outside the sandbox on URLs the model chose),
   a valid port, no credentials;
6. the first URLS_PROBED_MAX URLs are probed (HEAD, then GET if HEAD is refused, body never read, no redirect
   followed, URL_TIMEOUT_S seconds each, wall clock): a URL that answers 400 or more fails the
   check. Deviation from a literal "< 400", on purpose: the codes in UNVERIFIABLE (401, 403,
   429 and every 5xx) are what sites answer to robots or when in trouble, they do not prove the
   page does not exist, so they count as "not verifiable" and do not fail. No answer at all
   (no network, DNS error, timeout) never fails the check.

The check cannot tell whether the answer is right, only that it has the shape of a sourced answer
and that the sources exist.
"""
from __future__ import annotations

import ipaddress
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from idle_agent.tasks.base import RULES, TaskHandler, register
from idle_agent.tasks.words import word_count
from idle_agent.execution.workcopy import WorkCopy
from idle_agent.model import Task, State, TaskType

OUTPUT_FILE = "RESEARCH.md"
WORDS_MIN, WORDS_MAX = 150, 2500
SOURCES_MIN = 2
URLS_PROBED_MAX = 5
URL_TIMEOUT_S = 10
UNVERIFIABLE = {401, 403, 429}        # plus every 5xx: see the module docstring
SOURCES_HEADING = re.compile(r"^(#{2,6})\s+(?:Sources|Fonti)\s*:?\s*#*\s*$", re.MULTILINE | re.IGNORECASE)
URL = re.compile(r"https?://[^\s<>\[\]\"'`|]+", re.IGNORECASE)
HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$")
USER_AGENT = "Mozilla/5.0 (compatible; mac-idle-llm-agent; source check)"


def split_sources(text: str) -> tuple[str, str | None]:
    """(answer without the sources section, sources section or None if there is none).
    The section goes from its heading to the next heading of the same or a higher level."""
    found = list(SOURCES_HEADING.finditer(text))
    if not found:
        return text, None
    m = found[-1]                              # the heading is exactly "Sources": "## Sources of energy" is not it
    following = re.compile(rf"^#{{1,{len(m.group(1))}}}\s+\S", re.MULTILINE).search(text, m.end())
    end = following.start() if following else len(text)
    return text[:m.start()] + text[end:], text[m.end():end]


def url_in(text: str) -> list[str]:
    """URLs in order of appearance, without duplicates (same URL apart from case of the host,
    fragment and final slash). Closing punctuation and unbalanced ')' are not part of the URL."""
    seen: dict[str, str] = {}
    for u in URL.findall(text):
        while u and (u[-1] in ".,;:!?*_" or (u[-1] == ")" and u.count(")") > u.count("("))):
            u = u[:-1]
        try:
            s = urlsplit(u)
            key = f"{s.scheme.lower()}://{s.netloc.lower()}{s.path.rstrip('/')}?{s.query}"
        except ValueError:
            key = u
        seen.setdefault(key, u)
    return list(seen.values())


def valid_url(u: str) -> bool:
    try:
        s = urlsplit(u)
        s.port                                   # raises ValueError on a bad port
    except ValueError:
        return False
    host = (s.hostname or "").rstrip(".")
    if s.scheme.lower() not in ("http", "https") or s.username or s.password:
        return False
    try:
        ipaddress.ip_address(host)
        return False                             # no IP literals: local services are not sources
    except ValueError:
        pass
    return bool(HOST.match(host)) and not host.endswith((".local", ".localhost", ".internal"))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):         # a 3xx is an answer: do not go where it points
        return None


def _ask(u: str, method: str) -> int | None:
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(u, method=method, headers={"User-Agent": USER_AGENT}),
                       timeout=URL_TIMEOUT_S) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:                            # DNS, refused, TLS, timeout, odd URL: no answer
        return None


def http_status(u: str, limit_s: float = URL_TIMEOUT_S) -> int | None:
    """HTTP status of the URL, None if there is no answer within limit_s seconds in all
    (the thread makes the limit hold for DNS too, which urlopen's timeout does not cover)."""
    outcome: list[int | None] = [None]

    def worker() -> None:
        code = _ask(u, "HEAD")
        if code is not None and code >= 400:     # some servers refuse HEAD, even with a 404
            code = _ask(u, "GET") or code
        outcome[0] = code

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(limit_s)
    return outcome[0]


def unverifiable(code: int) -> bool:
    return code in UNVERIFIABLE or code >= 500


class Research(TaskHandler):
    type = TaskType.RESEARCH
    final_state_ok = State.DONE
    file_output = OUTPUT_FILE

    def problems(self, c: Task) -> str:
        if word_count(c.instructions) < 3:
            return "the instructions do not contain the question to answer"
        return ""

    def prompt(self, c: Task, work: Path, output_language: str = "English") -> str:
        return f"""Task: {c.title}

Answer this question by searching the web (with bash you can use curl to read pages):
===
{c.instructions.strip()}
===

Write the answer in the file {OUTPUT_FILE} in the current folder, in this format:
- first line: a Markdown title starting with "# ";
- then the answer, between {WORDS_MIN + 50} and 800 words (never more than {WORDS_MAX}), clear and concrete;
- at the bottom a section that starts with the line "## Sources" (keep this heading as it is, in
  English) and contains a list, one line per source starting with "- ", with the full address
  (https://…) of the pages you REALLY read and used: at least {SOURCES_MIN} different addresses.
Write the result in {output_language}.
Specific rules:
- The addresses are checked one by one: an invented address, or one that answers
  "page not found", makes the task fail. Copy the exact address of the page you read.
- Do not invent: if the pages are not enough to answer, write what is missing.
- Do not send data to any site: read only.

{RULES}
"""

    def check(self, c: Task, work: Path, workcopy: WorkCopy) -> tuple[bool, str]:
        f = Path(work) / OUTPUT_FILE
        if not f.is_file():
            return False, f"the file {OUTPUT_FILE} was not created"
        text = f.read_text(errors="replace")
        lines = [r for r in text.splitlines() if r.strip()]
        if not lines or not re.match(r"#{1,3}\s+\S", lines[0]):
            return False, "the title is missing: the first line must start with '# '"
        answer, sources = split_sources(text)
        n = word_count(answer)
        if n < WORDS_MIN:
            return False, f"answer too short: {n} words (sources excluded), minimum {WORDS_MIN}"
        if n > WORDS_MAX:
            return False, f"answer too long: {n} words (sources excluded), maximum {WORDS_MAX}"
        if sources is None:
            return False, "the '## Sources' section is missing"
        urls = url_in(sources)
        if len(urls) < SOURCES_MIN:
            return False, f"the Sources section has {len(urls)} distinct http(s) URLs, at least {SOURCES_MIN} are needed"
        invalid = [u for u in urls if not valid_url(u)]
        if invalid:
            return False, "invalid URLs in the sources: " + ", ".join(invalid[:5])[:300]
        responses = {u: http_status(u) for u in urls[:URLS_PROBED_MAX]}
        broken = [f"{u} (HTTP {k})" for u, k in responses.items() if k is not None and k >= 400 and not unverifiable(k)]
        if broken:
            return False, "sources that do not exist: " + ", ".join(broken)[:400]
        verified = sum(1 for k in responses.values() if k is not None and k < 400)
        return True, (f"Answer of {n} words with {len(urls)} sources; "
                      f"{verified} of {len(responses)} URLs probed respond"
                      + ("" if verified == len(responses) else " (the others cannot be verified: no network or access denied)") + ".")


register(Research())
