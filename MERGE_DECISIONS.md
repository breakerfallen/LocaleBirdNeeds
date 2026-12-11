# Merge decisions: Needs Nearby + AvianVisitors PUC → one app

NN = Needs Nearby (LocaleBirdNeeds/app, called ipad-display until phase 8). AV = AvianVisitors as the PUC build runs it.

## Overall
- **Base:** the Needs Nearby code in the LocaleBirdNeeds repo (breakerfallen/LocaleBirdNeeds). The PUC server and the chosen AV pieces move in; AvianVisitorsPUC is retired after.
- **Data sources:** both, as separate settings that can be on together on one install: `needs` (eBird sightings filtered by life lists) and `heard` (BirdWeather PUC detections).
- **Simple mode:** what it hides gets decided after the merge.

## Navigation
- The NN nav pill (Collage / Atlas / Checklists) becomes **Heard / eBird / Stats / Atlas**. Heard and eBird are each a collage of their own source; Stats is the Heard station's (phase 6).
- Checklists comes out of the pill and is dropped (see Bird detail).
- A tab only shows when its source is on (e.g. Heard-only install: Heard / Stats / Atlas; eBird-only: eBird / Atlas).

## Collage
- **Layout:** NN to-scale spiral (birds sized by body length).
- **Bird names:** NN Off / Below / Nested handwritten lettering.
- **Flying birds:** NN rule (fresh arrivals fly for a set window: Never / 24 h / 3 d / 7 d).
- **Hover / tap:** NN behaviour: info pill first, second tap opens the detail.
  - Pill always shows the common name. The rest depends on the source:
  - `needs`: who needs it, when last seen, hotspot name, distance.
  - `heard`: when last heard, times heard today, confidence.
- **Theme:** NN Auto / Light / true-black Dark.
- **Window picker** at the top of the collage (from the PUC build), on both collages:
  - eBird: 1D / 3D / 7D / 30D. It is the ⚙ Days out setting, so the two stay in step.
  - Heard: 1H / 12H / 24H / 7D / ALL, starting at 24H, remembered like Days out.
- **Heard collage** shows every bird heard in the window (no needs filter) and refreshes every 2 minutes; eBird stays hourly.
- **Heard pill confidence** is the best confidence within the picker's window.
- **Heard flight baseline:** only birds first heard after the mirror has 14+ days of history can fly as new arrivals; birds it heard in its first 14 days count as continuing (as NN does for eBird).

