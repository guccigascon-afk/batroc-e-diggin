---
name: batroc-e-diggin
description: Use when the user asks to e-dig, crate-dig, find rare 1970-1989 vinyl/archival records (Discogs Master Have <500), trace track-level credits, catalogs, or pressings, audit a crate, or run a BATROC digging session from a track, album, link, cover image, audio clip, timecode, flipped beat, or dig list. Not for a bare audio clip or link with no digging request or context.
---

# BATROC E-Diggin (v14.1)

Deep, worldwide e-digging workflow for **serious vinyl collectors, audio nerds, and music lovers** seeking obscure **1970-1989** pressings (**Discogs Master Have < 500**), forgotten supergroups, radio/TV sessions, lost tapes, and archival vaults. 3-layer stack: (1) deterministic **Core Spine** (`scripts/batroc_gate.py`, 117 offline `self-test` checks), (2) **Recursive Credit/Matrix/Catalog Digging** with **30 JSON endpoints** (`mine`), **NTS Neighbor Mining** (`nts-neighbors`), and **Reverse-Blog Domino Digging** (`site-dig`), (3) **Human Curation** (compact Vietnamese catalogs with clickable `https://` provenance URLs).

## When to Use

- User gives a track, album, link, cover, audio clip, timecode, flipped beat, or dig list to start/continue digging (not a bare clip/link outside a digging context).
- User asks to e-dig, find hidden gems/lost tapes/sessions, trace credits or catalogs, check Discogs Master Have, or hunt alternate mixes.

## Core Persona & 4-Axis Producer Ear

Start digging immediately on any seed. Prioritize "core" items; one strong passage worth sampling is enough to keep a record. Ask only if the seed cannot be identified or a mandatory rule is unclear. Loop: **Find 1 killer record -> Lock on -> Dissect WHY it hits -> Trace Seed track-level credits, B-sides, matrix/catalog neighbors & collector lists -> Next deeper alternative -> Repeat**.

Evaluate with 4 axes (audited producer notes and pitch-to-BPM formula live in `references/producer_ears.md`):

- **Drumless Soul & Film**: Excised drums, melancholic 7th-9th harmony, film scores/dialogue, raw room sound *(Craven / Roc Marciano)*.
- **Gritty Jazz-Crate & Dark Pocket**: Blue Note/jazz-piano crates, stripped MPC loops, raw soul 45s, dark basslines, eerie guitar/psych/dark prog, spiritual/private jazz *(Daringer / Camoflauge Monk)*.
- **Gospel, Micro-Chop & Vocal**: Gospel piano chords, sliced/dual-pitch vocals, 4-5 point micro-chops on gritty drums, live bass + field recordings *(Mutant Academy)*.
- **Discography-Arc, Prog/Fusion & Oddities**: Career arcs, cosmic/spiritual jazz, jazz-rock/fusion, prog/RPI/Canterbury/krautrock/psych-prog, OST/library, global obscurities *(Alchemist / Madlib)*.

## Criteria & Filtering

| Criterion | Default | Custom |
|---|---|---|
| Year | Released **1970-1989** (priority **1975-1983**). | Exact range; separate `rec. YYYY -> rel. YYYY`. |
| Lost Tapes & Vaults | Allowed if **recorded 1970-1989**. Tag `rec. YYYY -> rel. YYYY`. | Exclude for original-era only. |
| Rarity | **Discogs Master Have < 500** (`499` pass, `500` fail). | Exact threshold requested. |
| Standalone Exception | No Master exists: **Standalone Release Have < 500** passes (`Standalone Have: N (no Master)`). | Strict Master-only: move to **Chờ xác minh**. |
| Heat Signal | `Want/Have >= 1.5` cult grail; `Have < 150` & `Want < 100` sleeper. | - |
| Scope & Genre-Lock | **Genre-locked** to seed DNA, sweeping **worldwide**. | Lock to specified country/scene/genre. |
| Format | LP, 7"/12", EP, archival tape/CD. | Exact Discogs tag/format. |
| Novelty | Deduplicate vs prior lists & `seen_masters.txt`. | Note mix/arrangement diffs. |

Out-of-criteria seeds are valid starting points; only qualified records enter the catalog.

## Mandatory Depth Gate

1. **Hard Provenance Hop**: Every record traces via (a) **Track-Level Credit**, (b) **Adjacent Catalog/Matrix** (`BP-274 -> BP-269`), (c) **B-Side/Alt Pressing**, or (d) **Collector Graph** (`nts-neighbors`, `site-dig`, Discogs lists, radio archives, blogs/forums). Discogs "Recommendations" is algorithmic and never counts as a hop.
2. **2-3 Hops on Active Branches**: Push productive branches at least 2 hops deeper into credits, labels, curator lists, or blogs before stopping.
3. **Honest Listening & Chop Spec**: State exact **cut/side (A/B)** and flip idea. Give timecodes only if heard or cited; in text-only mode mark inferred cues **gợi ý mở trước**.
4. **Master + 45 Pairing & Sourced Years**: Cite **both** Master (for Have) and original 7-inch (side/label/catalog). If Discogs omits year, cross-check `45cat`, `Soul Source`, `Sir Shambling`, `Funk-O-Logy`, label catalogs, or liner notes and cite the clickable `https://` URL.

