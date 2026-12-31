// us-reg-monitor dashboard. Plain JavaScript, no library, no network request.
// 1) "how long ago" on every source, red when older than its watchdog_hours (judged with the browser's own clock,
//    so a dashboard that stopped updating still turns red);  2) table filters;  3) filter state kept in the URL #.
(function () {
  "use strict";
  document.documentElement.classList.add("js");
  document.addEventListener("DOMContentLoaded", function () {
    ages();
    document.querySelectorAll("form[data-filter-for]").forEach(setupFilters);
    document.querySelectorAll("button[data-sort]").forEach(setupSort);
    document.querySelectorAll("form[data-cols-for]").forEach(setupCols);
    document.querySelectorAll("table.mx").forEach(setupMatrixLook);
    reveal();
    window.addEventListener("hashchange", reveal);
    document.addEventListener("click", function (ev) {
      var a = ev.target.closest && ev.target.closest("a[href^='#']");
      if (a && a.getAttribute("href") === location.hash) setTimeout(reveal, 0);
    });
  });

  // A jump link (#src-S3, #sources …) whose target sits in a folded block opens that block first, so the link
  // never lands on nothing. Filter states in the # (they contain "=") are left to setupFilters.
  function reveal() {
    var id = location.hash.replace(/^#/, "");
    if (!id || id.indexOf("=") !== -1) return;
    var el = document.getElementById(decodeURIComponent(id));
    if (!el) return;
    var opened = false;
    for (var d = el.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) {
      if (!d.open) { d.open = true; opened = true; }
    }
    if (opened) el.scrollIntoView();
  }

  function ago(hours) {
    if (hours < 1) return Math.max(0, Math.round(hours * 60)) + " 分钟前";
    if (hours < 48) return Math.round(hours) + " 小时前";
    return Math.round(hours / 24) + " 天前";
  }

  function ages() {
    var now = Date.now();
    document.querySelectorAll("[data-ts]").forEach(function (el) {
      var t = Date.parse(el.getAttribute("data-ts") || ""), limit = parseFloat(el.getAttribute("data-limit") || "0");
      var hours = isNaN(t) ? Infinity : (now - t) / 3600000;
      var stale = !(hours <= limit);
      el.classList.toggle("stale", stale);
      if (isNaN(t)) return;
      var label = el.querySelector(".ago") || el;
      label.textContent = (el.querySelector(".ago") ? "上次成功 " : "") + el.getAttribute("data-display") +
        "（" + ago(hours) + (stale ? "，超过 " + limit + " 小时" : "") + "）";
    });
  }

  function rowsOf(table) {
    return Array.prototype.filter.call(table.querySelectorAll("tr"), function (tr) { return tr.hasAttribute("data-sev") || tr.hasAttribute("data-kind"); });
  }

  function setupFilters(form) {
    var table = document.getElementById(form.getAttribute("data-filter-for"));
    if (!table) return;
    readHash(form);
    form.addEventListener("change", function () { apply(form, table); writeHash(form); });
    window.addEventListener("hashchange", function () { readHash(form); apply(form, table); });
    apply(form, table);
  }

  function selected(form) {
    var groups = {};
    form.querySelectorAll("input[type=checkbox]:checked").forEach(function (box) {
      (groups[box.name] = groups[box.name] || []).push(box.value);
    });
    var rel = form.querySelector("input[name=rel]:checked");
    return { groups: groups, rel: rel ? rel.value : "all" };
  }

  var TOGGLES = { "only-issue": ["issue", "1"], "hide-backfill": ["backfill", "0"], "only-future": ["future", "1"],
                  "only-flag": ["flag", "1"] };

  function apply(form, table) {
    var s = selected(form), shown = 0, rows = rowsOf(table);
    rows.forEach(function (tr) {
      var ok = s.rel !== "rel" || tr.getAttribute("data-rel") === "1";
      Object.keys(s.groups).forEach(function (name) {
        if (!ok) return;
        if (TOGGLES[name]) { ok = tr.getAttribute("data-" + TOGGLES[name][0]) === TOGGLES[name][1]; return; }
        var have = (tr.getAttribute("data-" + name) || "").split(" ");
        ok = s.groups[name].some(function (v) { return have.indexOf(v) !== -1; });
      });
      tr.classList.toggle("hidden", !ok);
      if (ok) shown += 1;
    });
    var count = document.querySelector("[data-count-for='" + table.id + "']");
    if (count) count.textContent = "显示 " + shown + " 条（共 " + rows.length + " 条）";
  }

  function writeHash(form) {
    var s = selected(form), parts = [];
    if (form.querySelector("input[name=rel]")) parts.push("rel=" + s.rel);
    Object.keys(s.groups).sort().forEach(function (k) { parts.push(encodeURIComponent(k) + "=" + s.groups[k].map(encodeURIComponent).join(",")); });
    history.replaceState(null, "", "#" + parts.join("&"));
  }

  function readHash(form) {
    var h = location.hash.replace(/^#/, "");
    if (!h || h.indexOf("=") === -1) return;
    var want = {};
    h.split("&").forEach(function (kv) {
      var i = kv.indexOf("=");
      if (i > 0) want[decodeURIComponent(kv.slice(0, i))] = kv.slice(i + 1).split(",").map(decodeURIComponent);
    });
    // a link that names filters without "rel" means "show all that match"
    var rel = want.rel ? want.rel[0] : "all";
    form.querySelectorAll("input[name=rel]").forEach(function (r) { r.checked = r.value === rel; });
    form.querySelectorAll("input[type=checkbox]").forEach(function (box) {
      if (TOGGLES[box.name] && !want[box.name]) return;  // keep a toggle's default unless the link sets it
      box.checked = !!(want[box.name] && want[box.name].indexOf(box.value) !== -1);
      if (box.checked) { var d = box.closest("details"); if (d) d.open = true; }
    });
  }

  // 101 matrix: show or hide the columns of a category (cells carry data-col = category code)
  function setupCols(form) {
    var table = document.getElementById(form.getAttribute("data-cols-for"));
    if (!table) return;
    function apply() {
      var off = {};
      form.querySelectorAll("input[name=col]").forEach(function (box) { off[box.value] = !box.checked; });
      table.querySelectorAll("[data-col]").forEach(function (cell) {
        cell.classList.toggle("hidden", !!off[cell.getAttribute("data-col")]);
      });
    }
    form.addEventListener("change", apply);
    apply();
  }

  // 101 matrix, look only: a line before the first column of each category, and the row and column under the
  // pointer highlighted so a cell can be read against its regulation and its subcategory. Changes no text.
  function setupMatrixLook(table) {
    var cols = {};
    Array.prototype.forEach.call(table.rows, function (tr) {
      var prev = null, i = 0;
      Array.prototype.forEach.call(tr.cells, function (cell) {
        var c = cell.getAttribute("data-col");
        if (c && c !== prev) cell.classList.add("g0");
        prev = c;
        if (!tr.classList.contains("band")) {
          (cols[i] = cols[i] || []).push(cell);
          cell.setAttribute("data-ci", i);
        }
        i += 1;
      });
    });
    var on = [];
    function clear() { on.forEach(function (el) { el.classList.remove("hl"); }); on = []; }
    table.addEventListener("mouseover", function (ev) {
      var cell = ev.target.closest("td, th");
      if (!cell || !table.contains(cell)) return;
      clear();
      var ci = cell.getAttribute("data-ci");
      if (ci && ci !== "0") (cols[ci] || []).forEach(function (el) { el.classList.add("hl"); on.push(el); });
    });
    table.addEventListener("mouseleave", clear);
  }

  function setupSort(btn) {
    btn.addEventListener("click", function () {
      var table = document.getElementById(btn.getAttribute("data-sort"));
      if (!table) return;
      var key = btn.getAttribute("data-key"), rows = rowsOf(table), parent = rows.length ? rows[0].parentNode : null;
      if (!parent) return;
      rows.forEach(function (tr, i) { if (!tr.hasAttribute("data-order")) tr.setAttribute("data-order", i); });
      rows.sort(function (a, b) {
        if (key === "keydate") {
          var x = a.getAttribute("data-keydate"), y = b.getAttribute("data-keydate");
          if (x !== y) return x < y ? -1 : 1;
        }
        return a.getAttribute("data-order") - b.getAttribute("data-order");
      });
      rows.forEach(function (tr) { parent.appendChild(tr); });
    });
  }
})();
