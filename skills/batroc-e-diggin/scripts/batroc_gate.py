#!/usr/bin/env python3
"""
batroc_gate.py — Core Spine deterministic gate & Isolated Breadth Miner for BATROC E-Diggin.

Zero external dependencies (Python 3 stdlib only).

Subcommands:
  mine <query> [--max-per-source 3] [--timeout 7] [--exact-only] [--json]
      Isolated parallel pre-miner (0 LLM tokens): queries 30 JSON endpoints (17 Blogspots, 6 WordPress.com REST v1.1,
      5 self-hosted WordPress, Archive.org Audio, NTS Radio API v2). Fast targeted cross-check — not a substitute
      for niche/gospel/45s DBs. Each source is error-isolated, returns excerpts, and tags [EXACT] vs [LOOSE].

  site-dig <blog_url> [--query "<term>"] [--tag "<label>"] [--full] [--max 10] [--json]
      Ad-hoc domino digger for any discovered Blogspot, WordPress, or RSS/Atom blog.

  nts-neighbors <artist/track or NTS episode URL> [--window 2] [--max-episodes 3] [--json]
      Pull ±N neighboring tracks played immediately before/after a target record on NTS Radio episodes.

  taste add <discogs_id_or_url> <hit|skip> "<note>" | taste show
      Lightweight TSV producer taste memory.

  audit <crate.md|crate.json> [--seen seen_masters.txt] [--max-have 499] [--min-year 1970] [--max-year 1989]
      Offline Core Spine gate: enforces era window (1970-1989 original release OR 1970-1989 recording
      for archival/lost-tape releases), Have < threshold, Master/Release ID dedup,
      audio-link coverage, and single-country echo-chamber concentration (>70%).

  check-audio <crate.md|crate.json> [--strict] [--all]
      Live YouTube oEmbed + Archive.org/Bandcamp check on qualified crate sections (pass --all to include
      non-qualified sections): verifies HTTP 200 and matches YouTube title against record title.

  playlist <crate.md|crate.json> [--all] [--batch-size 50]
      Build 1-click anonymous YouTube watch_videos queue URL(s) for hardware/vinyl auditioning (SP-404/MPC).

  yt-channel <channel_url_or_UC_id> [--max 15] [--json]
      Pull latest uploads from an underground YouTube ripper channel via public Atom feed (0 API key).

  export-seen <crate.md|crate.json> [--out seen_masters.txt] [--max-have 499] [--min-year 1970] [--max-year 1989]
      Appends gate-passing Discogs Master/Release IDs (m123 / r456) to a cross-session dedup ledger.

  discogs <master|release|artist> <id>
      Official Discogs API v2 lookup (requires DISCOGS_TOKEN env var; 60 req/min).
      Note: /masters/{id} does not expose deduplicated Master Have; main_release_have is a lower bound.

  self-test
      Offline Red/Green TDD regression suite verifying Core Spine rules, relevance tagging & miner isolation.
"""

import argparse
import concurrent.futures
import html
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
import xml.etree.ElementTree as ET

USER_AGENT = os.environ.get(
    "BATROC_USER_AGENT",
    "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)",
).strip()
DISCOGS_API = "https://api.discogs.com"

RE_DISCOGS_URL = re.compile(r"https?://(?:www\.)?discogs\.com/(?:[a-z]{2}/)?(master|release)/(\d+)")
RE_YT_URL = re.compile(r"https?://(?:(?:www|m|music)\.)?(?:youtube\.com/(?:watch\?(?:[^)\s\"'>]*&)?v=|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})")
RE_ALT_AUDIO_URL = re.compile(r"https?://(?:[\w.-]+\.)?(?:archive\.org/(?:details|embed)/[^\s)\]>\"\']+|bandcamp\.com/(?:album|track)/[^\s)\]>\"\']+)", re.IGNORECASE)
RE_ALT_AUDIO_URL = re.compile(RE_ALT_AUDIO_URL.pattern.replace(
    r"archive\.org/(?:details|embed)/[^\s)\]>\"\']+", r"archive\.org/(?:details|embed)/(?:[^\s()\[\]<>\"]|\([^\s()]*\))+(?<!')"), re.IGNORECASE)
RE_LIST_ITEM = re.compile(r"^(?:[*+-]|\d+\.)\s+")
RE_SUB_ITEM = re.compile(r"^\s+(?:[*+-]|\d+\.)\s+")
_SEP = r"[.,'\u2019\u00a0\u2007\u2009\u202f ]"  # thousands separators
_GAP = r"[.,'\u2019_\u00a0\u2007\u2009\u202f \t]+"  # anything that may sit inside one written number
# digit groups join only as a thousands form (1-3 digits, then groups of exactly 3); "48, 2 LP" stops at 48
_NUM = rf"(?:[0-9]{{1,3}}(?:{_GAP}[0-9]{{3}}(?![0-9]))+|[0-9]+(?:[.,][0-9]+)?)(?:\s?(?:[kK](?![^\W\d_])|(?i:thousand|nghìn|ngàn)\b))?"
_NUM_END = rf"(?![0-9/]|[.,'\u2019_][0-9]|{_GAP}[0-9]{{3}}(?![0-9]))"  # never backtrack to part of a number
RE_HAVE = re.compile(rf"(?<!/)\bHave:\s*({_NUM}){_NUM_END}", re.IGNORECASE)  # never Want/Have
RE_HAVE_CELL = re.compile(rf"\**\s*({_NUM})\s*(?:\([^)]*\))?\s*\**")
# record metadata (colon required; prose like "Master Have 356" is commentary), used to detect dropped record lines
RE_HAVE_CLAIM = re.compile(rf"(?<!/)\bHave\**:\**\s*[~<>≈≤]?\s*({_NUM}){_NUM_END}", re.IGNORECASE)
# any Have mention, used to check a highlight line against its table row
RE_HAVE_LOOSE = re.compile(rf"(?<!/)\b(?:(?:Have|HAVE)\b\s*:?|have:)\s*[~<>≈≤]?\s*({_NUM}){_NUM_END}")
RE_YEAR = re.compile(r"\b(19[5-9]\d|20[0-2]\d)\b")
RE_REC_STRIP = re.compile(r"\(?\s*(?:rec\.?|thu|recorded)\s*19[5-9]\d\s*\)?", re.IGNORECASE)
RE_REC_YEAR = re.compile(r"(?:rec\.?|thu|recorded)\s*(19[5-9]\d)", re.IGNORECASE)

RE_REC_LINE = re.compile(r"^(?:[*+-]\s+)?(?:\*\*[^*]+:\*\*\s*)?(?:`|(?:rec\.|rec\b|recorded)\s*:?\s*19)", re.IGNORECASE)


def _parse_have(tok: str) -> int | None:
    """'1 200' / '1.200' / '1,200' -> 1200, '2k' / '2 thousand' -> 2000; anything ambiguous -> None (HAVE-MISSING)."""
    t = tok.strip()
    k = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s?(?:k|thousand|nghìn|ngàn)", t, re.IGNORECASE)
    if k:
        return round(float(k.group(1).replace(",", ".")) * 1000)
    ok = re.fullmatch(rf"\d+|\d{{1,3}}({_SEP})\d{{3}}(?:\1\d{{3}})*", t)  # one separator style, groups of 3
    return int(re.sub(r"\D", "", t)) if ok else None


def _meta_rec_year(line: str, cells=(), year_col=None) -> int | None:
    """rec. year from the record's metadata only (backtick block, metadata parenthetical, year-like table cell)."""
    segs = [b for i, b in enumerate(re.findall(r"`([^`]+)`", line)) if i == 0 or "·" in b or RE_HAVE.search(b)]
    if not segs:
        segs = [g for g in re.findall(r"\((?:[^()]|\([^()]*\))*\)", line) if "·" in g or RE_HAVE.search(g)]
    # "`...` · [links]) (rec. 1979)": a bare rec. tag right after the metadata, with only links in between
    segs += re.findall(r"`[^`]*`(?:\s*\)|\s*·\s*\[[^\]]*\]\([^)]*\))*\s*(\((?:rec\.?|recorded)\s*19\d\d\))", line, re.IGNORECASE)
    for i, c in enumerate(cells):
        c = c.strip("*` ")
        if i == year_col or re.match(r"\(?\s*(?:rec\b|recorded|thu\s*19|19\d\d|20\d\d)", c, re.IGNORECASE):
            segs.append(c)
    for seg in segs:
        m = RE_REC_YEAR.search(seg)
        if m:
            return int(m.group(1))
    return None


AUDIO_MATCH_STOPWORDS = {
    "the", "and", "you", "for", "are", "her", "his", "not", "but", "with", "from",
    "that", "this", "all", "one", "two", "out", "now", "our", "who", "why", "how",
    "del", "los", "las", "les", "des", "une", "con", "por", "para", "vol", "part",
    "feat", "featuring", "band", "group", "orchestra", "trio", "quartet", "quintet",
    "soul", "funk", "jazz", "love", "music", "records", "mix", "edit", "version",
}


def _pick_discogs_ref(text: str) -> tuple[str | None, str | None]:
    """Return (type, id) from text, always preferring 'master' over 'release' when both appear (45s pairing)."""
    matches = RE_DISCOGS_URL.findall(text or "")
    if not matches:
        return None, None
    for kind, did in matches:
        if kind == "master":
            return kind, did
    return matches[0][0], matches[0][1]


def _extract_year_from_meta(meta: str):
    cleaned = RE_REC_STRIP.sub("", meta)
    parts = [p.strip() for p in re.split(r"[·|]", cleaned) if p.strip()]
    for part in parts:
        m_exact = re.fullmatch(r"(19[5-9]\d|20[0-2]\d)", part)
        if m_exact:
            return int(m_exact.group(1))
    first = parts[0] if parts else cleaned
    m = RE_YEAR.search(first)
    return int(m.group(1)) if m else None


def _release_year(line: str):
    """Release year = standalone year segment in backtick block (`YYYY · Country · Have: N` or
    `Label 2000 | YYYY · Country · Have: N`), falling back to first year in first segment or
    metadata parenthetical `(YYYY · ... · Have: N)` if backticks were omitted.
    Ignores years in titles/notes and strips any `(rec. YYYY)` part."""
    bt = re.search(r"`([^`]+)`", line)
    if bt:
        return _extract_year_from_meta(bt.group(1))
    for pm in re.finditer(r"\(([^)]+)\)", line):
        seg = pm.group(1)
        if "·" in seg or "|" in seg or RE_HAVE.search(seg):
            y = _extract_year_from_meta(seg)
            if y is not None:
                return y
    return None


# 30 JSON endpoints (live-tested; wpcom uses &fields=title,excerpt,URL and wp uses &_fields=title,excerpt,link to prevent IncompleteRead)
MINER_SOURCES = [
    ("blogger", "diskoryxeion", "https://diskoryxeion.blogspot.com"),
    ("blogger", "cabezademoog", "https://cabezademoog.blogspot.com"),
    ("blogger", "polish-jazz", "https://polish-jazz.blogspot.com"),
    ("blogger", "rytmipiosenka", "http://rytmipiosenka.blogspot.com"),
    ("blogger", "yugovinyl", "http://yugovinyl.blogspot.com"),
    ("blogger", "aussiefunk", "https://aussiefunk.blogspot.com"),
    ("blogger", "femalesoulgrooves", "https://insearchoffemalesoulgrooves.blogspot.com"),
    ("blogger", "malesoulgrooves", "https://insearchofmalesoulgrooves.blogspot.com"),
    ("blogger", "sweeeeetsoul", "https://sweeeeetsoul.blogspot.com"),
    ("blogger", "redkelly", "https://redkelly.blogspot.com"),
    ("blogger", "stepfatherofsoul", "https://stepfatherofsoul.blogspot.com"),
    ("blogger", "homeofthegroove", "https://homeofthegroove.blogspot.com"),
    ("blogger", "jazzprofiles", "https://jazzprofiles.blogspot.com"),
    ("blogger", "blissout", "http://blissout.blogspot.com"),
    ("blogger", "jazznyt", "http://jazznyt.blogspot.com"),
    ("blogger", "pqrrecords", "https://pqrrecords.blogspot.com"),
    ("blogger", "unencumbered", "https://unencumberedmusicreviews.blogspot.com"),
    ("wpcom", "allerlei2013", "allerlei2013riffmaster.wordpress.com"),
    ("wpcom", "londonjazzcollector", "londonjazzcollector.wordpress.com"),
    ("wpcom", "eldiabolik", "eldiabolik.wordpress.com"),
    ("wpcom", "gangstersoulharmony", "gangstersoulharmony.wordpress.com"),
    ("wpcom", "groovenutrecords", "groovenutrecords.wordpress.com"),
    ("wpcom", "modernsoul", "modernsoul.wordpress.com"),
    ("wp", "funky16corners", "https://funky16corners.com"),
    ("wp", "upptamm", "https://upptamm.com"),
    ("wp", "psychedelicbabymag", "https://www.psychedelicbabymag.com"),
    ("wp", "dustandgrooves", "https://dustandgrooves.com"),
    ("wp", "jazzrocksoul", "https://jazzrocksoul.com"),
    ("archive", "archive.org", "https://archive.org"),
    ("nts", "nts.live", "https://www.nts.live"),
]


