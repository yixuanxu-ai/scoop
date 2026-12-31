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
  // the registry's API; the session cookie only counts with X-Blocks: 1 (other sites cannot send it)
  function api(method, url, body, raw) {
    var o = {method: method, credentials: "same-origin", headers: {"X-Blocks": "1"}};
    if (raw !== undefined) { o.body = raw; } else if (body !== undefined) { o.body = JSON.stringify(body); o.headers["Content-Type"] = "application/json"; }
    return fetch(url, o).then(function (r) {
      return r.json().catch(function () { return {ok: false, error: "the registry did not answer (HTTP " + r.status + ")."}; })
        .then(function (j) { if (!r.ok || j.ok === false) throw j; return j; });
    });
  }
  function why(e) { return (e && e.error ? e.error : "something went wrong.") + (e && e.fix ? " " + e.fix : ""); }
  var me = null, meReady = api("GET", root + "api/me").then(function (j) { me = j; return j; }, function () { return null; });
  meReady.then(function (m) {
    var b = document.getElementById("me");
    if (b && m) { b.textContent = m.name; b.href = root + "account.html"; b.classList.add("signed"); }
  });

  // log in, sign up, set a password
  document.querySelectorAll(".authform").forEach(function (f) {
    f.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var msg = f.querySelector("[data-msg]"), body = {};
      new FormData(f).forEach(function (v, k) { body[k] = v; });
      if (f.id === "claim-form") body.token = new URLSearchParams(location.hash.slice(1) || location.search).get("token") || "";
      msg.textContent = "…";
      api("POST", f.getAttribute("data-api"), body).then(function () {
        var next = new URLSearchParams(location.search).get("next") || "";
        location.href = /^\/[a-z0-9\/._-]*$/i.test(next) && next.indexOf("//") < 0 ? next : root + "account.html";
      }, function (e) { msg.textContent = why(e); });
    });
  });

  // a package's "Rate it"
  var rf = document.getElementById("rate-form");
  if (rf) {
    var pick = 0, btns = rf.querySelectorAll(".star-btn"), rmsg = document.getElementById("rate-msg"), undo = document.getElementById("rate-undo");
    function lit(n) { btns.forEach(function (b, j) { b.classList.toggle("lit", j < n); }); }
    btns.forEach(function (b, i) {
      b.addEventListener("mouseenter", function () { lit(i + 1); });
      b.addEventListener("click", function () { pick = i + 1; lit(pick); });
    });
    rf.querySelector(".give").addEventListener("mouseleave", function () { lit(pick); });
    meReady.then(function (m) {
      if (!m) {
        rf.querySelector("textarea").disabled = true;
        rmsg.innerHTML = '<a href="' + root + "login.html?next=" + encodeURIComponent(location.pathname + "#ratings") + '">Log in</a> to rate it.';
        return;
      }
      var pk = rf.getAttribute("data-package");
      api("GET", root + "api/rating/" + pk).then(function (r) {
        if (r.stars) { pick = r.stars; lit(pick); rf.review.value = r.review; undo.hidden = false; rmsg.textContent = "Your rating. Change it any time."; }
      }, function () {});
    });
    function send(stars) {
      if (!me) { location.href = root + "login.html?next=" + encodeURIComponent(location.pathname + "#ratings"); return; }
      rmsg.textContent = "…";
      api("POST", root + "api/rate", {package: rf.getAttribute("data-package"), stars: stars, review: rf.review.value}).then(function () {
        rmsg.textContent = stars ? "Thanks! Your rating is saved." : "Your rating is taken back.";
        undo.hidden = !stars;
        if (!stars) { pick = 0; lit(0); rf.review.value = ""; }
      }, function (e) { rmsg.textContent = why(e); });
    }
    rf.addEventListener("submit", function (ev) { ev.preventDefault(); if (!pick) { rmsg.textContent = "Pick 1 to 5 stars first."; return; } send(pick); });
    undo.addEventListener("click", function () { send(0); });
  }

  // the account page
  var acc = document.getElementById("account");
  if (acc) meReady.then(function (m) {
    if (!m) { document.getElementById("account-out").hidden = false; return; }
    acc.hidden = false;
    function say(form, t) { var el = form.querySelector("[data-msg]") || form.parentNode.querySelector("[data-msg]"); if (el) el.textContent = t; }
    document.getElementById("acc-name").textContent = m.name;
    document.getElementById("acc-page").href = root + "user/" + m.name + "/";
    document.getElementById("acc-avatar").src = m.avatar;
    var pf = document.getElementById("profile-form");
    ["display", "bio", "link", "location"].forEach(function (k) { pf[k].value = m[k] || ""; });
    pf.addEventListener("submit", function (ev) {
      ev.preventDefault();
      api("POST", root + "api/profile", {display: pf.display.value, bio: pf.bio.value, link: pf.link.value, location: pf.location.value})
        .then(function () { say(pf, "Saved."); }, function (e) { say(pf, why(e)); });
    });
    document.getElementById("avatar-file").addEventListener("change", function () {
      var f = this.files[0];
      if (f) api("POST", root + "api/avatar", undefined, f).then(function (j) { document.getElementById("acc-avatar").src = j.avatar; }, function (e) { alert(why(e)); });
    });
    document.getElementById("avatar-clear").addEventListener("click", function () {
      api("POST", root + "api/avatar", undefined, new Blob([])).then(function () { document.getElementById("acc-avatar").src = root + "avatars/" + m.name + "?x=" + Date.now(); });
    });
    document.getElementById("logout").addEventListener("click", function () { api("POST", root + "api/logout").then(function () { location.href = root; }); });
    function day(t) { return new Date(t * 1000).toLocaleDateString(undefined, {year: "numeric", month: "short", day: "numeric"}); }
    function keys() {
      api("GET", root + "api/keys").then(function (j) {
        document.getElementById("key-list").innerHTML = j.keys.map(function (k) {
          return "<tr><td>" + esc(k.label) + ' <code class="hash">' + esc(k.id) + "</code></td><td>" + day(k.created) + "</td><td>" + day(k.expires) +
            '</td><td><button class="linkish" data-key="' + esc(k.id) + '">Revoke</button></td></tr>';
        }).join("") || '<tr><td colspan="4" class="note">No keys.</td></tr>';
      });
    }
    keys();
    document.getElementById("key-list").addEventListener("click", function (ev) {
      var b = ev.target.closest("[data-key]");
      if (b) api("DELETE", root + "api/keys/" + b.getAttribute("data-key")).then(keys);
    });
    var kf = document.getElementById("key-form");
    kf.addEventListener("submit", function (ev) {
      ev.preventDefault();
      api("POST", root + "api/keys", {label: kf.label.value}).then(function (j) {
        var nk = document.getElementById("new-key");
        nk.hidden = false;
        nk.innerHTML = "Your new key (shown once; copy it now): <code>" + esc(j.key) + '</code> <button class="copy" data-copy="' + esc(j.key) + '">Copy</button>';
        kf.label.value = ""; keys();
      }, function (e) { alert(why(e)); });
    });
    var of = document.getElementById("org-form"), ol = document.getElementById("org-list");
    function orgs() {
      api("GET", root + "api/me").then(function (j) {
        ol.innerHTML = j.orgs.map(function (o) {
          var own = o.role === "owner";
          return '<div class="org" data-org="' + esc(o.name) + '"><p><a href="' + root + "user/" + esc(o.name) + '/"><b>' + esc(o.display || o.name) + "</b></a> <span class=\"n\">@" +
            esc(o.name) + " · " + esc(o.role) + "</span></p>" + (own ? '<p class="members note"></p><form class="row add"><input name="name" placeholder="add a member by name" maxlength="39">' +
            '<select name="role"><option value="member">member</option><option value="owner">owner</option></select><button class="btn ghost">Add</button></form>' : "") + "</div>";
        }).join("") || '<p class="note">You are in no organization.</p>';
        ol.querySelectorAll(".org").forEach(function (d) {
          var org = d.getAttribute("data-org"), mem = d.querySelector(".members");
          function show(list) {
            if (mem) mem.innerHTML = "Members: " + list.map(function (x) {
              return esc(x.name) + (x.role === "owner" ? " (owner)" : "") + ' <button class="linkish" data-drop="' + esc(x.name) + '">remove</button>';
            }).join(", ");
          }
          if (mem) api("GET", root + "api/orgs/" + org + "/members").then(function (j) { show(j.members); });
          var add = d.querySelector("form.add");
          if (add) add.addEventListener("submit", function (ev) {
            ev.preventDefault();
            api("POST", root + "api/orgs/" + org + "/members", {name: add.name.value, role: add.role.value}).then(function (j) { add.name.value = ""; show(j.members); }, function (e) { alert(why(e)); });
          });
          if (mem) mem.addEventListener("click", function (ev) {
            var b = ev.target.closest("[data-drop]");
            if (b) api("POST", root + "api/orgs/" + org + "/members", {name: b.getAttribute("data-drop"), role: null}).then(function (j) { show(j.members); }, function (e) { alert(why(e)); });
          });
        });
      });
    }
    orgs();
    of.addEventListener("submit", function (ev) {
      ev.preventDefault();
      api("POST", root + "api/orgs", {name: of.name.value, display: of.display.value}).then(function () { of.reset(); say(of, "Created."); orgs(); }, function (e) { say(of, why(e)); });
    });
    var pw = document.getElementById("password-form");
    pw.addEventListener("submit", function (ev) {
      ev.preventDefault();
      api("POST", root + "api/password", {old: pw.old.value, "new": pw["new"].value}).then(function () { pw.reset(); say(pw, "Changed."); }, function (e) { say(pw, why(e)); });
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
    return '<span class="stars" role="img" aria-label="' + avg.toFixed(1) + ' out of 5 stars"><span class="s-fg" style="width:' + pct + '%"></span></span>';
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