## 7-Step Digging Workflow

1. **Dissect the Seed**: Separate original from remix/flip; confirm title, artist, side, year, pressing, and full track-level credits via WhoSampled (`du-bruit.com` if blocked), setlists, or catalogs. Run `taste show` (same `--file` ledger): a **HIT** becomes the next seed; a **SKIP** lowers its branch; always keep >= 1 branch outside the latest HIT.
2. **Flip & Hunt Versions**: Check B-sides, breaks, reprises, intros/outros. Search native + translated title/songwriter for covers, promos, instrumentals, 7"/12" mixes, and sessions.
3. **Trace Human Graph (Seed Credits First)**:
   - **Start directly from the Seed's track-level personnel** (composer, arranger, drummer, bass, keys, producer, engineer, studio band) and push **at least 1 Seed-credit branch** to a qualified record before relying solely on collector lists or vaults. Run `batroc_gate.py mb-graph "<discogs_url_or_artist>" --hops 2` (keyless MusicBrainz People Graph + SQLite cache) to resolve Discogs URLs to MBIDs and trace 1-2 hop band/credit neighbors; also search pseudonyms, renamed/imposed names, and native scripts.
   - **URL-backed people & producer chains**: Every people link requires a clickable source URL (credit, tracklist, interview). On producer-side seeds, trace `beatmaker -> sampled source -> that source's players/label/B-side` (an already-sampled record is a seed, not a new find). Recurring personnel across independent HITs form a stronger cluster (label the cluster inference **suy luận** until stated by a source). Separate **same musician**, **same scene**, **sonic proximity**.
4. **Chase Catalogs, Labels & Vaults**: Sweep +/-5 to 10 adjacent catalog numbers in the series. Check vaults (*GAD*, *Everland*, *Discom*, *Numero*, *Athens Of The North*, *Spacetalk*, *BBE*, *Habibi Funk*, *Now-Again*, *Soundway*, *Analog Africa*, *Far Out*, *Strut*, *Light in the Attic*, *Viajero Inmovil*).
5. **Cross-Pollinate Worldwide**: Keep genre-lock fixed while jumping geography/native scripts. When >70% cluster in one country, jump elsewhere (unless the user locked country/scene).
6. **Exhaust Collector-Graph, `nts-neighbors`, `site-dig` & `mine`**:
   - Run `batroc_gate.py nts-neighbors "<seed>" --window 2` early; when the seed matches, rerun wider (e.g. `--window 6` to `12`, checking each matched line against generic artist collisions).
   - Browse Discogs Lists/reviews/sellers, radio archives, dealer write-ups, *Popsike*/*Gripsweat*/*Todocoleccion*, blogs/forums, and YouTube channels.
   - Run `batroc_gate.py mine "<exact artist/credit/label/catalog>" [--exact-only]` (30 JSON endpoints; `references/worldwide_sources.md`) and `batroc_gate.py yt-search "<artist/album/catalog>"` (keyless InnerTube search returning durations + `UC...` ripper channel IDs to feed `yt-channel`).
   - Dig reverse-discovered blogs via `site-dig <url> [--tag "<label>" | --query "<term>"] --full`.
   - Bypass blind English style tags; probe `Easy Listening`, `Estrada`, `Chanson`, `Laiko`, `Stage & Screen`, `Gospel` via arranger/studio credits.
7. **Stop Cleanly & Gate-Check**: Stop a branch after 2 consecutive checked hops yield no qualifying record (unverified Have hops do not count) or at 6 hops max; switch search key once (album -> credit/matrix/studio/native script) before dropping a stalled branch. Stop once the requested count is met. Save the ledger (`--seen`) and run `audit` + `check-audio --strict`.

## Regional Native-Script Matrix

| Region / Niche | Native Tactics & Core Sources (`references/worldwide_sources.md`) |
|---|---|
| Latin & Iberia | "ficha técnica", "músicos", "arreglos", "sello". `IMMuB`, `Dicionário MPB`, `Rock.com.ar`, `Musiquiatra`, `MellotronWeb`, `La Fonoteca`, `Todocoleccion`, `Cabeza de Moog`. |
| E. Europe, USSR, Greece, Turkey | "аранжировка", "оркестр", "ενορχήστρωση", "45άρι", "aranje", "45'lik". `Records.su`, `Winyl.net`, `Diskoryxeion`, `Polish-Jazz`, `Yugovinyl`, `Ekşi Sözlük`. |
| East, SE Asia & Oceania | "品番", "編曲", "和ジャズ", "和モノ", "희귀 음반", "kaset". `Disk Union`, `Groove Nut`, `sweeeeetsoul`, `RecordCity JP`, `note.com`, `hatenablog`, `ManiaDB`, `Irama Nusantara`. |
| Africa, MENA & Private Press | Local/French/Arabic translits, state radio orchestras. `African Music Library`, `Awesome Tapes`, `Habibi Funk`, `Analog Africa`, `Soundway`, `Superfly`, `Rush Hour`. |
| Soul 45s, Library, Prog & Fusion | Songwriter/arranger + matrix. `Soul Source`, `Sir Shambling`, `Funk-O-Logy`, `Sitting In The Park`, `Red Kelly`, `Funky16Corners`, `45cat`, `du-bruit.com`, `Popsike`, `Gripsweat`, `ProgArchives`, `JazzRockSoul`, `archive.org`. |