def _clean_title(line: str) -> str:
    s = RE_LIST_ITEM.sub("", line.strip())
    s = re.sub(r"\s*\(`.*", "", s.strip())
    s = re.sub(r"\*+", "", s).strip()
    return s[:100]


def _fold_unicode(text: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    return s.replace("ı", "i").replace("ς", "σ")


def _norm_title_key(title: str) -> str:
    s = re.sub(r"\s*\(\d{1,3}\)(?=\s*(?:[-–—]|$))", "", title or "")
    s = _fold_unicode(s)
    s = re.sub(r"[^\w]+", " ", s, flags=re.UNICODE).replace("_", " ")
    return re.sub(r"\s+", " ", s).strip()


def _has_word(word: str, hay: str) -> bool:
    """Whole-word match on folded text; CJK has no word spaces, so substring there."""
    if any(ord(c) > 0x2E80 for c in word):
        return word in hay
    edge = r"[0-9a-z\u0370-\u04ff]"
    return bool(re.search(rf"(?<!{edge}){re.escape(word)}(?!{edge})", hay))


def _generic_uploader(yt_author: str) -> bool:
    """Auto-generated channels such as "Release - Topic" name no artist."""
    return re.sub(r"\s*-\s*topic$", "", (yt_author or "").strip().lower()) in ("release", "various artists", "various", "va")


_VERSION_MARK = re.compile(r"\b(karaoke|live|cover|instrumental|remix|demo|tribute|acapella|a cappella|sped up|slowed|nightcore|(?:part|pt\.?)\s*\d+)\b", re.IGNORECASE)
GENERIC_ONE_WORD_TITLES = AUDIO_MATCH_STOPWORDS | {"go", "home", "time", "life", "you", "yes", "dream", "peace", "joy", "intro", "interlude", "outro", "theme", "together"}


def _other_version(record_title: str, yt_title: str) -> bool:
    """A bracketed Karaoke/Live/Cover/... marker on the video that the record does not carry."""
    norm = lambda found: {re.sub(r"\W", "", m).lower() for m in found}
    # both halves of a song, or a picture of the sleeve, are not another version
    whole = r"\b(?:part|pt\.?)\s*\d+\s*(?:&|and|\+|,|-|/)\s*(?:(?:part|pt\.?)\s*)?\d+|\b(?:front|back|sleeve|album|lp)\s+cover\b|\bcover\s+(?:art|scan)\b"
    video = norm(m for g in re.findall(r"[(\[]([^()\[\]]*)[)\]]", yt_title) for m in _VERSION_MARK.findall(re.sub(whole, " ", g, flags=re.IGNORECASE)))
    return bool(video - norm(_VERSION_MARK.findall(record_title)))


def _title_only_match(title: str, yt_title: str) -> str:
    """Generic uploader only: exact title (or one "A / B" side), ignoring "(...)" suffixes and a leading "I ".
    Returns the matched key, "" if none."""
    bare = lambda t: _norm_title_key(re.sub(r"(?:\s*[(\[][^()\[\]]*[)\]])+\s*$", "", t))
    yt = bare(yt_title)
    return next((k for k in map(bare, [title, *re.split(r"\s+/\s+", title)]) if k and yt in (k, f"i {k}")), "")


def _audio_verdict(record_title: str, yt_title: str, yt_author: str = "") -> str:
    """match / mismatch / unverified (a generic one-word title from a generic uploader proves nothing)."""
    if _other_version(record_title, yt_title):
        return "mismatch"
    if _artist_matches_record(record_title, yt_title, yt_author):
        return "match"
    parts = re.split(r"\s+[-–—]\s+", record_title or "", maxsplit=1)
    key = _title_only_match(parts[1], yt_title) if len(parts) == 2 and _generic_uploader(yt_author) else ""
    if not key:
        return "mismatch"
    return "unverified" if key in GENERIC_ONE_WORD_TITLES else "match"


def _audio_matches_record(record_title: str, yt_title: str, yt_author: str = "") -> bool:
    return _audio_verdict(record_title, yt_title, yt_author) == "match"


def _script(text: str) -> str:
    """latin / other / mixed, judged on letters only."""
    latin = {ord(c) < 0x250 or 0x1E00 <= ord(c) < 0x1F00 for c in text if c.isalpha()}
    return "mixed" if len(latin) > 1 else "latin" if True in latin else "other" if latin else "mixed"


def _artist_matches_record(record_title: str, yt_title: str, yt_author: str = "") -> bool:
    """'Artist – Title' records need the artist (track uploads need not carry the album title)."""
    parts = re.split(r"\s+[-–—]\s+", record_title or "", maxsplit=1)
    artist = _norm_title_key(parts[0]) if len(parts) == 2 else ""
    if artist in ("", "various", "various artists", "va", "unknown artist"):
        return _words_match(record_title, yt_title, yt_author)
    # "Симеон ... (Simeon ...)": one name in two scripts, so either one names the artist
    alias = re.fullmatch(r"\s*([^()]+?)\s*\(([^()]+)\)\s*", parts[0])
    if alias and {_script(alias[1]), _script(alias[2])} >= {"latin", "other"} and "mixed" not in (_script(alias[1]), _script(alias[2])):
        if any(_artist_matches_record(f"{name} - {parts[1]}", yt_title, yt_author) for name in alias.groups()):
            return True
    words = [w for w in artist.split() if len(w) >= 3 or any(ord(c) > 0x2E80 for c in w)]
    if not words:  # initials only, e.g. "I.N.D."
        letters = [c for c in artist if c.isalnum()]
        if not letters:
            return False
        text = f"{yt_title} {yt_author}"
        edge = lambda body: r"(?<![^\W_])(?:" + body + r")(?![^\W_])"
        # "M.A." / "MA" name the artist; a plain word such as "Ma" does not
        if (re.search(edge(r"\.?".join(map(re.escape, (c.upper() for c in letters))) + r"\.?"), text)
                or re.search(edge(r"\.".join(map(re.escape, letters)) + r"\."), text, re.IGNORECASE)):
            return True
        # ...or be spelled out as the uploader's name, e.g. "Into New Dimensions - Topic"
        if [w[0] for w in _norm_title_key(re.sub(r"\s*-\s*Topic$", "", yt_author)).split()] == letters:
            return True
        title = _norm_title_key(parts[1])
        hay = f" {_norm_title_key(yt_title)} "
        if len(title.split()) >= 2:
            return f" {title} " in hay  # the full multi-word title
        return bool(title) and f" {title} " in hay and bool(re.search(edge(r"[\W_]*".join(map(re.escape, letters))), _fold_unicode(text)))
    if all(w in AUDIO_MATCH_STOPWORDS for w in words):
        # e.g. "Love": the bare word proves nothing, so require it as the uploader or the "Artist - " prefix
        author = _norm_title_key(re.sub(r"\s*-\s*Topic$", "", yt_author))
        head = re.split(r"\s*[-–—|:]\s+", yt_title, maxsplit=1)
        return author == artist or (len(head) == 2 and _norm_title_key(head[0]) == artist)
    names = re.split(r"(?i)\s*(?:&|/|,|\+|\bfeat\.|\bft\.|\band\b|\bwith\b|\bpresents\b)\s*", re.sub(r"\(\d+\)", "", parts[0]))
    names = [re.sub(r"\b(?:rev|reverend|pastor|evangelist|sister|brother)\b\.?", " ", n, flags=re.IGNORECASE) for n in names]
    return any(_words_match(n, yt_title, yt_author, is_name=True) for n in names if n.strip())


def _words_match(record_title: str, yt_title: str, yt_author: str = "", is_name: bool = False) -> bool:
    rec_f = _fold_unicode(record_title)
    hay = _fold_unicode(f"{yt_title} {yt_author}")
    # Support 1-letter initial + non-stopword surname across Latin/Greek/Cyrillic (e.g. "Κ. Καφάσης" <-> "Κώστας Καφάσης")
    init_dot_re = re.compile(r"(?<!\w)([^\W\d_])\.\s+([^\W\d_]{3,})", flags=re.UNICODE)
    init_opt_re = re.compile(r"(?<!\w)([^\W\d_])\.?\s+([^\W\d_]{3,})", flags=re.UNICODE)
    unmatched_init_surnames = set()
    for init, surname in init_dot_re.findall(rec_f):
        if surname not in AUDIO_MATCH_STOPWORDS:
            if re.search(rf"(?<!\w){re.escape(init)}[^\W\d_]*\.?\s+{re.escape(surname)}(?!\w)", hay, flags=re.UNICODE):
                return True
            unmatched_init_surnames.add(surname)
    for init, surname in init_opt_re.findall(hay):
        if surname not in AUDIO_MATCH_STOPWORDS:
            if re.search(rf"(?<!\w){re.escape(init)}[^\W\d_]*\.?\s+{re.escape(surname)}(?!\w)", rec_f, flags=re.UNICODE):
                return True
    raw_tokens = re.findall(r"[^\W_]+", rec_f, flags=re.UNICODE)
    all_tokens = [t for t in raw_tokens if len(t) >= 3 or (len(t) >= 2 and any(ord(c) > 0x2E80 for c in t))]
    if not all_tokens:
        return False
    # Filter generic stopwords & unmatched dotted-initial surnames so "Κ. Καφάσης" never falls back to lone "Καφάσης"
    non_stop = [t for t in all_tokens if t not in AUDIO_MATCH_STOPWORDS and t not in unmatched_init_surnames]
    if not non_stop:
        phrase = " ".join(all_tokens)
        return (len(all_tokens) >= 2 or (is_name and not unmatched_init_surnames)) and bool(re.search(r"(?<![^\W_])" + r"[\W_]+".join(map(re.escape, all_tokens)) + r"(?![^\W_])", hay))
    # For plain 2-word names with no separator (e.g. "John Brown" vs "James Brown"), require both tokens
    if len(raw_tokens) == 2 and len(non_stop) == 2 and not re.search(r"[-–—:/|]", record_title or ""):
        return all(_has_word(t, hay) for t in non_stop)
    hits = sum(_has_word(t, hay) for t in non_stop)
    need = (len(non_stop) if len(non_stop) <= 2 else len(non_stop) - 1) if is_name else 1
    return hits >= need


def _strip_html(text: str) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", s).strip()


def _tag_relevance(query: str, title: str, excerpt: str) -> str:
    """Distinguish exact phrase/all-token matches from loose body-only matches."""
    q = _fold_unicode(query).strip()
    hay = _fold_unicode(f"{title} {excerpt}")
    if q in hay:
        return "EXACT"
    tokens = [t for t in re.split(r"\s+", q) if len(t) >= 2]
    if tokens and all(t in hay for t in tokens):
        return "EXACT"
    return "LOOSE"


_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from batroc_discovery import (
    MB_API,
    RE_DISCOGS_CANON,
    RE_MBID,
    _canonical_discogs_url,
    _http_get_json,
    _http_post_json,
    _mb_cache_get,
    _mb_cache_set,
    _mb_get_json_cached,
    _mb_resolve_target,
    _mb_traverse_graph,
    _parse_innertube_search,
    _read_json_response,
    _text_from_yt_runs,
    cmd_mb_graph,
    cmd_yt_search,
)

def _mine_one_source(kind: str, name: str, target: str, query: str, limit: int, timeout: float) -> dict:
    """Error-isolated single-source adapter (matklad isolation pattern)."""
    q_enc = urllib.parse.quote(query)
    hits = []
    try:
        if kind == "blogger":
            url = f"{target}/feeds/posts/summary?q={q_enc}&alt=json&max-results={limit}"
            data = _http_get_json(url, timeout=timeout)
            for e in (data.get("feed") or {}).get("entry") or []:
                title = _strip_html((e.get("title") or {}).get("$t", ""))
                body = _strip_html(((e.get("summary") or e.get("content") or {}).get("$t", "")))[:160]
                link = ""
                for l in e.get("link") or []:
                    if l.get("rel") == "alternate":
                        link = l.get("href", "")
                        break
                if title and link:
                    hits.append({
                        "source": name,
                        "match": _tag_relevance(query, title, body),
                        "title": title,
                        "excerpt": body,
                        "url": link,
                    })
        elif kind == "wpcom":
            url = f"https://public-api.wordpress.com/rest/v1.1/sites/{target}/posts/?search={q_enc}&number={limit}&fields=title,excerpt,URL"
            data = _http_get_json(url, timeout=timeout)
            for p in data.get("posts") or []:
                title = _strip_html(p.get("title", ""))
                body = _strip_html(p.get("excerpt", ""))[:160]
                link = p.get("URL", "")
                if title and link:
                    hits.append({
                        "source": name,
                        "match": _tag_relevance(query, title, body),
                        "title": title,
                        "excerpt": body,
                        "url": link,
                    })
        elif kind == "wp":
            url = f"{target}/wp-json/wp/v2/posts?search={q_enc}&per_page={limit}&_fields=title,excerpt,link"
            data = _http_get_json(url, timeout=timeout)
            if isinstance(data, list):
                for p in data:
                    title = _strip_html((p.get("title") or {}).get("rendered", ""))
                    body = _strip_html((p.get("excerpt") or {}).get("rendered", ""))[:160]
                    link = p.get("link", "")
                    if title and link:
                        hits.append({
                            "source": name,
                            "match": _tag_relevance(query, title, body),
                            "title": title,
                            "excerpt": body,
                            "url": link,
                        })
        elif kind == "archive":
            aq = urllib.parse.quote(f'mediatype:audio AND ({query})')
            url = f"https://archive.org/advancedsearch.php?q={aq}&fl[]=identifier,title,creator,year&rows={limit}&output=json"
            data = _http_get_json(url, timeout=timeout)
            for d in ((data.get("response") or {}).get("docs") or []):
                ident = d.get("identifier", "")
                title = str(d.get("title") or ident)
                creator = str(d.get("creator") or "")
                yr = d.get("year")
                label = f"{title} ({yr})" if yr else title
                if ident:
                    hits.append({
                        "source": name,
                        "match": _tag_relevance(query, label, creator),
                        "title": _strip_html(label),
                        "excerpt": _strip_html(creator)[:160],
                        "url": f"https://archive.org/details/{ident}",
                    })
        elif kind == "nts":
            url = f"https://www.nts.live/api/v2/search?q={q_enc}&version=2&limit={limit}"
            data = _http_get_json(url, timeout=timeout)
            for r in (data.get("results") or [])[:limit]:
                art = r.get("article") or {}
                title = _strip_html(r.get("title") or art.get("title") or "")
                body = _strip_html(r.get("local_date") or r.get("item_type") or "")
                path = art.get("path") or ""
                link = f"https://www.nts.live{path}" if path.startswith("/") else path
                if title and link:
                    hits.append({
                        "source": name,
                        "match": _tag_relevance(query, title, body),
                        "title": title,
                        "excerpt": body,
                        "url": link,
                    })
        else:
            return {"source": name, "ok": False, "error": f"unknown kind {kind}", "hits": []}
        return {"source": name, "ok": True, "error": None, "hits": hits[:limit]}
    except Exception as e:
        return {"source": name, "ok": False, "error": f"{type(e).__name__}: {e}", "hits": []}


def _http_get_text(url: str, timeout: float = 8.0) -> str:
    import http.client
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/xml, application/rss+xml, application/atom+xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        try:
            data = r.read(2_000_000)
        except http.client.IncompleteRead as e:
            data = e.partial
            print(f"WARNING: truncated response (IncompleteRead), using partial data: {url}", file=sys.stderr)
        return data.decode("utf-8", errors="ignore")


def _extract_embedded_links(raw_html: str) -> dict:
    txt = html.unescape(raw_html or "")
    discogs = [f"https://www.discogs.com/{k}/{i}" for k, i in dict.fromkeys(RE_DISCOGS_URL.findall(txt))]
    youtube = [f"https://www.youtube.com/watch?v={vid}" for vid in dict.fromkeys(RE_YT_URL.findall(txt))]
    alt = list(dict.fromkeys(RE_ALT_AUDIO_URL.findall(txt)))
    return {"discogs": discogs[:5], "youtube": youtube[:5], "alt_audio": alt[:3]}


def _normalize_origin(raw_url: str) -> tuple[str, str]:
    u = raw_url.strip()
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    host = p.netloc.lower()
    return f"{p.scheme}://{host}", host


def _parse_blogger_feed(data: dict, limit: int, full: bool = False) -> dict:
    feed = data.get("feed") or {}
    blog_title = _strip_html((feed.get("title") or {}).get("$t", ""))
    total = (feed.get("openSearch$totalResults") or {}).get("$t", "")
    feed_tags = [c.get("term", "") for c in (feed.get("category") or []) if c.get("term")]
    posts = []
    for e in (feed.get("entry") or [])[:limit]:
        title = _strip_html((e.get("title") or {}).get("$t", ""))
        link = next((l.get("href", "") for l in (e.get("link") or []) if l.get("rel") == "alternate"), "")
        tags = [c.get("term", "") for c in (e.get("category") or []) if c.get("term")]
        if title and link:
            item = {"title": title, "url": link, "tags": tags[:6]}
            if full:
                raw_body = ((e.get("content") or e.get("summary") or {}).get("$t", ""))
                item["excerpt"] = _strip_html(raw_body)[:320]
                item["links"] = _extract_embedded_links(raw_body)
            posts.append(item)
    return {"blog_title": blog_title, "total": str(total), "top_tags": feed_tags[:20], "posts": posts}


def _parse_rss_atom(xml_text: str, query: str, tag: str, limit: int, full: bool = False) -> dict:
    root = ET.fromstring(xml_text.strip())
    q_fold = _fold_unicode(query) if query.strip() else ""
    t_fold = _fold_unicode(tag) if tag.strip() else ""

    def _lname(el):
        return el.tag.split("}", 1)[-1].lower()

    blog_title = ""
    posts = []
    all_tags = []
    channel = next((c for c in root if _lname(c) == "channel"), root)
    for c in channel:
        if _lname(c) == "title" and not blog_title:
            blog_title = _strip_html(c.text or "")

    entries = [el for el in channel if _lname(el) in ("item", "entry")]
    for el in entries:
        title, link, raw_body = "", "", ""
        tags = []
        for ch in el:
            nm = _lname(ch)
            if nm == "title" and not title:
                title = _strip_html(ch.text or "")
            elif nm == "link":
                href = ch.attrib.get("href") or (ch.text or "").strip()
                if href and (not link or ch.attrib.get("rel", "alternate") == "alternate"):
                    link = href
            elif nm == "category":
                term = (ch.attrib.get("term") or ch.text or "").strip()
                if term:
                    tags.append(term)
                    all_tags.append(term)
            elif nm in ("encoded", "content", "description", "summary"):
                cand = ch.text or ""
                if len(cand) > len(raw_body):
                    raw_body = cand
        if not title or not link:
            continue
        hay = _fold_unicode(f"{title} {' '.join(tags)} {_strip_html(raw_body)[:400]}")
        if q_fold and q_fold not in hay:
            continue
        if t_fold and not any(t_fold in _fold_unicode(tg) for tg in tags):
            continue
        item = {"title": title, "url": link, "tags": tags[:6]}
        if full:
            item["excerpt"] = _strip_html(raw_body)[:320]
            item["links"] = _extract_embedded_links(raw_body)
        posts.append(item)
        if len(posts) >= limit:
            break
    top_tags = [t for t, _ in Counter(all_tags).most_common(15)]
    return {"blog_title": blog_title, "total": str(len(entries)), "top_tags": top_tags, "posts": posts}


def site_dig(url: str, query: str = "", tag: str = "", limit: int = 10, timeout: float = 8.0, full: bool = False, fetcher=None, text_fetcher=None) -> dict:
    """Ad-hoc domino digger for any discovered Blogspot, WordPress, or RSS/Atom blog (Hatena, Note, LiveJournal, etc.)."""
    fetch = fetcher or _http_get_json
    tfetch = text_fetcher or _http_get_text
    origin, host = _normalize_origin(url)
    q_enc = urllib.parse.quote(query.strip()) if query.strip() else ""
    t_enc = urllib.parse.quote(tag.strip()) if tag.strip() else ""

    def _try_blogger():
        mode = "default" if full else "summary"
        base = f"{origin}/feeds/posts/{mode}"
        if t_enc:
            base += f"/-/{t_enc}"
        ep = f"{base}?alt=json&max-results={limit}"
        if q_enc:
            ep += f"&q={q_enc}"
        data = fetch(ep, timeout) if fetcher else fetch(ep, timeout=timeout)
        parsed = _parse_blogger_feed(data, limit, full=full)
        return {"ok": True, "kind": "blogger", "origin": origin, **parsed}

    def _try_wpcom():
        fields = "found,posts(title,URL,tags,content,excerpt)" if full else "found,posts(title,URL,tags)"
        ep = f"https://public-api.wordpress.com/rest/v1.1/sites/{host}/posts/?number={limit}&fields={fields}"
        if q_enc:
            ep += f"&search={q_enc}"
        if t_enc:
            ep += f"&tag={t_enc}"
        data = fetch(ep, timeout) if fetcher else fetch(ep, timeout=timeout)
        posts = []
        for p in (data.get("posts") or [])[:limit]:
            title = _strip_html(p.get("title", ""))
            link = p.get("URL", "")
            tags = list((p.get("tags") or {}).keys())[:6]
            if title and link:
                item = {"title": title, "url": link, "tags": tags}
                if full:
                    raw_body = p.get("content") or p.get("excerpt") or ""
                    item["excerpt"] = _strip_html(raw_body)[:320]
                    item["links"] = _extract_embedded_links(raw_body)
                posts.append(item)
        return {"ok": True, "kind": "wpcom", "origin": origin, "blog_title": host, "total": str(data.get("found", "")), "top_tags": [], "posts": posts}

    def _try_wp():
        tag_id = None
        if t_enc:
            try:
                tep = f"{origin}/wp-json/wp/v2/tags?slug={urllib.parse.quote(tag.strip().lower().replace(' ', '-'))}&_fields=id"
                tag_id = (fetch(tep, timeout) if fetcher else fetch(tep, timeout=timeout))[0]["id"]
            except Exception:
                tag_id = None  # reported by _warn
        term = q_enc or ("" if tag_id else t_enc)
        fields = "title,link,content,excerpt" if full else "title,link"
        ep = f"{origin}/wp-json/wp/v2/posts?per_page={limit}&_fields={fields}"
        if term:
            ep += f"&search={term}"
        if tag_id:
            ep += f"&tags={tag_id}"
        data = fetch(ep, timeout) if fetcher else fetch(ep, timeout=timeout)
        if not isinstance(data, list):
            raise ValueError("not wp-json list")
        posts = []
        for p in data[:limit]:
            title = _strip_html((p.get("title") or {}).get("rendered", ""))
            link = p.get("link", "")
            if title and link:
                item = {"title": title, "url": link, "tags": []}
                if full:
                    raw_body = ((p.get("content") or p.get("excerpt") or {}).get("rendered", ""))
                    item["excerpt"] = _strip_html(raw_body)[:320]
                    item["links"] = _extract_embedded_links(raw_body)
                posts.append(item)
        return {"ok": True, "kind": "wp", "origin": origin, "blog_title": host, "total": "", "top_tags": [], "posts": posts, "tag_applied": bool(tag_id)}

    def _try_rss():
        cands = []
        raw = url.strip()
        if re.search(r"(?:/rss|/feed|/atom|\.xml|\.rss)$", raw, re.I):
            cands.append(raw if re.match(r"^https?://", raw, re.I) else "https://" + raw)
        if "note.com" in host:
            p = urllib.parse.urlsplit(raw if re.match(r"^https?://", raw, re.I) else "https://" + raw)
            seg = [s for s in p.path.split("/") if s]
            if seg:
                cands.append(f"{origin}/{seg[0]}/rss")
        cands.extend([f"{origin}/rss", f"{origin}/feed", f"{origin}/atom.xml", f"{origin}/rss.xml", f"{origin}/data/rss"])
        err = "no rss feed"
        for ep in dict.fromkeys(cands):
            try:
                xml_txt = tfetch(ep, timeout) if text_fetcher else tfetch(ep, timeout=timeout)
                if "<" not in xml_txt or ("<rss" not in xml_txt.lower() and "<feed" not in xml_txt.lower() and "<rdf" not in xml_txt.lower()):
                    continue
                parsed = _parse_rss_atom(xml_txt, query, tag, limit, full=full)
                return {"ok": True, "kind": "rss/atom", "origin": origin, **parsed}
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
        raise RuntimeError(err)

    def _try_single_post():
        full_url = url.strip()
        if not re.match(r"^https?://", full_url, re.I):
            full_url = "https://" + full_url
        raw_html = tfetch(full_url, timeout) if text_fetcher else tfetch(full_url, timeout=timeout)
        if not raw_html or "<" not in raw_html:
            raise ValueError("not html")
        clean_html = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
        og_m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', clean_html, re.I)
        if not og_m:
            og_m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']', clean_html, re.I)
        h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", clean_html, re.I | re.S)
        t_m = re.search(r"<title[^>]*>(.*?)</title>", clean_html, re.I | re.S)
        title = _strip_html(og_m.group(1) if og_m else (h1_m.group(1) if h1_m else (t_m.group(1) if t_m else "")))
        if not title:
            raise ValueError("no title found")
        body_m = re.search(r"<body[^>]*>(.*)</body>", clean_html, re.I | re.S)
        body_html = body_m.group(1) if body_m else clean_html
        item = {"title": title, "url": full_url, "tags": []}
        if full:
            main = re.sub(r"<(nav|header|footer|aside|form)\b[^>]*>.*?</\1>", " ", body_html, flags=re.I | re.S)
            box = re.search(r'<(?:div|section)[^>]+class=["\'][^"\']*(?<![\w-])(?:entry-content|post-content|post-body|entry-body|entry)(?![\w-])[^"\']*["\'][^>]*>', main, re.I)
            art = re.search(r"<(article|main)\b[^>]*>(.*?)</\1>", main, re.I | re.S)
            item["excerpt"] = _strip_html(main[box.end():] if box else art.group(2) if art else main)[:320]
            item["links"] = _extract_embedded_links(body_html)
        return {"ok": True, "kind": "post", "origin": origin, "blog_title": host, "total": "1", "top_tags": [], "posts": [item]}

    if "blogspot." in host:
        order = [_try_blogger, _try_rss]
    elif "wordpress.com" in host:
        order = [_try_wpcom, _try_rss]
    elif any(k in host for k in ("hatenablog", "note.com", "livejournal.com", "over-blog", "canalblog", "fc2.com")):
        order = [_try_rss, _try_wp, _try_blogger]
    else:
        order = [_try_wp, _try_blogger, _try_rss]

    raw_u = url.strip()
    parsed_u = urllib.parse.urlsplit(raw_u if re.match(r"^https?://", raw_u, re.I) else "https://" + raw_u)
    path_u = (parsed_u.path or "/").rstrip("/")
    # Only recognised permalink shapes are single posts; any other path (label, category, archive, blog root) lists the feed.
    is_index_or_feed = bool(re.search(r"/(?:index\.[^/]*|feed|rss|atom|[^/]*\.(?:xml|rss))$", path_u, re.I))
    is_post_path = not is_index_or_feed and bool(
        re.search(r"\.html?$", path_u, re.I)
        or re.search(r"/(?:19|20)\d\d/(?:0[1-9]|1[0-2])/(?:\d\d/)?[^/]*[^\d/][^/]*$", path_u)
        or re.search(r"^/entry/.", path_u)
        or ("note.com" in host and re.search(r"^/[^/]+/n/[^/]+$", path_u))
    )
    if is_post_path and not q_enc and not t_enc:
        order = [_try_single_post] + order

    segs = [x for x in path_u.split("/") if x]
    quiet = (not segs or bool(re.search(r"/(?:feed|rss|atom|[^/]*\.(?:xml|rss))$|^/feeds/", path_u, re.I))
             or ("note.com" in host and len(segs) == 1))  # note.com/<user> picks that user's feed
    listing_words = {"category", "tag", "tags", "search", "label", "author", "page", "archive", "archives"}
    ambiguous = bool(not quiet and not is_post_path and not q_enc and not t_enc and "." not in segs[-1]
                     and not listing_words & {x.lower() for x in segs}
                     and not re.fullmatch(r"(?:/(?:19|20)\d\d(?:/\d\d){0,2})", path_u)
                     and (_try_wp in order or _try_wpcom in order))

    def _try_slug():
        slug = urllib.parse.quote(urllib.parse.unquote(segs[-1]))
        if _try_wpcom in order:
            ep = f"https://public-api.wordpress.com/rest/v1.1/sites/{host}/posts/slug:{slug}"
        else:
            ep = f"{origin}/wp-json/wp/v2/posts?slug={slug}&_fields=title,link,content,excerpt"
        data = fetch(ep, timeout) if fetcher else fetch(ep, timeout=timeout)
        p = data[0] if isinstance(data, list) else data
        link = p.get("link") or p.get("URL") or ""
        if urllib.parse.unquote(urllib.parse.urlsplit(link).path).rstrip("/").lower() != urllib.parse.unquote(path_u).lower():
            raise ValueError("slug not found at this path")
        title, body = p.get("title"), p.get("content") or p.get("excerpt") or ""
        title = title.get("rendered", "") if isinstance(title, dict) else title
        body = body.get("rendered", "") if isinstance(body, dict) else body
        item = {"title": _strip_html(title), "url": link, "tags": []}
        if full:
            item["excerpt"] = _strip_html(body)[:320]
            item["links"] = _extract_embedded_links(body)
        return {"ok": True, "kind": "post", "origin": origin, "blog_title": host, "total": "1", "top_tags": [], "posts": [item]}

    if ambiguous:
        order = [_try_slug] + order

    def _warn(res):
        notes = []
        if res["kind"] != "post" and not quiet:
            if is_post_path and not q_enc and not t_enc:
                notes.append(f"could not read the single post at '{path_u}'; listing newest posts instead")
            elif ambiguous:
                notes.append(f"could not resolve '{segs[-1]}' as a single post; path ignored, listing newest posts instead")
            elif re.search(r"/(?:19|20)\d\d(?:/|$)", path_u):
                notes.append(f"date path '{path_u}' ignored: this listing is not filtered by date")
            else:
                notes.append(f"path '{path_u}' ignored: this listing is from the whole site")
        if res["kind"] == "wp" and t_enc and not res.get("tag_applied"):
            notes.append("--tag not applied on WordPress, searched --query only" if q_enc else "--tag used as a text search on WordPress, not a tag filter")
        if notes:
            res["warning"] = "; ".join(notes)
        return res

    last_err = ""
    for fn in order:
        try:
            return _warn(fn())
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
    return {"ok": False, "kind": "unknown", "origin": origin, "error": last_err, "blog_title": host, "total": "", "top_tags": [], "posts": []}


