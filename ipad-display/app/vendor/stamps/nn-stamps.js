/* Needs Nearby's use of the AvianVisitors stamps (see README.md here).

   Load after stamps.js and the stamp-batch-*.js files. It:
   - adds the SVG filters the stamps refer to (filters.svg.html in AV), once;
   - wraps STAMPS.markup so every stamp it makes carries no AvianVisitors
     brand text and no issue number ("Nº 12"): both were AV's, and this app
     decided to blank them (MERGE_DECISIONS.md, "Stamps").

   The number is blanked by giving each stamp a sentinel index that can't occur
   in any other text, then removing that number (and a "Nº" before it) from
   the stamp's visible text. Ids and attributes keep the sentinel, so each
   stamp's SVG ids stay unique on the page. */
(function () {
  "use strict";
  var S = window.STAMPS;
  if (!S || S.nnWrapped) return;

  var BASE = 9100000;               // sentinel indexes: 9100001, 9100002, ...
  var next = 0;
  var BRAND = /A\s*V\s*I\s*A\s*N\s*[·•\-\s]*V\s*I\s*S\s*I\s*T\s*O\s*R\s*S/gi;
  var BRAND_WORD = /^\s*(AVIAN|VISITORS|Avian|Visitors)\s*$/;
  var NUMBER_MARK = /N\s*(º|°|o\.)\s*/g;
  var EDGE_SEP = /^[\s·•|—–\-\/]+|[\s·•|—–\-\/]+$/g;

  function addFilters() {
    if (document.getElementById("stampFilters")) return;
    fetch("vendor/stamps/filters.svg.html").then(function (r) { return r.ok ? r.text() : ""; })
      .then(function (svg) {
        if (!svg || document.getElementById("stampFilters")) return;
        var holder = document.createElement("div");
        holder.innerHTML = svg;
        while (holder.firstChild) document.body.appendChild(holder.firstChild);
      }).catch(function () {});
  }

  function clean(html, sentinel) {
    var t = document.createElement("template");
    t.innerHTML = html;
    var root = t.content;
    var walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    var texts = [];
    while (walk.nextNode()) texts.push(walk.currentNode);
    texts.forEach(function (n) {
      var v = n.nodeValue, was = v;
      if (BRAND_WORD.test(v)) v = "";
      v = v.replace(BRAND, "");
      if (v.indexOf(sentinel) !== -1) v = v.split(sentinel).join("").replace(NUMBER_MARK, "");
      else if (/^\s*N\s*(º|°)\s*$/.test(v)) v = "";
      if (v !== was) n.nodeValue = v.replace(EDGE_SEP, "");
    });
    // A stamp's "Nº" in its own element, next to the (now blank) number.
    root.querySelectorAll("[aria-label]").forEach(function (e) {
      e.setAttribute("aria-label", e.getAttribute("aria-label").replace(BRAND, "").trim());
    });
    var div = document.createElement("div");
    div.appendChild(root.cloneNode(true));
    return div.innerHTML;
  }

  var markup = S.markup;
  S.markup = function (bird, cutoutUrl, template) {
    if (!bird) return "";
    var b = Object.assign({}, bird, { index: BASE + (++next) });
    return clean(markup(b, cutoutUrl, template), String(b.index));
  };
  S.nnWrapped = true;

  if (document.body) addFilters();
  else document.addEventListener("DOMContentLoaded", addFilters);
})();
