# AvianVisitors stamps

The Atlas draws an unphotographed bird's card as its family's stamp. The
designs are AvianVisitors' (github.com/Twarner491/AvianVisitors, frontend at
commit f04b93f6 of the PUC fork), CC BY-NC-SA 4.0 like the rest of that
project. Fonts: `fonts/stamp/SOURCES.md` (SIL OFL 1.1). Textures and reference
plates: `assets/stamp/SOURCES.md`.

Copied as they are: `stamps.js`, `stamps.css`, `stamp-batch-{root,a,b,c}.{js,css}`,
`filters.svg.html`, `fonts/`, `assets/`, `avian/assets/references/`,
`grain.png`, `stats-press.png`, and `nest-eggs.webp` (AV's picture for a bird
with no art). One change: the image paths the JS gives relative to the page
(`./assets/stamp/`, `./avian/assets/references/`) now start `./vendor/stamps/`.

Ours: `nn-stamps.js`. It adds the SVG filters and blanks the AvianVisitors
brand text and the issue number on every stamp (MERGE_DECISIONS.md, Atlas,
"Stamps"). The stamps get the board's art from `/api/cutout?sci=&pose=` in
server.py.

To take a newer AV version: copy the same files again, redo the path change,
and check a stamp of every family for brand text (the Atlas section of
MERGE_DECISIONS.md says how it was checked).