def cmd_site_dig(args) -> int:
    res = site_dig(args.url, query=args.query or "", tag=args.tag or "", limit=args.max, timeout=args.timeout, full=args.full)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if not res["ok"]:
        print(f"SITE-DIG FAILED ({res['origin']}): {res.get('error')}")
        return 1
    tot = f", total={res['total']}" if res.get("total") else ""
    print(f"=== SITE-DIG: {res['blog_title'] or res['origin']} ({res['kind']}{tot}) ===")
    if res.get("warning"):
        print(f"WARNING: {res['warning']}")
    if res.get("top_tags"):
        print("Top tags: " + ", ".join(res["top_tags"][:15]))
    if not res["posts"]:
        print("  (0 matching posts)")
    for p in res["posts"]:
        tag_s = f" [{', '.join(p['tags'])}]" if p.get("tags") else ""
        print(f"  - {p['title']}{tag_s} -> {p['url']}")
        if p.get("excerpt"):
            print(f"      excerpt: {p['excerpt']}")
        links = p.get("links") or {}
        for lk_kind in ("discogs", "youtube", "alt_audio"):
            if links.get(lk_kind):
                print(f"      {lk_kind}: {', '.join(links[lk_kind])}")
    return 0


def nts_neighbors(query_or_url: str, window: int = 2, max_episodes: int = 3, match_term: str = "", timeout: float = 8.0, fetcher=None) -> dict:
    """Pull ±window neighboring tracks played immediately before/after a target record on NTS Radio episodes."""
    fetch = fetcher or _http_get_json
    q = query_or_url.strip()
    target_match = (match_term or ("" if "/episodes/" in q else q)).strip()
    episodes = []

    if "/episodes/" in q:
        p = urllib.parse.urlsplit(q if re.match(r"^https?://", q, re.I) else f"https://www.nts.live{q}")
        episodes.append({"path": p.path.rstrip("/"), "title": p.path.rstrip("/").split("/")[-1], "url": f"https://www.nts.live{p.path.rstrip('/')}"})
    else:
        q_enc = urllib.parse.quote(q)
        search_url = f"https://www.nts.live/api/v2/search?q={q_enc}&version=2&limit={max_episodes * 4}"
        data = fetch(search_url, timeout) if fetcher else fetch(search_url, timeout=timeout)
        seen_ep = set()
        for r in data.get("results") or []:
            art = r.get("article") or {}
            path = (art.get("path") or "").rstrip("/")
            if "/episodes/" in path and path not in seen_ep:
                seen_ep.add(path)
                episodes.append({"path": path, "title": _strip_html(r.get("title") or path), "url": f"https://www.nts.live{path}"})
                if len(episodes) >= max_episodes:
                    break

    tokens = [t for t in re.findall(r"[^\W_]+", _fold_unicode(target_match), flags=re.UNICODE) if len(t) >= 2]
    out_eps = []

    def _one_ep(ep):
        tl_url = f"https://www.nts.live/api/v2{ep['path']}/tracklist"
        tl = fetch(tl_url, timeout) if fetcher else fetch(tl_url, timeout=timeout)
        tracks = []
        for t in tl.get("results") or []:
            art = _strip_html(t.get("artist") or "")
            ttl = _strip_html(t.get("title") or "")
            if art or ttl:
                tracks.append(f"{art} – {ttl}".strip(" –"))
        matches = []
        if tokens:
            for idx, tr in enumerate(tracks):
                hay = _fold_unicode(tr)
                if all(tok in hay for tok in tokens) or (len(tokens) >= 2 and sum(tok in hay for tok in tokens) >= max(2, len(tokens) - 1)):
                    lo = max(0, idx - window)
                    hi = min(len(tracks), idx + window + 1)
                    matches.append({"index": idx, "matched": tr, "neighbors": [{"pos": i - idx, "track": tracks[i]} for i in range(lo, hi)]})
        return {"episode": ep["title"], "url": ep["url"], "total_tracks": len(tracks), "matches": matches, "all_tracks": tracks if not matches else []}

    for ep in episodes:
        try:
            out_eps.append(_one_ep(ep))
        except Exception as e:
            out_eps.append({"episode": ep["title"], "url": ep["url"], "error": f"{type(e).__name__}: {e}", "matches": []})

    return {"ok": True, "query": q, "episodes_checked": len(out_eps), "episodes": out_eps}


