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

// Who is using this device: one person from config.json "people", chosen on
// the ⚙ page and kept in this browser only, so each phone or iPad can be a
// different person. Nobody chosen (a shared screen) is null.
function deviceUserId() {
  try { return localStorage.getItem("nn-user") || null; } catch (e) { return null; }
}
function setDeviceUserId(id) {
  try {
    if (id) localStorage.setItem("nn-user", id); else localStorage.removeItem("nn-user");
    localStorage.removeItem("nn-whose");   // Whose needs starts again as just this person
  } catch (e) {}
}
const deviceUser = (cfg) => peopleOf(cfg).find((p) => p.id === deviceUserId()) || null;
// Whose needs on the eBird collage. With a person on this device it is kept
// here (starting as just them); a shared screen uses the install's ⚙ choice.
function deviceWhose(cfg) {
  const u = deviceUser(cfg);
  if (!u) return Array.isArray(cfg && cfg.whose) ? cfg.whose : [];
  try {
    const w = JSON.parse(localStorage.getItem("nn-whose") || "null");
    if (Array.isArray(w)) return w.filter((id) => peopleOf(cfg).some((p) => p.id === id));
  } catch (e) {}
  return [u.id];
}
function setDeviceWhose(list) {
  try { localStorage.setItem("nn-whose", JSON.stringify(list)); } catch (e) {}
}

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
// The chooser that opens from the eBird or Heard button on its collage.
function openPlacePop(kind, anchor) {
  const old = document.querySelector(".place-pop");
  if (old) { old.remove(); return; }
  const pop = document.createElement("div");
  pop.className = "place-pop";
  pop.setAttribute("role", "dialog");
  const close = () => { pop.remove(); document.removeEventListener("pointerdown", outside, true); };
  const outside = (e) => { if (!pop.contains(e.target) && !anchor.contains(e.target)) close(); };
  const head = (t) => { const h = document.createElement("div"); h.className = "ph"; h.textContent = t; pop.appendChild(h); };
  const post = (url, body) => getJSON(url, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) });
  const place = () => {
    const r = anchor.getBoundingClientRect();
    pop.style.left = Math.max(8, Math.min(window.innerWidth - pop.offsetWidth - 8, r.left + r.width / 2 - pop.offsetWidth / 2)) + "px";
    if (r.top > window.innerHeight / 2) pop.style.bottom = (window.innerHeight - r.top + 8) + "px";
    else pop.style.top = (r.bottom + 8) + "px";
  };
  fetch("/api/config").then((r) => r.json()).then((c) => {
    if (kind === "needs") {
      head("SEEN NEAR");
      for (const p of c.places || []) {
        const b = document.createElement("button");
        b.textContent = p.name;
        if (p.id === c.place) b.className = "cur";
        b.addEventListener("click", () => {
          if (p.id === c.place) { close(); return; }
          post("/api/places", { select: p.id }).then(() => location.reload())
            .catch((e) => alert(e.message));
        });
        pop.appendChild(b);
      }
    } else {
      head("HEARD AT");
      const sts = c.stations || [];
      const boxes = [];
      const save = () => {
        const on = boxes.filter((x) => x.box.checked).map((x) => x.id);
        if (!on.length) return Promise.resolve(false);
        return post("/api/settings", { stations_on: on }).then(() => true);
      };
      const allRow = document.createElement("label");
      const allBox = document.createElement("input"); allBox.type = "checkbox";
      allRow.append(allBox, document.createTextNode("All"));
      const sync = () => { allBox.checked = boxes.every((x) => x.box.checked); };
      allBox.addEventListener("change", () => {
        if (!allBox.checked) { allBox.checked = true; return; }   // at least one stays ticked
        boxes.forEach((x) => { x.box.checked = true; });
        save().then(() => location.reload()).catch((e) => alert(e.message));
      });
      if (sts.length > 1) {
        pop.appendChild(allRow);
        const sep = document.createElement("div"); sep.className = "sep"; pop.appendChild(sep);
      }
      for (const st of sts) {
        const row = document.createElement("label");
        const box = document.createElement("input"); box.type = "checkbox"; box.checked = !!st.shown;
        row.append(box, document.createTextNode(st.name || st.bw_name || "Station " + st.id));
        box.addEventListener("change", () => {
          sync();
          save().then((ok) => {
            if (ok) location.reload();
            else { box.checked = true; sync(); }   // keep at least one
          }).catch((e) => alert(e.message));
        });
        boxes.push({ id: st.id, box });
        pop.appendChild(row);
      }
      sync();
    }
    const foot = document.createElement("div"); foot.className = "sep"; pop.appendChild(foot);
    const more = document.createElement("button");
    more.textContent = kind === "needs" ? "Add or edit places…" : "Add or edit stations…";
    more.style.fontSize = "12.5px"; more.style.color = "var(--ink-soft)";
    more.addEventListener("click", () => { close(); openSettingsSheet(); });
    pop.appendChild(more);
    document.body.appendChild(pop);
    place();
    setTimeout(() => document.addEventListener("pointerdown", outside, true), 0);
  }).catch(() => {});
}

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
    .view-toggle a.on.pick { cursor: pointer; }
    .view-toggle a.on.pick::after { content: "▾"; margin-left: 6px; font-size: 10px; opacity: .8; }
    .place-pop { position: fixed; z-index: 60; min-width: 220px; max-width: 320px; padding: 6px 0;
      background: var(--paper); color: var(--ink); border: 1px solid var(--paper-edge); border-radius: 12px;
      box-shadow: 0 6px 20px rgba(60,45,20,0.18); font-size: 14px; }
    .place-pop .ph { padding: 6px 14px 4px; font-size: 11.5px; color: var(--ink-soft); letter-spacing: .04em; }
    .place-pop button, .place-pop label { display: flex; align-items: center; gap: 10px; width: 100%;
      padding: 9px 14px; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
    .place-pop button:hover, .place-pop label:hover { background: var(--paper-edge); }
    .place-pop .cur { font-weight: 600; }
    .place-pop .cur::after { content: "✓"; margin-left: auto; }
    .place-pop .sep { border-top: 1px solid var(--paper-edge); margin: 4px 0; }
    ${(opts.noPad || inline) ? "" : "body { padding-bottom: 72px; }"}`;
  document.head.appendChild(st);
  const bar = document.createElement("nav");
  bar.className = "view-toggle " + (inline ? "inline" : "floating");
  bar.setAttribute("aria-label", "View");
  const tabs = {};
  [["heard", "Heard", "index.html?source=heard"], ["needs", "eBird", "index.html?source=needs"],
   ["stats", "Stats", "stats.html"], ["atlas", "Atlas", "atlas.html"],
   ["quiz", "Quiz", "atlas.html?quiz=1"]].forEach(([id, label, href]) => {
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
  // On the eBird or Heard collage, its own button opens a chooser: which
  // eBird place, or which stations.
  if (current === "needs" || current === "heard") {
    const a = tabs[current];
    a.classList.add("pick");
    a.setAttribute("role", "button");
    a.title = current === "needs" ? "Choose the eBird place" : "Choose the stations";
    a.addEventListener("click", (e) => { e.preventDefault(); openPlacePop(current, a); });
  }
  if (opts.before) opts.before.insertAdjacentElement("beforebegin", bar);
  else if (opts.after) opts.after.insertAdjacentElement("afterend", bar);
  else (opts.mount || document.body).appendChild(bar);

  if (!inline && opts.autoHide) {
    let timer = null;
    const show = () => {
      bar.classList.remove("hidden");
      clearTimeout(timer);
      timer = setTimeout(function hide() {
        if (document.querySelector(".place-pop")) { timer = setTimeout(hide, opts.autoHide); return; }
        bar.classList.add("hidden");
      }, opts.autoHide);
    };
    ["pointermove", "pointerdown", "touchstart", "keydown"].forEach((ev) =>
      document.addEventListener(ev, show, { passive: true }));
    show();
  }
  return bar;
}

// The Heard station tick list as a "Stations ▾" dropdown (Heard collage and
// Stats, beside the window picker). One shared setting with the ⚙ page; only
// shown once two or more stations are saved. onChange runs after a change is
// saved, to reload the page's data.
function mountStationPicker(host, onChange) {
  if (!document.getElementById("stationPickStyle")) {
    const st = document.createElement("style");
    st.id = "stationPickStyle";
    st.textContent = `
      .stpick { position: relative; flex: none; font-size: 12px; }
      .stpick[hidden] { display: none; }
      .stpick > button { font: inherit; letter-spacing: .04em; min-height: 30px; padding: 0 12px;
        border: 1px solid var(--paper-edge); border-radius: 999px; background: var(--paper);
        color: var(--ink); cursor: pointer; max-width: 230px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .stpick .menu { position: absolute; top: calc(100% + 6px); left: 50%; transform: translateX(-50%);
        min-width: 220px; padding: 6px; background: var(--paper); border: 1px solid var(--paper-edge);
        border-radius: 10px; box-shadow: 0 6px 18px rgba(40,30,15,.16); z-index: 40; text-align: left; }
      .stpick .menu[hidden] { display: none; }
      .stpick label { display: flex; align-items: center; gap: 9px; padding: 7px 8px; border-radius: 7px;
        cursor: pointer; color: var(--ink); font-size: 14px; white-space: nowrap; }
      .stpick label:hover { background: var(--paper-edge); }
      .stpick input { width: 16px; height: 16px; accent-color: var(--ink); margin: 0; }
      .stpick .hint { color: var(--ink-soft); font-size: 11px; padding: 4px 8px 2px; }`;
    document.head.appendChild(st);
  }
  const wrap = document.createElement("div");
  wrap.className = "stpick";
  wrap.hidden = true;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-haspopup", "true");
  btn.setAttribute("aria-expanded", "false");
  const menu = document.createElement("div");
  menu.className = "menu";
  menu.hidden = true;
  wrap.append(btn, menu);
  host.appendChild(wrap);
  let stations = [];
  const label = () => {
    const on = stations.filter((s) => s.shown);
    btn.textContent = (on.length === 1 ? on[0].name || "Station " + on[0].id
      : on.length === stations.length ? "All " + on.length + " stations" : on.length + " stations") + " ▾";
  };
  const open = (yes) => { menu.hidden = !yes; btn.setAttribute("aria-expanded", yes ? "true" : "false"); };
  btn.addEventListener("click", () => open(menu.hidden));
  document.addEventListener("pointerdown", (e) => { if (!wrap.contains(e.target)) open(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") open(false); });
  function update(list) {
    stations = (list || []).map((s) => Object.assign({}, s));
    wrap.hidden = stations.length < 2;
    menu.innerHTML = "";
    for (const st of stations) {
      const row = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = !!st.shown;
      box.addEventListener("change", async () => {
        const ticked = stations.filter((s) => (s.id === st.id ? box.checked : s.shown)).map((s) => s.id);
        if (!ticked.length) { box.checked = true; return; }   // keep one
        try {
          await getJSON("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ stations_on: ticked }) });
          st.shown = box.checked;
          label();
          if (onChange) onChange();
        } catch (e) { box.checked = !box.checked; }
      });
      row.append(box, document.createTextNode(st.name || "Station " + st.id));
      menu.appendChild(row);
    }
    const hint = document.createElement("div");
    hint.className = "hint";
    hint.textContent = "Ticked stations are shown together.";
    menu.appendChild(hint);
    label();
  }
  return { update };
}

function escapeHTML(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}


/* ---- ⚙ as a panel over the page -------------------------------------------
   The cog opens Lists & settings over whatever page you're on and closing it
   puts you back exactly there (same Atlas page, same scroll). The panel is
   settings.html in a frame; it tells this page when a setting changed, and on
   close the page refreshes its own data in place (window.nnAfterSettings).
   A theme change shows on the page underneath at once. */
let SHEET_CHANGED = false;
window.nnSettingsChanged = () => { SHEET_CHANGED = true; };
function closeSettingsSheet() {
  const sh = document.getElementById("nnSheet");
  if (!sh) return;
  sh.remove();
  document.documentElement.style.overflow = "";
  document.removeEventListener("keydown", sheetKey, true);
  if (SHEET_CHANGED && typeof window.nnAfterSettings === "function") {
    try { window.nnAfterSettings(); } catch (e) {}
  }
  SHEET_CHANGED = false;
}
window.nnCloseSettings = closeSettingsSheet;
function sheetKey(e) { if (e.key === "Escape") closeSettingsSheet(); }
function openSettingsSheet(hash) {
  if (document.getElementById("nnSheet")) return;
  if (!document.getElementById("nnSheetCss")) {
    const st = document.createElement("style");
    st.id = "nnSheetCss";
    st.textContent = `
      #nnSheet { position: fixed; inset: 0; z-index: 1000; background: rgba(20, 16, 10, 0.32);
                 display: flex; justify-content: center; align-items: stretch; padding: 18px 14px; }
      #nnSheet .panel { width: min(1000px, 100%); background: var(--paper, #f3ead3); border-radius: 14px;
                        box-shadow: 0 18px 50px rgba(0,0,0,0.3); overflow: hidden; display: flex; }
      #nnSheet iframe { border: 0; width: 100%; height: 100%; background: transparent; }`;
    document.head.appendChild(st);
  }
  SHEET_CHANGED = false;
  const sh = document.createElement("div");
  sh.id = "nnSheet";
  const panel = document.createElement("div"); panel.className = "panel";
  const fr = document.createElement("iframe");
  fr.src = "settings.html?sheet=1" + (hash || "");
  fr.title = "Lists and settings";
  panel.appendChild(fr);
  sh.appendChild(panel);
  // Tapping outside the panel closes it.
  sh.addEventListener("click", (e) => { if (e.target === sh) closeSettingsSheet(); });
  document.body.appendChild(sh);
  document.documentElement.style.overflow = "hidden";
  document.addEventListener("keydown", sheetKey, true);
}
// Every cog on every page opens the panel (a cmd/ctrl-click still opens the
// full page in a new tab).
document.addEventListener("click", (e) => {
  const a = e.target.closest && e.target.closest("a.cog");
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
  e.preventDefault();
  openSettingsSheet();
});