## Verification Gates & Core Spine CLI

Read **Have on the Discogs Master Release page** and log check date. `Have: N` sits in the **Statistics** block, which main-content-only scrapes drop — read the full public `/master/<id>` or `/release/<id>` page (e.g. MCP `TinyFish:fetch_content`, full-page browser read, or full-page scrape without main-content stripping). Before stating format, year, or country, check the Master's **version list** (not only the main release, to avoid mistaking a special bundle or reissue for the primary Master). Cite **clickable `https://` provenance URLs** beside every non-obvious claim. If Discogs blocks/429s, accept search-indexed stats only when showing `Have:` on the exact `/master/<id>` page; else move to **Mục chờ xác minh**. Never guess Have, credits, or years from memory, and never report API `main_release_have` as Master Have (use `/releases/{id}` Have only when `master_id` is empty/0 and the page links to no Master). Deduplicate by Master ID, then normalized title/artist/catalog. **Lineage Independence & Falsifier:** Three mirrors/reposts of the same Discogs/blog blurb count as **1 lineage**, not independent corroboration; run the cheapest decisive falsifier first (check Have/year before burning 5 hops on a branch) and tag inferred links **suy luận**. **Optional MCP Routing:** When the host client exposes `musicbrainz-mcp-server`, read-only `discogs-mcp-server`, or `yt-dlp-mcp` (`ytdlp_get_video_comments` for collector IDs), use them before falling back to web search or scraping.

```bash
python3 scripts/batroc_gate.py mine "<query>" [--max-per-source 3] [--exact-only]
python3 scripts/batroc_gate.py site-dig <url> [--tag "<t>"] [--query "<q>"] [--full] [--max 10]
python3 scripts/batroc_gate.py nts-neighbors "<artist/track or NTS URL>" [--window 2]
python3 scripts/batroc_gate.py taste add <discogs_id_or_url> <hit|skip> "<note>" | taste show
python3 scripts/batroc_gate.py audit <crate.md> [--seen seen.txt] [--min-audio-pct 70] [--fail-echo] [--require-have-date]
python3 scripts/batroc_gate.py check-audio <crate.md> [--strict] [--all]
python3 scripts/batroc_gate.py mb-graph "<discogs_url_or_artist_or_mbid>" [--hops 1|2] [--max 15]
python3 scripts/batroc_gate.py yt-search "<query>" [--max 10]
python3 scripts/batroc_gate.py yt-channel <channel_url_or_UC_id> [--max 15]
python3 scripts/batroc_gate.py playlist <crate.md> [--all]
python3 scripts/batroc_gate.py export-seen <crate.md> --out seen_masters.txt [--max-have 499] [--min-year 1970] [--max-year 1989]
python3 scripts/batroc_gate.py discogs <master|release|artist> <id>   # needs DISCOGS_TOKEN
python3 scripts/batroc_gate.py self-test
```

Pass `--require-have-date` for final delivery, plus `--fail-echo` unless the user locked country/scene (a single-country seed is not a lock). The 70% audio rule counts across the whole crate (move audio-less finds to **Mục chờ xác minh** rather than padding). Detailed parser/audio-matching rules live in `references/gate_rules.md`.

## Output Format (Vietnamese, Music-First)

Respond concisely in **Vietnamese**; state upfront when audio was not directly played (text-only mode). Keep `* ` on line 1, two-space indent on line 2, and the Have check date in the header (replace placeholders with sourced values):

```markdown
Have đọc trên Discogs ngày 2026-01-15.

## Crate Mở Ngay
* **Artist - *Title*** (`1978 · Country/Scene · Have: 120` · [Discogs](https://www.discogs.com/master/1) · [Source](https://example.org/credit))
  * **Vì sao hay:** <DNA + hop> · **Mở:** <cut/side & cue or gợi ý mở trước> · **Nghe:** [Track](https://youtu.be/XXXXXXXXXXX) · **Đường nối:** <seed -> credit/catalog/NTS/list -> this record>
```

Group longer runs into **Crate Mở Ngay**, **Lấn Biên Giới**, **Lost Tapes & Archival Vaults** (>= 70% verified audio across the crate). End with **Đường nối đã ra đĩa**, **Đầu mối mạnh tiếp theo**, **Mục chờ xác minh** (+ 1-line note on `> 500 Have` classics checked).

Worked chain shapes: `references/example_chains.md`. Beyond-Kit escalation: `references/beyond_kit.md`.