def cmd_nts_neighbors(args) -> int:
    res = nts_neighbors(args.target, window=args.window, max_episodes=args.max_episodes, match_term=args.match or "", timeout=args.timeout)
    eps = res["episodes"]
    rc = 1 if eps and all(e.get("error") or not e.get("total_tracks") for e in eps) else 0
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return rc
    print(f"=== NTS NEIGHBORS: '{res['query']}' ({res['episodes_checked']} episodes) ===")
    if not res["episodes"]:
        print("  (0 matching NTS episodes)")
        return 0
    for ep in res["episodes"]:
        print(f"\n[{ep['episode']}] {ep['url']}")
        if ep.get("error"):
            print(f"  ERROR: {ep['error']}")
            continue
        if ep.get("matches"):
            for m in ep["matches"]:
                for nb in m["neighbors"]:
                    mark = ">> [MATCH]" if nb["pos"] == 0 else f"   [{nb['pos']:+d}]   "
                    print(f"  {mark} {nb['track']}")
        elif not ep.get("total_tracks"):
            print("  ERROR: 0 tracks (episode not found or no tracklist)")
        else:
            print(f"  (No exact track match; showing first 8 of {ep['total_tracks']} tracks)")
            for tr in ep.get("all_tracks", [])[:8]:
                print(f"    - {tr}")
    return rc


