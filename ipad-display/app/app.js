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
// here once /api/config loads.
function applyTheme(theme) {
  try {
    if (!theme) return;
    localStorage.setItem("nn-theme", theme);
    document.documentElement.classList.toggle("dark", theme === "dark");
  } catch (e) {}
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
const fetchSpecies = (code) => getJSON(`/api/species?code=${encodeURIComponent(code)}`);

function fmtDate(iso) {
  if (!iso) return "";
  const d = new Date(iso.replace(" ", "T"));
  if (isNaN(d)) return iso;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

// A bird on the collage opens its page in the atlas notebook, landing on the
// Where tab — the collage question is "it's here, where do I go see it".
function speciesLinkParams(obs) {
  const p = new URLSearchParams({
    code: obs.speciesCode || "",
    tab: "where",
  });
  return `atlas.html?${p.toString()}`;
}

// The two faces of the app — the collage (what's here now) and the atlas
// notebook (everything ever recorded). Every page mounts this fixed footer
// toggle so either is one tap away. opts.bottom lifts it above a page's own
// fixed furniture; opts.noPad skips the body padding for fixed-layout pages.
function mountViewToggle(current, opts) {
  opts = opts || {};
  const st = document.createElement("style");
  st.textContent = `
    .view-toggle { position: fixed; left: 50%; bottom: ${opts.bottom || 10}px;
      transform: translateX(-50%); z-index: 30; display: inline-flex;
      border: 1px solid var(--paper-edge); border-radius: 999px;
      background: var(--paper); overflow: hidden; font-size: 12.5px;
      box-shadow: 0 2px 6px rgba(60,45,20,0.12); }
    html.dark .view-toggle { box-shadow: none; }
    .view-toggle a { display: inline-flex; align-items: center; min-height: 34px;
      padding: 0 16px; color: var(--ink-soft); text-decoration: none; border: 0; }
    .view-toggle a.on { background: var(--ink); color: var(--paper); }
    ${opts.noPad ? "" : "body { padding-bottom: 72px; }"}`;
  document.head.appendChild(st);
  const bar = document.createElement("nav");
  bar.className = "view-toggle";
  bar.setAttribute("aria-label", "View");
  [["collage", "Collage", "index.html"], ["atlas", "Atlas", "atlas.html"],
   ["checklists", "Checklists", "checklists.html"]].forEach(([id, label, href]) => {
    const a = document.createElement("a");
    a.textContent = label;
    if (id === current) { a.className = "on"; a.setAttribute("aria-current", "page"); }
    else a.href = href;
    bar.appendChild(a);
  });
  document.body.appendChild(bar);
  return bar;
}

function escapeHTML(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}
