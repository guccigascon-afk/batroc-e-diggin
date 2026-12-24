# BATROC E-Diggin (v14.1 — Modular Zero-Dep Kit)

**Deep, worldwide vinyl & sample crate-digging system** for hardware beatmakers (**SP-404, SP-303, MPC2000XL, MPC2500**), vinyl collectors, and obsessive music lovers.

*Hệ thống đào đĩa hiếm & tìm sample đa quốc gia dành cho anh em chơi SP-404 / SP-303 / MPC2000XL, dân sưu tầm đĩa than và người mê nhạc hiếm.*

---

## Why BATROC? / Tại sao dùng BATROC?

- **Real obscurity gate:** Enforces **1970–1989** original pressings (plus archival/lost-tape vaults recorded 1970–1989) and **Discogs Master Have < 500** — no recycled "rare groove" clichés.
- **Genre-agnostic, texture-first ear:** Covers **Soul/Gospel 45s, Jazz-Rock & Fusion, Prog Rock / Eclectic Prog / RPI / Canterbury / Krautrock / Psych-Prog, Film OST / Euro Library, Spiritual/Private Jazz**, and worldwide obscurities across all languages.
- **Zero-dependency CLI (`scripts/batroc_gate.py (core CLI) + batroc_discovery.py (mb-graph / yt-search) + batroc_tests.py (116 TDD checks)`):** Runs on Python 3 stdlib only (Windows / macOS / Linux, zero `pip install`).
- **Hardware-ready auditioning:** Generates a **1-click anonymous YouTube queue URL** (`playlist`) so you can plug straight into your **SP-404 / SP-303 / MPC2000XL** line-in and audition an entire crate hands-free.
- **Deterministic verification (`self-test` (116 offline checks)):** Audits year bounds, Have limits, Unicode + cross-session deduplication, live YouTube/Archive/Bandcamp links, and prevents hallucinated claims.

---

## 30-Second Quickstart / Bắt đầu trong 30 giây

### Option A — Use as an AI Skill (Claude Code / Gemini CLI / Cursor)
Install or unzip `batroc-e-diggin/` into your skills directory, then drop any seed (track title, album, Discogs link, cover photo, or audio clip):
> *"Dig from Jewel – Paradise (JP-181, 1981). Find <500 Have gems worldwide."*

### Option B — Use on Any Web LLM (ChatGPT / Claude / Gemini Web)
No setup needed: copy `templates/quick_dig_prompt.md`, paste your seed track/album/image at the bottom, and run. To push 2 hops deeper when a session heats up, follow up with `templates/beyond_kit_prompt.md`.

### Option C — Standalone Python CLI (No AI Required)
```bash
# 1. Verify the kit on your machine (offline, all checks must PASS)
python3 scripts/batroc_gate.py self-test

# 2. Sweep 30 underground blogs, Archive.org & NTS Radio in ~5s
python3 scripts/batroc_gate.py mine "Keith Stevens" --exact-only

# 3. Pull ±2 neighboring tracks played around a record on NTS Radio
python3 scripts/batroc_gate.py nts-neighbors "Jewel Paradise" --window 2

# 4. Pull latest 15 rips from a small underground YouTube ripper channel
python3 scripts/batroc_gate.py yt-channel "https://www.youtube.com/@handle" --max 15

# 5. Deep-dig inside any discovered Blogspot / WordPress / Hatena / Note RSS blog
python3 scripts/batroc_gate.py site-dig "https://cabezademoog.blogspot.com" --query "1976" --full

# 6. Audit a crate & generate a 1-click YouTube queue for SP-404 / MPC line-in
python3 scripts/batroc_gate.py audit my_crate.md --seen seen_masters.txt
python3 scripts/batroc_gate.py check-audio my_crate.md --strict
python3 scripts/batroc_gate.py playlist my_crate.md

# 7. Track your personal ear (HIT / SKIP) & cross-session seen ledger
python3 scripts/batroc_gate.py taste add m1323693 hit "Warm Rhodes, open intro"
python3 scripts/batroc_gate.py export-seen my_crate.md --out seen_masters.txt
```

---

## Directory Layout / Cấu trúc gói

- `SKILL.md` — Core 7-step workflow, 4-axis producer ear, and verification gates.
- `scripts/batroc_gate.py` — Zero-dependency Python CLI (`mine`, `site-dig`, `nts-neighbors`, `yt-channel`, `playlist`, `taste`, `audit`, `check-audio`, `export-seen`, `discogs`, `self-test`).
- `references/worldwide_sources.md` — Live-verified directory of global blogs, forums, auction archives, dealers, and radio vaults.
- `references/producer_ears.md` — Source-attributed listening notes across 11 sample-based producers.
- `references/beyond_kit.md` — Optional deep escalation playbook (Dual-Anchor, Negative-Filtered Sweep, Ripper Mining, Escape Hatches).
- `templates/` — Ready-to-paste prompts (`quick_dig_prompt.md`, `beyond_kit_prompt.md`) and starter logs (`seen_masters.example.txt`, `taste_log.example.tsv`).
