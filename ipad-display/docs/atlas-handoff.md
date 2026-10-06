# Atlas redesign — handoff

**Ask:** redesign the Atlas page so it reads as a notebook with pages, rather than an
endless scrolling grid of cards.

This describes what exists today, what data is available, and what can't move.

---

## The app in one paragraph

**Needs Nearby** is a self-hosted bird board that runs on a spare iPad on the wall. It pulls
recent eBird sightings within ~24 miles of a point in Franktown, Colorado, keeps only the
species missing from the household's life lists, and draws them as a spiral collage on warm
paper — every bird to scale by real body length, in kachō-e woodblock illustration.

The **Atlas** is its second screen: a reference grid of every species the app has ever
recorded here, reached from a link in the collage footer. Where the collage shows what's
around *right now and still needed*, the Atlas is the cumulative record — it only grows.
Tapping a card opens that species' detail page.

The file is `ipad-display/app/atlas.html` — 187 lines including its own `<style>` and
`<script>`.

---

## What's on the page now

One scrolling column. No pagination of any kind.

1. **Header bar** — back link to the collage, the word "Atlas", and a live count reading
   `73 of 256 species recorded here`.
2. **Controls** — two pill groups, right-aligned.
   Filter: *Needs* (default) / *All seen here*.
   Sort: *Most recent* (default) / *A–Z* / *By size*.
3. **The grid** — `grid-template-columns: repeat(auto-fill, minmax(150px, 1fr))`, 16px gap.
   About 6 columns on the iPad in landscape, reflowing to 2 on a phone. Every species is one
   card; all of them render at once.
4. **Credit footer** — illustration attribution and the CC BY-NC-SA licence. Required.

### The card

```
┌─────────────────┐
│   [110×110]     │  woodblock illustration, perched pose, transparent PNG
│                 │  object-fit: contain, soft drop shadow
│ Stilt Sandpiper │  common name — 13.5px semibold
│ Calidris himan… │  scientific name — 10.5px italic, muted
│ last Aug 22 ·   │  first + last recorded here, abbreviated
│   first Aug 22  │
│      ● ●        │  need dots — one per person who still needs it,
│                 │  colour identifies the person, tooltip names them,
│  wiki   eBird   │  absent when nobody needs it
└─────────────────┘  outbound links, new tab
```

Everything above the links is one tap target leading to the species page.

Card CSS as it stands:

```css
.card {
  display: flex; flex-direction: column; align-items: center; text-align: center;
  background: #fbf6e8; border: 1px solid var(--paper-edge); border-radius: 10px;
  padding: 12px 8px 10px;
}
.card img  { width: 110px; height: 110px; object-fit: contain;
             filter: drop-shadow(0 2px 3px rgba(60,45,20,0.15)); }
.card .nm  { font-size: 13.5px; font-weight: 600; margin-top: 8px; line-height: 1.15; }
.card .sc  { color: var(--ink-soft); font-style: italic; font-size: 10.5px; }
.card .when{ color: var(--ink-soft); font-size: 10.5px; margin-top: 4px; }
.card .dot { width: 7px; height: 7px; border-radius: 50%; margin: 0 2px; }
```

---

## Data available per species

One `GET /api/atlas` returns the whole array, already enriched. Five fields go **unused**
today — they're the most interesting raw material for a redesign.

| Field | Example | Used now | Notes |
|---|---|---|---|
| `comName` | `American Crow` | yes | up to 42 chars — hybrids are the long ones |
| `sciName` | `Corvus brachyrhynchos` | yes | |
| `speciesCode` | `amecro` | yes | links to eBird; also the image key |
| `img` | `/images/…_perched.png` | yes | transparent PNG, cropped tight to the bird |
| `imgFlight` | `/images/…_flight.png` | **no** | a second pose exists for nearly every species |
| `firstSeen` | `2026-07-04 16:42` | yes | first recorded here, ever |
| `lastSeen` | `2026-08-22 11:32` | yes | drives the default sort |
| `lastLoc` | `Bethany Lutheran Church…` | **no** | hotspot name of the most recent sighting |
| `needs` | `{kathryn: false, melissa: true}` | yes | per person; drives dots and the filter |
| `lengthIn` | `17.5` | **no** | real body length; drives "By size" but every card draws the same size |
| `shape` | `corvid` | **no** | one of 14 families — a ready-made grouping |
| `hasArt` | `true` | **no** | false = drawing a generic silhouette |
| `credit` | `{author, license, …}` | no | per-image attribution, shown on the species page |
| `firstFetchedAt` | `0` | no | arrival stamp; non-zero and recent = fresh arrival |
| `guessedSize` | `false` | no | true when the length is a fallback, not real data |