## Rule: your own eBird data
- Life lists and the sightings export are snapshots from your last upload; the app doesn't update when you change eBird. Nothing in the app may look like it has your latest eBird data.
- (Nearby sightings are different: they come from eBird's public API every hour.)

## Bird detail
- **One species page for every bird:** the NN species page, the same whichever source is on. Each section shows only when its setting is on (both can be on together).
  - **eBird section** (when eBird is on): map + table of nearby sightings.
  - **Heard section** (when Heard is on): recordings with spectrograms, detection history, first/last heard, confidence.
- **Description:** NN bundled descriptions (offline, no Wikipedia).
- **Your own records:** both the NN Mine tab (sightings export + notes) and the AV Photos section (household photos).
- **Checklists page:** dropped. Each Mine sighting links to its checklist on ebird.org (the export's Submission ID). No as-of labels.
  - _Being checked by you:_ whether ebird.org checklist links open signed out (test link: https://ebird.org/checklist/S90754952).

## Atlas
- **Contents:** the full AviList world checklist, seen or not (as NN).
- **Look:** NN card grid (scientific name, first/last seen, need dots, sorting), but each card's picture is a **polaroid** of the newest household photo when the species has photos, and an **AV stamp** when it doesn't.
- **Scope dropdown:** kept as is (ABA Area / World / optional home region from config).
- **Filters:** Needs · Seen nearby (eBird) · Heard · Photographed. Sorting stays Most recent / A–Z / By size.

## Settings, art, hosting
- **Settings:** one NN ⚙ page, extended with the Heard and eBird switches and the PUC settings (station ID, minimum confidence, …). Simple mode decides later what it hides.
- **Art:** NN libraries, gap filler, uploader and silhouettes, plus AV's look-alike art (91a68c1c) as a step before falling back to a silhouette.
- **From AV, also bring over:** illustration bundles, and the Stats page (heard detections only; the page shows only when Heard is on).
- **Not bringing over:** educators mode, correcting detections, live audio, AV admin/system/log pages.
- **Hosting:** decide later.

## Open questions (other than the build-order calls below)
1. Do ebird.org checklist links open signed out? (you're checking)
2. Simple mode: what it hides (after the merge).
3. Hosting (after simple mode).

## Build order

Each phase ends with the app running and checked in the browser, then a commit. Phases are in dependency order: later ones need the earlier ones.

### 0. Prepare the repo — done
- Branch `one-app` off `needs-nearby` in LocaleBirdNeeds.
- `CLAUDE.md` files: here (the rules), in `eBirdStatus/` (open sessions in LocaleBirdNeeds), and in AvianVisitorsPUC (read-only; kept out of that repo's git).
- This file moved into the repo.
- `ipad-display.retired` zipped to `eBirdStatus/archive/ipad-display.retired.zip` (all 806 files checked) and the folder moved to the Trash.
- Descriptions snapshot (9,665 species) and art previews committed as `db0799c9`. `build_descriptions.py` is still running; commit the rest when it finishes.

### 1. Sources on the server — done
- `config.json` has `"sources": {"needs": true, "heard": false}` (those are the defaults when it's absent) and a `"birdweather"` block for the station (see `config.example.json`). Since phase 7 they only seed a new install; after that they live under ⚙ → Sources.
- The BirdWeather mirror lives in `ipad-display/heard.py` (moved from `puc/server.py`): SQLite in `data/heard.db`, 2-minute polling, 30-day backfill. Its queries keep AvianVisitors' JSON shapes for the Stats page later.
- New routes, all 404 while Heard is off: `/api/heard/status`, `/api/heard/recording?detection=`, and `/api/heard/<action>` for stats, lifelist, recent, species, timeseries, firstseen, calendar, rhythm, hourly.
- With eBird off, `/api/nearby` answers 404 and `/api/species` skips the eBird call. `/api/config` reports `sources`.
- Not moved: the Wikipedia lookup (NN descriptions instead), photos (phase 3), art aliases (phase 5), AV menu/admin.
- Checked: eBird only, Heard only, both on, both off, and a bad station ID (Heard turns itself off with a warning). All nine queries answer, and a recording plays through.
- `.claude/launch.json` now lives in the repo too.

### 2. Navigation and the Heard collage — done
- Nav pill is Heard / eBird / Atlas; a tab shows only while its source is on. The collage is `index.html?source=heard` or `?source=needs`; without one it opens the first source that's on, and a link to a source that's off goes to the other.
- Window picker at the top of the collage, fading with the nav pill. eBird 1D / 3D / 7D / 30D writes Days out; Heard 1H / 12H / 24H / 7D / ALL is saved as `heard_hours` (24 to start).
- Heard collage: `/api/heard/collage`, every bird heard in the window, refreshed every 2 minutes. Pill: name · heard N min ago · N times today · best confidence in the window.
- Heard birds fly by the 14-day rule, with the baseline: nothing first heard in the mirror's first 14 days counts as new.
- Checklists page and its two API routes removed; each Mine sighting links to its checklist on ebird.org (new tab). Sightings without an eBird checklist ID show as plain text.
- Checked in headless Chrome: both sources, each alone, old links redirecting, the 7D Heard window saving, the Heard pill, and the eBird links on a bird's Sightings tab.
- Not changed: on hover, the nav pill sits on top of the info pill, as it already did before this phase.

### 3. Species page — done
- The species page is the Atlas bird page (tabs About / Notes / Sightings / Where).
- **Heard tab** (new, only while Heard is on). A bird tapped on the Heard collage opens on it, as eBird birds open on Where.
  - Totals: detections, first heard, last heard, best confidence, and PUC's rarity word (detections per day since first heard: 5+ common, 1+ regular, 0.2+ occasional, else rare).
  - Daily chart of detections over the last 30 days.
  - The PUC detection list (newest 500): each row opens to its spectrogram with play, time, scrub and loop handles, as in PUC.
- **Where tab** shows only while eBird is on.
- **Photos tab** (new, only when the bird has photos in the household folder): the PUC folder + `photos.json` (PUC commits 448d87aa, f04b93f6), newest first with date · place, byline and link. `photos_dir`, set under ⚙ → Sources since phase 7. NN's own "+ photo" uploads stay in Sightings.
- Built: `app/recordings.js` (PUC's recording rows and spectrogram painter, moved from `apt.js`); `/api/heard/species` adds a 30-day `daily` count; `/api/household-photos?sci=` and `/household-photos/<slug>/<file>` serve only files `photos.json` lists.
- Checked in headless Chrome: Eastern Phoebe's Heard tab (totals, chart, 47 recordings, a spectrogram painting, play, pause, loop) and Photos tab (6 photos with captions and pbase links); collage links landing on Heard / Where; Heard-only, eBird-only and no-photo-folder installs showing the right tabs; an old Photos link falling back to Sightings.
- Left alone: `app/species.html`, an older species page nothing links to any more.

### 4. Atlas — done
- **Filters** are chips that combine (a bird must match every chip that's on), replacing the All / Needs button:
  - Needs: as before.
  - Seen nearby (while eBird is on): every bird reported on eBird within the distance setting and the Days out window, needed or not.
  - Heard (while Heard is on): birds heard within the Heard collage's window.
  - Photographed: birds with photos in the household photo folder (not the + photo uploads).
  - With Seen nearby, Heard or Photographed on, the contents page hides orders with no matching bird; Needs alone still lists them with a "complete" stamp.
  - A chip shows only while its source is on (Seen nearby: eBird; Heard: Heard; Photographed: the folder has photos). Needs always shows.
- **Card pictures:** a photographed bird's card shows a small polaroid of its newest folder photo (no caption) in the picture slot; other cards keep their NN plate.
- **Stamps (settled after phase 5):** an unphotographed bird's Atlas card shows AV's family stamp in the ~70px picture slot (today's size; the design shows, the text won't read). Photographed birds keep the polaroid.
  - The "AVIANVISITORS" line is blanked, including where a design has it built in. The "Nº" number is blanked.
  - The stamps draw the board's art (chosen library, fill-gaps, look-alike) through a small `/api/cutout?sci=&pose=` route in AV's address form, so flight-drawn families (doves, gulls) get their flight pose. Without it the dove stamp came out blank: the earlier note blaming NN's art was wrong (the woodblock library is AV's own cutouts).
  - The kit (`stamps.js`, its CSS, batch files, fonts, textures) is ~6 MB.
  - Built. The kit is in `app/vendor/stamps/` (README there says what was copied and changed); `nn-stamps.js` blanks the brand text and number in the stamp's visible text only, so SVG ids stay unique. A bird with no art gets the family stamp with AV's egg-nest picture.
  - The pale Cardinal and Woodpecker stamps match AV: neither family has its own design in AV, so both get AV's shared "ribbon" stamp, which draws the bird pale grey on purpose (`stamp-batch-c.js`). Many families do the same.
  - Checked in headless Chrome on the test server: all 142 ABA-area families, 608 stamps, no "Avian", "Visitors", "Nº" or issue number left in any stamp's text; a stamp of each of the 17 designs the families use looked over by eye.
- Later, not this phase: the Sightings tab and its + photo uploads will change (to talk about separately).
- Built: `/api/atlas-filters` (nearby codes, heard [code, sci] pairs, sci -> newest folder photo); chips in the Atlas header in place of the All / Needs button; polaroids on species cards.
- Checked in headless Chrome: Heard (9 birds in 2 orders), Seen nearby (143 birds; 36 with Needs also on), Needs still listing all 27 orders, polaroids on the heard passerines, the chips offered on eBird-only, Heard-only and no-photo-folder installs, and the header at iPad width.

### 5. Art — done
- **Look-alikes:** a bird's own art (chosen library, then the fill-gaps library), then a look-alike's art, then a silhouette. PUC's three pairs (Carolina → Black-capped Chickadee, Brown-headed → Pygmy Nuthatch, Fish → American Crow) are the defaults; `art_aliases` in `config.json` adds or overrides pairs. No label anywhere when look-alike art is used.
- **Bundles:** every official and community pack from avianvisitors.com except the Holiday overprints (~3.1 GB, 1,529 distinct species), each its own NN image library, picked on the ⚙ page as now.
  - Installed by `install_bundles.py`, run once by hand (resumable, checks every file's SHA-256). A new install gets bundles only if someone runs it there. Images stay out of git.
  - Official Japanese Woodblock is skipped (NN's woodblock library already has it).
  - Official Birds of America fills in around the hand-picked plates in `images/birds-of-america/` (picks kept) by running NN's own `fetch_boa_art.py --all`, which prefers single-bird plates and skips birds that only have group plates (it needs Pillow; `.venv-sd/bin/python` has it).
- Installed on this Mac: 10 bundle libraries (`images/bundle-*`, ~2.4 GB) plus Birds of America 209 → 437 birds (2 group-only birds skipped). `images/` is 3.1 GB.
  - A bundle sometimes lists one bird twice, under old and new scientific names; both land on one file.
  - Bundles name birds by the name they were drawn under; renamed ones are saved under the current eBird name, matched by common name.
- Checked: look-alikes (Carolina Chickadee → Black-capped on the Heard collage while the chosen and fill-gaps libraries lack it; its page also offers the Florida bundle's own Carolina Chickadee), all 12 libraries on the ⚙ page (pickers now wrap), European Robin drawn from the England bundle, Atlas load time unchanged (~2 s).
- Not done: `build_species_data.py --audit` for sizes of the newly illustrated species (fetch_boa_art suggests it).

### 6. Stats page — done
- **Where:** a Stats tab in the nav pill, where PUC had it: Heard / eBird / Stats / Atlas. Hidden (and the page sends you to the collage) while Heard is off.
- **What:** all of PUC's Stats page, in `app/stats.html`: the timeline (one column per bird, height = times heard) with its switch to the by-hour table; By Period, Top Species and First Detections; the Rhythm line over last week's average; and, in ALL, the date pager and calendar for past days. Hover highlights a bird across the page; a tap opens its Atlas page on the Heard tab (the Atlas now also takes `?sci=`).
- **Window:** the same 1H / 12H / 24H / 7D / ALL picker as the Heard collage, sharing the saved `heard_hours`. Refreshes every 2 minutes, except on a past day.
- **Look:** PUC's layout and charts in NN's paper, ink, fonts and themes. PUC's printed-dot overlay on the page was left out. Timeline y-axis numbers use the short form (20.0k) so they fit.
- **History:** the Heard mirror now pulls the station's whole history on first run (`backfill_days` defaults to `"all"`: back to BirdWeather's first detection for the station; a number still works), so ALL and First Detections are true. Station 18183 went from 30 days (844 detections) to Oct 15, 2025 onward (79,896).
- Checked in headless Chrome on the test server: 24H and ALL, a past day with the calendar open, the by-hour table, light and dark, a 390 px phone width, and a timeline column opening Purple Martin's Heard tab. No console errors.

### 7. Settings page — done
- Extend the NN ⚙ page with the source switches and PUC settings (station ID, minimum confidence, photos folder).
- **Decided:**
  - Changes apply right away (as Days out does) and are saved with the other ⚙ settings; `config.json` values are only the starting point.
  - A **Sources** group at the top: eBird on/off, Heard on/off with its stations and minimum confidence, and the photos folder (always shown; photos work with either source). Rows for a source that's off are hidden (Distance, Days out, Whose needs when eBird is off).
  - **Stations:** up to 5 saved BirdWeather stations. A station ID is checked with BirdWeather before it's saved, and the page shows its name. Any of them can be ticked; the ticked ones are shown together. Every saved station keeps syncing, ticked or not. Removing one deletes its detections from the app's copy, after a confirm.
  - The tick list is one shared setting, on the ⚙ page and as a "Stations ▾" dropdown beside the 1H–ALL picker on the Heard collage and Stats (only once 2+ stations are saved). At least one stays ticked.
  - With 2+ stations ticked, the app names the station where it fits: each recording row on a bird's Heard tab, and "heard at <station>" in the collage pill.
  - **Minimum confidence:** one slider, 0–95% in 5% steps, for all stations. It filters what's shown (every detection is kept), so changing it applies to the past too.
- **Built:** ⚙ → Sources card in `app/settings.html`; `POST /api/settings` takes `sources`, `stations_on`, `min_confidence`, `photos_dir`, and the new `POST /api/stations` adds (checked with BirdWeather; bad ID, duplicate and the limit of 5 refused) or removes a station. The Heard mirror (`heard.db`) now records each detection's station (existing rows were given the first configured station) and keeps every detection; what's shown is filtered by ticked stations and minimum confidence. The sync always runs and picks up changes at once. `config.json`'s `sources`, `birdweather.station_id`, `birdweather.min_confidence` and `photos_dir` only seed a new install (`config.example.json` says so).
- Checked on the test server, API and headless Chrome: adding station 17000 (BirdWeather App) next to 18183, both shown together (79,956), one at a time from the collage and Stats dropdown, station names on recording rows and in the pill, the 80% slider, eBird off hiding its rows, turning both sources off refused, removing 17000 with its confirm (rows and facts gone, also when removed mid-sync), and a 390 px phone width. No console errors. Test station removed and settings put back afterwards.

### 8. Retire the old copies — done
- Archive AvianVisitorsPUC once every piece above is in.
- Rename `ipad-display/` to `app/`, updating paths, README and launch configs. Wait until `build_descriptions.py` has finished, since it runs from that folder.
- **Decided:**
  - The inner web-pages folder `ipad-display/app/` becomes `web/`, so the pages end up in `app/web/` (not `app/app/`).
  - AvianVisitorsPUC is archived the way `ipad-display.retired` was: zipped to `eBirdStatus/archive/AvianVisitorsPUC.zip`, every file checked against the zip, then the folder moved to the Trash.
  - Claude stops both running servers first (the app on 8080 and the PUC server on 8090) and doesn't restart either; the household starts the app again from `app/`.
- **Done:** `ipad-display/` renamed to `app/` and its `app/` web folder to `web/` (`server.py` serves `web/`; `build_silhouettes.py`, READMEs, docs, CLAUDE.md and both launch configs updated). Checked from the new folder on a test server: every page, script and API answered, collage, Atlas and ⚙ rendered with no console errors. The app on 8080 was stopped and left off.
- **AvianVisitorsPUC archived:** its server (8090) had been restarted by another Claude session, so it was stopped again and left off; the folder was zipped to `eBirdStatus/archive/AvianVisitorsPUC.zip` (1.6 GB, all 1,593 files unpacked and compared byte for byte, its git history included) and moved to the Trash.

### Defaults for the household (after phase 8)
The app is for Kathryn and her parents, so it starts set up for them.
- **Station:** a new install starts with Heard on and BirdWeather station 18183 saved, named **Treasure Cove**. It comes back whenever no station is left, so while it's the only one it can't be removed (no × shown); removing it is possible once another station is saved.
- **Station names:** any saved station can be renamed on the ⚙ page (✎ beside it); blank goes back to BirdWeather's name, which is shown beside the household's. Saved in `station_names` in ⚙ settings.
- **Photos folder:** the default is `photos/` inside the app folder, so the photos travel with the app to another computer or a Pi. It holds a copy of `~/Pictures/Carlton Sheely Bird Photos` (553 birds; the original stays) and is kept out of git. The ⚙ page replaces the typed path with **Choose folder…** (a picker that browses the home folder and the app folder on the computer running the app, and only takes a folder with a `photos.json`) and **Use default**.
- Checked on the test server: Treasure Cove appears with no station saved; rename and back; the picker browsing Home, Pictures and the app folder, refusing a folder with no photos.json and staying inside home and the app folder; Use default. This install's settings now hold the station, its name and `photos`.

### Centrepiece (after phase 8)
From a happy accident: woodblock had no Fish Crow, so its full Birds of America plate filled in, landed in the middle, and made the collage.
- **Centrepiece** is a choice in the ⚙ Illustrations row, next to the libraries (saved as `centrepiece` with the library set to Japanese Woodblock). With it on:
  - One bird a day, among the birds the collage draws, is shown as its full Birds of America plate (flowers, branches and all) in the middle. The pick is the lowest hash of (local date, scientific name), so it changes daily and holds all day while that bird is on the board.
  - The plate is drawn large: at least as big as the largest bird, and a little more.
  - Only that bird is a plate. Every other bird is Japanese Woodblock; woodblock's gaps are filled from the other Japanese Woodblock packs (biggest first), then a silhouette. "Fill gaps from" is hidden while Centrepiece is on.
  - Both collages, Heard and eBird, each pick their own centre bird.
- **Fish Crow's size** was 36 in (Wikipedia's wingspan, read as its length); it's now 15 in, curated in `build_species_data.py`. Curated sizes now drop a Wikipedia range that is far off (11 such ranges, e.g. Great Blue Heron "4.8–6 in"); 14 other crows' estimates moved from 17.7 to 17.5 in.
- Checked on the test server: one plate on each collage (24 h, 7 days, eBird) and on a phone width, the Fish Crow drawn from the Florida woodblock pack, sizes compared before picking "large". No console errors. This install's settings were put back (Centrepiece off) for the household to choose.

### Woodblock packs (after phase 8)
The ⚙ Illustrations row had more choices than styles: the main Japanese Woodblock set, 8 regional Japanese Woodblock packs and Canberra / ACT Kachō-e all share one style.
- They are **one choice, "Japanese Woodblock (10 packs)"**. Each pack stays in its own folder with its own credit (Attribution still lists them all, and `install_bundles.py` can still update them); only the ⚙ rows and the bird pages treat them as one. Birds of America and Evolutionary Impressionist stay separate. A setting that named a pack becomes Japanese Woodblock.
- **Which picture:** the household picks per bird on its Atlas page (pills read "Woodblock · England, UK"; "Use this woodblock picture", "Back to the default"), saved in `data/art_picks.json` (not in git). Unpicked: the main set, then the North American packs (Florida, Southern Ontario), then the rest, biggest first. Centrepiece uses the same order.
- The Iceland Gull is picked as the England, UK drawing (the one whose chest was repaired), since the default order would now give it the Florida drawing.
- Checked on the test server: ⚙ shows Birds of America, Evolutionary Impressionist, Japanese Woodblock (10 packs), Centrepiece; picking on the Iceland Gull's page changes the collage's picture; a non-woodblock pick is refused.

### Pick woodblocks (Atlas)
Asked for by the household: compare a bird's woodblock pictures, keep one perched and one in flight, and get rid of the rest to save disk space.
- A **"▦ Pick woodblocks · N"** pill on the Atlas contents (beside "plates to redo") lists every bird in the current scope with more than one woodblock picture in a pose. Birds with the most pictures to choose from come first (ties in taxonomic order); 12 at a time.
- Each bird shows the household's own photos (from the photos folder) above its woodblock pictures, perched and in flight, on hot pink (so see-through holes in a cut-out show), each labeled with its pack. Tap one of each, then **Keep these · move the other N to the Trash** (asks first).
- Rejected pictures go to the **Trash** (recoverable until it's emptied), are listed in that pack's `images/<pack>/_rejected.json`, and `install_bundles.py` / `fetch_bundled_art.py` skip them so they don't come back. Perched and in-flight may come from different packs; the collage uses both.
- **Needs work:** under each row, the selected picture (before keeping) or the kept one (after) has a "Needs work? Say why…" box; a flag on a picture that's then sent to the Trash is dropped with it; it flags the picture for re-render with the note. The bird page's "✍ flag plate" now asks for the reason too. Notes show under "plates to redo" (`data/plate_flags.json`).
- Picks from this page replace the single "Use this woodblock picture" pick for that bird.
- Tested: comparing and selecting in a browser; keep-and-trash on copies of the Iceland Gull files (the real files weren't touched); notes on the test server.

### Atlas header and Quiz (replaces the first header tidy-up)
- **Title row** on every Atlas page: the path back ("Atlas › Waterfowl ›", each part clickable) above the title, then the switcher **Heard · eBird · Stats · Atlas · Quiz**, then ⚙. No back arrow (only Art upkeep keeps one). The grey totals line under "Atlas" is gone.
- **Show row** (hidden on a bird's page and the quiz): **Show** [menu] **in** [Area menu], and a count on the right ("38 of 71 species") for the page you're on.
  - Show is one choice at a time (no stacking): All birds; for each person in `config.json` *still needs* and *has seen*; *Seen near* each eBird place; *Heard at* the station (or "your stations" when several are ticked); Photographed. People and places come from the config and settings, never from the code.
  - Area: World, ABA area, or any US state or Canadian province. A state's eBird checklist is fetched the first time it's picked and kept in `data/`. The old fixed `atlas_region` scope is gone (a saved "region" becomes ABA area).
- **Group pages** keep a small row for sort (A–Z / Recent), Silhouette and Collapse all. The Kathryn / Melissa pills and "Quiz me" are gone from them.
- **Quiz** is its own page (the switcher's Quiz, `atlas.html?quiz=1`), not tied to whatever was on screen. Pick a group (or all groups) and an area (its own, remembered); questions use the household's photos, as before.
- "plates to redo" and "Pick woodblocks" are on the ⚙ page (Art upkeep), not on the Atlas.

### eBird places
- Up to **5 eBird places**, each with a name and coordinates, on the ⚙ page (eBird places, beside Distance): add, rename ✎, remove ×. The first comes from `config.json` lat/lng (named by `place_name`, else "Home"). This install: **Castle Rock** (39.3906, −104.7486) and **Treasure Cove** (30.2803, −89.8256, the Treasure Cove BirdWeather station's own location, Bayou Liberty, Slidell).
- The eBird collage shows **one place at a time**. On the eBird collage, tapping **eBird** in the switcher opens a popup to pick the place. Distance, Days out and Whose needs apply to every place. The collage's line reads "within 31 mi of Castle Rock".
- On the Heard collage, tapping **Heard** opens a popup of the stations with tick boxes and **All** (one, several or all); the same ticks as the ⚙ page.
- Only the install's first place feeds the Atlas's "seen here" record, so looking at another place doesn't make its birds look local.

### People
- A third person, **Carl**, is in this install's `config.json` (`people`). Each person gets a life-list column on the ⚙ page and *still needs* / *has seen* in the Atlas Show menu. Until a person's life list is uploaded, the collage counts no needs for them. 

### Whose needs (eBird collage)
- On the ⚙ page only, **Whose needs** is a row of tick buttons, one per person, plus **No filter**. The eBird collage shows birds that any ticked person still needs; one, several or all can be ticked. **No filter** (nobody ticked) shows every bird seen near the place, and the caption reads "227 species seen". The old Both/Everyone choice is gone; a saved "both" means everyone ticked.
- The "life list not uploaded" warning on the collage names only ticked people.

### This device is (who is using it)
- A **This device is** card at the top of the ⚙ page: one pill per person in `config.json` `people`, plus **Shared**. Saved in the browser only (`nn-user`), so each phone or iPad can be a different person.
- **Whose dates the Atlas shows:** the person in the Show menu (*Carl still needs*, *Carl has seen*), else this device's person. Shared with no person in Show: none.
- **Atlas rows:** "last <date> · <place>" is that person's own newest sighting (their eBird sightings export, or in-app sightings), never the household's newest or other birders' nearby reports (the old line showed today's report near home, e.g. Canada Goose "last Dec 10 · Washington Park" when Kathryn's last was Jul 9). *Most recent* sorts by it.
- **Family lines** (order page) always say whose count it is: "7 of 9 species seen by Kathryn", for the same person. Shared with no person in Show keeps the household counts.
- **eBird pill:** unchanged, names who needs it (no "you need": a device can be shared).
- **Whose needs:** on a device with a person, the ⚙ row is this device's own (starts as just them; changing the person resets it). A shared device uses and changes the install's choice, as before.
- **Atlas Show** opens on "<person> still needs" on a device with a person.
- The ⚙ panel also closes on a click on its own paper outside the cards, not only on the dimmed page.

### Whose sighting a date is (Atlas bird page)
- The bird page no longer shows one combined "life list" date line. It shows a line per person who has seen the bird, with that person's own dates from their sightings export ("Kathryn 170d since last seen · Jun 23, 2026 first seen"). Someone with the bird on their life list but no sightings export reads "on the life list, no dated sighting". People who still need it get no line.
- The facts row reads **seen by** (names) beside **still needed by**, in place of "life list first / last".

### The ⚙ cog opens a panel
- The ⚙ cog (collage, Atlas) and the "Add or edit places/stations…" link in the switcher popups open Lists & settings as a **panel over the page**, not a new page. **×**, Esc or tapping outside closes it, back on the same page at the same spot. If anything was saved, the page underneath refreshes its own data in place. `settings.html` still works as a page by itself.
- **Auto / Light / Dark** sits at the top of the ⚙ page, beside the title, in place of the Appearance row further down. A change shows on the page underneath at once.

### Bird page redesign (Atlas)
- Designed from a mockup (`app/docs/bird-page-mockup.html`). Replaces the "Whose sighting a date is" header lines above.
- **Header:** one picture with a strip along its bottom: an art menu (the woodblock pick is the ✓ in it, with "Use this woodblock picture" / "Back to the default woodblock" as menu entries), Perched / Flight, and ✍ (flag). The small stamp beside the name, the need badge and the place under the picture are gone. Beside the picture: name, scientific name, path, and a chip per person (✓ Kathryn, or "Carl needs"); a chip opens Sightings. The "here" and per-person date lines are gone.
- **Tabs:** About · Sightings · Photos · Heard · eBird. No tab repeats its name as a heading. Notes is gone (an old Notes link opens About; the topic text stays in `data/bird_notes.json`).
- **About:** description, the taxonomy grid and links; the record grid (first/last here, seen by, last hotspot, still needed by) is gone.
- **Sightings:** one row per sighting with a pill for who saw it. People with the bird on their life list but no dated sighting come first, one gray row each. Then eBird checklists (from the sightings exports) and in-app sightings, newest first. "Add a sighting" and the per-row "+ note" and "+ photo" are gone (photos are added on the Photos tab); older notes and photos still show on their sighting.
- **In-app sightings:** `config.json` `in_app` lists people who record in the app, not on eBird (this install: Carl). Their "+ Carl saw it" shows only while nothing records them seeing the bird; date (today) and an optional place. Saved in `data/app_sightings.json`; a saved sighting puts the bird on their life list; each has a remove.
- **Photos:** always a tab: the household photo folder, then + photo uploads not tied to a sighting, then the import tile.
- **Heard:** with two or more saved stations, a bar picks one station or All stations (every saved one). It opens on the station ticked for the Heard collage when just one is ticked, else All.
- **eBird** (was Where): other birders' reports only, never the household's own (the old first row and last-seen pin are gone; that pin turned the Scaly-breasted Munia's map into a US map). One bar of areas: each eBird place (within the distance setting), each place's state, each place's country; it opens on the collage's place. A line under it says what's shown. The first place's own record ("Near Castle Rock: first reported … · last …", the old "here") shows under that place's pill. A place's state comes from its nearest eBird hotspot, kept in `data/place_regions.json`.
- Not done, for later: Melissa's first-seen date and place (the life-list parser keeps only names; needs a parser change and a fresh upload), and Carl's dates from his photo life list (`eBirdStatus/data/dad_photo_life_list.csv`, not read by the app).
- Checked on a test server in headless Chrome: every tab on Hooded Merganser, Barred Owl's Heard tab, each eBird area (Castle Rock with its record, Colorado, US), and "+ Carl saw it" on Graylag Goose (saved, chip turned ✓, removed again). Two or more stations not checked: this install has one.

### After the merge
- Simple mode (what it hides), then hosting.
