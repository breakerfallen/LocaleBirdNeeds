# Roadmap — four ideas from upstream, audited against how this board is used

**How the board is actually used (the yardstick for everything below).**
A household of two, Kathryn and Melissa, each with their own eBird life list.
One iPad on the wall, in dark mode, set to Kathryn's needs within 24 miles of
Franktown over the last 7 days. The server runs on a Mac, listens on
127.0.0.1 only, and is reached over Tailscale — so phones on Tailscale can
open it anywhere, but nothing is exposed to the internet. The whole point of
the board is to notice a bird one of you still needs while it is still there.
Art: the woodblock set, with Audubon filling gaps; 16 recorded species are
still silhouettes. eBird is polled at most hourly — and, importantly, only
when a page asks for `/api/nearby` and the cache is stale. Nobody looking,
no poll.

Order below is the recommended order of work.

---

## 1. Per-device view (small, do first)

**Idea.** Let a phone open the board showing *its owner's* needs while the
iPad keeps showing Kathryn's, without the two fighting over the one shared
settings file.

**Audit.** Fits the use case exactly: two people, one wall display, two
phones. Today every ⚙ change writes `data/settings.json`, so Melissa
flipping "Whose needs" on her phone changes the wall. Cheap to fix, and it
also makes idea 2 work per person.

**Plan.**
- URL parameters override the saved settings for that page load:
  `?whose=melissa&theme=light&labels=off&days=3`. Server-side settings are
  untouched. The links between pages (collage → species → atlas) carry the
  overrides along, so the whole app stays in that view.
- "Remember on this device": a toggle on the ⚙ page that stores the
  overrides in `localStorage`, so a home-screen bookmark on Melissa's phone
  opens as hers every time. The ⚙ page says plainly which settings are
  *this device's* and which are *the wall's*.
- Distance stays shared (it drives the eBird query and the cache); whose,
  days, theme, names and flight window can be per device. The server already
  returns all nearby sightings and the client filters by need, so per-device
  "whose" costs nothing.
- Files: `web/app.js` (read overrides, merge into the config object every
  page uses), `web/settings.html` (the device toggle), `server.py` (no
  change beyond accepting `?whose=` on `/api/nearby` if filtering moves
  server-side — it need not).

**Done when** Melissa's phone and the iPad can show different people, days
and themes at the same time, and a phone can change its own view without
the wall changing.

**Size.** Half a day.

---

## 2. Arrival notifications (the most valuable)

**Idea.** When the hourly poll finds a *fresh arrival* that someone still
needs, tell that person.

**Audit.** This is the feature the use case is missing. A wall board is
passive: you only learn about the Sabine's Gull if you happen to walk past
the iPad before it leaves. A push to the right phone turns the board into
something you act on. The app already decides what a fresh arrival is (first
recorded by the poll within the flight window, or back after 14+ days) and
already knows who needs it; this is wiring, not new logic.

Two things in the current design work against it and must change:

- **Polling is request-driven.** If nobody opens a page, eBird is never
  asked and no notification can fire. Add a background poll thread that
  refreshes the cache hourly whether or not anyone is looking (the existing
  `_cache_lock` makes that safe). This also makes the "fresh arrivals fly"
  timing honest.
- **"Everything stays local."** Any push service means bird names and a
  hotspot leave the machine. Keep it opt-in, off unless configured, and
  send the minimum. Options, in order of fit:
  1. **ntfy** on a private topic — a free app, works over Tailscale if you
     self-host, or via ntfy.sh with a random topic name. Simplest, and one
     topic per person is natural.
  2. **Pushover** — paid once, very reliable, per-person user keys.
  3. **Email** via an SMTP account — no app, but slow and noisy.
  Recommend ntfy; the code is one HTTP POST.

**Plan.**
- Background poll: a daemon thread that calls the existing refresh at the
  configured interval; the request path keeps serving from cache.
- Config: `"notify": {"ntfy_url": "...", "topics": {"kathryn": "...",
  "melissa": "..."}, "max_miles": 15, "quiet_hours": [22, 6]}`. Documented
  in `config.example.json`, off when absent.
- One message per poll per person: the birds that are fresh arrivals *and*
  that person's needs *and* within `max_miles` (you may show 24 miles on the
  wall but only want to drive 15). Common name, hotspot, miles, hours ago;
  tap opens the species page over Tailscale.