def _norm_discogs_key(id_or_url: str) -> str:
    s = id_or_url.strip()
    kind, did = _pick_discogs_ref(s)
    if kind and did:
        return ("m" if kind == "master" else "r") + did
    return s.lower()


def taste_add(path: str, id_or_url: str, verdict: str, note: str) -> dict:
    """Append or update a producer taste rating (HIT / SKIP + musical note) in a lightweight TSV log."""
    key = _norm_discogs_key(id_or_url)
    v = verdict.strip().upper()
    if v not in ("HIT", "SKIP"):
        raise ValueError("verdict must be hit or skip")
    clean_note = re.sub(r"[\t\r\n]+", " ", (note or "").strip())
    today = time.strftime("%Y-%m-%d")
    rows = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split("\t")
                if len(parts) >= 3 and parts[1].strip().lower() != key:
                    rows.append(s)
    rows.append(f"{today}\t{key}\t{v}\t{clean_note}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("# date\tdiscogs_id\tverdict\tnote\n")
        for r in rows:
            f.write(r + "\n")
    return {"date": today, "id": key, "verdict": v, "note": clean_note, "total": len(rows)}


def taste_load(path: str, filter_verdict: str = "") -> list[dict]:
    if not os.path.exists(path):
        return []
    fv = filter_verdict.strip().upper()
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split("\t")
            if len(parts) >= 3:
                v = parts[2].strip().upper()
                if fv and v != fv:
                    continue
                out.append({"date": parts[0].strip(), "id": parts[1].strip(), "verdict": v, "note": parts[3].strip() if len(parts) >= 4 else ""})
    return out


def cmd_taste(args) -> int:
    if args.taste_cmd == "add":
        res = taste_add(args.file, args.id, args.verdict, args.note)
        print(f"TASTE SAVED: [{res['verdict']}] {res['id']} — {res['note']} (total={res['total']} in {args.file})")
        return 0
    rows = taste_load(args.file, filter_verdict=args.filter or "")
    print(f"=== PRODUCER TASTE LOG ({len(rows)} entries in {args.file}) ===")
    for r in rows:
        print(f"  [{r['verdict']}] {r['id']} ({r['date']}): {r['note']}")
    return 0


def run_miner(query: str, sources=None, limit: int = 3, timeout: float = 7.0, exact_only: bool = False) -> dict:
    srcs = sources if sources is not None else MINER_SOURCES
    t0 = time.time()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, max(1, len(srcs)))) as ex:
        futs = [ex.submit(_mine_one_source, k, n, t, query, limit, timeout) for (k, n, t) in srcs]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())
    all_hits = [h for r in results for h in r["hits"]]
    if exact_only:
        all_hits = [h for h in all_hits if h["match"] == "EXACT"]
    all_hits.sort(key=lambda h: (0 if h["match"] == "EXACT" else 1, h["source"]))
    ok_cnt = sum(1 for r in results if r["ok"])
    err_list = sorted((r["source"], r["error"]) for r in results if not r["ok"])
    return {
        "query": query,
        "elapsed_s": round(time.time() - t0, 2),
        "sources_ok": ok_cnt,
        "sources_total": len(srcs),
        "errors": err_list,
        "hits": all_hits,
    }


def cmd_mine(args) -> int:
    res = run_miner(args.query, limit=args.max_per_source, timeout=args.timeout, exact_only=args.exact_only)
    rc = 1 if res["sources_total"] and not res["sources_ok"] else 0
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return rc
    exact_cnt = sum(1 for h in res["hits"] if h["match"] == "EXACT")
    print(f"=== BATROC PRE-MINER: '{res['query']}' ({res['sources_ok']}/{res['sources_total']} sources OK, {len(res['hits'])} hits [{exact_cnt} EXACT], {res['elapsed_s']}s) ===")
    for h in res["hits"]:
        ex = f" | {h['excerpt'][:100]}" if h.get("excerpt") else ""
        print(f"  [{h['match']}][{h['source']}] {h['title']} — {h['url']}{ex}")
    if res["errors"]:
        print("\nISOLATED SOURCE ERRORS (skipped cleanly):")
        for src, err in res["errors"]:
            print(f"  [{src}] {err}")
    return rc


def _norm_seen_token(raw_tok: str) -> str:
    t = raw_tok.strip().lower()
    if not t:
        return ""
    m = re.search(r"(?:^|/)(master|release)/(\d+)", t)
    if m:
        return f"{m.group(1)[0]}{m.group(2)}"
    m2 = re.fullmatch(r"([mr])(\d+)", t)
    if m2:
        return f"{m2.group(1)}{m2.group(2)}"
    return t


def load_seen_entries(path: str | None) -> tuple[set[str], dict[str, str]]:
    if not path or not os.path.exists(path):
        return set(), {}
    seen_ids: set[str] = set()
    seen_titles: dict[str, str] = {}
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split("#", 1)
            raw_tok = parts[0].strip().split()[0] if parts[0].strip() else ""
            tok = _norm_seen_token(raw_tok)
            if tok:
                seen_ids.add(tok)
                if len(parts) == 2:
                    tkey = _norm_title_key(re.sub(r"^(?:\s*\[[^\]]*\])+", "", parts[1]))
                    if tkey:
                        seen_titles[tkey] = tok
    return seen_ids, seen_titles


def load_seen_ids(path: str | None) -> set[str]:
    return load_seen_entries(path)[0]


NON_QUALIFIED_HEADING_PREFIXES = (
    "ghi chu", "ngoai nguong", "dinh chinh", "cho xac minh", "muc cho xac minh",
    "dau moi", "duong noi", "bi loai", "da loai", "tham khao", "tong ket",
    "hai seed", "seed dau vao", "seeds",
    "chua xac minh", "muc chua xac minh", "unverified",
    "disqualified", "pending", "next leads", "leads", "excluded",
    "rejected", "out of scope", "references", "sources checked",
)

NON_QUALIFIED_HEADING_CONTAINS = (
    "bi loai", "vuot gate", "cho xac minh", "seed dau vao", "khong dem vao",
)


def _is_non_qualified_heading(line: str) -> bool:
    h = line.lstrip("#").strip()
    h = re.sub(r"^[^\w]+", "", h, flags=re.UNICODE)
    h = re.sub(r"^(?:[0-9]+|[A-Za-z][0-9]*)[.)]\s+", "", h)  # "3. ", "B. ", "C) ", "A1. "
    h = re.sub(r"^[^\w]+", "", h, flags=re.UNICODE)
    folded = _fold_unicode(h).replace("đ", "d")
    if any(folded.startswith(pref) for pref in NON_QUALIFIED_HEADING_PREFIXES):
        return True
    return any(sub in folded for sub in NON_QUALIFIED_HEADING_CONTAINS)


def _is_prose_mention(block: str) -> bool:
    """Under "Bản khác": "**Label:** [Name, 1998](url) ..." with no Have/owner count, no year outside links,
    no "Artist – Title" dash, and every year in the link texts outside 1970-1989."""
    text = re.sub(r"\]\([^)]*\)", "]", RE_LIST_ITEM.sub("", block.strip()))  # keep link texts, drop URLs
    if not re.match(r"\*\*[^*]+:\*\*", text) or re.search(r"\bhave\b|người có|owners?\b|`|\s[-–—]\s", text, re.IGNORECASE):
        return False
    linked = [int(y) for t in re.findall(r"\[[^\]]*\]", text) for y in RE_YEAR.findall(t)]
    return bool(linked) and not any(1970 <= y <= 1989 for y in linked) and not RE_YEAR.search(re.sub(r"\[[^\]]*\]", " ", text))


def _same_record(line: str, row: dict) -> bool:
    """A highlight line agrees with `row`: same title, a shared artist word, and no contradicting year or count."""
    text = RE_LIST_ITEM.sub("", line.strip())
    bold = re.match(r"\*\*(.*?)\*\*", text)
    name = bold.group(1) if bold else re.split(r"\s*(?:\(|\[|`|·|:|\b(?:19|20)\d\d\b)", text)[0]
    split = lambda t: [_norm_title_key(x) for x in re.split(r"\s+[-–—]\s+", t.replace("*", ""), maxsplit=1)]
    mine, theirs = split(name), split(row["title"])
    if len(mine) != len(theirs) or mine[-1] != theirs[-1]:
        return False
    if len(mine) == 2 and not ({w for w in mine[0].split() if len(w) > 2} & set(theirs[0].split()) or mine[0] == theirs[0]):
        return False
    plain = re.sub(r"https?://[^\s)\]]+", " ", text)
    known = (row["year"], row["rec_year"])
    if any(y not in known and not 1970 <= y <= 1989 for y in map(int, RE_YEAR.findall(plain))):
        return False
    if any(int(y) not in known for y in re.findall(r"\(\s*((?:19|20)\d\d)\b", plain)):
        return False
    counts = [m.group(1) for m in RE_HAVE_LOOSE.finditer(plain)]
    counts += re.findall(rf"({_NUM})\s*(?:owners?\b|người|have\b)", plain, re.IGNORECASE)
    return all(_parse_have(c) == row["have"] for c in counts)


def _map_table_columns(headers: list[str]) -> dict:
    cols = {"artist": None, "title": None, "year": None, "country": None, "have": None}
    for i, raw_h in enumerate(headers):
        h = _fold_unicode(raw_h).replace("đ", "d").strip()
        name = re.sub(r"\([^)]*\)|[*`]", "", h).strip()
        if cols["have"] is None and name in ("have", "master have", "standalone have", "discogs have"):
            cols["have"] = i
        elif cols["year"] is None and ("year" in h or h.startswith("nam")):
            cols["year"] = i
        elif cols["country"] is None and any(k in h for k in ("country", "scene", "region", "quoc gia", "vung")):
            cols["country"] = i
        elif cols["artist"] is None and any(k in h for k in ("artist", "nghe si", "ban nhac")):
            cols["artist"] = i
        elif cols["title"] is None and any(k in h for k in ("title", "album", "record", "dia", "track")):
            cols["title"] = i
    return cols


def _is_separator_row(line: str) -> bool:
    s = line.strip()
    if not (s.startswith("|") and s.endswith("|")):
        return False
    cells = [c.strip() for c in s.strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r"[-:\s]+", c or "") for c in cells)


