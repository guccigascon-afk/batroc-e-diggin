# BATROC Beyond-Kit — Advanced Escalation Playbook

Load this playbook **only** when the user asks to go deeper ("bật Beyond-Kit" / "go ham") or when standard 7-step branches stall. Never let this escalation drift away from the original Seed's sonic DNA.

## 1. Dual-Anchor (Neo Kép)
- Pick the **1–2 rarest verified finds (`Have < 300`)** from the initial crate as secondary springboards.
- Push **2 hops deeper** through their track-level credits, small labels, pressing plants, or curator graphs.
- Before qualifying any new find, **re-anchor strictly to the original Seed's sonic DNA** (zero taste drift) and stop cleanly within standard crate size.

## 2. Cross-Platform Negative-Filtered Sweep ("Trừ Rác")
- For flagship finds, run negative-filtered searches to surface non-Blogspot underground stashes:
  - `"Artist" "Album" -discogs -spotify -apple -youtube FLAC OR "vinyl rip"`
  - Query the exact original catalog number **with and without hyphens/spaces** (e.g. `"JP-181"` / `"JP 181"` / `"ATX-4451"`).
- Target platforms: *WordPress*, *HatenaBlog*, *Note.com*, *FC2*, *LiveJournal*, *Over-Blog*, *CanalBlog*, *VK*.
- Fire `python3 scripts/batroc_gate.py site-dig <blog_url> --full` into the top 1–2 discovered sources.

## 3. Setlist & Ripper-Channel Mining
- Run `python3 scripts/batroc_gate.py nts-neighbors "<artist/track>" --window 2` on every matching NTS episode.
- Whenever verified live audio sits on a small specialist vinyl/45s YouTube ripper channel, inspect its recent uploads with:
  `python3 scripts/batroc_gate.py yt-channel "<channel_url_or_UC_id>" --max 15`

## 4. Dead-End Escape Hatches (Cửa Ngầm Phá Bế Tắc)
Trigger **only** when main credit/label branches dry up or Discogs credits are blank:
1. **Studio / Engineer / Pressing Plant**: Trace the cutting studio or pressing plant (`Boddie`, `Nashville Record Productions`, `Rite Record Productions`, `Bud Pressner`, `Ardent`, `Studio S-1`) to preserve room dust and drum pocket.
2. **Small Center-Label Publisher**: Trace the publisher printed on the 45/LP label (`BMI`, `ASCAP`, `SACEM`, `SADAIC`, `JASRAC`).
3. **Cover Illustrator / Photographer**: Reverse-trace sleeve artists (high yield on 70s Library, Jazz, Prog, and Private Press).
4. **Period Press & State Radio Vaults**: Search *Jazz Forum*, *Pelo*, *Swing Journal*, *INA.fr*, *Polskie Radio*.
5. **Misspellings & Lyric Snippets**: Test diacritic-stripped / misspelled variants or search 4–6 distinctive lyric words in quotes.

## 5. Curator Bridge (optional)
- From `nts-neighbors`, pick a neighbor from outside the Seed's home scene and look it up in a niche curator archive that fits its format (e.g. a radio show playlist page).
- Tracks played near it in the same set are leads, not proof of quality: every lead still passes the normal gate and provenance rules.
- Untested beyond one example.
