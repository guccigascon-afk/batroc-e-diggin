#!/usr/bin/env python3
"""BATROC E-Diggin Discovery Module — Zero-dep stdlib MusicBrainz People Graph & YouTube InnerTube."""

import gzip
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = os.environ.get(
    "BATROC_USER_AGENT",
    "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)",
).strip()


def _active_user_agent() -> str:
    for mod_name in ("batroc_gate", "__main__"):
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        if mod_name == "__main__":
            mod_file = str(getattr(mod, "__file__", "") or "")
            if not mod_file.endswith("batroc_gate.py"):
                continue
        ua = getattr(mod, "USER_AGENT", None)
        if isinstance(ua, str):
            return ua
    return USER_AGENT


def _read_json_response(resp) -> object:
    raw = resp.read()
    headers = getattr(resp, "headers", None) or {}
    enc = (headers.get("Content-Encoding") or "").lower()
    if enc == "gzip":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8", errors="ignore"))


def _http_get_json(url: str, timeout: float = 7.0) -> object:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _active_user_agent(), "Accept": "application/json", "Accept-Encoding": "gzip"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return _read_json_response(r)


def _http_post_json(url: str, payload: dict, timeout: float = 8.0) -> object:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": _active_user_agent(),
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return _read_json_response(r)




# --- v14.0 Pure E-Diggin: Keyless MusicBrainz People Graph & InnerTube Search ---
MB_API = "https://musicbrainz.org/ws/2"
RE_DISCOGS_CANON = re.compile(
    r"https?://(?:www\.)?discogs\.com/(?:[a-z]{2}/)?(master|release|artist)/(\d+)",
    re.IGNORECASE,
)
RE_MBID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_MB_LAST_REQ = [0.0]


def _canonical_discogs_url(url: str) -> str:
    m = RE_DISCOGS_CANON.search((url or "").strip())
    if not m:
        return ""
    return f"https://www.discogs.com/{m.group(1).lower()}/{m.group(2)}"