- Guard rails: no messages during quiet hours (queue until morning); nothing
  after a catch-up re-baseline (the code already refuses to fly the whole
  flock after downtime — reuse that flag so it doesn't notify the whole
  flock either); never retry more than once; failures go to the server log.
- Rarities: eBird's "notable" endpoint is a separate, cheap call. Worth a
  second toggle later — "tell me about anything notable within 15 miles even
  if it isn't a need" — but not in the first cut.
- Files: `server.py` (poll thread, notifier), `config.example.json`,
  `README.md`.

**Done when** a poll that yields a fresh needed arrival within range sends
one ntfy message to the right person, nothing is sent with the config
absent, and a test against a local HTTP stub shows the exact payload.

**Size.** A day, including the poll thread.

---

## 3. Vision check on the art (reframed; small)

**Idea (upstream's).** Send each generated illustration to a vision model,
without naming the species, and have it report what bird it sees and
whether the anatomy is plausible (wing/leg/tail counts, an added perch).

**Audit.** As upstream uses it — QA for hundreds of AI-generated images —
it does not match this board. Here illustrations are generated one at a
time from `RENDER_PROMPTS.md`, and a human looks at each before uploading;
the model would be checking what you already checked. Only 16 recorded
species still lack art.

Where it *does* fit is the Birds of America library: 209 plates were chosen
automatically by counting opaque regions, and the heuristic cannot tell a
bird from a branch or a painted pond. A vision pass over those 209 files
asking "one bird, no scenery, which species?" would flag the handful of
whole-scene plates (pintail, loon pair, waxwing on a branch) and any
mis-mapped names in a few minutes. It is a build-time script; the running
app still makes no calls.

**Plan.**
- `audit_art.py --library birds-of-america` walks a library, sends each
  perched image to the provider already configured for `build_images.py`
  (OpenAI or Gemini; Pillow downscales to ~512px first to keep cost to a
  few cents total), and writes `images/<library>/_audit.json` with the
  model's guess, bird count, scenery yes/no, and a confidence.
- The ⚙ "Bird images" card shows a small flag on species whose audit says
  "scenery" or "guess ≠ name", linking to `choices.json` guidance; or, more
  simply, the script prints the list and you edit `choices.json` and re-run
  `fetch_boa_art.py`.
- Reuse the same script on your own uploads later if you ever generate in
  bulk.

**Done when** the audit lists the known scenery plates and nothing obviously
wrong among the single-bird picks; the ones you agree with are overridden in
`choices.json`.

**Size.** Half a day. Needs an OpenAI or Gemini key for one run.

---

## 4. A frame image (defer; reshape into a journal page)

**Idea (upstream's).** Render the collage server-side to a PNG so an e-ink
frame or an art-mode TV can show it with no browser.

**Audit.** The use case already has its display: an iPad in a browser, in
true-black dark mode chosen specifically for that screen. Unless an e-ink
panel or a Frame TV is on the shopping list, a PNG endpoint is engineering
for hardware you do not have. The server-side renderer would also duplicate
the browser's packing, name-nesting and mask logic in Pillow — the largest
piece of work of the four, with the least use.

What *is* attractive in upstream's frame work is the **journal page**
layout (issue 34): a quiet, book-like page — date header, one cell per
species seen today with its name in small caps and a handwritten count,
trailing off with "& n more". That fits the notebook feel of the redesigned
Atlas and would read well on the iPad as a second view, e.g. overnight or
when few birds are around. It needs no PNG: it is a web page, and a future
frame could screenshot it the way upstream's does.

**Plan (if and when).**
- `web/journal.html`: today's fresh arrivals and needs as a page, Caveat
  for the counts, the existing species data for names, links to species
  pages. A footer toggle to flip the iPad between collage and journal, or an
  automatic switch when fewer than N birds are on the board.
- Only if hardware appears: a `/frame.png` route using whatever headless
  browser is then installed to screenshot the journal or collage page,
  cached until the sightings cache changes. No Pillow reimplementation.

**Done when** the journal page shows the same birds as the board in a
readable single-page layout on the iPad.

**Size.** A day for the page; the PNG route is a separate, later decision.

---

## Not planned, and why

- **LAN password / admin lock** — Tailscale already limits who can reach
  the server; the write endpoints are only open to devices you admitted.
- **Educators mode, live audio, spectrograms** — microphone features.
- **Bundle catalog browser in settings** — two libraries plus your own is
  the whole catalog here; a folder and `library.json` is enough.
- **Updater / installer** — the app runs from the clone; `git pull` is the
  updater.
