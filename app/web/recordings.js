// Heard recordings: the PUC build's recording rows, moved from AvianVisitors'
// apt.js (detail modal + spectrogram code). Each row opens to a spectrogram
// painted in the browser from the recording itself, with play/pause, a time
// readout, drag-to-scrub and a loop section marked by two handles.
//
//   HeardRecordings.renderList(ol, detections, urlFor)
//     ol          an empty <ol> to fill
//     detections  [{detection_id, d, t, conf}] newest first (/api/heard/species)
//     urlFor(det) the audio URL for one detection
//   HeardRecordings.stop()   stop whatever is playing
//   HeardRecordings.rarityLabel(total, firstSeen)
(function () {
  "use strict";

  const ICON_PLAY = '<svg viewBox="0 0 12 12" fill="currentColor"><path d="M3 2 L10 6 L3 10 Z"/></svg>';
  const ICON_PAUSE = '<svg viewBox="0 0 12 12" fill="currentColor"><rect x="3" y="2" width="2.5" height="8"/><rect x="6.5" y="2" width="2.5" height="8"/></svg>';
  const ICON_LOOP = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.2 5.4h7.6l-1.7-1.7M12.8 10.6H5.2l1.7 1.7"/><path d="M12.8 5.4v2M3.2 10.6v-2"/></svg>';

  const css = `
  .reclist { list-style: none; margin: 0; padding: 0; }
  .reclist .rec-row { border-top: 1px solid var(--paper-edge); }
  .reclist .rec-row:first-child { border-top: 0; }
  .reclist .rec-row-toggle { display: grid; grid-template-columns: minmax(70px, .8fr) minmax(54px, .5fr) minmax(110px, 1fr);
    gap: 12px; align-items: center; width: 100%; min-height: 46px; padding: 8px 0; border: 0;
    color: inherit; background: transparent; text-align: left; cursor: pointer; font: inherit; }
  .reclist .rec-row-toggle b { font-weight: 500; font-family: var(--mono, ui-monospace, Menlo, monospace);
    font-size: 12.5px; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .reclist .rec-row-toggle .dt b { color: var(--ink-soft); }
  .reclist .rec-head { display: grid; grid-template-columns: minmax(70px, .8fr) minmax(54px, .5fr) minmax(110px, 1fr);
    gap: 12px; color: var(--ink-soft); font-family: var(--mono, ui-monospace, Menlo, monospace);
    font-size: 9.5px; letter-spacing: .08em; text-transform: uppercase; padding-bottom: 4px; }
  .reclist .rec-spectro { position: relative; height: 0; margin: 0; overflow: hidden;
    border: 1px solid var(--paper-edge); border-radius: 6px; color: var(--ink); background: var(--paper);
    opacity: 0; transition: height 220ms cubic-bezier(.22,1,.36,1), margin 220ms ease, opacity 160ms ease; }
  .reclist .rec-row.expanded .rec-spectro { height: 150px; margin: 2px 0 14px; opacity: 1; }
  .reclist .rec-spectro canvas { position: absolute; z-index: 0; inset: 0 0 32px; display: block;
    width: 100%; height: calc(100% - 32px); opacity: 0; }
  .reclist .rec-spectro canvas.ready { opacity: 1; }
  .reclist .rec-spectro-loading { position: absolute; inset: 0 0 32px; z-index: 1; display: grid; place-items: center;
    color: var(--ink-soft); font: 500 9px/1 var(--mono, ui-monospace, Menlo, monospace);
    letter-spacing: .08em; text-transform: uppercase; pointer-events: none; }
  .reclist .rec-spectro-played { position: absolute; z-index: 2; inset: 0 auto 32px 0; width: 0;
    background: color-mix(in srgb, var(--ink) 6%, transparent); pointer-events: none; }
  .reclist .rec-loop-region { position: absolute; z-index: 3; top: 0; bottom: 32px; width: 25%; left: 0;
    border-inline: 1px solid color-mix(in srgb, var(--ink) 46%, transparent);
    background: color-mix(in srgb, var(--ink) 5%, transparent); opacity: 0; pointer-events: none; }
  .reclist .rec-spectro[data-loop] .rec-loop-region { opacity: 1; }
  .reclist .rec-spectro-cursor { position: absolute; z-index: 4; top: 10px; bottom: 32px; left: 0; width: 1px;
    background: var(--ink); transform: translateX(-50%); opacity: 0; pointer-events: none; }
  .reclist .rec-spectro.armed .rec-spectro-cursor { opacity: .72; }
  .reclist .rec-spectro-cursor::after { content: ""; position: absolute; left: 50%; top: -7px; width: 4px; height: 9px;
    border-radius: 999px; background: var(--ink); transform: translateX(-50%); }
  .reclist .rec-spectro-scrub { position: absolute; z-index: 5; inset: 0 0 32px; cursor: ew-resize; touch-action: pan-y; }
  .reclist .rec-spectro-scrub:focus-visible { outline: 1px solid color-mix(in srgb, var(--ink) 45%, transparent); outline-offset: -2px; }
  .reclist .rec-loop-handle { display: none; position: absolute; z-index: 6; top: 0; bottom: 32px; width: 18px; padding: 0;
    border: 0; background: transparent; color: var(--ink); cursor: col-resize; transform: translateX(-50%); touch-action: none; }
  .reclist .rec-spectro[data-loop] .rec-loop-handle { display: block; }
  .reclist .rec-loop-handle::before { content: ""; position: absolute; top: 12px; bottom: 0; left: 50%; width: 1px;
    background: currentColor; transform: translateX(-50%); opacity: .52; }
  .reclist .rec-loop-handle::after { content: ""; position: absolute; top: 3px; left: 50%; width: 4px; height: 10px;
    border-radius: 999px; background: currentColor; transform: translateX(-50%); opacity: .82; }
  .reclist .rec-player-controls { position: absolute; z-index: 7; inset: auto 0 0; height: 32px; padding: 0 6px;
    display: grid; grid-template-columns: 26px minmax(0, 1fr) auto; align-items: center; gap: 7px;
    border-top: 1px solid var(--paper-edge); color: var(--ink); background: var(--paper); }
  .reclist .rec-player-toggle, .reclist .rec-loop-toggle { border: 0; color: inherit; background: transparent; cursor: pointer; }
  .reclist .rec-player-toggle { width: 26px; height: 26px; padding: 0; display: grid; place-items: center; border-radius: 3px; opacity: .86; }
  .reclist .rec-player-toggle svg { display: block; width: 12px; height: 12px; }
  .reclist .rec-player-toggle[data-active="true"] { opacity: .66; }
  .reclist .rec-player-toggle[data-error="true"] { opacity: .38; cursor: not-allowed; }
  .reclist .rec-player-time { overflow: hidden; white-space: nowrap; color: var(--ink-soft);
    font: 500 10px/1 var(--mono, ui-monospace, Menlo, monospace); font-variant-numeric: tabular-nums; }
  .reclist .rec-loop-toggle { height: 24px; padding: 0 7px; display: inline-flex; align-items: center; gap: 4px;
    border-radius: 4px; color: var(--ink-soft); font: 600 9px/1 var(--mono, ui-monospace, Menlo, monospace);
    letter-spacing: .08em; text-transform: uppercase; }
  .reclist .rec-loop-toggle svg { width: 13px; height: 13px; }
  .reclist .rec-loop-toggle[aria-pressed="true"] { color: var(--ink); background: var(--paper-edge); }
  .reclist .rec-empty { padding: 14px 0; color: var(--ink-soft); }`;
  const st = document.createElement("style");
  st.textContent = css;
  document.head.appendChild(st);

  // ---- formatting -----------------------------------------------------------
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function fmtRecTime(d, t) {
    if (!d) return "-";
    const date = new Date(d + "T" + (t || "00:00:00"));
    if (isNaN(date.getTime())) return d + " " + (t || "");
    const ago = Math.floor((Date.now() - date.getTime()) / 1000);
    if (ago < 60) return ago + "s ago";
    if (ago < 3600) return Math.floor(ago / 60) + "m ago";
    if (ago < 86400) return Math.floor(ago / 3600) + "h ago";
    return Math.floor(ago / 86400) + "d ago";
  }
  function fmtDateLine(d, t) {
    if (!d) return "";
    const date = new Date(d + "T" + (t || "00:00:00"));
    if (isNaN(date.getTime())) return d + " " + (t || "");
    return date.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " · " + (t ? t.slice(0, 5) : "");
  }
  // PUC's rarity word: this station's detections per day since first heard.
  function rarityLabel(total, firstSeenIso) {
    if (!total) return "-";
    let days = 1;
    if (firstSeenIso) {
      const t = Date.parse(String(firstSeenIso).replace(" ", "T"));
      if (!isNaN(t)) days = Math.max(1, Math.ceil((Date.now() - t) / 86400000));
    }
    const perDay = total / days;
    if (perDay >= 5) return "common";
    if (perDay >= 1) return "regular";
    if (perDay >= 0.2) return "occasional";
    return "rare";
  }
  const clamp01 = (v) => Math.max(0, Math.min(1, +v || 0));
  function fmtAudioTime(seconds) {
    seconds = Math.max(0, isFinite(seconds) ? seconds : 0);
    const mins = Math.floor(seconds / 60), secs = Math.floor(seconds % 60);
    return mins + ":" + (secs < 10 ? "0" : "") + secs;
  }

  // ---- player state (one recording plays at a time) -----------------------
  let audioEl = null, activeBtn = null, audioToken = 0, cursorRaf = null;
  const activeRow = () => activeBtn && activeBtn.closest(".rec-row");

  function setPlayState(button, playing) {
    if (!button) return;
    if (playing) button.setAttribute("data-active", "true");
    else button.removeAttribute("data-active");
    button.setAttribute("aria-label", playing ? "Pause recording" : "Play recording");
    button.innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
  }
  function setPosition(row, pct, arm) {
    const strip = row && row.querySelector(".rec-spectro");
    if (!strip) return;
    pct = clamp01(pct);
    const pctStr = (pct * 100).toFixed(3) + "%";
    const duration = +(row.dataset.audioDuration || 0);
    if (arm !== false) strip.classList.add("armed");
    strip.querySelector(".rec-spectro-played").style.width = pctStr;
    strip.querySelector(".rec-spectro-cursor").style.left = pctStr;
    const slider = strip.querySelector(".rec-spectro-scrub");
    slider.setAttribute("aria-valuenow", String(Math.round(pct * 100)));
    slider.setAttribute("aria-valuetext", duration ? fmtAudioTime(pct * duration) + " of " + fmtAudioTime(duration)
                                                   : Math.round(pct * 100) + " percent");
    strip.querySelector(".rec-player-time").textContent =
      fmtAudioTime(pct * duration) + " / " + (duration ? fmtAudioTime(duration) : "--:--");
    row.dataset.pendingSeek = String(pct);
  }
  function loopBounds(row) {
    let start = clamp01(row && row.dataset.loopStart || 0);
    let end = clamp01(row && row.dataset.loopEnd || 0);
    if (end - start < .04) { end = Math.min(1, start + .25); start = Math.max(0, end - .25); }
    return { start, end };
  }
  function syncLoopRegion(row) {
    const strip = row && row.querySelector(".rec-spectro");
    if (!strip) return;
    const b = loopBounds(row);
    row.dataset.loopStart = String(b.start);
    row.dataset.loopEnd = String(b.end);
    const enabled = row.dataset.loopEnabled === "true";
    strip.toggleAttribute("data-loop", enabled);
    const region = strip.querySelector(".rec-loop-region");
    region.style.left = (b.start * 100).toFixed(2) + "%";
    region.style.width = ((b.end - b.start) * 100).toFixed(2) + "%";
    const duration = +(row.dataset.audioDuration || 0);
    strip.querySelectorAll(".rec-loop-handle").forEach((h) => {
      const value = h.dataset.edge === "end" ? b.end : b.start;
      h.style.left = (value * 100).toFixed(2) + "%";
      h.setAttribute("aria-valuenow", String(Math.round(value * 100)));
      h.setAttribute("aria-valuetext", duration ? fmtAudioTime(value * duration) : Math.round(value * 100) + " percent");
      h.tabIndex = enabled ? 0 : -1;
    });
    const button = strip.querySelector(".rec-loop-toggle");
    button.setAttribute("aria-pressed", enabled ? "true" : "false");
    button.setAttribute("aria-label", enabled ? "Stop repeating selected section" : "Repeat a selected section");
  }
  function setLoopEnabled(row, enabled) {
    if (!row) return;
    if (enabled) {
      const current = clamp01(row.dataset.pendingSeek || 0);
      let b = loopBounds(row);
      if (row.dataset.loopInitialized !== "true") {
        b.start = current;
        b.end = Math.min(1, current + .25);
        if (b.end - b.start < .08) b.start = Math.max(0, b.end - .25);
        row.dataset.loopStart = String(b.start);
        row.dataset.loopEnd = String(b.end);
        row.dataset.loopInitialized = "true";
      }
      row.dataset.loopEnabled = "true";
      if (activeRow() === row && audioEl && audioEl.duration) {
        b = loopBounds(row);
        const pct = audioEl.currentTime / audioEl.duration;
        if (pct < b.start || pct >= b.end) {
          audioEl.currentTime = b.start * audioEl.duration;
          setPosition(row, b.start);
        }
      }
    } else {
      row.dataset.loopEnabled = "false";
    }
    syncLoopRegion(row);
  }

  // The cursor follows audio.currentTime every frame (timeupdate is ~4 Hz).
  function startCursorLoop() {
    if (cursorRaf) return;
    const tick = () => {
      const row = activeRow();
      if (!audioEl || !row || !row.isConnected) { cursorRaf = null; if (audioEl && row && !row.isConnected) stop(); return; }
      if (audioEl.duration) {
        if (row.dataset.loopEnabled === "true") {
          const b = loopBounds(row);
          if (audioEl.currentTime >= b.end * audioEl.duration - .025) audioEl.currentTime = b.start * audioEl.duration;
        }
        setPosition(row, audioEl.currentTime / audioEl.duration);
      }
      cursorRaf = requestAnimationFrame(tick);
    };
    cursorRaf = requestAnimationFrame(tick);
  }
  function stopCursorLoop() {
    if (cursorRaf) { cancelAnimationFrame(cursorRaf); cursorRaf = null; }
  }
  // Pause but keep the audio element, so scrubbing and resuming work.
  function pause() {
    stopCursorLoop();
    if (audioEl) { try { audioEl.pause(); } catch (e) {} }
    if (activeBtn) setPlayState(activeBtn, false);
  }
  // Hard stop: switching rows, leaving the tab, or the page re-rendering.
  function stop() {
    stopCursorLoop();
    audioToken += 1;
    if (audioEl) { try { audioEl.pause(); } catch (e) {} audioEl = null; }
    if (activeBtn) {
      const prev = activeRow();
      if (prev) {
        prev.querySelector(".rec-spectro").classList.remove("armed");
        setPosition(prev, 0, false);
      }
      setPlayState(activeBtn, false);
      activeBtn = null;
    }
  }

  // ---- spectrogram ----------------------------------------------------------
  let specCtx = null;
  function getSpecCtx() {
    if (!specCtx) {
      const C = window.AudioContext || window.webkitAudioContext;
      if (C) specCtx = new C();
    }
    return specCtx;
  }
  const decodedCache = {};

  // In-place radix-2 FFT on parallel real/imag arrays (n a power of 2).
  function fft(real, imag) {
    const n = real.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) {
        let t = real[i]; real[i] = real[j]; real[j] = t;
        t = imag[i]; imag[i] = imag[j]; imag[j] = t;
      }
    }
    for (let size = 2; size <= n; size <<= 1) {
      const half = size >> 1;
      const ang = -2 * Math.PI / size;
      const wR = Math.cos(ang), wI = Math.sin(ang);
      for (let sBase = 0; sBase < n; sBase += size) {
        let cR = 1, cI = 0;
        for (let sb = 0; sb < half; sb++) {
          const a = sBase + sb, b = a + half;
          const trA = real[b] * cR - imag[b] * cI;
          const tiA = real[b] * cI + imag[b] * cR;
          real[b] = real[a] - trA; imag[b] = imag[a] - tiA;
          real[a] = real[a] + trA; imag[a] = imag[a] + tiA;
          const nR = cR * wR - cI * wI;
          cI = cR * wI + cI * wR;
          cR = nR;
        }
      }
    }
  }

  function paintSpectrogram(canvas, audioBuffer) {
    canvas.__paintToken = (canvas.__paintToken || 0) + 1;
    canvas.__paintRetries = 0;
    const token = canvas.__paintToken;
    // Wait a frame so the strip has finished opening.
    requestAnimationFrame(() => paintNow(canvas, audioBuffer, token));
  }
  // Paint in the page's own paper and ink, so both themes match.
  function palette(canvas) {
    const strip = canvas.closest(".rec-spectro");
    const controls = strip && strip.querySelector(".rec-player-controls");
    const ch = (value, fallback) => {
      const parts = String(value || "").match(/[\d.]+/g);
      return parts && parts.length >= 3 ? [Math.round(+parts[0]), Math.round(+parts[1]), Math.round(+parts[2])] : fallback;
    };
    return { bg: ch(strip && getComputedStyle(strip).backgroundColor, [243, 234, 210]),
             fg: ch(controls && getComputedStyle(controls).color, [43, 39, 31]) };
  }
  function paintNow(canvas, audioBuffer, token) {
    if (!document.contains(canvas) || canvas.__paintToken !== token) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const strip = canvas.parentElement;
    const cssW = strip.clientWidth;
    const cssH = strip.clientHeight - strip.querySelector(".rec-player-controls").offsetHeight;
    if (cssW < 32 || cssH < 32) {
      const row = canvas.closest(".rec-row");
      if (row && !row.classList.contains("expanded")) return;
      if (++canvas.__paintRetries > 120) return;
      requestAnimationFrame(() => paintNow(canvas, audioBuffer, token));
      return;
    }
    const W = Math.max(1, Math.floor(cssW * dpr));
    const H = Math.max(1, Math.floor(cssH * dpr));
    canvas.width = W; canvas.height = H;
    const ctx = canvas.getContext("2d");
    const samples = audioBuffer.getChannelData(0);
    const sr = audioBuffer.sampleRate;
    const FFT_SIZE = 1024, bins = FFT_SIZE >> 1, nyquist = sr / 2;
    // The band birds use: 200 Hz up to 12 kHz (kinglets, warblers).
    const fLo = 200, fHi = Math.min(12000, nyquist);
    const binLo = Math.max(1, Math.floor(fLo / nyquist * bins));
    const binHi = Math.min(bins - 1, Math.ceil(fHi / nyquist * bins));
    const win = new Float32Array(FFT_SIZE);
    for (let i = 0; i < FFT_SIZE; i++) win[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (FFT_SIZE - 1));
    const hop = Math.max(1, Math.floor((samples.length - FFT_SIZE) / Math.max(1, W - 1)));
    const real = new Float32Array(FFT_SIZE), imag = new Float32Array(FFT_SIZE);
    const imgData = ctx.createImageData(W, H);
    const data = imgData.data;
    const pal = palette(canvas);
    const [BG_R, BG_G, BG_B] = pal.bg, [FG_R, FG_G, FG_B] = pal.fg;
    for (let p = 0; p < data.length; p += 4) { data[p] = BG_R; data[p + 1] = BG_G; data[p + 2] = BG_B; data[p + 3] = 255; }
    // Rows map to bins on a mildly log scale, so low notes get more room.
    const rowToBin = new Int32Array(H);
    for (let row = 0; row < H; row++) {
      const t = 1 - row / (H - 1);
      rowToBin[row] = Math.max(binLo, Math.min(binHi, Math.round(binLo + (binHi - binLo) * Math.pow(t, 1.55))));
    }
    // Each clip is normalised against itself: subtract each frequency's
    // steady noise floor, then map between energy percentiles.
    const rawMin = -110, rawMax = 10;
    const energy = new Float32Array(W * H).fill(rawMin);
    const magScale = Math.max(1, FFT_SIZE * .5);
    let cols = 0;
    for (let col = 0; col < W; col++) {
      const start = col * hop;
      if (start + FFT_SIZE > samples.length) break;
      for (let s = 0; s < FFT_SIZE; s++) { real[s] = samples[start + s] * win[s]; imag[s] = 0; }
      fft(real, imag);
      for (let row = 0; row < H; row++) {
        const b = rowToBin[row];
        const mag = Math.sqrt(real[b] * real[b] + imag[b] * imag[b]);
        energy[row * W + col] = 20 * Math.log10(mag / magScale + 1e-9);
      }
      cols = col + 1;
    }
    const hMin = 0, hMax = 60, hist = new Uint32Array(160);
    let count = 0;
    for (let row = 0; row < H; row++) {
      const rh = new Uint32Array(96);
      for (let c = 0; c < cols; c++) {
        const idx = Math.max(0, Math.min(rh.length - 1, Math.floor((energy[row * W + c] - rawMin) / (rawMax - rawMin) * rh.length)));
        rh[idx] += 1;
      }
      const target = Math.max(1, cols) * .55;
      let seen = 0, floor = rawMin;
      for (let k = 0; k < rh.length; k++) {
        seen += rh[k];
        if (seen >= target) { floor = rawMin + (k / (rh.length - 1)) * (rawMax - rawMin); break; }
      }
      for (let c = 0; c < cols; c++) {
        const i = row * W + c;
        const v = Math.max(0, energy[i] - floor);
        energy[i] = v;
        count += 1;
        hist[Math.max(0, Math.min(hist.length - 1, Math.floor((v - hMin) / (hMax - hMin) * hist.length)))] += 1;
      }
    }
    const pctl = (fraction) => {
      const target = Math.max(1, count) * fraction;
      let seen = 0;
      for (let h = 0; h < hist.length; h++) {
        seen += hist[h];
        if (seen >= target) return hMin + (h / (hist.length - 1)) * (hMax - hMin);
      }
      return hMax;
    };
    const inkFloor = pctl(.7);
    let inkCeiling = pctl(.995);
    if (inkCeiling - inkFloor < 8) inkCeiling = inkFloor + 8;
    for (let i = 0; i < energy.length; i++) {
      let v = (energy[i] - inkFloor) / Math.max(1, inkCeiling - inkFloor);
      v = v < 0 ? 0 : v > 1 ? 1 : v;
      v = Math.pow(v, 1.32);
      const e = v * v * (3 - 2 * v);
      const px = i * 4;
      data[px] = BG_R + Math.round((FG_R - BG_R) * e);
      data[px + 1] = BG_G + Math.round((FG_G - BG_G) * e);
      data[px + 2] = BG_B + Math.round((FG_B - BG_B) * e);
      data[px + 3] = 255;
    }
    ctx.putImageData(imgData, 0, 0);
    canvas.classList.add("ready");
  }

  function ensureSpectrogram(row) {
    const url = row.dataset.src;
    const strip = row.querySelector(".rec-spectro");
    const loading = strip.querySelector(".rec-spectro-loading");
    let canvas = strip.querySelector("canvas");
    if (canvas && canvas.classList.contains("ready")) { loading.style.display = "none"; return; }
    if (!canvas) {
      canvas = document.createElement("canvas");
      strip.insertBefore(canvas, strip.querySelector(".rec-spectro-played"));
    }
    loading.style.display = "";
    loading.textContent = "rendering spectrogram…";
    const done = () => { loading.style.display = "none"; };
    const fail = (why) => { loading.style.display = ""; loading.textContent = why; };
    if (decodedCache[url]) { paintSpectrogram(canvas, decodedCache[url]); done(); return; }
    const ctx = getSpecCtx();
    if (!ctx) { fail("spectrogram unavailable"); return; }
    fetch(url)
      .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.arrayBuffer(); })
      .then((buf) => ctx.decodeAudioData(buf))
      .then((ab) => { decodedCache[url] = ab; paintSpectrogram(canvas, ab); done(); })
      .catch(() => fail("recording unavailable"));
  }

  function setExpanded(row, expanded) {
    row.classList.toggle("expanded", expanded);
    row.querySelector(".rec-row-toggle").setAttribute("aria-expanded", expanded ? "true" : "false");
    row.querySelector(".rec-spectro").setAttribute("aria-hidden", expanded ? "false" : "true");
    if (expanded) { ensureSpectrogram(row); syncLoopRegion(row); }
    else if (activeRow() === row) pause();
  }

  function play(row) {
    const button = row.querySelector(".rec-player-toggle");
    if (!button || button.disabled) return;
    setExpanded(row, true);
    if (activeRow() === row && audioEl) {
      if (!audioEl.paused) { pause(); return; }
      const b = loopBounds(row);
      if (row.dataset.loopEnabled === "true" && audioEl.duration) {
        const pct = audioEl.currentTime / audioEl.duration;
        if (pct < b.start || pct >= b.end) audioEl.currentTime = b.start * audioEl.duration;
      }
      const p = audioEl.play();
      if (p && p.catch) p.catch(() => setPlayState(button, false));
      return;
    }
    stop();
    activeBtn = button;
    button.removeAttribute("data-error");
    const audio = new Audio();
    const token = ++audioToken;
    audioEl = audio;
    audio.preload = "metadata";
    const live = () => token === audioToken && audio === audioEl;
    const unavailable = () => {
      if (!live()) return;
      stopCursorLoop();
      setPlayState(button, false);
      button.setAttribute("data-error", "true");
      button.setAttribute("aria-label", "Recording unavailable");
      button.disabled = true;
      row.querySelector(".rec-player-time").textContent = "unavailable";
    };
    audio.addEventListener("loadedmetadata", () => {
      if (!live()) return;
      row.dataset.audioDuration = String(audio.duration || 0);
      syncLoopRegion(row);
      let seek = clamp01(row.dataset.pendingSeek || 0);
      if (row.dataset.loopEnabled === "true") {
        const b = loopBounds(row);
        if (seek < b.start || seek >= b.end) seek = b.start;
      }
      if (audio.duration) { try { audio.currentTime = seek * audio.duration; } catch (e) {} }
      setPosition(row, seek, seek > 0);
    });
    audio.addEventListener("playing", () => { if (live()) { setPlayState(button, true); startCursorLoop(); } });
    audio.addEventListener("pause", () => {
      if (!live() || audio.ended) return;
      setPlayState(button, false);
      stopCursorLoop();
    });
    audio.addEventListener("ended", () => {
      if (!live()) return;
      if (row.dataset.loopEnabled === "true" && audio.duration) {
        audio.currentTime = loopBounds(row).start * audio.duration;
        audio.play().catch(() => pause());
        return;
      }
      setPosition(row, 1);
      setPlayState(button, false);
      stopCursorLoop();
    });
    audio.addEventListener("error", unavailable);
    audio.src = row.dataset.src;
    const p = audio.play();
    if (p && p.catch) p.catch((err) => {
      if (!live()) return;
      if (err && err.name === "NotAllowedError") { setPlayState(button, false); return; }
      unavailable();
    });
  }

  // ---- list -----------------------------------------------------------------
  function rowHtml(d, src) {
    return '<li class="rec-row" data-src="' + esc(src) + '">'
      + '<button class="rec-row-toggle" type="button" aria-expanded="false">'
      + '<span><b>' + esc(fmtRecTime(d.d, d.t)) + '</b></span>'
      + '<span><b>' + ((+d.conf || 0) * 100).toFixed(0) + '%</b></span>'
      + '<span class="dt"><b>' + esc(fmtDateLine(d.d, d.t)) + '</b>'
      + (d.stationName ? ' · ' + esc(d.stationName) : '') + '</span>'
      + '</button>'
      + '<div class="rec-spectro" aria-hidden="true">'
      + '<div class="rec-spectro-loading">loading spectrogram…</div>'
      + '<div class="rec-spectro-played"></div>'
      + '<div class="rec-loop-region" aria-hidden="true"></div>'
      + '<div class="rec-spectro-cursor"></div>'
      + '<div class="rec-spectro-scrub" role="slider" aria-label="Scrub recording" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" tabindex="0"></div>'
      + '<button class="rec-loop-handle" data-edge="start" type="button" role="slider" aria-label="Repeat section start" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" tabindex="-1"></button>'
      + '<button class="rec-loop-handle" data-edge="end" type="button" role="slider" aria-label="Repeat section end" aria-valuemin="0" aria-valuemax="100" aria-valuenow="25" tabindex="-1"></button>'
      + '<div class="rec-player-controls">'
      + '<button class="rec-player-toggle" type="button" aria-label="Play recording">' + ICON_PLAY + '</button>'
      + '<span class="rec-player-time" aria-hidden="true">0:00 / --:--</span>'
      + '<button class="rec-loop-toggle" type="button" aria-label="Repeat a selected section" aria-pressed="false">' + ICON_LOOP + '<span>loop</span></button>'
      + '</div></div></li>';
  }

  let drag = null;   // {row, edge?}: a scrub or a loop handle being dragged
  function pctFromEvent(row, clientX) {
    const rect = row.querySelector(".rec-spectro").getBoundingClientRect();
    return rect.width ? clamp01((clientX - rect.left) / rect.width) : 0;
  }
  function seekTo(row, pct) {
    pct = clamp01(pct);
    setPosition(row, pct);
    if (activeRow() === row && audioEl && audioEl.duration) {
      try { audioEl.currentTime = pct * audioEl.duration; } catch (e) {}
    }
  }
  function moveLoopEdge(row, edge, pct) {
    const b = loopBounds(row);
    pct = clamp01(pct);
    if (edge === "start") b.start = Math.min(pct, b.end - .04);
    else b.end = Math.max(pct, b.start + .04);
    row.dataset.loopStart = String(clamp01(b.start));
    row.dataset.loopEnd = String(clamp01(b.end));
    row.dataset.loopInitialized = "true";
    syncLoopRegion(row);
  }
  document.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    if (drag.edge) moveLoopEdge(drag.row, drag.edge, pctFromEvent(drag.row, ev.clientX));
    else seekTo(drag.row, pctFromEvent(drag.row, ev.clientX));
  });
  document.addEventListener("pointerup", () => { drag = null; });
  document.addEventListener("pointercancel", () => { drag = null; });

  function wire(ol) {
    ol.addEventListener("click", (ev) => {
      const t = ev.target;
      const playBtn = t.closest(".rec-player-toggle");
      if (playBtn) { play(playBtn.closest(".rec-row")); return; }
      const loopBtn = t.closest(".rec-loop-toggle");
      if (loopBtn) {
        const row = loopBtn.closest(".rec-row");
        setLoopEnabled(row, row.dataset.loopEnabled !== "true");
        return;
      }
      if (t.closest(".rec-spectro-scrub, .rec-loop-handle")) return;
      const toggle = t.closest(".rec-row-toggle");
      const row = toggle && toggle.closest(".rec-row");
      if (row) setExpanded(row, !row.classList.contains("expanded"));
    });
    ol.addEventListener("pointerdown", (ev) => {
      const handle = ev.target.closest(".rec-loop-handle");
      if (handle) {
        const row = handle.closest(".rec-row");
        if (row.dataset.loopEnabled !== "true") return;
        drag = { row, edge: handle.dataset.edge };
        moveLoopEdge(row, drag.edge, pctFromEvent(row, ev.clientX));
        try { handle.setPointerCapture(ev.pointerId); } catch (e) {}
        ev.preventDefault();
        return;
      }
      const scrub = ev.target.closest(".rec-spectro-scrub");
      if (!scrub) return;
      const row = scrub.closest(".rec-row");
      if (!row.classList.contains("expanded")) return;
      drag = { row };
      seekTo(row, pctFromEvent(row, ev.clientX));
      try { scrub.setPointerCapture(ev.pointerId); } catch (e) {}
    });
    ol.addEventListener("keydown", (ev) => {
      const scrub = ev.target.closest(".rec-spectro-scrub");
      const handle = ev.target.closest(".rec-loop-handle");
      if (!scrub && !handle) return;
      const row = (scrub || handle).closest(".rec-row");
      let value = +((scrub || handle).getAttribute("aria-valuenow") || 0) / 100;
      const step = ev.shiftKey ? .1 : .02;
      if (ev.key === "ArrowLeft" || ev.key === "ArrowDown") value -= step;
      else if (ev.key === "ArrowRight" || ev.key === "ArrowUp") value += step;
      else if (ev.key === "PageDown") value -= .1;
      else if (ev.key === "PageUp") value += .1;
      else if (ev.key === "Home") value = 0;
      else if (ev.key === "End") value = 1;
      else return;
      if (handle) moveLoopEdge(row, handle.dataset.edge, value);
      else seekTo(row, value);
      ev.preventDefault();
    });
  }

  function renderList(ol, detections, urlFor) {
    ol.classList.add("reclist");
    ol.innerHTML = detections.length
      ? '<li class="rec-head" aria-hidden="true"><span>When</span><span>Conf.</span><span>Date</span></li>'
        + detections.map((d) => rowHtml(d, urlFor(d))).join("")
      : '<li class="rec-empty">No recordings yet.</li>';
    wire(ol);
  }

  window.HeardRecordings = { renderList, stop, rarityLabel, fmtRecTime };
})();