def _mb_cache_get(db_path: str, key: str, ttl: float = 604800.0, now: float | None = None):
    if not db_path or not os.path.exists(db_path):
        return None
    ts = time.time() if now is None else now
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS mb_cache (cache_key TEXT PRIMARY KEY, fetched_at REAL NOT NULL, payload TEXT NOT NULL)"
        )
        row = conn.execute(
            "SELECT fetched_at, payload FROM mb_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        if not row:
            return None
        fetched_at, payload = row
        try:
            fetched_num = float(fetched_at)
        except (TypeError, ValueError):
            return None
        if (ts - fetched_num) > ttl:
            return None
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            return None
    finally:
        conn.close()


def _mb_cache_set(db_path: str, key: str, obj: object, now: float | None = None) -> None:
    if not db_path:
        return
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    ts = time.time() if now is None else now
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS mb_cache (cache_key TEXT PRIMARY KEY, fetched_at REAL NOT NULL, payload TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO mb_cache (cache_key, fetched_at, payload) VALUES (?, ?, ?)",
            (key, float(ts), json.dumps(obj, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()


def _mb_get_json_cached(url: str, cache_path: str = "", timeout: float = 8.0, retries: int = 3) -> object:
    if cache_path:
        cached = _mb_cache_get(cache_path, url)
        if cached is not None:
            return cached
    last_err = None
    for attempt in range(max(1, retries)):
        wait = 1.05 - (time.monotonic() - _MB_LAST_REQ[0])
        if wait > 0:
            time.sleep(wait)
        _MB_LAST_REQ[0] = time.monotonic()
        try:
            data = _http_get_json(url, timeout=timeout)
            if cache_path and isinstance(data, dict):
                _mb_cache_set(cache_path, url, data)
            return data
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 503) and attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    raise last_err


def _mb_resolve_target(target: str, fetch_json_fn=None) -> dict:
    """Resolve a Discogs URL, MBID, or artist name into seed MusicBrainz artist MBIDs."""
    t = (target or "").strip()
    if not t:
        raise ValueError("empty target")
    fetcher = fetch_json_fn or _http_get_json
    canon = _canonical_discogs_url(t)
    if canon:
        q = urllib.parse.quote(canon, safe="")
        url = f"{MB_API}/url?resource={q}&inc=artist-rels+release-rels+release-group-rels&fmt=json"
        data = fetcher(url)
        if not isinstance(data, dict):
            raise ValueError("unexpected MusicBrainz url response")
        artist_ids, rg_ids = [], []
        for rel in data.get("relations") or []:
            if not isinstance(rel, dict):
                continue
            art = rel.get("artist")
            if isinstance(art, dict) and art.get("id") and art["id"] not in artist_ids:
                artist_ids.append(art["id"])
            rg = rel.get("release_group") or rel.get("release-group")
            if isinstance(rg, dict) and rg.get("id") and rg["id"] not in rg_ids:
                rg_ids.append(rg["id"])
        # If Discogs master/release URL only linked to a release-group, resolve its artist-credits
        if not artist_ids and rg_ids:
            rg_url = f"{MB_API}/release-group/{rg_ids[0]}?inc=artist-credits&fmt=json"
            rg_data = fetcher(rg_url)
            if isinstance(rg_data, dict):
                for ac in rg_data.get("artist-credit") or []:
                    art = (ac or {}).get("artist") if isinstance(ac, dict) else None
                    if isinstance(art, dict) and art.get("id") and art["id"] not in artist_ids:
                        artist_ids.append(art["id"])
        return {"resolved_via": "discogs-url", "canonical_url": canon, "artist_ids": artist_ids, "rg_ids": rg_ids}

    if RE_MBID.match(t):
        return {"resolved_via": "mbid", "artist_ids": [t.lower()], "rg_ids": []}

    q_exact = urllib.parse.quote(f'artist:"{t}"')
    data = fetcher(f"{MB_API}/artist?query={q_exact}&limit=3&fmt=json")
    artists = (data.get("artists") or []) if isinstance(data, dict) else []
    if not artists:
        q_loose = urllib.parse.quote(t)
        data = fetcher(f"{MB_API}/artist?query={q_loose}&limit=3&fmt=json")
        artists = (data.get("artists") or []) if isinstance(data, dict) else []
    artist_ids = [a["id"] for a in artists[:1] if isinstance(a, dict) and a.get("id")]
    return {"resolved_via": "artist-search", "artist_ids": artist_ids, "rg_ids": []}


def _mb_traverse_graph(
    seed_artist_ids: list[str],
    max_hops: int = 1,
    min_year: int = 1970,
    max_year: int = 1989,
    max_neighbors: int = 8,
    fetch_fn=None,
) -> dict:
    """Cycle-safe BFS over MusicBrainz artist relations and 1970-1989 release-groups."""
    hops = max(1, min(int(max_hops), 2))
    visited: set[str] = set()
    seen_rgs: set[str] = set()
    artists_out: list[dict] = []
    edges_out: list[dict] = []
    releases_out: list[dict] = []
    frontier = [(aid, 0) for aid in seed_artist_ids if aid]

    while frontier:
        aid, depth = frontier.pop(0)
        if aid in visited:
            continue
        visited.add(aid)
        adata = fetch_fn("artist", aid)
        if not isinstance(adata, dict):
            continue
        aname = adata.get("name") or aid
        discogs_urls = []
        neighbor_count = 0
        for rel in adata.get("relations") or []:
            if not isinstance(rel, dict):
                continue
            rtype = rel.get("type") or ""
            u = rel.get("url")
            if isinstance(u, dict) and "discogs.com/" in (u.get("resource") or ""):
                discogs_urls.append(u["resource"])
            nbr = rel.get("artist")
            if isinstance(nbr, dict) and nbr.get("id") and nbr["id"] != aid:
                edges_out.append({
                    "from": aname,
                    "from_id": aid,
                    "role": rtype,
                    "to": nbr.get("name") or nbr["id"],
                    "to_id": nbr["id"],
                    "hop": depth + 1,
                })
                if depth + 1 < hops and nbr["id"] not in visited and neighbor_count < max_neighbors:
                    frontier.append((nbr["id"], depth + 1))
                    neighbor_count += 1

        artists_out.append({
            "id": aid,
            "name": aname,
            "country": adata.get("country") or "",
            "hop": depth,
            "discogs": discogs_urls[:2],
        })

        rgdata = fetch_fn("rgs", aid)
        for rg in (rgdata.get("release-groups") or []) if isinstance(rgdata, dict) else []:
            if not isinstance(rg, dict):
                continue
            rgid = rg.get("id") or ""
            if not rgid or rgid in seen_rgs:
                continue
            fdate = (rg.get("first-release-date") or "").strip()
            ym = re.match(r"^(\d{4})", fdate)
            if ym:
                yr = int(ym.group(1))
                if yr < min_year or yr > max_year:
                    continue
                yr_str = str(yr)
            else:
                yr_str = "?"
            seen_rgs.add(rgid)
            releases_out.append({
                "rg_id": rgid,
                "artist": aname,
                "artist_id": aid,
                "title": rg.get("title") or "",
                "year": yr_str,
                "type": rg.get("primary-type") or "",
                "hop": depth,
                "mb_url": f"https://musicbrainz.org/release-group/{rgid}",
            })

    releases_out.sort(key=lambda r: (r["hop"], r["year"], r["title"].lower()))
    return {"artists": artists_out, "edges": edges_out, "releases": releases_out}


def cmd_mb_graph(args) -> int:
    if not (getattr(args, "target", "") or "").strip():
        print("ERROR: mb-graph requires a non-empty target", file=sys.stderr)
        return 2
    cache_path = (getattr(args, "cache", "") or "").strip()
    timeout = float(getattr(args, "timeout", 8.0))

    def _live_json(url: str) -> object:
        return _mb_get_json_cached(url, cache_path=cache_path, timeout=timeout)

    def _live_fetch(kind: str, ident: str) -> object:
        if kind == "artist":
            return _live_json(f"{MB_API}/artist/{ident}?inc=artist-rels+url-rels&fmt=json")
        if kind == "rgs":
            return _live_json(f"{MB_API}/release-group?artist={ident}&limit=50&fmt=json")
        raise ValueError(f"unknown mb kind: {kind}")

    try:
        resolved = _mb_resolve_target(args.target, fetch_json_fn=_live_json)
        if not resolved["artist_ids"]:
            print(f"ERROR: mb-graph found no MusicBrainz artist for: {args.target}", file=sys.stderr)
            return 1
        graph = _mb_traverse_graph(
            resolved["artist_ids"],
            max_hops=getattr(args, "hops", 1),
            min_year=getattr(args, "min_year", 1970),
            max_year=getattr(args, "max_year", 1989),
            fetch_fn=_live_fetch,
        )
    except Exception as exc:
        print(f"ERROR: mb-graph failed: {exc}", file=sys.stderr)
        return 1

    max_items = max(1, int(getattr(args, "max", 15)))
    graph["resolved"] = resolved
    graph["releases"] = graph["releases"][:max_items]
    if getattr(args, "json", False):
        print(json.dumps(graph, ensure_ascii=False, indent=2))
        return 0

    print(f"=== BATROC MB-GRAPH ({resolved['resolved_via']}) ===")
    for a in graph["artists"]:
        dc = f" | Discogs: {a['discogs'][0]}" if a["discogs"] else ""
        print(f"  [Hop {a['hop']}] {a['name']} ({a['country'] or '?'}) — https://musicbrainz.org/artist/{a['id']}{dc}")
    if graph["edges"]:
        print(f"--- Credit / Band Links ({len(graph['edges'])}) ---")
        for e in graph["edges"][:max_items]:
            print(f"  [{e['role']}] {e['from']} -> {e['to']} (https://musicbrainz.org/artist/{e['to_id']})")
    print(f"--- Releases ({args.min_year}-{args.max_year}, showing {len(graph['releases'])}) ---")
    for r in graph["releases"]:
        print(f"  [{r['year']} · {r['type'] or '?'} · Hop {r['hop']}] {r['artist']} - {r['title']} ({r['mb_url']})")
    return 0


def _text_from_yt_runs(obj) -> str:
    if not isinstance(obj, dict):
        return ""
    if isinstance(obj.get("simpleText"), str):
        return obj["simpleText"].strip()
    runs = obj.get("runs")
    if isinstance(runs, list):
        return "".join(r.get("text", "") for r in runs if isinstance(r, dict)).strip()
    return ""


def _parse_innertube_search(data: object, max_results: int = 10) -> list[dict]:
    """Safely extract video results from YouTube InnerTube search JSON."""
    if not isinstance(data, dict):
        return []
    try:
        sections = (
            data.get("contents", {})
            .get("twoColumnSearchResultsRenderer", {})
            .get("primaryContents", {})
            .get("sectionListRenderer", {})
            .get("contents", [])
        )
    except AttributeError:
        return []
    if not isinstance(sections, list):
        return []

    out: list[dict] = []
    seen: set[str] = set()
    cap = max(1, int(max_results))
    for sec in sections:
        if not isinstance(sec, dict):
            continue
        isr = sec.get("itemSectionRenderer")
        if not isinstance(isr, dict):
            continue
        items = isr.get("contents")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            vr = item.get("videoRenderer")
            if not isinstance(vr, dict):
                continue
            raw_vid = vr.get("videoId")
            vid = raw_vid.strip() if isinstance(raw_vid, str) else ""
            if not vid or vid in seen:
                continue
            seen.add(vid)
            owner_obj = vr.get("ownerText") or vr.get("longBylineText") or vr.get("shortBylineText") or {}
            channel = _text_from_yt_runs(owner_obj)
            channel_id = ""
            if isinstance(owner_obj, dict) and isinstance(owner_obj.get("runs"), list):
                for run in owner_obj["runs"]:
                    if isinstance(run, dict):
                        nav = run.get("navigationEndpoint")
                        be = nav.get("browseEndpoint") if isinstance(nav, dict) else None
                        cid = be.get("browseId", "") if isinstance(be, dict) else ""
                        if isinstance(cid, str) and cid:
                            channel_id = cid
                            break
            out.append({
                "video_id": vid,
                "url": f"https://youtu.be/{vid}",
                "title": _text_from_yt_runs(vr.get("title")),
                "duration": _text_from_yt_runs(vr.get("lengthText")) or "?",
                "channel": channel,
                "channel_id": channel_id,
                "views": _text_from_yt_runs(vr.get("shortViewCountText")),
            })
            if len(out) >= cap:
                return out
    return out


def cmd_yt_search(args) -> int:
    query = (args.query or "").strip()
    if not query:
        print("ERROR: yt-search requires a non-empty query", file=sys.stderr)
        return 2
    payload = {
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": "2.20241120.01.00",
                "hl": "en",
                "gl": "US",
            }
        },
        "query": query,
    }
    try:
        data = _http_post_json(
            "https://www.youtube.com/youtubei/v1/search?prettyPrint=false",
            payload,
            timeout=float(getattr(args, "timeout", 8.0)),
        )
        results = _parse_innertube_search(data, max_results=getattr(args, "max", 10))
    except Exception as exc:
        print(f"ERROR: yt-search failed: {exc}", file=sys.stderr)
        return 1

    if getattr(args, "json", False):
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    print(f"=== BATROC YT-SEARCH ({len(results)} hits): {query} ===")
    for r in results:
        cid = f" [{r['channel_id']}]" if r["channel_id"] else ""
        print(f"  [{r['duration']}] {r['title']} — {r['channel']}{cid} | {r['url']}")
    return 0
