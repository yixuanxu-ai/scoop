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

  // package pages: the thumbnails swap the large picture
  var shot = document.getElementById("shot");
  document.querySelectorAll(".thumb").forEach(function (t, i) {
    t.addEventListener("click", function () {
      shot.src = t.getAttribute("data-src");
      shot.alt = shot.alt.replace(/\d+$/, String(i + 1));
      document.querySelectorAll(".thumb").forEach(function (o) { o.classList.toggle("on", o === t); });
    });
  });
  // the "Rate it" stars light up to the one under the pointer
  document.querySelectorAll(".give").forEach(function (g) {
    var s = g.querySelectorAll(".star-btn");
    s.forEach(function (a, i) {
      function lit(n) { s.forEach(function (b, j) { b.classList.toggle("lit", j < n); }); }
      a.addEventListener("mouseenter", function () { lit(i + 1); });
      a.addEventListener("focus", function () { lit(i + 1); });
      g.addEventListener("mouseleave", function () { lit(0); });
    });
  });

  var mine = document.getElementById("mine");
  if (mine) mine.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var u = mine.u.value.trim().toLowerCase();
    if (/^[a-z0-9-]{1,39}$/.test(u)) location.href = root + "user/" + u + "/";
  });

  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); }
  function fnv(s) {
    var h = 0x811c9dc5, b = new TextEncoder().encode(s);
    for (var i = 0; i < b.length; i++) h = Math.imul(h ^ b[i], 0x01000193) >>> 0;
    return h >>> 0;
  }
  function mulberry(seed) {      // the same generator as site/build.py
    var st = seed >>> 0;
    return function () {
      st = (st + 0x6d2b79f5) >>> 0;
      var t = st;
      t = Math.imul(t ^ (t >>> 15), t | 1) >>> 0;
      t = (t ^ ((t + (Math.imul(t ^ (t >>> 7), t | 61) >>> 0)) >>> 0)) >>> 0;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function count(n) { return n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e4 ? (n / 1e3).toFixed(1) + "k" : n.toLocaleString("en-US"); }
  function stars(avg) {
    var pct = Math.round(Math.max(0, Math.min(5, avg)) / 5 * 100);
    return '<span class="stars" role="img" aria-label="' + avg.toFixed(1) + ' out of 5 stars"><span class="s-bg">★★★★★</span><span class="s-fg" style="width:' + pct + '%">★★★★★</span></span>';
  }
  function card(r) {       // the same card as site/build.py's
    var logo = r.logo ? '<img class="logo" src="' + root + esc(r.logo) + '" alt="" width="56" height="56" loading="lazy">'
      : '<span class="logo none" style="--h:' + (fnv(r.id) % 360) + '" aria-hidden="true">' + esc(r.name.slice(0, 1).toUpperCase()) + "</span>";
    var rate = r.ratings ? stars(r.rating) + ' <span class="n">' + r.rating.toFixed(1) + " (" + r.ratings + ")</span>" : '<span class="n">No ratings yet</span>';
    return '<a class="card" href="' + root + "p/" + esc(r.publisher) + "/" + esc(r.name) + '/">' + logo + '<span class="ci"><span class="cn"><b>' + esc(r.name) +
      '</b> <span class="ver">' + esc(r.latest) + '</span></span><span class="cp">' + esc(r.publisher) + '</span><span class="cs">' + esc(r.description) +
      '</span><span class="cm">' + rate + ' <span class="n">· ' + count(r.downloads) + " download" + (r.downloads === 1 ? "" : "s") + "</span></span></span></a>";
  }
  function index() { return fetch(root + "api/index.json").then(function (r) { return r.json(); }); }

  // the blocks of the day: if the day has turned since the site was built, pick again for today, the way the build does
  var daily = document.getElementById("daily");
  if (daily) {
    var today = new Date().toISOString().slice(0, 10);
    if (daily.getAttribute("data-day") !== today) index().then(function (rows) {
      var pool = rows.slice().sort(function (a, b) { return a.id < b.id ? -1 : a.id > b.id ? 1 : 0; }), rnd = mulberry(fnv(today));
      for (var i = pool.length - 1; i > 0; i--) { var j = Math.floor(rnd() * (i + 1)), t = pool[i]; pool[i] = pool[j]; pool[j] = t; }
      document.getElementById("daily-cards").innerHTML = pool.slice(0, +daily.getAttribute("data-k")).map(card).join("");
      document.getElementById("daily-date").textContent = new Date(today + "T12:00:00Z").toLocaleDateString("en-US", {weekday: "long", month: "long", day: "numeric", timeZone: "UTC"});
      daily.setAttribute("data-day", today);
    });
  }

  // search: in the browser, over api/index.json, sorted as the discover page's lists are
  var hits = document.getElementById("hits");
  if (!hits) return;
  var params = new URLSearchParams(location.search), q = params.get("q") || "", sort = params.get("sort") || "";
  document.getElementById("q").value = q;
  document.getElementById("sort").value = sort;
  document.getElementById("sort").addEventListener("change", function () { this.form.submit(); });
  document.querySelectorAll('.top input[name="q"]').forEach(function (i) { i.value = q; });
  var names = {top: "top rated", trending: "trending", downloads: "most downloaded", "new": "newest", rising: "rising", updated: "recently updated"};
  index().then(function (rows) {
    var words = q.toLowerCase().split(/\s+/).filter(Boolean), cut = new Date(Date.now() - 60 * 864e5).toISOString();
    var scored = rows.map(function (r) {
      var name = r.id.toLowerCase(), blocks = r.blocks.join(" ").toLowerCase();
      var text = [name, r.description, r.author, blocks, (r.keywords || []).join(" ")].join(" ").toLowerCase();
      var s = 0;
      for (var i = 0; i < words.length; i++) {
        var w = words[i];
        if (text.indexOf(w) < 0) return null;
        s += (r.name === w ? 20 : 0) + (name.indexOf(w) >= 0 ? 8 : 0) + (blocks.indexOf(w) >= 0 ? 6 : 0) + 1;
      }
      return {r: r, s: s};
    }).filter(Boolean);
    if (sort === "rising") scored = scored.filter(function (x) { return x.r.first >= cut; });
    var by = {
      top: function (a, b) { return b.r.score - a.r.score || b.r.downloads - a.r.downloads; },
      trending: function (a, b) { return b.r.week - a.r.week || b.r.score - a.r.score; },
      downloads: function (a, b) { return b.r.downloads - a.r.downloads; },
      "new": function (a, b) { return a.r.first < b.r.first ? 1 : -1; },
      rising: function (a, b) { return (b.r.week - b.r.before) - (a.r.week - a.r.before) || b.r.week - a.r.week; },
      updated: function (a, b) { return a.r.updated < b.r.updated ? 1 : -1; }
    }[sort] || function (a, b) { return b.s - a.s || b.r.score - a.r.score || (a.r.updated < b.r.updated ? 1 : -1); };
    scored.sort(by);
    var what = names[sort] ? ", " + names[sort] + " first" : "";
    document.getElementById("count").textContent = (words.length ? scored.length + " result" + (scored.length === 1 ? "" : "s") + " for “" + q + "”" : scored.length + " packages") + what;
    hits.innerHTML = scored.map(function (x) { return card(x.r); }).join("") ||
      '<p class="note">Nothing matches. Try a block name such as ConvBlock, or <a href="' + root + 'help.html#make">make it yourself</a>.</p>';
  });
})();
