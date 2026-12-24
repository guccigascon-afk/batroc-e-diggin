#!/usr/bin/env python3
"""BATROC E-Diggin Offline TDD Regression Suite (T1-T115) — Lazy-loaded by batroc_gate.py self-test."""

import argparse
import contextlib
import http.client
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import batroc_discovery as _disc


def run_self_test(gate) -> int:
    """Offline Red/Green TDD regression suite (Simon Willison / matklad Core Spine)."""
    orig_globals = dict(globals())
    try:
        globals().update({k: v for k, v in vars(gate).items() if not k.startswith("__")})
        globals()["__file__"] = gate.__file__
        return _run_self_test_body(gate)
    finally:
        cur = globals()
        for k in list(cur.keys()):
            if k not in orig_globals:
                del cur[k]
        cur.update(orig_globals)


def _run_self_test_body(gate) -> int:
    checks = []

    def check(name: str, cond: bool, detail: str = ""):
        checks.append((name, cond, detail))

    sample_md = """# Test Crate
## Crate Mở Ngay
* **Pass499 – *Edge*** (`1978 · France · Have: 499` · [Discogs](https://www.discogs.com/master/101))
  * **Nghe:** [Clip](https://youtu.be/abcdefghijk)
* **Fail500 – *Over*** (`1978 · France · Have: 500` · [Discogs](https://www.discogs.com/master/102))
* **VaultOK – *Lost Tape*** (`2021 (rec. 1979) · Poland · Have: 88` · [Discogs](https://www.discogs.com/master/103))
* **FailYear – *Too Late*** (`1995 · Japan · Have: 40` · [Discogs](https://www.discogs.com/master/104))
* **DupLocal – *Clone*** (`1977 · Italy · Have: 50` · [Discogs](https://www.discogs.com/master/101))
* **DupSeen – *Old*** (`1976 · Greece · Have: 60` · [Discogs](https://www.discogs.com/master/999))
"""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
        tf.write(sample_md)
        tmp_path = tf.name
    try:
        recs = parse_markdown_crate(tmp_path)
        res = audit_records(recs, seen={"m999"})
        fails = "\n".join(res["failures"])
        check("T1: Have 499 passes", "Pass499" not in fails, fails)
        check("T2: Have 500 fails [HAVE-FAIL]", "[HAVE-FAIL] Fail500" in fails, fails)
        check("T3: Archival vault rec.1979 passes", res["archival_cnt"] == 1 and "VaultOK" not in fails, fails)
        check("T4: Year 1995 fails [YEAR-FAIL]", "[YEAR-FAIL] FailYear" in fails, fails)
        check("T5: Local dup fails [DUP-LOCAL]", "[DUP-LOCAL] DupLocal" in fails, fails)
        check("T6: Cross-session dup fails [DUP-SEEN]", "[DUP-SEEN] DupSeen" in fails, fails)
    finally:
        os.unlink(tmp_path)

    echo_recs = [
        {"title": f"PL{i}", "discogs_type": "master", "discogs_id": str(200 + i), "have": 50, "year": 1978, "country": "Poland", "youtube_ids": ["aaaaaaaaaaa"]}
        for i in range(5)
    ]
    res_echo = audit_records(echo_recs, seen=set())
    check("T7: Echo-chamber >70% warns", any("[ECHO-CHAMBER]" in w for w in res_echo["warnings"]), str(res_echo["warnings"]))

    res_iso = run_miner("test", sources=[("invalid_kind", "broken_src", "http://127.0.0.1:1")], limit=1, timeout=1.0)
    check("T8: Miner isolates broken adapter", res_iso["sources_ok"] == 0 and len(res_iso["errors"]) == 1, str(res_iso))

    check(
        "T9: Relevance tagger distinguishes EXACT vs LOOSE",
        _tag_relevance("Janko Nilovic", "Janko Nilovic - Supra Pop", "") == "EXACT"
        and _tag_relevance("Janko Nilovic", "Cosmic Sounds Shop Ad", "Buy vinyl now") == "LOOSE",
        "relevance tagger mismatch",
    )

    yl = parse_markdown_crate_text("## C\n* **A – *B*** (`1978 · France · Have: 5` · [D](https://www.discogs.com/master/1)) reissue 1995\n* **E – *F*** (`2021 (rec. 1979) · Poland · Have: 5` · [D](https://www.discogs.com/master/2))\n")
    check("T10: year read from backtick block only", yl[0]["year"] == 1978 and yl[1]["year"] == 2021 and yl[1]["rec_year"] == 1979, str([(e["year"], e["rec_year"]) for e in yl]))
    noaud = [{"title": f"N{i}", "discogs_type": "master", "discogs_id": str(300 + i), "have": 5, "year": 1978, "youtube_ids": []} for i in range(5)]
    check("T11: 0% audio fails [AUDIO-FAIL]", any("[AUDIO-FAIL]" in f for f in audit_records(noaud, set())["failures"]))
    check("T12: --min-audio-pct 0 disables", not any("[AUDIO-FAIL]" in f for f in audit_records(noaud, set(), min_audio_pct=0)["failures"]))
    nod = [{"title": "Fake", "have": 3, "year": 1978, "youtube_ids": ["aaaaaaaaaaa"]}]
    check("T13: record without Discogs link fails", any("[NO-DISCOGS-URL]" in f for f in audit_records(nod, set())["failures"]))

    check(
        "T14: rec. 1977 -> rel. 1983 parses release year 1983",
        _release_year("* **Alas – *Pinta Tu Aldea*** (`rec. 1977 -> rel. 1983 · Argentina · Have: 252`)") == 1983
        and _release_year("* **X – *Y*** (`(rec. 1979) 2021 · Poland · Have: 5`)") == 2021,
    )
    check("T15: empty crate fails [EMPTY-CRATE]", any("[EMPTY-CRATE]" in f for f in audit_records([], set())["failures"]))
    dup_mr = [
        {"title": "Same Artist – Same Album", "discogs_type": "master", "discogs_id": "3", "have": 10, "year": 1978, "youtube_ids": ["aaaaaaaaaaa"]},
        {"title": "Same Artist – Same Album", "discogs_type": "release", "discogs_id": "3", "have": 10, "year": 1978, "youtube_ids": ["aaaaaaaaaaa"]},
    ]
    check("T16: master/release m3 vs r3 same title fails [DUP-TITLE]", any("[DUP-TITLE]" in f for f in audit_records(dup_mr, set())["failures"]))
    check(
        "T17: audio title matcher catches mismatch vs exact match",
        _audio_matches_record("Alex Rodríguez – Búsqueda", "Álex Rodríguez - Búsqueda (Full Album)", "Munster")
        and not _audio_matches_record("Tantor – Tantor", "Completely Unrelated Cat Video", "RandomChannel"),
    )

    leads_md = (
        "## Crate Mở Ngay\n"
        "* **Bibleway – *Tears*** (`1977 · US · Have: 99` · [Discogs](https://www.discogs.com/master/555))\n"
        "  * **Nghe:** [Track](https://youtu.be/abcdefghijk)\n"
        "## Đầu mối mạnh tiếp theo\n"
        "* **Unverified Lead – *Skip Me*** ([Discogs](https://www.discogs.com/master/777))\n"
        "## Bị loại\n"
        "* **Too Common – *Classic*** (`1975 · US · Have: 900` · [Discogs](https://www.discogs.com/master/888))\n"
    )
    leads_recs = parse_markdown_crate_text(leads_md)
    check("T18: parser ignores Đầu mối / Bị loại sections", len(leads_recs) == 1 and leads_recs[0]["discogs_id"] == "555", str(leads_recs))

    table_md = (
        "## Crate Mở Ngay\n"
        "| Artist | Album | Year | Stat | Link | Audio |\n"
        "|---|---|---|---|---|---|\n"
        "| Bibleway | Tears | 1977 | Have: 99 | [Discogs](https://www.discogs.com/master/555) | [YT](https://youtu.be/abcdefghijk) |\n"
    )
    table_recs = parse_markdown_crate_text(table_md)
    check("T19: parser reads Markdown table crates", len(table_recs) == 1 and table_recs[0]["have"] == 99 and table_recs[0]["year"] == 1977, str(table_recs))

    cross_mr = [{"title": "Same Artist – Same Album", "discogs_type": "release", "discogs_id": "3", "have": 10, "year": 1978, "youtube_ids": ["aaaaaaaaaaa"]}]
    res_cross = audit_records(cross_mr, seen={"m3"}, seen_titles={_norm_title_key("Same Artist – Same Album"): "m3"})
    check("T20: cross-session m3 vs r3 fails [DUP-SEEN-TITLE]", any("[DUP-SEEN-TITLE]" in f for f in res_cross["failures"]), str(res_cross["failures"]))

    check("T21: miner has 30 endpoints including redkelly, funky16corners & modernsoul", len(MINER_SOURCES) == 30 and any(s[1] == "redkelly" for s in MINER_SOURCES) and any(s[1] == "funky16corners" for s in MINER_SOURCES))

    hdr_md = (
        "## Lấn Biên Giới (đã loại trùng)\n"
        "* **BadEdge – *Late*** (`1995 · US · Have: 900` · [Discogs](https://www.discogs.com/master/601))\n"
        "## 3. Đầu mối mạnh tiếp theo\n"
        "* **LeadOnly – *Skip*** ([Discogs](https://www.discogs.com/master/602))\n"
    )
    hdr_recs = parse_markdown_crate_text(hdr_md)
    hdr_fails = "\n".join(audit_records(hdr_recs, set(), min_audio_pct=0)["failures"])
    check("T22: heading with '(đã loại trùng)' is still audited", len(hdr_recs) == 1 and "[YEAR-FAIL]" in hdr_fails and "[HAVE-FAIL]" in hdr_fails, hdr_fails)

    cyr_two = [
        {"title": "Аллегро – Аллегро", "discogs_type": "master", "discogs_id": "701", "have": 40, "year": 1980, "youtube_ids": ["aaaaaaaaaaa"]},
        {"title": "Песняры – Песняры", "discogs_type": "master", "discogs_id": "702", "have": 40, "year": 1978, "youtube_ids": ["bbbbbbbbbbb"]},
    ]
    res_cyr_ok = audit_records(cyr_two, set())
    res_cyr_dup = audit_records(
        [{"title": "Аллегро – Контрасты", "discogs_type": "release", "discogs_id": "709", "have": 40, "year": 1980, "youtube_ids": ["aaaaaaaaaaa"]}],
        seen={"m709"},
        seen_titles={_norm_title_key("Аллегро – Контрасты"): "m709"},
    )
    check(
        "T23: Unicode title dedup separates Cyrillic LPs & catches Cyrillic ledger dup",
        not res_cyr_ok["failures"] and any("[DUP-SEEN-TITLE]" in f for f in res_cyr_dup["failures"]),
        f"ok={res_cyr_ok['failures']} dup={res_cyr_dup['failures']}",
    )

    bare_tbl = (
        "## Crate Mở Ngay\n"
        "| Artist | Album | Year | Scene | Have | Discogs | Audio |\n"
        "|---|---|---|---|---|---|---|\n"
        "| Bibleway | Tears | 1977 | US / Gary | 99 | [Discogs](https://www.discogs.com/master/555) | [YT](https://youtu.be/abcdefghijk) |\n"
    )
    bt_recs = parse_markdown_crate_text(bare_tbl)
    check(
        "T24: table with bare numeric Have column parses Have, country & clean title",
        len(bt_recs) == 1 and bt_recs[0]["have"] == 99 and bt_recs[0]["country"] == "US" and bt_recs[0]["title"] == "Bibleway – Tears",
        str(bt_recs),
    )

    num_md = "## Crate Mở Ngay\n1. **NumBad – *Late*** (`1995 · US · Have: 900` · [Discogs](https://www.discogs.com/master/610))\n"
    num_recs = parse_markdown_crate_text(num_md)
    num_fails = "\n".join(audit_records(num_recs, set(), min_audio_pct=0)["failures"])
    check("T25: numbered list entries are audited", len(num_recs) == 1 and "[YEAR-FAIL]" in num_fails and "[HAVE-FAIL]" in num_fails, num_fails)

    alt_md = (
        "## Crate Mở Ngay\n"
        "* **ArchRec – *Tape*** (`1977 · US · Have: 50` · [Discogs](https://www.discogs.com/master/620))\n"
        "  * **Nghe:** [Archive](https://archive.org/details/bibleway-tears)\n"
        "* **BCRec – *Vault*** (`1976 · US · Have: 16` · [Discogs](https://www.discogs.com/release/621))\n"
        "  * **Nghe:** [Bandcamp](https://timedriftrecords.bandcamp.com/album/tears)\n"
    )
    alt_res = audit_records(parse_markdown_crate_text(alt_md), set())
    check("T26: Archive.org and Bandcamp links count as audio", alt_res["with_audio"] == 2 and not alt_res["failures"], str(alt_res))

    check(
        "T27: Cyrillic audio title matcher rejects unrelated English video",
        not _audio_matches_record("Аллегро – Контрасты", "Cat Video", "CutePets")
        and _audio_matches_record("Аллегро – Контрасты", "Ансамбль Аллегро - Контрасты (1980)", "Melodiya"),
    )

    sub_md = (
        "## Crate Mở Ngay\n"
        "* **GoodRec – *LP*** (`1977 · US · Have: 50` · [Discogs](https://www.discogs.com/master/801))\n"
        "### Bị loại\n"
        "* **SkipSub – *Classic*** (`1975 · US · Have: 900` · [Discogs](https://www.discogs.com/master/802))\n"
    )
    sub_recs = parse_markdown_crate_text(sub_md)
    check("T28: ### Bị loại subheading is also skipped", len(sub_recs) == 1 and sub_recs[0]["discogs_id"] == "801", str(sub_recs))

    lettered = parse_markdown_crate_text(
        "## A. Đạt lọc\n* **Ok** (`1978 · US · Have: 5` · [D](https://www.discogs.com/master/901))\n"
        "## B. Chờ xác minh\n* **Pend** ([D](https://www.discogs.com/master/902))\n"
        "## C) Bị loại / reference\n### Quá phổ biến\n* **Rej** ([D](https://www.discogs.com/master/903))\n"
    )
    check("T29: lettered headings excluded, subheadings inherit", [e["discogs_id"] for e in lettered] == ["901"], str(lettered))
    wh = parse_markdown_crate_text(
        "## Crate\n| Artist | Want/Have | Master Have | Discogs |\n|--|--|--|--|\n"
        "| A | 6.2 | 900 | https://www.discogs.com/master/904 |\n"
        "* **B** (`1978 · US · Want/Have: 6.2 · Have: 900` · [D](https://www.discogs.com/master/905))\n"
    )
    check("T30: Want/Have is never read as Have", [e["have"] for e in wh] == [900, 900], str(wh))

    def _missing(url):
        raise urllib.error.HTTPError(url, 404, "nf", None, None)

    bc = "https://x.bandcamp.com/track/y"
    check(
        "T31: Archive/Bandcamp links are verified, never assumed live",
        check_alt_audio(bc, _missing) == "DEAD"
        and check_alt_audio(bc, lambda u: (200, "https://bandcamp.com/signup", b"")) == "DEAD"
        and check_alt_audio(bc, lambda u: (200, u, b"")) == "LIVE"
        and check_alt_audio("https://archive.org/details/none", lambda u: (200, u, b"{}")) == "DEAD",
    )

    sd_mock = lambda u, t: {
        "feed": {
            "title": {"$t": "La Nave"},
            "openSearch$totalResults": {"$t": "719"},
            "category": [{"term": "1976"}, {"term": "Jazz"}],
            "entry": [{"title": {"$t": "Rodolfo Haerle - Situaciones (1976)"}, "link": [{"rel": "alternate", "href": "https://naveargenta.blogspot.com/2022/09/rodolfo.html"}], "category": [{"term": "1976"}]}],
        }
    }
    sd_res = site_dig("https://naveargenta.blogspot.com/2022/09/rodolfo-haerle-situaciones-1976.html", tag="1976", fetcher=sd_mock)
    check(
        "T32: site-dig normalizes post URL & parses Blogger feed + tags",
        sd_res["ok"] and sd_res["origin"] == "https://naveargenta.blogspot.com" and len(sd_res["posts"]) == 1 and "1976" in sd_res["top_tags"],
        str(sd_res),
    )

    sd_full_mock = lambda u, t: {
        "feed": {
            "title": {"$t": "La Nave"},
            "openSearch$totalResults": {"$t": "719"},
            "entry": [{
                "title": {"$t": "Rodolfo Haerle - Situaciones (1976)"},
                "link": [{"rel": "alternate", "href": "https://naveargenta.blogspot.com/2022/09/rodolfo.html"}],
                "content": {"$t": "<p>Bass: Machi. https://www.discogs.com/master/12345 and https://youtu.be/abcdefghijk</p>"},
                "category": [{"term": "1976"}],
            }],
        }
    }
    sdf = site_dig("https://naveargenta.blogspot.com", full=True, fetcher=sd_full_mock)
    check(
        "T33: site-dig --full extracts excerpt & embedded Discogs/YouTube links",
        sdf["ok"]
        and "Bass: Machi" in sdf["posts"][0]["excerpt"]
        and "https://www.discogs.com/master/12345" in sdf["posts"][0]["links"]["discogs"]
        and "https://www.youtube.com/watch?v=abcdefghijk" in sdf["posts"][0]["links"]["youtube"],
        str(sdf),
    )

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Wa-Jazz Hatena</title>
    <item><title>Mikio Masuda - Trace (1974)</title><link>https://wajazz.hatenablog.com/entry/trace</link>
    <category>和ジャズ</category><description>East Wind EW-7004 https://youtu.be/Nm0QAC2fnPk</description></item>
    </channel></rss>"""
    sdr = site_dig("https://wajazz.hatenablog.com", query="Masuda", full=True, text_fetcher=lambda u, t: rss_xml)
    check(
        "T34: site-dig RSS/Atom fallback parses non-Blogspot international blogs",
        sdr["ok"] and sdr["kind"] == "rss/atom" and len(sdr["posts"]) == 1 and "https://www.youtube.com/watch?v=Nm0QAC2fnPk" in sdr["posts"][0]["links"]["youtube"],
        str(sdr),
    )

    def _nts_mock(u, t):
        if "/search?" in u:
            return {"results": [{"title": "Pheno-Men", "article": {"path": "/shows/bill/episodes/ep1"}}]}
        return {"results": [
            {"artist": "Track A", "title": "Intro"},
            {"artist": "Track B", "title": "Before"},
            {"artist": "Alain Mion", "title": "Pheno-Men"},
            {"artist": "Track C", "title": "After"},
        ]}

    nts_r = nts_neighbors("Alain Mion", window=1, max_episodes=1, fetcher=_nts_mock)
    nbs = nts_r["episodes"][0]["matches"][0]["neighbors"]
    check(
        "T35: nts-neighbors pulls exact ±window tracks around matched record",
        len(nbs) == 3 and nbs[0]["pos"] == -1 and nbs[1]["pos"] == 0 and nbs[2]["pos"] == 1 and "Track B" in nbs[0]["track"],
        str(nbs),
    )

    with tempfile.TemporaryDirectory() as td:
        tf = os.path.join(td, "taste.tsv")
        taste_add(tf, "https://www.discogs.com/master/523339-Edition-Speciale", "hit", "Warm Rhodes pocket")
        taste_add(tf, "m523339", "hit", "Updated note")
        taste_add(tf, "r999", "skip", "Too synth-pop")
        hits = taste_load(tf, "hit")
        skips = taste_load(tf, "skip")
        check(
            "T36: taste log normalizes URLs, deduplicates re-rates & filters hit/skip",
            len(hits) == 1 and hits[0]["id"] == "m523339" and hits[0]["note"] == "Updated note" and len(skips) == 1,
            f"hits={hits} skips={skips}",
        )

    # T37: Table header containing check date (e.g. 2026-12-15) is still detected as header
    dated_tbl = (
        "## Crate Mở Ngay\n"
        "| Nghệ sĩ – Đĩa | Scene | Năm | Have (Master, 2026-12-15) | Discogs | Nghe |\n"
        "|---|---|---:|---:|---|---|\n"
        "| **Pamoja – *Oooh, Baby*** | Chicago, US | 1975 | **382** | [m1411415](https://www.discogs.com/master/1411415) | [YT](https://youtu.be/z_mcJaO_qkw) |\n"
    )
    dt_recs = parse_markdown_crate_text(dated_tbl)
    check(
        "T37: table header with date (2026-12-15) still maps Have/Year/Country cleanly",
        len(dt_recs) == 1 and dt_recs[0]["have"] == 382 and dt_recs[0]["year"] == 1975 and dt_recs[0]["discogs_id"] == "1411415",
        str(dt_recs),
    )

    # T38: Localized Discogs URLs (/ja/master/, /es/release/) & reversed 45 · Master ordering
    loc_md = (
        "## Crate Mở Ngay\n"
        "* **Pao – *You*** (`1980 · Japan · Have: 85` · [45](https://www.discogs.com/ja/release/999) · [Master](https://www.discogs.com/ja/master/1062818))\n"
        "  * **Nghe:** [Clip](https://youtu.be/m9sI6WDHgbY)\n"
    )
    loc_recs = parse_markdown_crate_text(loc_md)
    check(
        "T38: localized Discogs URL parsed & Master preferred over 45 regardless of order",
        len(loc_recs) == 1 and loc_recs[0]["discogs_type"] == "master" and loc_recs[0]["discogs_id"] == "1062818",
        str(loc_recs),
    )

    # T39: Indented Line 2 without bullet still attaches YouTube link & rec. year
    nobul_md = (
        "## Crate Mở Ngay\n"
        "* **Vault – *Tape*** (`2013 · US · Have: 54` · [Master](https://www.discogs.com/master/1046233))\n"
        "  **Vì sao hay:** rec. 1979 · **Nghe:** [YT](https://youtu.be/RJCiCE7GkWQ)\n"
    )
    nb_recs = parse_markdown_crate_text(nobul_md)
    check(
        "T39: indented Line 2 without bullet attaches audio URL & rec_year",
        len(nb_recs) == 1 and nb_recs[0]["youtube_ids"] == ["RJCiCE7GkWQ"] and nb_recs[0]["rec_year"] == 1979,
        str(nb_recs),
    )

    # T40: Mid-heading 'bị loại' / 'Hai Seed đầu vào' sections are excluded
    mid_md = (
        "## 0. Hai Seed đầu vào (Reference — không đếm)\n"
        "* **Seed – *Ref*** (`1981 · US · Have: 43` · [Master](https://www.discogs.com/master/1323693))\n"
        "## 2. Crate Đạt Lọc\n"
        "* **Real – *Gem*** (`1980 · US · Have: 46` · [Master](https://www.discogs.com/master/409869))\n"
        "## 4. Các đĩa đã kiểm nhưng bị loại do vượt gate Have >= 500\n"
        "* **Over – *Classic*** (`1982 · US · Have: 1018` · [Master](https://www.discogs.com/master/211137))\n"
    )
    mid_recs = parse_markdown_crate_text(mid_md)
    check(
        "T40: Seed/Reference and mid-heading 'bị loại' sections excluded cleanly",
        len(mid_recs) == 1 and mid_recs[0]["discogs_id"] == "409869",
        str(mid_recs),
    )

    # T41: Stopword rejection in audio title matcher
    check(
        "T41: audio title matcher ignores generic stopwords ('The', 'You', 'And', 'Love')",
        not _audio_matches_record("The Jewels – You And I", "You won't believe the cat video", "RandomChannel")
        and _audio_matches_record("The Jewels – You And I", "The Jewels - Paradise (1981)", "SoulChannel"),
    )

    # T42: extract_audio_scope respects qualified sections by default & includes all with include_all=True
    scope_md = (
        "## Crate Mở Ngay\n"
        "* **Good – *Track*** (`1980 · US · Have: 46` · [Master](https://www.discogs.com/master/409869))\n"
        "  * **Nghe:** [YT](https://youtu.be/1C_JAm1--DA)\n"
        "## Mục chờ xác minh\n"
        "* **Pending – *Vault*** ([Master](https://www.discogs.com/master/1046233) · [YT](https://youtu.be/RJCiCE7GkWQ))\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
        tf.write(scope_md)
        sp_path = tf.name
    try:
        q_yt, _, _ = extract_audio_scope(sp_path, include_all=False)
        a_yt, _, _ = extract_audio_scope(sp_path, include_all=True)
        check(
            "T42: check-audio scope matches audit (excludes Mục chờ xác minh unless --all)",
            q_yt == ["1C_JAm1--DA"] and sorted(a_yt) == ["1C_JAm1--DA", "RJCiCE7GkWQ"],
            f"q={q_yt} a={a_yt}",
        )
    finally:
        os.unlink(sp_path)

    # T43: Missing backticks on out-of-range year or missing year MUST FAIL (no silent PASS)
    nobt_md = (
        "## Crate Mở Ngay\n"
        "* **Bad1995 – *Late*** (1995 · US · Have: 50 · [Discogs](https://www.discogs.com/master/101))\n"
        "  * **Nghe:** [YT](https://youtu.be/abcdefghijk)\n"
        "* **NoYear – *Blank*** (`US · Have: 50` · [Discogs](https://www.discogs.com/master/102))\n"
        "  * **Nghe:** [YT](https://youtu.be/abcdefghijk)\n"
    )
    nobt_fails = "\n".join(audit_records(parse_markdown_crate_text(nobt_md), set())["failures"])
    check(
        "T43: unbackticked 1995 fails [YEAR-FAIL] & omitted year fails [YEAR-MISSING]",
        "[YEAR-FAIL] Bad1995" in nobt_fails and "[YEAR-MISSING] NoYear" in nobt_fails,
        nobt_fails,
    )

    # T44: Discogs (N) disambiguation suffix stripped for [DUP-TITLE]
    disamb_recs = [
        {"title": "Jewel (3) – Cut 'n' Polished", "discogs_type": "master", "discogs_id": "101", "have": 344, "year": 1982, "youtube_ids": ["aaaaaaaaaaa"]},
        {"title": "Jewel – Cut 'n' Polished", "discogs_type": "release", "discogs_id": "202", "have": 120, "year": 1982, "youtube_ids": ["aaaaaaaaaaa"]},
    ]
    disamb_fails = "\n".join(audit_records(disamb_recs, set())["failures"])
    check("T44: Discogs (N) artist suffix still caught as [DUP-TITLE]", "[DUP-TITLE]" in disamb_fails, disamb_fails)

    # T45: Qualified heading with '(không đếm trùng)' is NOT silently skipped
    kdt_md = (
        "## Lấn Biên Giới (không đếm trùng)\n"
        "* **Smuggled – *Bad*** (`1999 · US · Have: 999` · [Master](https://www.discogs.com/master/109))\n"
        "  * **Nghe:** [YT](https://youtu.be/abcdefghijk)\n"
    )
    kdt_fails = "\n".join(audit_records(parse_markdown_crate_text(kdt_md), set())["failures"])
    check("T45: heading '(không đếm trùng)' is still audited", "[YEAR-FAIL]" in kdt_fails and "[HAVE-FAIL]" in kdt_fails, kdt_fails)

    # T46: music.youtube.com and watch?list=...&v=... recognized as valid YouTube audio
    ytv_md = (
        "## Crate Mở Ngay\n"
        "* **A – *B*** (`1978 · US · Have: 50` · [Master](https://www.discogs.com/master/111))\n"
        "  * **Nghe:** [YT](https://music.youtube.com/watch?v=abcdefghijk)\n"
        "* **C – *D*** (`1979 · US · Have: 50` · [Master](https://www.discogs.com/master/112))\n"
        "  * **Nghe:** [YT](https://www.youtube.com/watch?list=PL123&v=12345678901)\n"
    )
    ytv_recs = parse_markdown_crate_text(ytv_md)
    check(
        "T46: music.youtube.com and watch?list=...&v=... parsed as YouTube IDs",
        len(ytv_recs) == 2 and ytv_recs[0]["youtube_ids"] == ["abcdefghijk"] and ytv_recs[1]["youtube_ids"] == ["12345678901"],
        str(ytv_recs),
    )

    # T47: Automated sync guard — every blog/WP host in MINER_SOURCES appears in references/worldwide_sources.md
    ws_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "references", "worldwide_sources.md")
    if os.path.exists(ws_path):
        with open(ws_path, encoding="utf-8") as wsf:
            ws_txt = wsf.read()
        missing_ws = [
            name for kind, name, target in MINER_SOURCES
            if kind in ("blogger", "wpcom", "wp")
            and target.replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0] not in ws_txt
        ]
        check("T47: MINER_SOURCES stays in sync with references/worldwide_sources.md", not missing_ws, f"missing={missing_ws}")
    else:
        check("T47: MINER_SOURCES sync guard (worldwide_sources.md absent in isolated dir)", True, "")

    # T48: build_playlist_urls deduplicates, preserves order & batches at <= 50
    pl_urls = build_playlist_urls([f"vid{i:08d}" for i in range(55)] + ["vid00000000"], batch_size=50)
    check(
        "T48: playlist URL builder deduplicates & splits >50 tracks into clean batches",
        len(pl_urls) == 2 and pl_urls[0].startswith("https://www.youtube.com/watch_videos?video_ids=vid00000000,") and pl_urls[1].count(",") == 4,
        str(pl_urls),
    )

    # T49: yt_channel_feed parses YouTube Atom XML cleanly (offline mock)
    yt_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
      <title>Midwest 45s</title>
      <entry><yt:videoId>abcdefghijk</yt:videoId><title>Jewel - Paradise (1981)</title>
      <link rel="alternate" href="https://www.youtube.com/watch?v=abcdefghijk"/><published>2026-01-01T00:00:00+00:00</published></entry>
    </feed>"""
    yt_res = yt_channel_feed("UC1234567890123456789012", limit=5, text_fetcher=lambda u, t: yt_xml)
    check(
        "T49: yt-channel Atom parser extracts channel title, video ID & URL",
        yt_res["ok"] and yt_res["channel"] == "Midwest 45s" and len(yt_res["videos"]) == 1 and yt_res["videos"][0]["id"] == "abcdefghijk",
        str(yt_res),
    )

    # T50: yt_channel_feed resolves @handle HTML -> UC channel_id -> Atom feed
    def _handle_mock(u, t):
        if "feeds/videos.xml" in u:
            return yt_xml
        return '<html><script>{"channelId":"UC1234567890123456789012"}</script></html>'
    yt_h = yt_channel_feed("https://www.youtube.com/@midwest45s", limit=5, text_fetcher=_handle_mock)
    check(
        "T50: yt-channel resolves @handle to UC channel_id and parses Atom feed",
        yt_h["ok"] and "UC1234567890123456789012" in yt_h["feed_url"] and len(yt_h["videos"]) == 1,
        str(yt_h),
    )

    # T51: load_seen_entries normalizes master/<id>, release/<id>, and full Discogs URLs to m<id>/r<id>
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as sf:
        sf.write("master/56550  # Test Master\nrelease/813096  # Test Release\nhttps://www.discogs.com/master/99901-Foo\n")
        sf_path = sf.name
    try:
        s_ids, _ = load_seen_entries(sf_path)
    finally:
        os.unlink(sf_path)
    check(
        "T51: load_seen_entries normalizes master/N, release/N & URLs to mN/rN",
        {"m56550", "r813096", "m99901"}.issubset(s_ids),
        str(sorted(s_ids)),
    )

    # T52: cmd_audit fails fast (rc=2) when --seen file does not exist
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as cf:
        cf.write("## Crate\n* **A – B** (`1977 · US · Have: 12` · [Discogs](https://www.discogs.com/master/12345)) · [Nghe](https://youtu.be/dQw4w9WgXcQ)\n")
        cf_path = cf.name
    try:
        ns = argparse.Namespace(path=cf_path, seen="/tmp/definitely_missing_batroc_seen_xyz.txt", max_have=499, min_year=1970, max_year=1989, min_audio_pct=70.0)
        rc_missing = cmd_audit(ns)
    finally:
        os.unlink(cf_path)
    check(
        "T52: cmd_audit exits rc=2 when --seen path does not exist",
        rc_missing == 2,
        f"rc={rc_missing}",
    )

    # T53: Blockquote-smuggled unqualified record is parsed and caught
    bq_md = "## Crate Mở Ngay\n> * **Bad Artist – Smuggled** (`1995 · USA · Have: 9999` · [Discogs](https://www.discogs.com/master/9990016)) · [Nghe](https://youtu.be/dQw4w9WgXcQ)\n"
    bq_recs = parse_markdown_crate_text(bq_md)
    bq_res = audit_records(bq_recs, set())
    check(
        "T53: blockquote-smuggled record is parsed and fails year/have gates",
        len(bq_recs) == 1 and any("[HAVE-FAIL]" in f for f in bq_res["failures"]) and any("[YEAR-FAIL]" in f for f in bq_res["failures"]),
        str(bq_res["failures"]),
    )

    # T54: Release Have cited alongside a /master/ URL fails gate
    rh_md = "## Crate Mở Ngay\n* **Band – Album** (`1975 · YU · Release Have: 191` · [Discogs](https://www.discogs.com/master/2350363)) · [Nghe](https://youtu.be/dQw4w9WgXcQ)\n"
    rh_res = audit_records(parse_markdown_crate_text(rh_md), set())
    check(
        "T54: Release Have on a /master/ URL triggers [RELEASE-HAVE-ON-MASTER]",
        any("[RELEASE-HAVE-ON-MASTER]" in f for f in rh_res["failures"]),
        str(rh_res["failures"]),
    )

    # T55/T56: opt-in strict flags, tested end-to-end through cmd_audit
    import contextlib as _cl, io as _io, tempfile as _tf, types as _ty
    check("T55: have_date_logged accepts date in header only",
          have_date_logged("# X\nHave đọc ngày 2026-12-15\n## A\n") and have_date_logged("Have 15/12/2026\n## A")
          and not have_date_logged("# X\n## A\nHave 2026-12-15") and not have_date_logged("# X\nkhông ngày\n## A"))
    _rows = "".join(f"* **A{i} – *T{i}*** (`1977 · USA · Have: 10`) · [Discogs](https://www.discogs.com/master/{900+i}) · [Nghe](https://youtu.be/{'abcdefghij'[i]}aaaaaaaaaa)\n" for i in range(6))
    with _tf.TemporaryDirectory() as _d:
        _f = os.path.join(_d, "c.md")
        open(_f, "w", encoding="utf-8").write("# Crate\n\n## Crate Mở Ngay\n" + _rows)
        def _run(**kw):
            a = _ty.SimpleNamespace(path=_f, seen=None, max_have=499, min_year=1970, max_year=1989, min_audio_pct=70.0,
                                      fail_echo=False, require_have_date=False); a.__dict__.update(kw)
            with _cl.redirect_stdout(_io.StringIO()):
                return cmd_audit(a)
        check("T56: default keeps ECHO-CHAMBER as warning (rc 0); --fail-echo and --require-have-date make rc 1",
              _run() == 0 and _run(fail_echo=True) == 1 and _run(require_have_date=True) == 1)

    # T57: Unicode folding in _tag_relevance + Turkish dotless ı + Greek final sigma ς
    check(
        "T57: _tag_relevance folds diacritics & _fold_unicode folds ı->i and ς->σ",
        _tag_relevance("Tihomir Pop Asanovic", "Tihomir Pop Asanović – Majko Zemljo", "") == "EXACT"
        and _fold_unicode("Kısa") == "kisa"
        and _fold_unicode("Καφάσης") == "καφασησ",
        f"rel={_tag_relevance('Tihomir Pop Asanovic', 'Tihomir Pop Asanović – Majko Zemljo', '')} tr={_fold_unicode('Kısa')} el={_fold_unicode('Καφάσης')}",
    )

    # T58: Non-Latin initial-abbreviation matching across Latin/Greek/Cyrillic
    check(
        "T58: _audio_matches_record supports 1-letter initial + surname & rejects false name/stopword matches",
        _audio_matches_record("Κ. Καφάσης", "Κώστας Καφάσης - Τραγούδι (1975)", "")
        and _audio_matches_record("Κ. Καφάσης", "ΚΩΣΤΑΣ ΚΑΦΑΣΗΣ", "")
        and _audio_matches_record("Κώστας Καφάσης", "Κ. Καφάσης (1975)", "")
        and not _audio_matches_record("Κ. Καφάσης", "Κ. Νικολόπουλος", "")
        and not _audio_matches_record("John Brown", "James Brown - Live", "")
        and not _audio_matches_record("The Band", "Terry Band - Demo", ""),
        f"jb={_audio_matches_record('John Brown', 'James Brown - Live', '')} tb={_audio_matches_record('The Band', 'Terry Band - Demo', '')}",
    )

    # T59: Single-post site-dig HTML extraction with fallback on missing title
    post_html = (
        "<html><head><title>Diskoryxeion: 50s Post</title>"
        "<meta property='og:title' content='Diskoryxeion: 50 Rare 7-inch Singles'/>"
        "<style>body{color:red;}</style>"
        "<script>var x='https://youtu.be/badscript11';</script></head>"
        "<body><h1>50 Rare 7-inch Singles</h1>"
        "<p>Deep Greek vault notes. https://www.discogs.com/release/123456 https://youtu.be/goodvideo11</p>"
        "</body></html>"
    )
    sp_res = site_dig(
        "https://diskoryxeion.blogspot.com/2025/04/50.html",
        full=True,
        text_fetcher=lambda u, t: post_html,
        fetcher=lambda u, t: (_ for _ in ()).throw(RuntimeError("feed should not be hit")),
    )
    sp_fallback = site_dig(
        "https://naveargenta.blogspot.com/2022/09/post.html",
        text_fetcher=lambda u, t: "<html><body>no title here</body></html>",
        fetcher=sd_mock,
    )
    check(
        "T59: site-dig extracts single post (kind='post', strips script/style) & falls back on missing title",
        sp_res["ok"]
        and sp_res["kind"] == "post"
        and len(sp_res["posts"]) == 1
        and "50 Rare 7-inch Singles" in sp_res["posts"][0]["title"]
        and "Deep Greek vault notes" in sp_res["posts"][0].get("excerpt", "")
        and "color:red" not in sp_res["posts"][0].get("excerpt", "")
        and "badscript11" not in str(sp_res["posts"][0].get("links", {}))
        and "https://www.discogs.com/release/123456" in sp_res["posts"][0].get("links", {}).get("discogs", [])
        and "https://www.youtube.com/watch?v=goodvideo11" in sp_res["posts"][0].get("links", {}).get("youtube", [])
        and sp_fallback["ok"]
        and sp_fallback["kind"] == "blogger",
        f"sp={sp_res} fb={sp_fallback.get('kind')}",
    )

    # T60: 1-letter articles/prepositions (À/O/Y/A) in album titles must not break artist matching on track uploads
    check(
        "T60: _audio_matches_record handles 1-letter articles (À/O/Y/A) without blocking artist match",
        _audio_matches_record("Nivaldo Ornelas – À Tarde", "Nivaldo Ornelas - Cactus (1982) - Brazilian Jazz Fusion", "JazzManDean")
        and _audio_matches_record("Lô Borges – O Sol", "Lô Borges - Trem Azul", "MPB")
        and _audio_matches_record("Sui Generis – Y Nadie", "Sui Generis - Rasguña Las Piedras", "Rock")
        and _audio_matches_record("Miles Davis – A Tribute To Jack Johnson", "Miles Davis - Right Off", "Jazz")
        and not _audio_matches_record("Κ. Καφάσης – Παλιόπαιδο", "Νίκος Καφάσης - Άλλο Τραγούδι", "Greek"),
    )

    # T61: listing URLs without --query/--tag must list the feed, not be scraped as one post
    def _tx(u, t):
        if re.search(r"(?:/rss|/feed|atom\.xml|rss\.xml)$", u):
            return "<rss><channel><title>B</title><item><title>P1</title><link>https://e.com/1</link></item></channel></rss>"
        return "<html><head><title>Page</title></head><body>x</body></html>"
    def _kind(u):
        return site_dig(u, text_fetcher=_tx, fetcher=lambda u, t: (_ for _ in ()).throw(RuntimeError("no json")))["kind"]
    listing = [
        "https://x.blogspot.com/search/label/1976",
        "https://x.blogspot.com/search?q=soul",
        "https://x.wordpress.com/category/jazz/",
        "https://x.wordpress.com/tag/soul",
        "https://x.blogspot.com/2020/",
        "https://x.blogspot.com/2020/01/",
        "https://x.wordpress.com/2020/01/15/",
        "https://x.wordpress.com/2020/01/page/2/",
        "https://site.com/blog",
        "https://note.com/user",
        "https://x.hatenablog.com/archive/category/Jazz",
        "https://x.canalblog.com/archives/jazz/index.html",
        "https://site.com/2020/01/index.xml",
        "https://site.com/2020/01/atom.xml",
        "https://site.com/2020/01/rss.xml",
        "https://x.canalblog.com/archives/2020/01/index.html",
        "https://site.com/2020/01/index.php",
        "https://site.com/2020/01/feed/",
    ]
    single = [
        "https://x.blogspot.com/2025/04/title.html?m=1",
        "https://x.wordpress.com/2020/01/15/my-post/",
        "https://site.com/blog/2020/01/my-post",
        "https://note.com/user/n/n1a2b3c",
        "https://x.hatenablog.com/entry/2020/01/15/120000",
    ]
    bad = [(u, _kind(u)) for u in listing if _kind(u) != "rss/atom"] + [(u, _kind(u)) for u in single if _kind(u) != "post"]
    check("T61: site-dig lists the feed for index URLs & still extracts single-post permalinks", not bad, str(bad))

    # T62-T69 helpers: run cmd_audit on a crate string and capture output
    def _audit(md):
        with _tf.TemporaryDirectory() as d:
            f = os.path.join(d, "c.md")
            open(f, "w", encoding="utf-8").write(md)
            a = _ty.SimpleNamespace(path=f, seen=None, max_have=499, min_year=1970, max_year=1989, min_audio_pct=0.0,
                                    fail_echo=False, require_have_date=False)
            buf = _io.StringIO()
            with _cl.redirect_stdout(buf):
                rc = cmd_audit(a)
        return rc, buf.getvalue()
    def _rec(n, meta="`1978 · USA · Have: 10`", b="*", tail=""):
        return f"{b} **Art{n} – *Tit{n}*** ({meta}) · [D](https://www.discogs.com/master/{n}){tail}\n"
    H = "## Crate\n"

    # T62: thousand separators / k suffix never read as a small number
    hv = {t: parse_markdown_crate_text(H + _rec(1, f"`1978 · USA · Have: {t}`"))[0]["have"]
          for t in ("1 200", "1\u00a0200", "1\u202f200", "1.200", "1,200", "2k", "1.2k", "1,5", "48", "499.")}
    tv = parse_markdown_crate_text(H + "| Artist | Year | Have | Link |\n|---|---|---|---|\n| A | 1978 | 1 200 | https://www.discogs.com/master/1 |\n| B | 1978 | 3k | https://www.discogs.com/master/2 |\n")
    check("T62: Have with separators/k parses to the full number or nothing",
          list(hv.values()) == [1200, 1200, 1200, 1200, 1200, 2000, 1200, None, 48, 499] and [r["have"] for r in tv] == [1200, 3000],
          f"{hv} {[r['have'] for r in tv]}")

    # T63: no silent drops in a qualified section
    para = "**Art2 – *Tit2*** (`1978 · USA · Have: 900`) · [D](https://www.discogs.com/master/2)\n"
    r_plus = parse_markdown_crate_text(H + _rec(1, b="+"))
    drop = [_audit(H + _rec(1) + "\n" + x)[0] for x in (para, "### " + para, "```\n" + _rec(3))]
    drop.append(_audit(H + _rec(1) + "  Also: [D](https://www.discogs.com/master/9) Have: 900\n")[0])
    fine = [_audit(x)[0] for x in (H + _rec(1) + "```\ncode\n```\n",
                                   H + _rec(1) + "## Bị loại\n" + para,
                                   H + _rec(1) + "  Ghi chú: [D](https://www.discogs.com/master/1) Have: 10\n",
                                   H + _rec(1) + "Want/Have: 2 at [D](https://www.discogs.com/master/9)\n",
                                   "\ufeff" + H + _rec(1),
                                   # prose lines from a real crate: colon-less Have is commentary, not record metadata
                                   H + _rec(1) + "Nguồn: tracklist [Skyway Soul](https://www.discogs.com/master/9) (Master Have 356, tham khảo, không đếm).\n",
                                   H + _rec(1) + "  * 7\" soul. LP cùng nhóm: [BRS-4021](https://www.discogs.com/master/9) (1978, Have 251, Want 1.436).\n")]
    check("T63: '+' bullets parse; dropped record lines and unclosed fence fail",
          len(r_plus) == 1 and drop == [1, 1, 1, 1] and fine == [0] * 7, f"plus={len(r_plus)} drop={drop} fine={fine}")

    # T64: rec. year counts only from record metadata
    old_md = "`1995 · USA · Have: 10`"
    bad_rec = [_audit(H + _rec(1, old_md, tail=" cover bản thu 1975"))[0],
               _audit(H + _rec(1, old_md) + "  **Vì sao hay:** cover bản thu 1975\n")[0],
               _audit(H + "| Artist | Year | Have | Note | Link |\n|---|---|---|---|---|\n| A | 1995 | 10 | cover bản thu 1975 | https://www.discogs.com/master/1 |\n")[0]]
    good_rec = [_audit(H + _rec(1, m))[0] for m in ("`rec. 1977 -> rel. 1995 · USA · Have: 10`", "`1995 (rec. 1979) · USA · Have: 10`")]
    good_rec.append(_audit(H + "* **A – *B*** (2021 (rec. 1979) · Poland · Have: 10) · [D](https://www.discogs.com/master/1)\n")[0])
    good_rec.append(_audit(H + _rec(1, old_md) + "  rec. 1979\n")[0])
    good_rec.append(_audit(H + "| Artist | Year | Have | Link |\n|---|---|---|---|\n| A | 2005 (rec. 1979) | 10 | https://www.discogs.com/master/1 |\n")[0])
    check("T64: prose note cannot rescue an out-of-range release; metadata rec. year still works",
          bad_rec == [1, 1, 1] and good_rec == [0] * 5, f"bad={bad_rec} good={good_rec}")

    # T65: unverified headings are non-qualified
    n65 = [len(parse_markdown_crate_text(H + _rec(1) + f"## {h}\n" + _rec(2))) for h in ("Chưa xác minh", "Mục chưa xác minh", "Unverified")]
    check("T65: 'Chưa xác minh'/'Unverified' sections are non-qualified", n65 == [1, 1, 1], str(n65))

    # T66: audio matcher and check-audio verdicts
    m = _audio_matches_record
    yes = [m("Love – Soul", "Love - Soul"), m("Love – Forever Changes", "Love - Alone Again Or"), m("Ana – Sol", "Ana - Sol"),
           m("Tihomir Pop Asanovic – Majko Zemljo", "Tihomir Asanović - Track"), m("Various – Saudade Grooves", "Saudade Grooves full"),
           m("Art & Bob Stone – X", "Bob Stone - Y"),
           m("Rev. T.L. Barrett – Lord's Prayer", "T.L. Barrett - Lord's Prayer"),
           m("The Krash Band With Evelyn Holder – So I Can", "Krash Band - Pickled Bees Knees"),
           m("I.N.D. – Into New Dimensions", "I.N.D. - Into New Dimensions - Stay Sweet")]
    no = [m("Sol", "Guitar Solo"), m("Ana Frango – Sol", "Banana Frangos - Solo"), m("Jon Lucien – Rashida", "Someone Else - Rashida"),
          m("Love – Soul", "I love soul music"), m("John Brown – Live", "James Brown - Live")]
    import urllib.error as _ue
    def _ca(effect, strict=False, md=None):
        class _R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"title": effect, "author_name": "ch"}).encode()
        def _open(req, timeout=0):
            if isinstance(effect, Exception):
                raise effect
            return _R()
        real_open, real_sleep = urllib.request.urlopen, time.sleep
        with _tf.TemporaryDirectory() as d:
            f = os.path.join(d, "c.md")
            open(f, "w", encoding="utf-8").write(md or H + _rec(1, tail=" https://youtu.be/aaaaaaaaaaa"))
            buf = _io.StringIO()
            try:
                urllib.request.urlopen, time.sleep = _open, lambda s: None
                with _cl.redirect_stdout(buf):
                    rc = cmd_check_audio(_ty.SimpleNamespace(path=f, all=False, strict=strict))
            finally:
                urllib.request.urlopen, time.sleep = real_open, real_sleep
        return rc, buf.getvalue()
    e429 = _ca(_ue.HTTPError("u", 429, "x", None, None))[1]
    eto = _ca(TimeoutError("t"))[1]
    e404 = _ca(_ue.HTTPError("u", 404, "x", None, None))[1]
    shared = _ca("Art1 - Tit1", True, H + _rec(1, tail=" https://youtu.be/aaaaaaaaaaa") + _rec(2, tail=" https://youtu.be/aaaaaaaaaaa"))
    check("T66: whole-word artist matching; 429/timeout UNVERIFIED; shared video checked per record",
          all(yes) and not any(no) and "0 dead, 1 unverified" in e429 and "0 dead, 1 unverified" in eto and "1 dead" in e404
          and shared[0] == 1 and "1 YouTube title mismatch" in shared[1],
          f"yes={yes} no={no} 429={e429[-90:]!r} to={eto[-90:]!r} shared={shared}")

    # T67: export-seen exports only passing records, never glues lines; ledger tolerates BOM & [labels]
    with _tf.TemporaryDirectory() as d:
        f, led = os.path.join(d, "c.md"), os.path.join(d, "seen.txt")
        open(f, "w", encoding="utf-8").write(H + _rec(1) + _rec(2, "`1978 · USA · Have: 900`") + _rec(3, "`1995 · USA · Have: 1`"))
        open(led, "w", encoding="utf-8").write("\ufeffm7  # [HIT] Old – Thing")
        with _cl.redirect_stdout(_io.StringIO()):
            cmd_export_seen(_ty.SimpleNamespace(path=f, out=led, max_have=499, min_year=1970, max_year=1989))
        ids67, titles67 = load_seen_entries(led)
    check("T67: export-seen writes only gate-passing records; ledger BOM/newline/[label] safe",
          ids67 == {"m7", "m1"} and titles67.get(_norm_title_key("Old – Thing")) == "m7", f"{ids67} {titles67}")

    # T68: highlight list line repeating a table record
    tbl = "| Artist | Title | Year | Have | Link |\n|---|---|---|---|---|\n| Art1 | Tit1 | 1983 | 48 | https://www.discogs.com/master/1 |\n"
    hl = "* Art1 – Tit1 (1983, Have 48) [D](https://www.discogs.com/master/1)\n"
    ok68 = [_audit(H + x)[0] for x in (hl + tbl, tbl + "## Picks\n" + hl)]
    bad68 = [_audit(H + tbl + "## Picks\n" + hl.replace("Have 48", "Have 900"))[0],
             _audit(H + tbl + "## Picks\n" + hl.replace("master/1", "master/5"))[0]]
    check("T68: matching highlight line is not a second record; conflicting/unknown one still fails",
          ok68 == [0, 0] and bad68 == [1, 1], f"ok={ok68} bad={bad68}")

    # T69: mine exits non-zero when every source errors
    g = vars(gate)
    real_miner = g["run_miner"]
    def _mine_rc(okc, js):
        g["run_miner"] = lambda *a, **k: {"query": "q", "elapsed_s": 0, "sources_ok": okc, "sources_total": 2, "errors": [], "hits": []}
        try:
            with _cl.redirect_stdout(_io.StringIO()):
                return cmd_mine(_ty.SimpleNamespace(query="q", max_per_source=1, timeout=1, exact_only=False, json=js))
        finally:
            g["run_miner"] = real_miner
    rc69 = [_mine_rc(0, False), _mine_rc(0, True), _mine_rc(1, False)]
    check("T69: mine exits non-zero only when all sources error", rc69 == [1, 1, 0], str(rc69))

    # T70: generic "Release - Topic" uploader carries no artist -> title phrase decides
    r70 = "Carthan Ensemble – Go To The Rock"
    g70 = [m(r70, "I Go To The Rock", "Release - Topic"), m(r70, "Completely Other Song", "Release - Topic"),
           m(r70, "Rock Of Ages", "Release - Topic"), m(r70, "Dottie Rambo - Go To The Rock", "Release - Topic"),
           m("The Light Bearers – Vol. 1: Boundless Love", "Boundless Love", "The Ambassadors - Topic"),
           m("Art – Thank You Lord", "I Just Want To Thank You Lord", "Release - Topic"), m("Art – Thank You Lord", "Thank You Lord Jesus", "Release - Topic")]
    vid = " https://youtu.be/aaaaaaaaaaa"
    class _Rel:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"title": "I Go To The Rock", "author_name": "Release - Topic"}).encode()
    real_open, real_sleep = urllib.request.urlopen, time.sleep
    with _tf.TemporaryDirectory() as d:
        f = os.path.join(d, "c.md")
        open(f, "w", encoding="utf-8").write(H + "* **Carthan Ensemble – Go To The Rock** (`1982 · USA · Have: 3` · [D](https://www.discogs.com/master/1))" + vid + "\n")
        buf = _io.StringIO()
        try:
            urllib.request.urlopen, time.sleep = (lambda req, timeout=0: _Rel()), (lambda s: None)
            with _cl.redirect_stdout(buf):
                rc70 = cmd_check_audio(_ty.SimpleNamespace(path=f, all=False, strict=True))
        finally:
            urllib.request.urlopen, time.sleep = real_open, real_sleep
    check("T70: generic Topic uploader matches on title phrase only, and says so",
          g70 == [True] + [False] * 6 and rc70 == 0 and "title only" in buf.getvalue(), f"{g70} {rc70} {buf.getvalue()[-200:]!r}")

    # T71: ambiguous slug resolved via API; every ignored path is reported
    def _fx(u, t):
        if "slug=thomas-bobwall" in u:
            return [{"title": {"rendered": "Thomas"}, "link": "https://dg.com/thomas-bobwall/", "content": {"rendered": "Body"}}]
        if "slug=" in u:
            return []
        if "/wp-json/" in u:
            return [{"title": {"rendered": "Newest"}, "link": "https://dg.com/newest/"}]
        raise RuntimeError("no")
    def _sd(u, **kw):
        return site_dig(u, fetcher=_fx, text_fetcher=lambda u, t: "<html><title>x</title></html>", **kw)
    hit, miss = _sd("https://dg.com/thomas-bobwall/", full=True), _sd("https://dg.com/no-such-post/")
    lst = [_sd("https://dg.com/" + x) for x in ("archive/2020/07", "2020/07/", "category/jazz", "tag/soul")]
    quiet = [_sd("https://dg.com/" + x) for x in ("", "feed")]
    check("T71: slug URL resolves to the post, else lists with a warning; listings warn about ignored path",
          hit["kind"] == "post" and hit["posts"][0]["title"] == "Thomas" and "warning" not in hit
          and miss["kind"] == "wp" and "no-such-post" in miss.get("warning", "")
          and all(r["kind"] == "wp" and "ignored" in r.get("warning", "") for r in lst) and "date" in lst[0]["warning"]
          and not any("warning" in r for r in quiet),
          f"{hit['kind']} {miss.get('warning')} {[r.get('warning') for r in lst + quiet]}")

    # T72: no prose-bullet guessing: every linked bullet without Have fails; "Bản khác" sections are non-qualified
    link = "[D](https://www.discogs.com/master/5)"
    forms = ["* **Carthan Ensemble:** *Go To The Rock* " + link + " · [Nghe](https://youtu.be/aaaaaaaaaaa)\n  **Stat:** 1995 · Have: 900\n",
             "* **Title:** 1982, USA, " + link + "\n", "* **Artist:** A, *B* " + link + " (900 người có)\n",
             "* **Pick:** Art–Album " + link + "\n", "1. **Pick:** X " + link + "\n"]
    bad72 = [_audit(H + _rec(1) + x)[0] for x in forms]
    prose = "- **Depois:** [X, 1998](https://www.discogs.com/release/38194230)\n"
    ok72 = [_audit(H + _rec(1) + f"## {h}\n" + prose)[0] for h in ("Bản khác của bài core", "Ban khac", "3. Bản khác")]
    check("T72: labelled bullets without Have fail; 'Bản khác' headings are non-qualified",
          bad72 == [1] * 5 and ok72 == [0] * 3, f"bad={bad72} ok={ok72}")

    # T73: archive.org file URLs are checked against the item's file list
    files = lambda u: (200, u, json.dumps({"result": [{"name": "01 Heaven Is.mp3"}, {"name": "B (1).mp3"}]}).encode())
    base = "https://archive.org/details/item"
    st73 = [check_alt_audio(base + x, files) for x in ("", "/01+Heaven+Is.mp3", "/01%20Heaven%20Is.mp3", "/NO-SUCH.mp3", "/B+(1")]
    check("T73: nonexistent archive.org file is DEAD; truncated name UNVERIFIED",
          st73 == ["LIVE", "LIVE", "LIVE", "DEAD", "UNVERIFIED"], str(st73))

    # T74: explicit, non-empty User-Agent (supports BATROC_USER_AGENT env override)
    check("T74: User-Agent is non-empty and explicitly configured",
          bool(USER_AGENT) and ("Google-Agent" in USER_AGENT or USER_AGENT.startswith("BATROC")), USER_AGENT)

    # T75: --full single-post excerpt is article text, not page menus
    menu = "<div id='menu'>Funky16Status! Home About</div><nav>Archive Links</nav>"
    pages = [menu + "<div class='entry-content'><p>Real article text about a 45.</p></div><footer>f</footer>",
             "<header>ログイン</header><article><p>Real article text about a 45.</p></article>",
             "<div id='topmenu'>Home About</div><h2 class='entry-title'>T</h2><div class=\"entry\"><p>Real article text about a 45.</p></div>"]
    ex = [site_dig("https://x.com/2020/01/a-post", full=True, text_fetcher=lambda u, t, h=h: "<html><title>T</title><body>" + h + "</body></html>",
                   fetcher=_fx)["posts"][0]["excerpt"] for h in pages]
    check("T75: single-post excerpt starts at the article body", all(e.startswith("Real article text") for e in ex), str(ex))

    # T76: --tag on WordPress is never dropped silently
    w76 = [_sd("https://dg.com/", query="soul", tag="jazz").get("warning", ""), _sd("https://dg.com/", tag="jazz").get("warning", "")]
    check("T76: WordPress warns that --tag is not a tag filter", all("--tag" in w for w in w76), str(w76))

    # T77: NTS episode with no tracklist exits non-zero
    g77 = vars(gate)
    real_nts = g77["nts_neighbors"]
    def _nts_rc(eps):
        g77["nts_neighbors"] = lambda *a, **k: {"ok": True, "query": "q", "episodes_checked": len(eps), "episodes": eps}
        try:
            with _cl.redirect_stdout(_io.StringIO()):
                return cmd_nts_neighbors(_ty.SimpleNamespace(target="q", window=2, max_episodes=1, match=None, timeout=1, json=False))
        finally:
            g77["nts_neighbors"] = real_nts
    ep0 = {"episode": "e", "url": "u", "total_tracks": 0, "matches": [], "all_tracks": []}
    rc77 = [_nts_rc([ep0]), _nts_rc([dict(ep0, total_tracks=3, all_tracks=["a"])]), _nts_rc([])]
    check("T77: nts-neighbors exits non-zero for a nonexistent/empty episode", rc77 == [1, 0, 0], str(rc77))

    # T78: missing crate path is a clean error
    res78 = []
    for cmd in ("audit", "check-audio", "playlist", "export-seen"):
        argv, err = sys.argv, _io.StringIO()
        try:
            sys.argv = ["batroc_gate.py", cmd, "/no/such/crate.md"]
            with _cl.redirect_stderr(err), _cl.redirect_stdout(_io.StringIO()):
                res78.append((main(), "not found" in err.getvalue()))
        except Exception as e:
            res78.append(type(e).__name__)
        finally:
            sys.argv = argv
    check("T78: missing crate path exits 2 with a message", res78 == [(2, True)] * 4, str(res78))

    # T79: Release - Topic exact equality after normalization (one word, A/B side, "(...)" suffix); substrings still fail
    rt = "Release - Topic"
    y79 = [m("Bibleway – Tears", "Tears", rt), m("The Lost Weekend – Trouble / Little Black Child", "Little Black Child", rt),
           m("Bibleway – Tears", "Tears (Remastered)", rt), m("Bibleway – Go To The Rock", "Go To The Rock (1982)", rt)]
    n79 = [m("Bibleway – Thank You Lord", "I Just Want To Thank You Lord", rt), m("Bibleway – Go To The Rock", "Never Go To The Rock Again", rt),
           m("Bibleway – Love", "Love Is The Key", rt), m("Bibleway – Tears", "Tears Of Joy (Remastered)", rt)]
    check("T79: generic uploader accepts exact titles after normalization only", all(y79) and not any(n79), f"yes={y79} no={n79}")

    # T80: under "Bản khác" only metadata-free prose is skipped; anything with record metadata is gated
    v = H + _rec(1) + "## Bản khác của bài core\n"
    lk = "[D](https://www.discogs.com/master/5)"
    bad80 = [_audit(v + x)[0] for x in (
        _rec(5, "`1995 · USA · Have: 900`"),
        "* **A – B** " + lk + " Have 900\n",
        "* **A:** *B* " + lk + "\n  **Stat:** 1995 · Have: 900\n",
        "* **Title:** 1982, USA, " + lk + "\n",
        "| Artist | Year | Have | Link |\n|---|---|---|---|\n| A | 1995 | 900 | https://www.discogs.com/master/5 |\n")]
    ok80 = [_audit(v + x)[0] for x in (
        "- **Depois:** [X, 1998](https://www.discogs.com/release/38194230) và [Y, 2021](https://www.discogs.com/release/2). Ngoài khung.\n",
        _rec(5))]
    check("T80: 'Bản khác' records are checked, prose is skipped", bad80 == [1] * 5 and ok80 == [0, 0], f"bad={bad80} ok={ok80}")

    # T81: "Bản khác" exempts only labelled prose whose link years are all out of range, and says so
    rl = "[D](https://www.discogs.com/release/9)"
    bad81 = [_audit(v + x)[0] for x in (
        "* **A – B** " + lk + "\n", "* **A – B** " + rl + "\n", "* [A – B (1995)](https://www.discogs.com/master/5)\n",
        "* **X:** [Y, 1982](https://www.discogs.com/master/5)\n", "* **A** " + lk + " (900 người có)\n",
        "* **X:** y " + lk + "\n1995 · Have: 900\n", "* **X:** [A – B, 1998](https://www.discogs.com/master/5)\n", "* **A** " + lk + "\n")]
    rc81, out81 = _audit(v + "- **Depois:** [X, 1998](https://www.discogs.com/release/38194230) và [Y, 2021](https://www.discogs.com/release/2). Ngoài khung.\n")
    check("T81: only clearly non-record prose is exempt under 'Bản khác', with a warning",
          bad81 == [1] * 8 and rc81 == 0 and "[PROSE-SKIPPED]" in out81, f"{bad81} {rc81} {out81}")

    # T82: version markers block a match; generic one-word titles are unverifiable
    marks = ("Karaoke", "Live", "Cover", "Instrumental", "Part 2", "Remix")
    n82 = [m("Bibleway – Tears", f"Tears ({x})", rt) for x in marks] + [m("Bibleway – Tears", "Bibleway - Tears [Karaoke Version]", "u")]
    y82 = [m("Bibleway – Tears", f"Tears ({x})", rt) for x in ("Remastered", "Album Version", "1982")]
    y82 += [m("Bibleway – Tears (Live)", "Tears (Live)", rt), m("Bibleway – Tears", "Bibleway - Tears (Official Audio)", "u")]
    def _ca2(title, rec):
        class _R2:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"title": title, "author_name": "Release - Topic"}).encode()
        real = urllib.request.urlopen, time.sleep
        with _tf.TemporaryDirectory() as d:
            f = os.path.join(d, "c.md")
            open(f, "w", encoding="utf-8").write(H + f"* **{rec}** (`1978 · USA · Have: 3` · [D](https://www.discogs.com/master/1)) https://youtu.be/aaaaaaaaaaa\n")
            buf = _io.StringIO()
            try:
                urllib.request.urlopen, time.sleep = (lambda req, timeout=0: _R2()), (lambda s: None)
                with _cl.redirect_stdout(buf):
                    rc = cmd_check_audio(_ty.SimpleNamespace(path=f, all=False, strict=True))
            finally:
                urllib.request.urlopen, time.sleep = real
        return rc, buf.getvalue()
    g82 = [_ca2(w, f"Bibleway – {w}") for w in ("Love", "Soul", "One", "Go")]
    check("T82: version markers fail; generic one-word Topic titles are UNVERIFIED",
          not any(n82) and all(y82) and all(rc == 1 and "1 unverified, 0 YouTube" in o and "[LIVE]" not in o for rc, o in g82),
          f"no={n82} yes={y82} {[o[-90:] for _, o in g82]}")

    # T83: initials-only artists match on the initials, never on a title word
    r83 = "I.N.D. – Into New Dimensions"
    a83 = [m(r83, "New Dimensions", "x"), m(r83, "Into The Night", "x"), m(r83, "I.N.D. - Stay Sweet", "x"), m(r83, "IND - Stay Sweet", "x"),
           m(r83, "Stay Sweet", "Into New Dimensions - Topic"), m(r83, "Stay Sweet", "In Deep - Topic")]
    check("T83: initials-only artist needs the initials", a83 == [False, False, True, True, True, False], str(a83))

    # T84: spaced / spelled Have numbers parse fully or not at all
    want84 = {"1, 200": None, "1  200": None, "1\u2019200": 1200, "2 thousand": 2000, "1 200": 1200, "1\u2007200": 1200,
              "1 200 000": 1200000, "1,200 300": None, "2,5k": 2500, "48 \u00b7 Want 3": 48, "251, Want 9": 251}
    got84 = {t: parse_markdown_crate_text(H + _rec(1, f"`1978 · USA · Have: {t}`"))[0]["have"] for t in want84}
    check("T84: Have never reads the leading digits of a longer number", got84 == want84, str(got84))

    # T85: records above the first ## are not skipped silently
    pre = [_audit(x + H + _rec(1))[0] for x in (_rec(2, "`1995 · Have: 900`"), "| A | 1995 | [D](https://www.discogs.com/master/7) |\n")]
    rc85, out85 = _audit("# C\nSeed: X, Master Have: 99 [Master](https://www.discogs.com/master/9)\n- Seed: [x](https://www.discogs.com/master/8)\n" + H + _rec(1))
    check("T85: preamble records fail; seed lines only warn", pre == [1, 1] and rc85 == 0 and out85.count("[PREAMBLE-LINK]") == 2, f"{pre} {rc85} {out85}")

    # T86: leftovers - adjacent rec. year, list highlight, archive names with () and ', WordPress tag filter
    rc86 = [_audit(H + _rec(1, "`1995 · USA · Have: 10`", tail=" (rec. 1979)"))[0],
            _audit(H + _rec(1) + "## Picks\n* Art1 – Tit1 (1978) [D](https://www.discogs.com/master/1)\n")[0]]
    u86 = parse_markdown_crate_text(H + _rec(1, tail=" [a](https://archive.org/details/i/B+(1).mp3) [b](https://archive.org/details/i/I'm+So.mp3)"))[0]["audio_urls"]
    eps = []
    def _wpt(u, t):
        eps.append(u)
        return [{"id": 7}] if "/tags?" in u else [{"title": {"rendered": "P"}, "link": "https://dg.com/p/"}]
    w86 = site_dig("https://dg.com/", query="soul", tag="Jazz", fetcher=_wpt)
    check("T86: adjacent rec. year, list highlight, archive URL chars and WordPress tag filter",
          rc86 == [0, 0] and u86 == ["https://archive.org/details/i/B+(1).mp3", "https://archive.org/details/i/I'm+So.mp3"]
          and "tags=7" in eps[-1] and "search=soul" in eps[-1] and "warning" not in w86, f"{rc86} {u86} {eps} {w86.get('warning')}")

    # T87: a highlight merges only into the same artist/title with no contradicting year or count
    u1 = "[D](https://www.discogs.com/master/1)"
    lrec = f"* **Ok – Ay** (`1978 · France · Have: 5` · {u1})\n"
    trec = f"| Artist | Title | Year | Have | Link |\n|---|---|---|---|---|\n| Ok | Ay | 1978 | 5 | {u1} |\n"
    bad87 = [_audit(H + t + "## Picks\n" + x)[0] for t in (lrec, trec) for x in (
        f"* **Zed – Never Checked** 1995 {u1} · 900 owners\n", f"* **Carthan Ensemble – Go To The Rock** {u1}\n",
        f"* **Zed – Ay** {u1}\n", f"* **Ok – Ay** 1995 {u1}\n", f"* **Ok – Ay** {u1} · 900 owners\n", f"* **Ok – Ay** {u1} · 900 người có\n")]
    tb = f"| Nghệ sĩ – đĩa | Năm | Have | Link |\n|---|---|---|---|\n| String Orchestra / Bogdanowicz – Captain Singleton Melodies | 1980 | 245 | {u1} |\n"
    ok87 = [_audit(H + x)[0] for x in (lrec + f"## Picks\n1. **Ok – *Ay*** (1978, Have 5): A1. {u1}\n",
            tb + f"## Picks\n3. **Dàn dây L. Bogdanowicz – Captain Singleton Melodies** (1980, Have 245): A4. {u1}\n")]
    check("T87: highlight merge needs matching artist/title and no contradiction", bad87 == [1] * 12 and ok87 == [0, 0], f"bad={bad87} ok={ok87}")

    # T88: initials need dotted/all-caps form (or the title too); full title still matches; markers are whole words
    ma, ind = "M.A. – Song", "I.N.D. – Into New Dimensions"
    y88 = [m(ma, "M.A. - Other", "u"), m(ma, "MA - Other", "u"), m(ma, "m.a. - x", "u"), m(ma, "Ma Song", "u"),
           m(ind, "Into New Dimensions", "x"), m("Voices Of Deliverance – Tears", "Voices Of Deliverance - Tears (Live)", "u") is False]
    n88 = [m(ma, "Ma Cherie", "x"), m(ma, "Ma! He is making eyes at me", "x"), m(ind, "Find Me", "x"), m(ind, "Into The Night", "x")]
    check("T88: initials and full-title matching", all(y88) and not any(n88), f"yes={y88} no={n88}")
    check("T89: a marker is allowed only if the record has it as a whole word",
          _other_version("Voices Of Deliverance – Tears", "Tears (Live)") and not _other_version("Bibleway – Tears (Live)", "Tears (Live)"))
    y90 = [m("Zed – Song", f"Zed - Song ({x})", "u") for x in ("Part 1 & 2", "Pt. 1 and Pt. 2", "Front Cover", "Album Cover Art")]
    n90 = [m("Zed – Song", f"Zed - Song ({x})", "u") for x in ("Part 2", "Cover", "Cover Version")]
    check("T90: 'Part 1 & 2' and 'Front Cover' are not other versions", all(y90) and not any(n90), f"yes={y90} no={n90}")

    # T91: only a thousands form joins digit groups
    want91 = {"48, 2 LP": 48, '45, 7"': 45, "266, 45 rpm": 266, "48 2 copies": 48, "48. 2nd press": 48, "48, 1979": 48,
              "1 200": 1200, "1.200": 1200, "1\u2019200": 1200, "1.200, 45 rpm": 1200, "1, 200": None, "266, 450 rpm": None,
              "1,5": None, "48,2": None, "1  200": None}
    got91 = {}
    for t in want91:
        r = parse_markdown_crate_text(H + _rec(1, f"`1978 · USA · Have: {t}`"))
        got91[t] = r[0]["have"]
    check("T91: first number parses unless the digits form a thousands group", got91 == want91,
          str({k: v for k, v in got91.items() if v != want91[k]}))

    r92 = "Симеон Щерев Квартет (Simeon Shterev Quartet) - Simeon Shterev Quartet"
    a92 = [m(r92, "Simeon Shterev Quartet - Sunset-Sunrise", "Alex"), m(r92, "Симеон Щерев Квартет - Memory", "Alex"),
           m("Simeon Shterev Quartet (Симеон Щерев Квартет) - LP", "Симеон Щерев Квартет - Memory", "Alex"),
           m(r92, "Milcho Leviev Quartet - Sunset", "Alex"), m("Sunbirds (Munich Band) - Zagara", "Munich Band - Ocean Song", "x")]
    check("T92: 'Native (Latin)' artist matches either script; same-script brackets are not an alias",
          a92 == [True, True, True, False, False], str(a92))

    def _ca93(code, strict):
        def _open(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, code, "x", None, None)
        real = urllib.request.urlopen, time.sleep
        with _tf.TemporaryDirectory() as d:
            f = os.path.join(d, "c.md")
            open(f, "w", encoding="utf-8").write(H + _rec(1).rstrip("\n") + " https://youtu.be/aaaaaaaaaaa\n")
            buf = _io.StringIO()
            try:
                urllib.request.urlopen, time.sleep = _open, (lambda s: None)
                with _cl.redirect_stdout(buf):
                    rc = cmd_check_audio(_ty.SimpleNamespace(path=f, all=False, strict=strict))
            finally:
                urllib.request.urlopen, time.sleep = real
        return rc, buf.getvalue()
    g93 = [_ca93(c, True) for c in (401, 403, 404)]
    check("T93: oEmbed 401/403 is UNVERIFIED with a reason, 404 is DEAD; all fail --strict",
          [rc for rc, _ in g93] == [1, 1, 1] and all("[UNVERIFIED %d]" % c in o and "embed" in o and "0 dead, 1 unverified" in o for c, (_, o) in zip((401, 403), g93))
          and "[DEAD 404]" in g93[2][1], str([o[-200:] for _, o in g93]))

    skill94 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "SKILL.md")
    if os.path.exists(skill94):
        fmt = open(skill94, encoding="utf-8").read().split("## Output Format", 1)[1]
        ex = re.search(r"```markdown\n(.*?)```", fmt, re.DOTALL)
        rc94, out94 = _audit(ex.group(1)) if ex else (None, "no fenced example")
        with _tf.TemporaryDirectory() as d:
            f = os.path.join(d, "c.md")
            open(f, "w", encoding="utf-8").write(ex.group(1) if ex else "")
            r94 = subprocess.run([sys.executable, "-I", "-B", os.path.abspath(__file__), "audit", f, "--require-have-date", "--fail-echo"], capture_output=True, text=True, timeout=30)
        check("T94: the SKILL.md output example passes the delivery gate as written",
              r94.returncode == 0 and "Records: 1 " in r94.stdout, r94.stdout[-300:] or out94)

    import http.client as _hc

    class _R95:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            raise _hc.IncompleteRead(b"<p>half", 100)

    real95, err95 = urllib.request.urlopen, _io.StringIO()
    try:
        urllib.request.urlopen = lambda req, timeout=0: _R95()
        with _cl.redirect_stderr(err95):
            got95 = _http_get_text("https://example.test/shows.htm")
    finally:
        urllib.request.urlopen = real95
    w95 = err95.getvalue()
    check("T95: a truncated text fetch returns the partial data and warns once, naming the URL",
          got95 == "<p>half" and len(w95.splitlines()) == 1 and "https://example.test/shows.htm" in w95, repr((got95, w95)))


    # --- v14.0 E-Diggin TDD Suite (T96-T110) ---
    try:
        c96_a = _canonical_discogs_url("https://www.discogs.com/fr/master/12345-Some-Artist-Album?utm=1")
        c96_b = _canonical_discogs_url("https://discogs.com/release/98765")
        c96_c = _canonical_discogs_url("https://example.com/master/12345")
        check("T96: _canonical_discogs_url normalizes localized/slugged URLs & rejects non-Discogs",
              c96_a == "https://www.discogs.com/master/12345" and c96_b == "https://www.discogs.com/release/98765" and c96_c == "",
              repr((c96_a, c96_b, c96_c)))
    except Exception as e96:
        check("T96: _canonical_discogs_url normalizes localized/slugged URLs & rejects non-Discogs", False, f"{type(e96).__name__}: {e96}")

    try:
        with _tf.TemporaryDirectory() as d97:
            db97 = os.path.join(d97, "mb_cache.sqlite")
            sqli_key = "artist:' OR '1'='1; DROP TABLE mb_cache;--"
            _mb_cache_set(db97, sqli_key, {"ok": True}, now=1000.0)
            hit97 = _mb_cache_get(db97, sqli_key, ttl=3600.0, now=1500.0)
            miss97 = _mb_cache_get(db97, sqli_key, ttl=3600.0, now=5000.0)
            check("T97: SQLite MB cache handles SQLi keys safely and enforces TTL",
                  hit97 == {"ok": True} and miss97 is None, repr((hit97, miss97)))
    except Exception as e97:
        check("T97: SQLite MB cache handles SQLi keys safely and enforces TTL", False, f"{type(e97).__name__}: {e97}")

    try:
        mb_fixtures = {
            "artist:mbid-A": {
                "id": "mbid-A", "name": "Arranger A", "country": "FR",
                "relations": [
                    {"type": "member of band", "direction": "forward", "artist": {"id": "mbid-B", "name": "Group B"}},
                ],
            },
            "artist:mbid-B": {
                "id": "mbid-B", "name": "Group B", "country": "FR",
                "relations": [
                    {"type": "member of band", "direction": "backward", "artist": {"id": "mbid-A", "name": "Arranger A"}},
                ],
            },
            "rgs:mbid-A": {
                "release-groups": [
                    {"id": "rg-1", "title": "1976 Gem", "first-release-date": "1976-04", "primary-type": "Album"},
                    {"id": "rg-2", "title": "1998 Reissue", "first-release-date": "1998", "primary-type": "Album"},
                ]
            },
            "rgs:mbid-B": {
                "release-groups": [
                    {"id": "rg-3", "title": "1982 Deep Cut", "first-release-date": "1982", "primary-type": "Single"},
                ]
            },
        }
        calls98 = []
        def fake_mb_fetch(kind, ident):
            calls98.append((kind, ident))
            return mb_fixtures[f"{kind}:{ident}"]
        g98 = _mb_traverse_graph(["mbid-A"], max_hops=2, min_year=1970, max_year=1989, fetch_fn=fake_mb_fetch)
        titles98 = sorted(r["title"] for r in g98["releases"])
        check("T98: _mb_traverse_graph traverses 2 hops, filters 1970-1989, and prevents cycles",
              titles98 == ["1976 Gem", "1982 Deep Cut"] and len(g98["artists"]) == 2 and calls98.count(("artist", "mbid-A")) == 1,
              repr((titles98, len(g98["artists"]), calls98)))
    except Exception as e98:
        check("T98: _mb_traverse_graph traverses 2 hops, filters 1970-1989, and prevents cycles", False, f"{type(e98).__name__}: {e98}")

    try:
        def fake_url_fetch(url):
            assert "resource=https%3A%2F%2Fwww.discogs.com%2Fmaster%2F555" in url
            return {
                "relations": [
                    {"type": "discogs", "artist": {"id": "mbid-X", "name": "Seed Artist"}},
                    {"type": "discogs", "release_group": {"id": "rg-555", "title": "Seed LP"}},
                ]
            }
        res99 = _mb_resolve_target("https://www.discogs.com/fr/master/555-Seed-LP", fetch_json_fn=fake_url_fetch)
        check("T99: _mb_resolve_target maps Discogs URL to MusicBrainz artist MBIDs",
              "mbid-X" in res99["artist_ids"] and res99["resolved_via"] == "discogs-url", repr(res99))
    except Exception as e99:
        check("T99: _mb_resolve_target maps Discogs URL to MusicBrainz artist MBIDs", False, f"{type(e99).__name__}: {e99}")

    try:
        err100 = _io.StringIO()
        real_mb_http = _disc._http_get_json
        def boom_json(url, timeout=7.0):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        ns100 = argparse.Namespace(target="https://www.discogs.com/master/999999999", hops=1, min_year=1970, max_year=1989, max=10, cache="", timeout=2.0, json=False)
        _disc._http_get_json = boom_json
        try:
            with _cl.redirect_stderr(err100):
                rc100 = cmd_mb_graph(ns100)
        finally:
            _disc._http_get_json = real_mb_http
        check("T100: cmd_mb_graph exits non-zero with stderr message on 404/network error",
              rc100 != 0 and ("404" in err100.getvalue() or "ERROR" in err100.getvalue()), repr((rc100, err100.getvalue())))
    except Exception as e100:
        check("T100: cmd_mb_graph exits non-zero with stderr message on 404/network error", False, f"{type(e100).__name__}: {e100}")

    try:
        it_payload = {
            "contents": {"twoColumnSearchResultsRenderer": {"primaryContents": {"sectionListRenderer": {"contents": [
                {"itemSectionRenderer": {"contents": [
                    {"promotedSparklesWebRenderer": {"id": "ad1"}},
                    {"videoRenderer": {
                        "videoId": "abcDEF12345",
                        "title": {"runs": [{"text": "Rare 1977 French Library LP"}]},
                        "lengthText": {"simpleText": "4:18"},
                        "ownerText": {"runs": [{"text": "Vinyle Archéologie", "navigationEndpoint": {"browseEndpoint": {"browseId": "UC1234567890"}}}]},
                        "shortViewCountText": {"simpleText": "1.2K views"},
                    }},
                    {"videoRenderer": {
                        "videoId": "abcDEF12345",
                        "title": {"runs": [{"text": "Duplicate Video"}]},
                    }},
                    {"videoRenderer": {
                        "videoId": "xyz98765432",
                        "title": {"simpleText": "B-Side Break 45rpm"},
                        "lengthText": {"simpleText": "3:05"},
                        "longBylineText": {"runs": [{"text": "Midwest 45s", "navigationEndpoint": {"browseEndpoint": {"browseId": "UC9999999999"}}}]},
                    }},
                ]}}
            ]}}}}
        }
        v101 = _parse_innertube_search(it_payload, max_results=5)
        check("T101: _parse_innertube_search extracts video/duration/channel_id, skips ads & deduplicates",
              len(v101) == 2 and v101[0]["video_id"] == "abcDEF12345" and v101[0]["channel_id"] == "UC1234567890" and v101[0]["duration"] == "4:18" and v101[1]["channel"] == "Midwest 45s",
              repr(v101))
    except Exception as e101:
        check("T101: _parse_innertube_search extracts video/duration/channel_id, skips ads & deduplicates", False, f"{type(e101).__name__}: {e101}")

    try:
        v102_a = _parse_innertube_search({}, max_results=5)
        v102_b = _parse_innertube_search({"contents": None}, max_results=5)
        check("T102: _parse_innertube_search handles empty/malformed JSON cleanly",
              v102_a == [] and v102_b == [], repr((v102_a, v102_b)))
    except Exception as e102:
        check("T102: _parse_innertube_search handles empty/malformed JSON cleanly", False, f"{type(e102).__name__}: {e102}")

    try:
        err103 = _io.StringIO()
        real_post = _disc._http_post_json
        def boom_post(url, payload, timeout=8.0):
            raise urllib.error.URLError("connection refused")
        ns103 = argparse.Namespace(query="rare 1977 library", max=5, timeout=2.0, json=False)
        _disc._http_post_json = boom_post
        try:
            with _cl.redirect_stderr(err103):
                rc103 = cmd_yt_search(ns103)
        finally:
            _disc._http_post_json = real_post
        check("T103: cmd_yt_search exits non-zero with stderr message on network failure",
              rc103 != 0 and "ERROR" in err103.getvalue(), repr((rc103, err103.getvalue())))
    except Exception as e103:
        check("T103: cmd_yt_search exits non-zero with stderr message on network failure", False, f"{type(e103).__name__}: {e103}")

    skill104 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "SKILL.md")
    if os.path.exists(skill104):
        raw104 = open(skill104, encoding="utf-8").read()
        size104 = len(raw104.encode("utf-8"))
        ok104 = (
            size104 <= 14500
            and "name: batroc-e-diggin" in raw104[:200]
            and "description: Use when" in raw104[:400]
            and "mb-graph" in raw104
            and "yt-search" in raw104
        )
        check("T104: SKILL.md stays <=14.5KB, valid frontmatter, documents mb-graph & yt-search",
              ok104, f"size={size104}")


    try:
        import gzip as _gz
        gz_bytes = _gz.compress(json.dumps({"ok": "gzipped"}).encode("utf-8"))
        class _GzipResp:
            headers = {"Content-Encoding": "gzip"}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return gz_bytes
        real_open105 = urllib.request.urlopen
        try:
            urllib.request.urlopen = lambda req, timeout=0: _GzipResp()
            got105 = _http_post_json("https://example.test/search", {"q": "test"})
        finally:
            urllib.request.urlopen = real_open105
        check("T105: _http_post_json decompresses Content-Encoding: gzip responses cleanly",
              got105 == {"ok": "gzipped"}, repr(got105))
    except Exception as e105:
        check("T105: _http_post_json decompresses Content-Encoding: gzip responses cleanly", False, f"{type(e105).__name__}: {e105}")

    try:
        attempts106 = [0]
        real_get106 = _disc._http_get_json
        real_sleep106 = time.sleep
        def flaky_503(url, timeout=7.0):
            attempts106[0] += 1
            if attempts106[0] < 3:
                raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
            return {"artists": [{"id": "mbid-ok"}]}
        _disc._http_get_json = flaky_503
        time.sleep = lambda _s: None
        try:
            got106 = _mb_get_json_cached("https://musicbrainz.org/ws/2/test106", cache_path="", timeout=2.0)
        finally:
            _disc._http_get_json = real_get106
            time.sleep = real_sleep106
        check("T106: _mb_get_json_cached retries transient 503/429 and returns data on recovery",
              got106 == {"artists": [{"id": "mbid-ok"}]} and attempts106[0] == 3, repr((attempts106[0], got106)))
    except Exception as e106:
        check("T106: _mb_get_json_cached retries transient 503/429 and returns data on recovery", False, f"{type(e106).__name__}: {e106}")


    try:
        weird_it = {
            "contents": {"twoColumnSearchResultsRenderer": {"primaryContents": {"sectionListRenderer": {"contents": [
                {"itemSectionRenderer": {"contents": [
                    {"videoRenderer": {"videoId": 12345, "title": {"simpleText": "Bad Int ID"}}},
                    {"videoRenderer": {
                        "videoId": "validID1234",
                        "title": {"simpleText": "Good Video Null Nav"},
                        "ownerText": {"runs": [{"text": "Some Channel", "navigationEndpoint": None}]},
                    }},
                ]}}
            ]}}}}
        }
        v107 = _parse_innertube_search(weird_it, max_results=5)
        check("T107: _parse_innertube_search survives null navigationEndpoint & non-string videoId",
              len(v107) == 1 and v107[0]["video_id"] == "validID1234" and v107[0]["channel_id"] == "", repr(v107))
    except Exception as e107:
        check("T107: _parse_innertube_search survives null navigationEndpoint & non-string videoId", False, f"{type(e107).__name__}: {e107}")

    try:
        with _tf.TemporaryDirectory() as d108:
            db108 = os.path.join(d108, "corrupt_ts.sqlite")
            c108 = sqlite3.connect(db108)
            c108.execute("CREATE TABLE mb_cache (cache_key TEXT PRIMARY KEY, fetched_at TEXT, payload TEXT)")
            c108.execute("INSERT INTO mb_cache VALUES (?, ?, ?)", ("k1", "not_a_float", json.dumps({"ok": 1})))
            c108.commit()
            c108.close()
            got108 = _mb_cache_get(db108, "k1")
            check("T108: _mb_cache_get treats corrupted non-numeric fetched_at as cache miss",
                  got108 is None, repr(got108))
    except Exception as e108:
        check("T108: _mb_cache_get treats corrupted non-numeric fetched_at as cache miss", False, f"{type(e108).__name__}: {e108}")

    try:
        def fake_rg_only(url):
            if "/ws/2/url?" in url:
                return {"relations": [{"type": "discogs", "release-group": {"id": "rg-only-1"}}]}
            if "/ws/2/release-group/rg-only-1" in url:
                return {"artist-credit": [{"artist": {"id": "mbid-rg-artist"}}]}
            raise AssertionError(url)
        r109 = _mb_resolve_target("https://www.discogs.com/release/777", fetch_json_fn=fake_rg_only)
        attempts109 = [0]
        real_get109 = _disc._http_get_json
        real_sleep109 = time.sleep
        def always_503(url, timeout=7.0):
            attempts109[0] += 1
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
        _disc._http_get_json = always_503
        time.sleep = lambda _s: None
        exhausted109 = False
        try:
            _mb_get_json_cached("https://musicbrainz.org/ws/2/test109", cache_path="", timeout=2.0, retries=3)
        except urllib.error.HTTPError as he109:
            exhausted109 = (he109.code == 503 and attempts109[0] == 3)
        finally:
            _disc._http_get_json = real_get109
            time.sleep = real_sleep109
        check("T109: release-group artist-credit fallback works & 503 retry exhaustion raises after 3 tries",
              r109["artist_ids"] == ["mbid-rg-artist"] and exhausted109, repr((r109, attempts109[0], exhausted109)))
    except Exception as e109:
        check("T109: release-group artist-credit fallback works & 503 retry exhaustion raises after 3 tries", False, f"{type(e109).__name__}: {e109}")

    try:
        err110 = _io.StringIO()
        ns110 = argparse.Namespace(target="   ", hops=1, min_year=1970, max_year=1989, max=10, cache="", timeout=2.0, json=False)
        with _cl.redirect_stderr(err110):
            rc110 = cmd_mb_graph(ns110)
        check("T110: cmd_mb_graph exits rc=2 on empty/whitespace target (consistent with yt-search)",
              rc110 == 2 and "ERROR" in err110.getvalue(), repr((rc110, err110.getvalue())))
    except Exception as e110:
        check("T110: cmd_mb_graph exits rc=2 on empty/whitespace target (consistent with yt-search)", False, f"{type(e110).__name__}: {e110}")


    # --- v14.1 Modular Refactor & Contract Tests (T111-T115) ---
    gate_lines111 = len(open(gate.__file__, encoding="utf-8").readlines())
    check("T111: batroc_gate.py stays modular (<= 2200 lines) with batroc_discovery & batroc_tests split",
          gate_lines111 <= 2200 and os.path.isfile(os.path.join(os.path.dirname(gate.__file__), "batroc_discovery.py")) and os.path.isfile(os.path.join(os.path.dirname(gate.__file__), "batroc_tests.py")),
          f"gate_lines={gate_lines111}")

    r112 = subprocess.run([sys.executable, "-I", "-B", gate.__file__, "mb-graph", "   ", "--cache", ""], capture_output=True, text=True, timeout=30)
    check("T112: python3 -I isolated mode imports batroc_discovery cleanly & rejects empty mb-graph with rc=2",
          r112.returncode == 2 and "ERROR" in r112.stderr, repr((r112.returncode, r112.stderr)))

    try:
        out113 = _io.StringIO()
        real_mb113 = _disc._mb_get_json_cached
        def fake_mb113(url, cache_path="", timeout=8.0, retries=3):
            if "/ws/2/artist?query=" in url:
                return {"artists": [{"id": "mbid-113"}]}
            if "/ws/2/artist/mbid-113" in url:
                return {"id": "mbid-113", "name": "Test Artist", "country": "FR", "relations": []}
            if "/ws/2/release-group?" in url:
                return {"release-groups": [{"id": "rg-113", "title": "1977 LP", "first-release-date": "1977", "primary-type": "Album"}]}
            raise AssertionError(url)
        _disc._mb_get_json_cached = fake_mb113
        try:
            ns113 = argparse.Namespace(target="Test Artist", hops=1, min_year=1970, max_year=1989, max=5, cache="", timeout=2.0, json=True)
            with _cl.redirect_stdout(out113):
                rc113 = cmd_mb_graph(ns113)
        finally:
            _disc._mb_get_json_cached = real_mb113
        j113 = json.loads(out113.getvalue())
        check("T113: mb-graph --json emits valid JSON with resolved/artists/edges/releases keys",
              rc113 == 0 and set(["resolved", "artists", "edges", "releases"]).issubset(j113.keys()) and j113["releases"][0]["title"] == "1977 LP",
              out113.getvalue()[:200])
    except Exception as e113:
        check("T113: mb-graph --json emits valid JSON with resolved/artists/edges/releases keys", False, f"{type(e113).__name__}: {e113}")

    try:
        out114 = _io.StringIO()
        real_post114 = _disc._http_post_json
        _disc._http_post_json = lambda url, payload, timeout=8.0: {
            "contents": {"twoColumnSearchResultsRenderer": {"primaryContents": {"sectionListRenderer": {"contents": [
                {"itemSectionRenderer": {"contents": [
                    {"videoRenderer": {"videoId": "vid114abcde", "title": {"simpleText": "Test Vinyl Rip"}, "lengthText": {"simpleText": "3:45"}}}
                ]}}
            ]}}}}
        }
        try:
            ns114 = argparse.Namespace(query="test vinyl", max=5, timeout=2.0, json=True)
            with _cl.redirect_stdout(out114):
                rc114 = cmd_yt_search(ns114)
        finally:
            _disc._http_post_json = real_post114
        j114 = json.loads(out114.getvalue())
        check("T114: yt-search --json emits valid JSON list with video_id/url/title/duration/channel_id",
              rc114 == 0 and isinstance(j114, list) and len(j114) == 1 and j114[0]["video_id"] == "vid114abcde" and "channel_id" in j114[0],
              out114.getvalue()[:200])
    except Exception as e114:
        check("T114: yt-search --json emits valid JSON list with video_id/url/title/duration/channel_id", False, f"{type(e114).__name__}: {e114}")

    try:
        with _tf.TemporaryDirectory() as d115:
            nested115 = os.path.join(d115, "sub", "dir", "cache.sqlite")
            _mb_cache_set(nested115, "k115", {"nested": True}, now=100.0)
            got115 = _mb_cache_get(nested115, "k115", ttl=60.0, now=120.0)
            check("T115: _mb_cache_set auto-creates nested parent directories cleanly",
                  os.path.isfile(nested115) and got115 == {"nested": True}, repr(got115))
    except Exception as e115:
        check("T115: _mb_cache_set auto-creates nested parent directories cleanly", False, f"{type(e115).__name__}: {e115}")


    # T116: runtime USER_AGENT mutation stays synced & plugin.json (if present) is valid 14.1.0 JSON
    orig_ua116 = gate.USER_AGENT
    try:
        gate.USER_AGENT = "AuditSyncProbe/1.0"
        ua_synced116 = (_disc._active_user_agent() == "AuditSyncProbe/1.0")
    finally:
        gate.USER_AGENT = orig_ua116
    pj116 = os.path.join(os.path.dirname(gate.__file__), "..", "..", "..", ".claude-plugin", "plugin.json")
    pj_ok116 = True
    if os.path.exists(pj116):
        pj_ok116 = (os.path.getsize(pj116) > 0 and json.loads(open(pj116, encoding="utf-8").read()).get("version") == "14.1.0")
    check("T116: runtime USER_AGENT stays synced across modules & plugin.json is valid 14.1.0",
          ua_synced116 and pj_ok116, repr((ua_synced116, pj_ok116)))

    # T117: Label names with 4-digit numbers (e.g. "Editions Montparnasse 2000") must not hijack standalone release year
    t117_ok_md = """Have đọc trên Discogs ngày 2026-12-24.
## Crate Mở Ngay
* **Yan Tregger - *Pictures (Pop Sound)*** (`Editions Montparnasse 2000 – MP 44 | 1975 · France · Have: 115` · [Discogs](https://www.discogs.com/master/919509))
  * **Vì sao hay:** Library · **Mở:** A1 · **Nghe:** [Track](https://youtu.be/F4zJV5NNCMA) · **Đường nối:** Seed -> MP 44
"""
    t117_bad_md = """Have đọc trên Discogs ngày 2026-12-24.
## Crate Mở Ngay
* **Fake Artist - *Modern Reissue*** (`Editions Montparnasse 2000 – MP 99 | 1995 · France · Have: 115` · [Discogs](https://www.discogs.com/master/919510))
  * **Vì sao hay:** Library · **Mở:** A1 · **Nghe:** [Track](https://youtu.be/F4zJV5NNCMA) · **Đường nối:** Seed -> MP 99
"""
    _f117_ok = gate.audit_records(gate.parse_markdown_crate_text(t117_ok_md), set())['failures']
    _f117_bad = gate.audit_records(gate.parse_markdown_crate_text(t117_bad_md), set())['failures']
    check(
        "T117: label name with '2000' does not hijack standalone release year (1975 passes, 1995 fails)",
        not any("[YEAR-FAIL]" in f for f in _f117_ok)
        and any("[YEAR-FAIL]" in f and "1995" in f for f in _f117_bad),
        f"ok_fails={_f117_ok}, bad_fails={_f117_bad}",
    )

    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"=== BATROC SELF-TEST: {passed}/{len(checks)} PASSED ===")
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f" -> {detail}"))
    return 0 if passed == len(checks) else 1


