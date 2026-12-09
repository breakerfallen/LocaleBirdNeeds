# LocaleBirdNeeds

One bird-collage app with two data sources, each switched on or off per install:

- **eBird** (`needs`): nearby eBird sightings, filtered by the household's life lists.
- **Heard** (`heard`): detections from a BirdWeather PUC station.

Both can be on at once. The app lives in `app/` (renamed from `ipad-display/`); its web pages are in `app/web/`.

## A merge is in progress

This app is absorbing the PUC build that used to live in `~/Development/AvianVisitorsPUC`.
`MERGE_DECISIONS.md` in this folder records what was decided and the build order.
Follow it, and don't make choices it leaves open: ask.

- `~/Development/AvianVisitorsPUC` is archived (`eBirdStatus/archive/AvianVisitorsPUC.zip`; the folder is in the Trash). Don't unpack or run it; ask if something from it is needed.
- `~/Development/eBirdStatus/ipad-display.retired` is an old copy, now archived. Never use it.

## Rules

- **No new settings pages, switches or menu items** unless `MERGE_DECISIONS.md` lists them. Options go in `config.json` or on the existing ⚙ page.
- Simple mode (a cut-down install for family members) is not designed yet. Don't build anything for it.
- The household's own eBird data (life lists, sightings export) is a snapshot from the last upload. Nothing in the app may look like it has the latest eBird data.
- Ask before deleting, renaming or moving files.
