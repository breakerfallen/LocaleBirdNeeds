// Shared client helpers. All data comes from the local server (same origin),
// which is the only thing that talks to eBird. No external calls from here.

// The household ("people") comes from /api/config — ids, display names, and
// per-bird `needs` flags all key off it, so nothing person-specific is
// hardcoded in these pages.
const PERSON_COLORS = [
  "var(--you, #3f6f52)", "var(--mel, #6a4a7a)",
  "var(--p2, #8a6d3b)", "var(--p3, #3b6e8a)",
];
const personColor = (i) => PERSON_COLORS[i % PERSON_COLORS.length];
const peopleOf = (cfg) => (cfg && cfg.people) || [];
const needsFor = (obj, pid) => !!(obj && obj.needs && obj.needs[pid]);
const needsAny = (obj) => !!(obj && obj.needs && Object.values(obj.needs).some(Boolean));

// Theme: applied instantly from localStorage by an inline <head> script on each
// page (no flash); server settings.json is the source of truth and reconciles
// here once /api/config loads. "auto" follows the device's own light/dark
// setting and re-resolves when it flips; an explicit light/dark always wins.
const DARK_MQ = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
let themePref = null;
function resolveTheme(theme) {
  if (theme === "auto") return DARK_MQ && DARK_MQ.matches ? "dark" : "light";
  return theme;
}
function applyTheme(theme) {
  try {
    if (!theme) return;
    themePref = theme;
    localStorage.setItem("nn-theme", theme);
    document.documentElement.classList.toggle("dark", resolveTheme(theme) === "dark");
  } catch (e) {}
}
if (DARK_MQ && DARK_MQ.addEventListener) {
  DARK_MQ.addEventListener("change", () => { if (themePref === "auto") applyTheme("auto"); });
}

async function getJSON(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let msg = `${url} failed: ${r.status}`;
    try {
      const j = await r.json();
      if (j && j.error) msg = j.error;
    } catch {}
    throw new Error(msg);
  }
  return r.json();
}

const fetchConfig = () => getJSON("/api/config");
const fetchNearby = () => getJSON("/api/nearby");
const fetchHeardCollage = () => getJSON("/api/heard/collage");

// Which sources this install has on ({needs, heard}), from /api/config. The
// last known answer is kept in localStorage so the nav can draw the right tabs
// before the config arrives.
function cachedSources() {
  try {
    const s = JSON.parse(localStorage.getItem("nn-sources") || "null");
    if (s && typeof s === "object") return { needs: !!s.needs, heard: !!s.heard };
  } catch (e) {}
  return { needs: true, heard: false };
}
function rememberSources(sources) {
  try { if (sources) localStorage.setItem("nn-sources", JSON.stringify(sources)); } catch (e) {}
}
const fetchSpecies = (code) => getJSON(`/api/species?code=${encodeURIComponent(code)}`);

function fmtDate(iso) {
  if (!iso) return "";
  const d = new Date(iso.replace(" ", "T"));
  if (isNaN(d)) return iso;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

// A bird on the collage opens its page in the atlas notebook, landing on the
// tab for the collage it came from: Where for eBird ("it's here, where do I
// go see it"), Heard for the station.
function speciesLinkParams(obs, source) {
  const p = new URLSearchParams({
    code: obs.speciesCode || "",
    tab: source === "heard" ? "heard" : "where",
  });
  return `atlas.html?${p.toString()}`;
}

// The two faces of the app — the collage (what's here now) and the atlas
// notebook (everything ever recorded). Every page mounts this fixed footer
// toggle so either is one tap away. opts.bottom lifts it above a page's own
// fixed furniture; opts.noPad skips the body padding for fixed-layout pages.
// The Heard / eBird / Stats / Atlas switcher; Heard and Stats only while the
// Heard source is on, eBird only while it is. Two placements:
//  - floating (the collage): a pill at the bottom that fades out after
//    `autoHide` ms without any pointer movement and comes back on a move, a
//    tap or a key — the picture should not have a menu sitting on it;
//  - inline (every other page): the same pill set into the page's own top bar,
//    passed as `mount` (or placed right `after` / `before` an element).
function mountViewToggle(current, opts) {
  opts = opts || {};
  const inline = !!(opts.mount || opts.after || opts.before);
  const st = document.createElement("style");
  st.textContent = `
    .view-toggle { display: inline-flex; z-index: 30;
      border: 1px solid var(--paper-edge); border-radius: 999px;
      background: var(--paper); overflow: hidden; font-size: 12.5px; }
    .view-toggle.floating { position: fixed; left: 50%; bottom: ${opts.bottom || 10}px;
      transform: translateX(-50%); box-shadow: 0 2px 6px rgba(60,45,20,0.12);
      transition: opacity .45s; }
    .view-toggle.floating.hidden { opacity: 0; pointer-events: none; }
    .view-toggle.inline { margin: 0 8px; flex-shrink: 0; font-size: 12px; }
    html.dark .view-toggle { box-shadow: none; }
    .view-toggle a { display: inline-flex; align-items: center; min-height: 34px;
      padding: 0 16px; color: var(--ink-soft); text-decoration: none; border: 0; }
    .view-toggle.inline a { min-height: 30px; padding: 0 12px; }
    .view-toggle a.on { background: var(--ink); color: var(--paper); }
    .view-toggle a[hidden] { display: none; }
    ${(opts.noPad || inline) ? "" : "body { padding-bottom: 72px; }"}`;
  document.head.appendChild(st);
  const bar = document.createElement("nav");
  bar.className = "view-toggle " + (inline ? "inline" : "floating");
  bar.setAttribute("aria-label", "View");
  const tabs = {};
  [["heard", "Heard", "index.html?source=heard"], ["needs", "eBird", "index.html?source=needs"],
   ["stats", "Stats", "stats.html"], ["atlas", "Atlas", "atlas.html"]].forEach(([id, label, href]) => {
    const a = document.createElement("a");
    a.textContent = label;
    if (id === current) { a.className = "on"; a.setAttribute("aria-current", "page"); }
    else a.href = href;
    tabs[id] = a;
    bar.appendChild(a);
  });
  const showSources = (sources) => {
    tabs.heard.hidden = !sources.heard;
    tabs.stats.hidden = !sources.heard;
    tabs.needs.hidden = !sources.needs;
  };
  showSources(cachedSources());
  fetchConfig().then((c) => {
    if (!c || !c.sources) return;
    rememberSources(c.sources);
    showSources(c.sources);
  }).catch(() => {});
  if (opts.before) opts.before.insertAdjacentElement("beforebegin", bar);
  else if (opts.after) opts.after.insertAdjacentElement("afterend", bar);
  else (opts.mount || document.body).appendChild(bar);

  if (!inline && opts.autoHide) {
    let timer = null;
    const show = () => {
      bar.classList.remove("hidden");
      clearTimeout(timer);
      timer = setTimeout(() => bar.classList.add("hidden"), opts.autoHide);
    };
    ["pointermove", "pointerdown", "touchstart", "keydown"].forEach((ev) =>
      document.addEventListener(ev, show, { passive: true }));
    show();
  }
  return bar;
}

function escapeHTML(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}
