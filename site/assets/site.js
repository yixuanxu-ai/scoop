(function () {
  document.documentElement.classList.add("js");
  var root = (document.querySelector('link[rel="stylesheet"]').getAttribute("href") || "").replace("assets/style.css", "");

  document.addEventListener("click", function (ev) {
    var b = ev.target.closest(".copy");
    if (!b) return;
    navigator.clipboard.writeText(b.getAttribute("data-copy")).then(function () {
      b.textContent = "Copied"; b.classList.add("done");
      setTimeout(function () { b.textContent = "Copy"; b.classList.remove("done"); }, 1500);
    });
  });

  // package pages: the sidebar's navigation switches the sections, as on pypi.org
  var tabs = document.querySelectorAll(".tabsnav a");
  function show(id) {
    if (!document.getElementById(id)) id = "description";
    tabs.forEach(function (t) { t.classList.toggle("on", t.getAttribute("data-tab") === id); });
    document.querySelectorAll(".tab-pane").forEach(function (p) { p.classList.toggle("on", p.id === id); });
  }
  if (tabs.length) {
    tabs.forEach(function (t) { t.addEventListener("click", function (ev) { ev.preventDefault(); history.replaceState(null, "", "#" + t.getAttribute("data-tab")); show(t.getAttribute("data-tab")); }); });
    show((location.hash || "#description").slice(1).replace(/^block-.*/, "blocks"));
  }

  var mine = document.getElementById("mine");
  if (mine) mine.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var u = mine.u.value.trim().toLowerCase();
    if (/^[a-z0-9-]{1,39}$/.test(u)) location.href = root + "user/" + u + "/";
  });

  // search: in the browser, over api/index.json
  var hits = document.getElementById("hits");
  if (!hits) return;
  var q = new URLSearchParams(location.search).get("q") || "";
  document.getElementById("q").value = q;
  document.querySelectorAll('.top input[name="q"]').forEach(function (i) { i.value = q; });
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); }
  function day(iso) { return new Date(iso).toLocaleDateString(undefined, {year: "numeric", month: "short", day: "numeric"}); }
  fetch(root + "api/index.json").then(function (r) { return r.json(); }).then(function (rows) {
    var words = q.toLowerCase().split(/\s+/).filter(Boolean);
    var scored = rows.map(function (r) {
      var name = (r.publisher + "/" + r.name).toLowerCase(), blocks = r.blocks.join(" ").toLowerCase();
      var text = [name, r.description, r.author, blocks, (r.keywords || []).join(" ")].join(" ").toLowerCase();
      var s = 0;
      for (var i = 0; i < words.length; i++) {
        var w = words[i];
        if (text.indexOf(w) < 0) return null;
        s += (r.name === w ? 20 : 0) + (name.indexOf(w) >= 0 ? 8 : 0) + (blocks.indexOf(w) >= 0 ? 6 : 0) + 1;
      }
      return {r: r, s: s};
    }).filter(Boolean).sort(function (a, b) { return b.s - a.s || (a.r.updated < b.r.updated ? 1 : -1); });
    document.getElementById("count").textContent = (words.length ? scored.length + " result" + (scored.length === 1 ? "" : "s") + " for “" + q + "”" : rows.length + " packages");
    hits.innerHTML = scored.map(function (x) {
      var r = x.r;
      return '<a class="row" href="' + root + "p/" + esc(r.publisher) + "/" + esc(r.name) + '/"><span class="rn">' + esc(r.publisher) + "/<b>" + esc(r.name) +
        '</b> <span class="ver">' + esc(r.latest) + '</span></span><span class="rd">' + day(r.updated) + '</span><span class="rs">' + esc(r.description) +
        '</span><span class="rb">' + r.blocks.map(function (b) { return "<code>" + esc(b) + "</code>"; }).join(" ") + "</span></a>";
    }).join("") || '<p class="note">Nothing matches. Try a block name such as ConvBlock, or <a href="' + root + 'help.html#make">make it yourself</a>.</p>';
  });
})();