def parse_markdown_crate(path: str, problems: list | None = None, notes: list | None = None) -> list[dict]:
    """Extract qualified record entries from a Producer/Collector Crate Markdown file.
    Record-like lines that yield no record and unclosed code fences are appended to `problems`."""
    with open(path, "r", encoding="utf-8-sig") as f:
        lines = f.readlines()

    entries = []
    current = None
    in_body = False
    excluded_level = None
    variant_level = None  # "Bản khác" sections: prose mentions of other versions are not records
    pending_header = None
    table_cols = None
    claims = []  # (line no, discogs key, stated Have) seen in qualified sections

    def _claim(n, text):
        dtype, did = _pick_discogs_ref(text)
        m = RE_HAVE_CLAIM.search(text)
        if dtype and m:
            claims.append((n, f"{dtype[0]}{did}", _parse_have(m.group(1))))

    in_fence = False
    fence_line = 0
    for idx_line, orig_raw in enumerate(lines):
        if re.match(r"^\s*(?:```|~~~)", orig_raw):
            in_fence = not in_fence
            fence_line = idx_line + 1
            continue
        if in_fence:
            continue
        raw = re.sub(r"^(?:\s*>\s*)+", "", orig_raw)
        line = raw.strip()
        heading = re.match(r"^(#{2,6})\s+", line)
        if heading:
            in_body = True
            pending_header = None
            table_cols = None
            level = len(heading.group(1))
            if excluded_level is None or level <= excluded_level:
                excluded_level = level if _is_non_qualified_heading(line) else None
            if variant_level is None or level <= variant_level:
                title = re.sub(r"^#+\W*(?:\w{1,3}[.)]\s+)?", "", line)
                variant_level = level if _fold_unicode(title).startswith("ban khac") else None
            if excluded_level is None:
                _claim(idx_line + 1, line)
            continue
        if not in_body:
            # before the first "##" nothing is a record: a record-shaped line fails, any other linked line is reported
            if _pick_discogs_ref(line)[1]:
                seed = re.match(r"(?:[*+-]\s+|\d+\.\s+)?\**seed\b", line, re.IGNORECASE)
                if (RE_LIST_ITEM.match(line) or line.startswith("|")) and not seed:
                    if problems is not None:
                        problems.append(f"[RECORD-BEFORE-HEADING] line {idx_line + 1}: move it under a ## section")
                elif notes is not None:
                    notes.append(f"[PREAMBLE-LINK] line {idx_line + 1}: Discogs link above the first ## is not audited")
            continue
        if excluded_level is not None:
            continue
        _claim(idx_line + 1, line)

        if not (line.startswith("|") and line.endswith("|")):
            pending_header = None
            table_cols = None

        if (current and current.get("_variant") and line and not line.startswith("|")
                and not RE_LIST_ITEM.match(line) and not raw.startswith(("  ", "\t"))):
            current["_variant"] += " " + line

        if RE_LIST_ITEM.match(raw):
            if current:
                entries.append(current)
            dtype, did = _pick_discogs_ref(line)
            m_have = RE_HAVE.search(line)
            m_year = _release_year(line)
            m_yt = RE_YT_URL.findall(line)
            m_alt = RE_ALT_AUDIO_URL.findall(line)
            country = "Unknown"
            bt = re.search(r"`([^`]+)`", line)
            if bt:
                parts = [p.strip() for p in bt.group(1).split("·")]
                if len(parts) >= 2 and not parts[1].lower().startswith("have"):
                    country = parts[1].split("/")[0].strip()
            current = {
                "title": _clean_title(line),
                "discogs_type": dtype,
                "discogs_id": did,
                "have": _parse_have(m_have.group(1)) if m_have else None,
                "year": m_year,
                "rec_year": _meta_rec_year(line),
                "_plain": None if bt else line,
                "_variant": line if variant_level else None,
                "country": country,
                "youtube_ids": list(m_yt),
                "audio_urls": list(m_alt),
                "have_is_release": bool(re.search(r"\brelease\s+have\b", line, re.IGNORECASE)),
            }
        elif current and (RE_SUB_ITEM.match(raw) or (line and (raw.startswith(("  ", "\t")) or re.match(r"^\*\*(?:Vì sao hay|Mở|Nghe):", line)))):
            if current.get("_variant"):
                current["_variant"] += " " + line
            dtype, did = _pick_discogs_ref(line)
            m_have = RE_HAVE.search(line)
            if RE_SUB_ITEM.match(raw) and dtype and did and m_have:
                m_year = _release_year(line)
                m_yt = RE_YT_URL.findall(line)
                m_alt = RE_ALT_AUDIO_URL.findall(line)
                entries.append({
                    "title": _clean_title(line),
                    "discogs_type": dtype,
                    "discogs_id": did,
                    "have": _parse_have(m_have.group(1)),
                    "year": m_year,
                    "rec_year": _meta_rec_year(line),
                    "country": current.get("country", "Unknown"),
                    "youtube_ids": list(m_yt),
                    "audio_urls": list(m_alt),
                })
            else:
                current["youtube_ids"].extend(RE_YT_URL.findall(line))
                current.setdefault("audio_urls", []).extend(RE_ALT_AUDIO_URL.findall(line))
                if not current.get("rec_year"):
                    m_rec = RE_REC_YEAR.search(line) if RE_REC_LINE.match(line) else None
                    if m_rec:
                        current["rec_year"] = int(m_rec.group(1))

        elif line.startswith("|") and line.endswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not cells:
                continue
            if all(re.fullmatch(r"[-:\s]+", c or "") for c in cells):
                if pending_header is not None:
                    table_cols = _map_table_columns(pending_header)
                    pending_header = None
                continue
            # Deterministic GFM header detection: a row immediately followed by |---|---| is ALWAYS a table header
            next_line = lines[idx_line + 1] if idx_line + 1 < len(lines) else ""
            if _is_separator_row(next_line):
                pending_header = cells
                continue

            dtype, did = _pick_discogs_ref(line)
            m_have = RE_HAVE.search(line)
            if not dtype and not m_have and not any(RE_YEAR.search(c) for c in cells):
                pending_header = cells
                continue

            have_val = _parse_have(m_have.group(1)) if m_have else None
            if have_val is None and table_cols and table_cols["have"] is not None and table_cols["have"] < len(cells):
                hm = RE_HAVE_CELL.fullmatch(cells[table_cols["have"]])
                if hm:
                    have_val = _parse_have(hm.group(1))

            if not (dtype or have_val is not None):
                continue
            if current:
                entries.append(current)
                current = None

            row_year = _release_year(line)
            if row_year is None and table_cols and table_cols["year"] is not None and table_cols["year"] < len(cells):
                c_clean = RE_REC_STRIP.sub("", cells[table_cols["year"]])
                ym = RE_YEAR.search(c_clean)
                if ym:
                    row_year = int(ym.group(1))
            if row_year is None:
                for c in cells:
                    c_clean = RE_REC_STRIP.sub("", c)
                    ym = RE_YEAR.search(c_clean)
                    if ym and not RE_DISCOGS_URL.search(c):
                        row_year = int(ym.group(1))
                        break

            country = "Unknown"
            if table_cols and table_cols["country"] is not None and table_cols["country"] < len(cells):
                c_val = re.sub(r"\*+", "", cells[table_cols["country"]]).strip()
                if c_val:
                    country = c_val.split("/")[0].strip()

            if table_cols and (table_cols["artist"] is not None or table_cols["title"] is not None):
                a_part = re.sub(r"\*+", "", cells[table_cols["artist"]]).strip() if (table_cols["artist"] is not None and table_cols["artist"] < len(cells)) else ""
                t_part = re.sub(r"\*+", "", cells[table_cols["title"]]).strip() if (table_cols["title"] is not None and table_cols["title"] < len(cells)) else ""
                title_cell = f"{a_part} – {t_part}" if (a_part and t_part) else (a_part or t_part)
            else:
                title_cell = re.sub(r"\*+", "", cells[0]).strip()
                if len(cells) >= 2 and not RE_YEAR.search(cells[1]) and not RE_DISCOGS_URL.search(cells[1]) and not RE_HAVE.search(cells[1]):
                    c2 = re.sub(r"\*+", "", cells[1]).strip()
                    if c2 and c2.lower() not in ("artist", "title", "album"):
                        title_cell = f"{title_cell} – {c2}" if title_cell else c2

            entries.append({
                "title": title_cell[:100],
                "discogs_type": dtype,
                "discogs_id": did,
                "have": have_val,
                "year": row_year,
                "rec_year": _meta_rec_year(line, cells, table_cols["year"] if table_cols else None),
                "_table": True,
                "country": country,
                "youtube_ids": list(RE_YT_URL.findall(line)),
                "audio_urls": list(RE_ALT_AUDIO_URL.findall(line)),
                "have_is_release": bool(re.search(r"\brelease\s+have\b", line, re.IGNORECASE)),
            })

    if current:
        entries.append(current)

    # A list line without a backtick metadata block that agrees with a table row is a highlight, not a new record
    key = lambda e: f"{e['discogs_type'][0]}{e['discogs_id']}" if e.get("discogs_id") else None
    rows = {key(e): e for e in reversed(entries) if (e.get("_table") or not e.get("_plain")) and key(e)}
    out = []
    for e in entries:
        text = e.pop("_plain", None)
        block = e.pop("_variant", None)
        if block and e["have"] is None and _is_prose_mention(block):
            if notes is not None:
                notes.append(f"[PROSE-SKIPPED] not counted as a record: {e['title'][:80]}")
            continue
        row = rows.get(key(e)) if text else None
        if row and _same_record(text, row):
            row["youtube_ids"] += e["youtube_ids"]
            row["audio_urls"] += e.get("audio_urls", [])
            continue
        if e["discogs_id"] or e["have"] is not None:
            out.append(e)
    for e in out:
        e.pop("_table", None)

    if problems is not None:
        if in_fence:
            problems.append(f"[UNCLOSED-FENCE] line {fence_line}: everything after it was skipped")
        for n, k, have in claims:
            if not any(key(e) == k and (have is None or e["have"] in (None, have)) for e in out):
                problems.append(f"[DROPPED-LINE] line {n}: {k} with Have was not read as a record (use a '*' bullet or table row)")
    return out


def parse_markdown_crate_text(text: str) -> list[dict]:
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
        tf.write(text)
        name = tf.name
    try:
        return parse_markdown_crate(name)
    finally:
        os.unlink(name)


def load_crate(path: str, problems: list | None = None, notes: list | None = None) -> list[dict]:
    if path.endswith(".json"):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else data.get("records", [])
    return parse_markdown_crate(path, problems, notes)


def audit_records(records: list[dict], seen: set[str], max_have: int = 499, min_year: int = 1970, max_year: int = 1989, seen_label: str = "seen", min_audio_pct: float = 70.0, seen_titles: dict[str, str] | None = None) -> dict:
    local_ids = set()
    local_titles = {}
    failures = []
    warnings = []
    countries = Counter()
    with_audio = 0
    archival_cnt = 0

    for idx, r in enumerate(records, 1):
        title = r.get("title", f"Record #{idx}")
        dtype = r.get("discogs_type")
        did = str(r.get("discogs_id")) if r.get("discogs_id") else None
        key = f"{dtype[0]}{did}" if (dtype and did) else None
        have = r.get("have")
        year = r.get("year")
        rec_year = r.get("rec_year")
        yt = r.get("youtube_ids") or []
        alt_audio = r.get("audio_urls") or []
        country = r.get("country", "Unknown")
        if country != "Unknown":
            countries[country] += 1

        if yt or alt_audio:
            with_audio += 1
        else:
            warnings.append(f"[NO-AUDIO] {title}")

        rel_ok = year is not None and (min_year <= int(year) <= max_year)
        rec_ok = rec_year is not None and (min_year <= int(rec_year) <= max_year)
        if year is None and rec_year is None:
            failures.append(f"[YEAR-MISSING] {title}: release/recording year required")
        elif not rel_ok and rec_ok:
            archival_cnt += 1
        elif not rel_ok and not rec_ok:
            failures.append(f"[YEAR-FAIL] {title}: {year} outside {min_year}-{max_year} (and no rec. year in range)")

        if have is None:
            failures.append(f"[HAVE-MISSING] {title}")
        elif int(have) > max_have:
            failures.append(f"[HAVE-FAIL] {title}: Have={have} > {max_have}")

        tkey = _norm_title_key(title)
        if tkey:
            if tkey in local_titles and local_titles[tkey] != key:
                failures.append(f"[DUP-TITLE] {title} duplicates '{local_titles[tkey]}' (same artist/title across {key or 'no-id'})")
            else:
                local_titles[tkey] = key
            if seen_titles and tkey in seen_titles and seen_titles[tkey] != key:
                failures.append(f"[DUP-SEEN-TITLE] {title} matches '{seen_titles[tkey]}' in {seen_label} (cross-session m/r dup)")

        if key:
            if key in local_ids:
                failures.append(f"[DUP-LOCAL] {title} ({key})")
            local_ids.add(key)
            if key in seen:
                failures.append(f"[DUP-SEEN] {title} ({key} already in {seen_label})")
        else:
            failures.append(f"[NO-DISCOGS-URL] {title}: Have cannot be checked without a Discogs link")

        if dtype == "master" and r.get("have_is_release"):
            failures.append(f"[RELEASE-HAVE-ON-MASTER] {title} (m{did} cites Release Have instead of Master Have)")
        if dtype == "release":
            warnings.append(f"[STANDALONE-RELEASE] {title} (r{did} — confirm no Master page exists)")

    total = len(records)
    if total == 0:
        failures.append("[EMPTY-CRATE] 0 qualified records parsed from crate")
    audio_pct = (100.0 * with_audio / total) if total else 0.0
    if total and audio_pct < min_audio_pct:
        failures.append(f"[AUDIO-FAIL] {with_audio}/{total} ({audio_pct:.0f}%) records have audio links < {min_audio_pct:.0f}%")
    known_total = sum(countries.values())
    if known_total >= 5 and countries:
        top_country, top_cnt = countries.most_common(1)[0]
        if top_cnt / known_total > 0.70:
            warnings.append(
                f"[ECHO-CHAMBER] {top_cnt}/{known_total} ({100*top_cnt/known_total:.0f}%) from '{top_country}' — trigger Cross-Border Jump!"
            )
    return {
        "total": total,
        "archival_cnt": archival_cnt,
        "with_audio": with_audio,
        "audio_pct": audio_pct,
        "failures": failures,
        "warnings": warnings,
    }