---

## Scale, and the edges that break layouts

- **256 species** in the atlas, growing every poll
- **73** currently needed — the default filter
- **14** silhouette families, wader through hummingbird
- **8** species with no illustration, drawing a generic silhouette

**Name length** runs from "Sora" to "Black-capped × Mountain Chickadee (hybrid)" at 42
characters. Two-line names are common; three-line ones exist.

**Body length** spans 3.25″ (Calliope Hummingbird) to 62″ (Trumpeter Swan) — a 19× range, if
a page ever wants to draw the Atlas to scale the way the collage does.

**Distribution is lopsided.** 115 of 256 are songbirds; the next largest family is 29. Any
design that allocates a page per family gets one enormous chapter and a dozen thin ones.

**The set only grows,** and new species arrive unpredictably — no fixed page count.

---

## The visual world

Five CSS custom properties carry the whole app, swapped wholesale between themes. Express
anything new in these rather than fresh literals.

| Token | Light | Dark |
|---|---|---|
| `--paper` | `#f3ead2` | `#000000` |
| `--paper-edge` | `#e7d9b6` | `#262626` |
| `--ink` | `#2b271f` | `#cbc5b6` |
| `--ink-soft` | `#7c7161` | `#98917f` |
| `--seal` | `#a2402f` | `#e79a86` |

**Dark mode is true black on purpose** — it switches OLED pixels off to save power on a
wall-mounted tablet. It is not a dark grey and shouldn't become one. Silhouettes invert to
light in this theme; the woodblock art does not.

**Body face** is `"Hoefler Text", "Songti SC", "Yu Mincho", Georgia, serif` — a serif stack
with CJK fallbacks suiting the woodblock idiom.

**Caveat** (SIL OFL) is bundled at `app/vendor/fonts/Caveat.ttf` and already carries the
collage's handwritten bird names — the obvious candidate for a notebook's hand.

**Motifs already in play:** warm mulberry paper, sumi-ink silhouettes, a red seal accent,
birds drawn to scale, names lettered along a bird's own back.

---

## Hard constraints

- **No build step, no dependencies.** Plain HTML, CSS and vanilla JS served by a ~900-line
  Python standard-library server. No bundler, no framework, no npm. A redesign ships as one
  edited `atlas.html`.
- **Nothing leaves the machine.** The running app talks to the eBird API and nothing else —
  no webfonts, no CDNs, no analytics. Any font or asset must be vendored into `app/vendor/`.
- **Both themes, always.** Light and dark are a user setting persisted server-side; the board
  is normally left on dark.
- **Touch first.** Primary device is an iPad in a kiosk, often behind Guided Access. No hover,
  no keyboard, no browser chrome. Anything relying on hover needs a tap equivalent.
- **Must survive 256+ cards** on tablet-class hardware, and keep working as that number grows.

---

## What has to survive

- **Every species reachable.** The Atlas is the complete record; nothing may become unfindable.
- **The route to the species page** — a map of recent local eBird sightings, plus a second tab
  holding the owner's own past sightings and notes.
- **Needs, visible at a glance.** Which birds are still needed and by whom is the point of the
  app. The colour-per-person convention is used on the collage too.
- **Filtering to needs, and the three sorts.** They can change shape or name, but the
  capability is load-bearing.
- **The illustration credit.** Licence terms require it.

---

## Open questions for the notebook

**What is a page a page *of*?** Nothing in the data says where one should end. Candidates
already present: family (lopsided — 115 songbirds), first-seen month (a chronological
journal), alphabetical spreads, or a fixed count per page that ignores meaning entirely.

**How do the sorts survive pagination?** Three sorts and a filter currently re-flow one grid.
If pages are meaningful groupings, sorting may have to re-paginate the whole notebook — or
the sorts become something else.

**Does a page turn, and how?** Swipe is natural on the iPad; so is a static spread with
next/back. Anything animated has to stay smooth with a hundred images on screen.

**How much does an entry hold?** A notebook page fits fewer, larger entries than a 150px grid
cell. That's an opportunity — `lastLoc`, `lengthIn`, the flight pose and the arrival stamp are
all unused — or an argument for a denser index page plus detail elsewhere.

**Does "to scale" come along?** The collage's defining move is that every bird is drawn at its
true relative size. The Atlas deliberately doesn't — it's a uniform reference grid. A notebook
could go either way, and it's a real fork in what the page is *for*.

---

*Needs Nearby is a variant of Teddy Warner's AvianVisitors, built by Breakerfallen, licensed
CC BY-NC-SA 4.0. Illustrations © Teddy Warner, SupraBitKid and Breakerfallen.*
