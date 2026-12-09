# Illustration credits

Illustrations live in libraries, one folder each, with the set's default credit
in its `library.json`. Per-image exceptions live in `data/image_credits.json`
(keyed `<library>/<file base>`); the credit shows on each species' detail page.

## `birds-of-america/` — Birds of America

John James Audubon, *Birds of America* (1827–38), engraved by Robert Havell and
William Home Lizars. Cutouts from the University of Pittsburgh Darlington
Collection scans, distributed as the AvianVisitors "Birds of America" bundle
(https://avianvisitors.com/bundles/birds-of-america), fetched by
`fetch_boa_art.py`. Rights: **No Copyright — United States**
(http://rightsstatements.org/vocab/NoC-US/1.0/) — the source library has not
determined copyright status elsewhere. `_sources.json` records which plate
cutout each file is.

## `woodblock/` — Japanese Woodblock

All illustrations in this library are **CC BY-NC-SA 4.0** — attribution
required, non-commercial use only, share-alike.

- **`<sci-name-slug>_perched.png` / `_flight.png`** (e.g.
  `corvus-corax_perched.png`) — from the **AvianVisitors** project by
  **Teddy Warner** (https://github.com/Twarner491/AvianVisitors), branch
  `avian-visitors`, `avian/assets/illustrations/`.
  The empty-nest illustration shown when nothing is needed
  (`web/vendor/images/nest.webp`) is from the same project
  (`avian/frontend/nest.webp`), same license.
  `_illustration_sources.json` records the repo-slug → installed-slug mapping
  used at install time.
- **eBird speciesCode-named files shipped with this branch** (e.g.
  `norgos_perched.png`) — created by **Breakerfallen**
  (https://github.com/Breakerfallen).
- **22 species filling Front Range gaps the main set misses** (e.g.
  `oreoscoptes-montanus_perched.png`) — from the **US-FL illustration bundle**
  by **SupraBitKid** (https://github.com/SupraBitKid/AvianVisitors), listed in
  upstream's `illustration-bundles.md`. Generated art in the same kacho-e
  style; that fork declares no license of its own, so these are treated as
  CC BY-NC-SA 4.0 inherited from the parent project.
## Your own libraries

- **Anything you add yourself** — via the ⚙ settings uploader (into any
  library, or a new one made with *New library…*) or `build_images.py` — is
  credited to you under CC BY-NC-SA 4.0: set `owner_name` in `config.json`
  before uploading. Edit a library's `library.json` to change its name or
  default credit.