def have_date_logged(text: str) -> bool:
    """True if the crate header (text before the first '##') states a Have check date."""
    head = re.split(r"(?m)^##\s", text, maxsplit=1)[0]
    return bool(re.search(r"\bHave\b", head, re.I) and re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}", head))


def cmd_audit(args) -> int:
    if args.seen and not os.path.exists(args.seen):
        print(f"ERROR: --seen file not found: {args.seen}", file=sys.stderr)
        return 2
    problems: list[str] = []
    notes: list[str] = []
    records = load_crate(args.path, problems, notes)
    seen, seen_titles = load_seen_entries(args.seen)
    res = audit_records(records, seen, args.max_have, args.min_year, args.max_year, args.seen or "seen", args.min_audio_pct, seen_titles=seen_titles)
    res["failures"] += problems
    res["warnings"] += notes

    if getattr(args, "fail_echo", False):
        for w in [w for w in res["warnings"] if w.startswith("[ECHO-CHAMBER]")]:
            res["warnings"].remove(w)
            res["failures"].append(w.replace("[ECHO-CHAMBER]", "[ECHO-CHAMBER-FAIL]", 1))
    if getattr(args, "require_have_date", False):
        try:
            _txt = open(args.path, encoding="utf-8").read()
        except OSError:
            _txt = ""
        if not have_date_logged(_txt):
            res["failures"].append("[HAVE-DATE-MISSING] crate header must state the Have check date (e.g. 'Have đọc trên Discogs ngày 2026-12-15')")
    print(f"=== BATROC GATE AUDIT: {os.path.basename(args.path)} ===")
    print(f"Records: {res['total']} (Archival/Vault: {res['archival_cnt']}) | Audio links: {res['with_audio']}/{res['total']} ({res['audio_pct']:.0f}%) | Hard Failures: {len(res['failures'])} | Warnings: {len(res['warnings'])}")
    if res["failures"]:
        print("\nHARD FAILURES:")
        for f in res["failures"]:
            print("  " + f)
    if res["warnings"]:
        print("\nWARNINGS:")
        for w in res["warnings"]:
            print("  " + w)

    status = "PASS" if not res["failures"] else "FAIL"
    print(f"\nGATE STATUS: {status}")
    return 0 if not res["failures"] else 1


def _fetch(url: str) -> tuple[int, str, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.geturl(), r.read(2_000_000)


def check_alt_audio(url: str, fetch=_fetch) -> str:
    """LIVE / DEAD / UNVERIFIED for an Archive.org or Bandcamp link. Never assumes LIVE."""
    url = url.rstrip(".,;:`·*'")
    try:
        ia = re.search(r"archive\.org/(?:details|embed)/([^/?#]+)(?:/([^?#]+))?", url, re.IGNORECASE)
        if ia:
            _, _, body = fetch(f"https://archive.org/metadata/{ia.group(1)}/files")
            listed = json.loads(body.decode("utf-8", errors="ignore")).get("result") or []
            if not listed or not ia.group(2):
                return "LIVE" if listed else "DEAD"
            names = {f.get("name", "") for f in listed}
            want = {urllib.parse.unquote(ia.group(2)).rstrip("/"), urllib.parse.unquote_plus(ia.group(2)).rstrip("/")}
            if want & names:
                return "LIVE"
            # the link regex stops at ")" or quotes, so a prefix of a real name cannot be judged
            return "UNVERIFIED" if any(n.startswith(w) for n in names for w in want) else "DEAD"
        status, final, _ = fetch(url)
        kind = "/track/" if "/track/" in url else "/album/"
        return "LIVE" if status == 200 and kind in final else "DEAD"
    except urllib.error.HTTPError as e:
        return "DEAD" if e.code in (404, 410) else "UNVERIFIED"
    except Exception:
        return "UNVERIFIED"


def extract_audio_scope(path: str, include_all: bool = False) -> tuple[list[str], list[str], dict[str, list[str]]]:
    """Return (yt_ids, alt_urls, vid_to_records) matching audit's qualified scope unless include_all=True."""
    vid_to_records: dict[str, list[str]] = {}
    qual_yt: set[str] = set()
    qual_alt: set[str] = set()
    for rec in load_crate(path):
        for vid in rec.get("youtube_ids") or []:
            vid_to_records.setdefault(vid, []).append(rec.get("title", ""))
            qual_yt.add(vid)
        for u in rec.get("audio_urls") or []:
            qual_alt.add(u)
    if include_all:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        qual_yt.update(RE_YT_URL.findall(text))
        qual_alt.update(RE_ALT_AUDIO_URL.findall(text))
    return sorted(qual_yt), sorted(qual_alt), vid_to_records


def cmd_check_audio(args) -> int:
    include_all = getattr(args, "all", False)
    yt_ids, alt_urls, vid_to_records = extract_audio_scope(args.path, include_all=include_all)
    scope_lbl = "all sections" if include_all else "qualified sections"
    print(f"=== BATROC AUDIO CHECK ({scope_lbl}): {len(yt_ids)} unique YouTube links ({len(alt_urls)} Archive/Bandcamp links) ===")
    dead = 0
    mismatches = 0
    yt_unverified = 0
    for vid in yt_ids:
        watch_url = f"https://www.youtube.com/watch?v={vid}"
        oembed = f"https://www.youtube.com/oembed?url={urllib.parse.quote(watch_url, safe='')}&format=json"
        req = urllib.request.Request(oembed, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                yt_title = data.get("title", "?")
                yt_author = data.get("author_name", "?")
                expected = vid_to_records.get(vid) or []
                verdicts = {rt: _audio_verdict(rt, yt_title, yt_author) for rt in expected}
                bad = [rt for rt, v in verdicts.items() if v == "mismatch"]
                mismatches += len(bad)
                warn = "".join(f" [AUDIO-MISMATCH vs '{rt}']" for rt in bad)
                state = "LIVE"
                if not bad and "unverified" in verdicts.values():
                    state = "UNVERIFIED"
                    yt_unverified += 1
                    warn = " [one-word generic title from a generic uploader: cannot tell which song]"
                elif not bad and _generic_uploader(yt_author) and not all(_audio_matches_record(rt, yt_title) for rt in expected):
                    warn = " [matched on title only: uploader names no artist]"
                print(f"  [{state}] {vid} | {yt_title} — {yt_author}{warn}")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 408, 429) or e.code >= 500:
                yt_unverified += 1
                why = " (private or embedding disabled: open by hand)" if e.code in (401, 403) else ""
                print(f"  [UNVERIFIED {e.code}] {watch_url}{why}")
            else:
                dead += 1
                print(f"  [DEAD {e.code}] {watch_url}")
        except Exception as e:
            yt_unverified += 1
            print(f"  [UNVERIFIED] {watch_url} ({e})")
        time.sleep(0.15)
    alt_live = 0
    alt_unverified = yt_unverified
    for url in alt_urls:
        state = check_alt_audio(url)
        print(f"  [{state}] {url}")
        alt_live += state == "LIVE"
        alt_unverified += state == "UNVERIFIED"
        dead += state == "DEAD"
    live = len(yt_ids) + len(alt_urls) - dead - alt_unverified
    strict = getattr(args, "strict", False)
    ok = dead == 0 and live > 0 and (not strict or (mismatches == 0 and alt_unverified == 0))
    print(f"\nAUDIO GATE: {'PASS' if ok else 'FAIL'} ({live} live, {dead} dead, {alt_unverified} unverified, {mismatches} YouTube title mismatch warnings)")
    return 0 if ok else 1



def build_playlist_urls(yt_ids: list[str], batch_size: int = 50) -> list[str]:
    """Build 1-click anonymous YouTube watch_videos URLs (max 50 IDs per batch, preserving order & deduping)."""
    uniq = list(dict.fromkeys(v for v in yt_ids if v))
    bs = max(1, min(50, int(batch_size)))
    return [
        "https://www.youtube.com/watch_videos?video_ids=" + ",".join(uniq[i:i + bs])
        for i in range(0, len(uniq), bs)
    ]


def cmd_playlist(args) -> int:
    include_all = getattr(args, "all", False)
    recs = load_crate(args.path)
    ordered_ids: list[str] = []
    for r in recs:
        for vid in r.get("youtube_ids") or []:
            if vid not in ordered_ids:
                ordered_ids.append(vid)
    if include_all:
        with open(args.path, "r", encoding="utf-8") as f:
            for vid in RE_YT_URL.findall(f.read()):
                if vid not in ordered_ids:
                    ordered_ids.append(vid)
    urls = build_playlist_urls(ordered_ids, batch_size=args.batch_size)
    if not urls:
        print("PLAYLIST: 0 YouTube links found.")
        return 1
    print(f"=== BATROC 1-CLICK PLAYLIST ({len(ordered_ids)} tracks, {len(urls)} queue URL(s)) ===")
    for idx, u in enumerate(urls, 1):
        print(f"  [{idx}] {u}")
    return 0


def _parse_yt_atom(xml_text: str, limit: int = 15) -> dict:
    root = ET.fromstring(xml_text.strip())
    def _ln(el):
        return el.tag.split("}", 1)[-1].lower()
    channel_title = ""
    videos = []
    for ch in root:
        nm = _ln(ch)
        if nm == "title" and not channel_title:
            channel_title = _strip_html(ch.text or "")
        elif nm == "entry":
            vid, title, url, pub = "", "", "", ""
            for e in ch:
                en = _ln(e)
                if en == "videoid":
                    vid = (e.text or "").strip()
                elif en == "title" and not title:
                    title = _strip_html(e.text or "")
                elif en == "link" and e.attrib.get("href"):
                    url = e.attrib["href"]
                elif en == "published":
                    pub = (e.text or "")[:10]
            if vid or url:
                videos.append({"id": vid, "title": title, "url": url or f"https://www.youtube.com/watch?v={vid}", "published": pub})
            if len(videos) >= limit:
                break
    return {"channel": channel_title, "videos": videos}


def yt_channel_feed(channel_or_url: str, limit: int = 15, timeout: float = 8.0, text_fetcher=None) -> dict:
    """Pull latest uploads from a YouTube channel or playlist via public Atom feed (0 API key)."""
    tfetch = text_fetcher or _http_get_text
    raw = channel_or_url.strip()
    feed_url = ""
    if "feeds/videos.xml" in raw:
        feed_url = raw
    elif re.fullmatch(r"UC[A-Za-z0-9_-]{22}", raw):
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={raw}"
    elif re.search(r"/channel/(UC[A-Za-z0-9_-]{22})", raw):
        cid = re.search(r"/channel/(UC[A-Za-z0-9_-]{22})", raw).group(1)
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
    elif re.search(r"[?&]list=([A-Za-z0-9_-]+)", raw):
        pid = re.search(r"[?&]list=([A-Za-z0-9_-]+)", raw).group(1)
        feed_url = f"https://www.youtube.com/feeds/videos.xml?playlist_id={pid}"
    else:
        page_url = raw if re.match(r"^https?://", raw, re.I) else f"https://www.youtube.com/{raw.lstrip('/')}"
        try:
            html_txt = tfetch(page_url, timeout) if text_fetcher else tfetch(page_url, timeout=timeout)
            m = re.search(r'"(?:externalId|channelId|browseId)"\s*:\s*"(UC[A-Za-z0-9_-]{22})"', html_txt) or re.search(r"channel_id=(UC[A-Za-z0-9_-]{22})", html_txt)
            if not m:
                return {"ok": False, "error": "Could not resolve UC channel_id from page", "channel": raw, "videos": []}
            feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "channel": raw, "videos": []}
    try:
        xml_txt = tfetch(feed_url, timeout) if text_fetcher else tfetch(feed_url, timeout=timeout)
        parsed = _parse_yt_atom(xml_txt, limit=limit)
        return {"ok": True, "feed_url": feed_url, **parsed}
    except Exception as e:
        return {"ok": False, "feed_url": feed_url, "error": f"{type(e).__name__}: {e}", "channel": raw, "videos": []}


def cmd_yt_channel(args) -> int:
    res = yt_channel_feed(args.channel, limit=args.max, timeout=args.timeout)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if not res["ok"]:
        print(f"YT-CHANNEL FAILED ({args.channel}): {res.get('error')}")
        return 1
    print(f"=== YT-CHANNEL: {res['channel'] or args.channel} ({len(res['videos'])} videos) ===")
    for v in res["videos"]:
        dt = f" [{v['published']}]" if v.get("published") else ""
        print(f"  - {v['title']}{dt} -> {v['url']}")
    vids = [v["id"] for v in res["videos"] if v.get("id")]
    if vids:
        print("\n1-click queue: " + build_playlist_urls(vids)[0])
    return 0


def cmd_export_seen(args) -> int:
    records = load_crate(args.path)
    passing = [r for r in records if not audit_records([r], set(), args.max_have, args.min_year, args.max_year, min_audio_pct=0)["failures"]]
    existing = load_seen_ids(args.out)
    added = 0
    glue = False
    if os.path.exists(args.out) and os.path.getsize(args.out):
        with open(args.out, "rb") as f:
            f.seek(-1, os.SEEK_END)
            glue = f.read() != b"\n"
    with open(args.out, "a", encoding="utf-8") as f:
        if glue:
            f.write("\n")
        for r in passing:
            dtype, did = r.get("discogs_type"), r.get("discogs_id")
            if dtype and did:
                key = f"{dtype[0]}{did}".lower()
                if key not in existing:
                    f.write(f"{key}  # {r.get('title', '')}\n")
                    existing.add(key)
                    added += 1
    print(f"Exported {added} new IDs to {args.out} (total tracked: {len(existing)}; skipped {len(records) - len(passing)} failing the gate)")
    return 0


def discogs_get(path: str, token: str) -> dict:
    url = DISCOGS_API + path
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Authorization": f"Discogs token={token}",
            "Accept": "application/vnd.discogs.v2.discogs+json",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def cmd_discogs(args) -> int:
    token = os.environ.get("DISCOGS_TOKEN", "").strip()
    if not token:
        print("ERROR: DISCOGS_TOKEN environment variable not set.", file=sys.stderr)
        print("Get a free Personal Access Token at https://www.discogs.com/settings/developers", file=sys.stderr)
        print("Or inspect the Discogs Master page live in a browser.", file=sys.stderr)
        return 2

    kind, item_id = args.kind, args.id
    try:
        return _cmd_discogs_inner(kind, item_id, token)
    except urllib.error.HTTPError as e:
        ra = e.headers.get("Retry-After") if e.headers else None
        extra = f" (Retry-After: {ra}s)" if ra else ""
        print(f"ERROR: Discogs API HTTP {e.code} for {kind}/{item_id}{extra}", file=sys.stderr)
        return 1
    except urllib.error.URLError as e:
        print(f"ERROR: Discogs API network failure for {kind}/{item_id}: {e.reason}", file=sys.stderr)
        return 1


def _cmd_discogs_inner(kind: str, item_id: int, token: str) -> int:
    if kind == "master":
        m = discogs_get(f"/masters/{item_id}", token)
        main_rel = m.get("main_release")
        out = {
            "master_id": m.get("id"),
            "title": m.get("title"),
            "year": m.get("year"),
            "main_release": main_rel,
            "genres": m.get("genres"),
            "styles": m.get("styles"),
            "uri": m.get("uri"),
            "note": "Discogs API /masters/{id} omits deduplicated Master Have; main_release_have is a lower bound.",
            "videos": [v.get("uri") for v in (m.get("videos") or []) if v.get("uri")][:5],
        }
        if main_rel:
            rel = discogs_get(f"/releases/{main_rel}", token)
            comm = rel.get("community") or {}
            out["main_release_have"] = comm.get("have")
            out["main_release_want"] = comm.get("want")
            out["country"] = rel.get("country")
            out["labels"] = [(l.get("name"), l.get("catno")) for l in (rel.get("labels") or [])]
            out["credits"] = [(a.get("name"), a.get("role"), a.get("id")) for a in (rel.get("extraartists") or [])][:15]
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif kind == "release":
        rel = discogs_get(f"/releases/{item_id}", token)
        comm = rel.get("community") or {}
        out = {
            "release_id": rel.get("id"),
            "master_id": rel.get("master_id"),
            "title": rel.get("title"),
            "year": rel.get("year"),
            "country": rel.get("country"),
            "have": comm.get("have"),
            "want": comm.get("want"),
            "labels": [(l.get("name"), l.get("catno")) for l in (rel.get("labels") or [])],
            "styles": rel.get("styles"),
            "uri": rel.get("uri"),
            "credits": [(a.get("name"), a.get("role"), a.get("id")) for a in (rel.get("extraartists") or [])][:15],
            "videos": [v.get("uri") for v in (rel.get("videos") or []) if v.get("uri")][:5],
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif kind == "artist":
        data = discogs_get(f"/artists/{item_id}/releases?sort=year&sort_order=asc&per_page=100", token)
        rows = [
            {
                "type": r.get("type"),
                "id": r.get("id"),
                "year": r.get("year"),
                "role": r.get("role"),
                "artist": r.get("artist"),
                "title": r.get("title"),
                "label": r.get("label"),
            }
            for r in (data.get("releases") or [])
            if r.get("year") and 1970 <= int(r["year"]) <= 1989
        ]
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


def cmd_self_test(_args) -> int:
    import batroc_tests
    return batroc_tests.run_self_test(sys.modules[__name__])


def main() -> int:
    p = argparse.ArgumentParser(description="BATROC E-Diggin Core Spine gate & isolated pre-miner")
    sub = p.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("mine", help="Parallel error-isolated pre-miner across 30 JSON endpoints")
    pm.add_argument("query", help="Artist, label, scene, or keyword to mine")
    pm.add_argument("--max-per-source", type=int, default=3)
    pm.add_argument("--timeout", type=float, default=7.0)
    pm.add_argument("--exact-only", action="store_true", help="Filter out loose body-only matches")
    pm.add_argument("--json", action="store_true")
    pm.set_defaults(func=cmd_mine)

    ps = sub.add_parser("site-dig", help="Ad-hoc domino digger on any discovered Blogspot, WordPress, or RSS/Atom blog")
    ps.add_argument("url", help="Any post URL or root URL on a Blogspot/WordPress/RSS blog")
    ps.add_argument("--query", default="", help="Search keyword inside that blog")
    ps.add_argument("--tag", default="", help="Filter by blog label/tag (e.g. 1976, Jazz, artist name)")
    ps.add_argument("--max", type=int, default=10)
    ps.add_argument("--timeout", type=float, default=8.0)
    ps.add_argument("--full", action="store_true", help="Fetch full post body to extract excerpts & embedded Discogs/YouTube links")
    ps.add_argument("--json", action="store_true")
    ps.set_defaults(func=cmd_site_dig)

    pn = sub.add_parser("nts-neighbors", help="Pull ±N neighboring tracks around a record from NTS Radio episode tracklists")
    pn.add_argument("target", help="Artist/track query or NTS episode URL")
    pn.add_argument("--window", type=int, default=2, help="Number of tracks before/after match (default: 2)")
    pn.add_argument("--max-episodes", type=int, default=3)
    pn.add_argument("--match", default="", help="Override track-matching term when passing an episode URL")
    pn.add_argument("--timeout", type=float, default=8.0)
    pn.add_argument("--json", action="store_true")
    pn.set_defaults(func=cmd_nts_neighbors)

    ptaste = sub.add_parser("taste", help="Record or view producer HIT/SKIP taste memory")
    tsub = ptaste.add_subparsers(dest="taste_cmd", required=True)
    ta = tsub.add_parser("add", help="Record a HIT or SKIP with musical note")
    ta.add_argument("id", help="Discogs Master/Release URL or ID (e.g. m523339)")
    ta.add_argument("verdict", choices=["hit", "skip"])
    ta.add_argument("note", help="Short musical reason (e.g. 'warm Rhodes, drumless intro')")
    ta.add_argument("--file", default="taste_log.tsv")
    ta.set_defaults(func=cmd_taste)
    ts = tsub.add_parser("show", help="Show saved taste memory")
    ts.add_argument("--filter", choices=["hit", "skip"], default="")
    ts.add_argument("--file", default="taste_log.tsv")
    ts.set_defaults(func=cmd_taste)

    pa = sub.add_parser("audit", help="Run offline deterministic gate on a crate file")
    pa.add_argument("path")
    pa.add_argument("--seen", default=None, help="Path to seen_masters.txt dedup ledger")
    pa.add_argument("--max-have", type=int, default=499)
    pa.add_argument("--min-year", type=int, default=1970)
    pa.add_argument("--max-year", type=int, default=1989)
    pa.add_argument("--min-audio-pct", type=float, default=70.0, help="Minimum %% of records with audio link (0 disables)")
    pa.add_argument("--fail-echo", action="store_true", help="Turn the ECHO-CHAMBER warning (>70%% one country) into a hard failure")
    pa.add_argument("--require-have-date", action="store_true", help="Fail unless the crate header states the date Have was read on Discogs")
    pa.set_defaults(func=cmd_audit)

    pc = sub.add_parser("check-audio", help="Verify qualified YouTube/Archive/Bandcamp links via oEmbed & title matching")
    pc.add_argument("path")
    pc.add_argument("--strict", action="store_true", help="Fail if any video title mismatches its record or is unverified")
    pc.add_argument("--all", action="store_true", help="Also check links inside non-qualified sections (Pending/Leads)")
    pc.set_defaults(func=cmd_check_audio)

    ppl = sub.add_parser("playlist", help="Generate 1-click anonymous YouTube watch_videos queue URL(s) from a crate")
    ppl.add_argument("path")
    ppl.add_argument("--all", action="store_true", help="Include YouTube links from non-qualified sections too")
    ppl.add_argument("--batch-size", type=int, default=50, help="Max video IDs per queue URL (1-50, default: 50)")
    ppl.set_defaults(func=cmd_playlist)

    pyt = sub.add_parser("yt-channel", help="Pull latest uploads from a YouTube ripper channel via public Atom feed")
    pyt.add_argument("channel", help="YouTube channel URL, @handle, UC... channel ID, or playlist URL")
    pyt.add_argument("--max", type=int, default=15)
    pyt.add_argument("--timeout", type=float, default=8.0)
    pyt.add_argument("--json", action="store_true")
    pyt.set_defaults(func=cmd_yt_channel)

    pe = sub.add_parser("export-seen", help="Export verified Discogs IDs to dedup ledger")
    pe.add_argument("path")
    pe.add_argument("--out", default="seen_masters.txt")
    pe.add_argument("--max-have", type=int, default=499)
    pe.add_argument("--min-year", type=int, default=1970)
    pe.add_argument("--max-year", type=int, default=1989)
    pe.set_defaults(func=cmd_export_seen)

    pd = sub.add_parser("discogs", help="Query official Discogs API v2 (requires DISCOGS_TOKEN)")
    pd.add_argument("kind", choices=["master", "release", "artist"])
    pd.add_argument("id", type=int)
    pd.set_defaults(func=cmd_discogs)

    pmb = sub.add_parser("mb-graph", help="Keyless MusicBrainz People Graph & Discogs URL resolver with SQLite cache")
    pmb.add_argument("target", help="Discogs master/release/artist URL, MusicBrainz UUID, or artist name")
    pmb.add_argument("--hops", type=int, default=1, choices=[1, 2], help="People-graph hop depth (1 or 2, default: 1)")
    pmb.add_argument("--min-year", type=int, default=1970)
    pmb.add_argument("--max-year", type=int, default=1989)
    pmb.add_argument("--max", type=int, default=15)
    pmb.add_argument("--cache", default=os.path.join(tempfile.gettempdir(), "batroc_mb_cache.sqlite"), help="SQLite cache path (empty to disable)")
    pmb.add_argument("--timeout", type=float, default=8.0)
    pmb.add_argument("--json", action="store_true")
    pmb.set_defaults(func=cmd_mb_graph)

    pyts = sub.add_parser("yt-search", help="Keyless YouTube InnerTube search (video ID, duration, channel ID for yt-channel)")
    pyts.add_argument("query", help="Search query (artist, album, label, catalog, vinyl rip)")
    pyts.add_argument("--max", type=int, default=10)
    pyts.add_argument("--timeout", type=float, default=8.0)
    pyts.add_argument("--json", action="store_true")
    pyts.set_defaults(func=cmd_yt_search)

    pt = sub.add_parser("self-test", help="Run offline Red/Green TDD regression suite")
    pt.set_defaults(func=cmd_self_test)

    args = p.parse_args()
    if getattr(args, "path", None) and not os.path.isfile(args.path):
        print(f"ERROR: crate file not found: {args.path}", file=sys.stderr)
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
