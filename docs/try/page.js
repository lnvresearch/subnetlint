/* The page: picks a subnet, shows what the check found, and compares two runs of the epoch calculation in yuma.js.
 * Names come from the chain, so text is only ever set as text, never as markup. */
"use strict";

var subnetlintIndex, subnetlintData;

(function () {
  // First three subnets as they are now, with a switch to preview. Nothing is said about them that another day could make wrong.
  var FIRST = [114, 44, 80], SWITCH = { rule: "yuma3" };
  // Then subnets as they were on one day, kept in fixed/. What the texts say was true then and stays true there.
  var EXAMPLES = [
    { text: "Nothing set aside for miners", sn: 60 },
    { text: "Pay set by three-week-old votes", sn: 57 },
    { text: "One miner takes everything", sn: 40 },
    { text: "What a switch to Yuma3 does", sn: 5, set: { rule: "yuma3" } }
  ];
  var RULES = { "null": "Null", yuma: "Yuma", yuma3: "Yuma3" };
  var SEVERITY = { high: "High", medium: "Medium", low: "Low", info: "Info" };
  var FLOWS = [["miners", "Reaches miners"], ["validators", "Validators and stakers"], ["owner", "Subnet owner"], ["burned", "Burned or recycled"],
               ["elsewhere", "Other subnets (gamma)"], ["unearned", "Miners' share that no miner has earned"]];
  var DEFAULT = { miners: 0.41, validators: 0.41, owner: 0.18 };
  var FAR = 150;                                     // the end of the look-ahead slider
  var SHORT = 5;                                     // rows shown before "show all"
  var BIG = 0.05;                                    // a validator this large is mentioned when it drops out

  // Two sets of data: the latest that passed the checks, and the kept day of the examples.
  var LATEST = { dir: "data/", index: null, data: {}, loading: {} }, KEPT = { dir: "fixed/", index: null, data: {}, loading: {} };
  var from = LATEST, reading = null, wanted = null, now = null, subnet = null, runs = {}, queued = false, timer = 0, scan = 0;
  var state = null;                                  // the settings on screen

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function fill(node, children) { node.textContent = ""; children.forEach(function (c) { node.appendChild(c); }); }
  function each(list, fn) { Array.prototype.forEach.call(list, fn); }
  function total(a) { return Array.prototype.reduce.call(a, function (x, y) { return x + y; }, 0); }

  /* ---- numbers as text ---- */
  function count(x) { return Math.round(x).toLocaleString("en-US"); }
  // The command line rounds to six digits first, then to two decimals of a percent. The same steps give the same text.
  // Python rounds an exact half to the even digit (0.125 -> 0.12), toFixed rounds it up.
  function exact(x) {
    var p = 100 * (Math.round(x * 1e6) / 1e6), half = Math.floor(8 * p) === 8 * p && (8 * p) % 2 === 1;
    return (half ? 2 * Math.round(50 * p) / 100 : p).toFixed(2) + "%";
  }
  function rough(x) {                                // nearly all is not "100%", nearly nothing is not "0%"
    var p = 100 * x;
    if (p >= 99.5 && p < 99.99999) return "over 99%";
    return p >= 9.95 || p === 0 ? p.toFixed(0) + "%" : p >= 0.95 ? p.toFixed(1) + "%" : p >= 0.005 ? p.toFixed(2) + "%" : "under 0.01%";
  }
  function aside(x) { return x < 0.0005 ? "0%" : rough(x); }     // a share of the emission: the chain keeps 1/65535 where the owner set nothing
  function pair(a, b) { return rough(a) !== rough(b) ? [rough(a), rough(b)] : [exact(a), exact(b)]; }
  function alpha(x) { return x >= 99.95 ? count(x) : x >= 0.05 ? x.toFixed(1) : x > 0 ? "under 0.1" : "0"; }
  function duration(blocks) {
    var min = blocks * 12 / 60;
    return min < 90 ? count(min) + " minutes" : min < 48 * 60 ? count(min / 60) + " hours" : count(min / 60 / 24) + " days";
  }
  function many(k, one) { return count(k) + " " + one + (k === 1 ? "" : "s"); }
  function cap(text) { return text.charAt(0).toUpperCase() + text.slice(1); }
  function title(d) { return "Subnet " + d.netuid + (d.name ? " · " + d.name : ""); }

  /* ---- settings ---- */
  function fresh(set) { return Object.assign({ rule: null, kappa: null, miners: null, epochs: 1, all: false, more: false }, set); }
  function today() { var p = now.params; return p.consensus_mode === "null" ? "null" : p.yuma3 ? "yuma3" : "yuma"; }
  function rule() { return state.rule || today(); }
  function mostForMiners() { return Math.floor(100 * total(now.emission_split) + 1e-6) / 100; }
  function tidy() {                                  // drop what is today's setting anyway, or impossible here
    if (state.rule === today() || (state.rule === "null" && today() !== "null")) state.rule = null;
    if (state.kappa !== null && Yuma.toU16(state.kappa) === now.params.kappa) state.kappa = null;
    if (state.miners !== null && (Math.abs(state.miners - now.emission_split[4]) < 0.005 || state.miners > mostForMiners())) state.miners = null;
  }
  function changes() {                               // [name, value for the calculation, value for the command line]
    var out = [], p = now.params, y3 = rule() === "yuma3";
    if (state.miners !== null) out.push(["miners_share", state.miners, String(state.miners)]);
    if (rule() !== today()) {
      if (p.consensus_mode === "null") out.push(["consensus_mode", "yuma", "yuma"]);
      if (y3 !== p.yuma3) out.push(["yuma3", y3, y3 ? "on" : "off"]);
    }
    if (state.kappa !== null && rule() !== "null") out.push(["kappa", Yuma.toU16(state.kappa), String(state.kappa)]);
    return out;
  }
  function changed() {                               // the change in words, as an introduction to its effect
    var out = [];
    if (state.miners !== null) out.push("the share set aside for miners at " + aside(state.miners) + " instead of " + aside(now.emission_split[4]));
    if (rule() !== today()) out.push(RULES[rule()] + " instead of " + RULES[today()]);
    if (state.kappa !== null && rule() !== "null") out.push("kappa at " + Math.round(100 * state.kappa) + "% instead of " + Math.round(100 * now.params.kappa / Yuma.U16) + "%");
    return out.length ? "With " + out.join(", and ") + ":" : "";
  }
  function ownerCommands(set) {                      // btcli lines that make the change; command_for in src/subnetlint/btcli.py
    var at = " --netuid " + now.netuid, parts, big;
    return set.map(function (c) {
      if (c[0] === "yuma3") return "btcli hparams set" + at + " --name yuma3_enabled --value " + c[1];
      if (c[0] === "consensus_mode") return "btcli hparams set" + at + " --name epoch_consensus --value Yuma";
      if (c[0] !== "miners_share") return "";                                            // kappa: only the network's root account
      parts = Yuma.withMinersShare(now.emission_split, c[1]);
      if (Math.abs(total(parts) - 1) > 1e-6) return "";                                  // the rest goes to other subnets
      parts = parts.map(function (x) { return Math.round(1e6 * x); });
      big = parts.indexOf(Math.max.apply(null, parts));
      parts[big] += 1e6 - total(parts);
      return "btcli subnets emission set" + at + ["burn", "recycle", "owner", "validator", "miner"].map(function (n, i) {
        return parts[i] || i > 1 ? " --" + n + " " + parts[i] / 1e4 + "%" : ""; }).join("");
    }).filter(Boolean);
  }
  function votesChange(set) { return set.filter(function (c) { return c[0] !== "miners_share"; }); }
  function run(set, epochs) {
    var o = {}, key;
    votesChange(set).forEach(function (c) { o[c[0]] = c[1]; });
    key = JSON.stringify([o, epochs]);
    if (Object.keys(runs).length > 60) runs = {};
    return runs[key] || (runs[key] = Yuma.run(Yuma.withSettings(subnet, o), epochs));
  }
  function pots(split) {                             // alpha a day for all validators and for all miners
    var day = 7200 * (now.alpha_per_block || 0);
    function pot(x) { return x * day < 1 ? 0 : x * day; }      // the chain keeps shares in steps of 1/65535, so "0%" can leave a crumb
    return { all: day, validators: pot(split[3]), miners: pot(split[4]) };
  }

  /* ---- loading: a script per subnet, because a page opened from disk may not fetch files ---- */
  function load(src, arrived, failed) {
    var s = document.createElement("script");
    s.src = src;
    s.onload = function () { s.remove(); if (!arrived()) failed(); };
    s.onerror = function () { s.remove(); failed(); };
    document.body.appendChild(s);
  }
  function key(u) { return now.keys[u] ? now.keys[u] + "… " : ""; }          // the file has the keys of those who vote or get votes
  function fail(text) { $("error").textContent = text; $("error").hidden = !text; }
  function has(set, n) { return set.index.subnets.some(function (s) { return s[0] === n; }) && (set === LATEST || EXAMPLES.some(function (e) { return e.sn === n; })); }
  // ``more``: quiet (nobody has to be told), link (the block of the data a link was made with)
  function start(set, n, wish, more) {
    var go = { set: set, n: n, wish: wish, more: more || {} };
    wanted = go;
    if (set === LATEST) $("subnet").value = String(n);
    if (set.data[n]) return show(set.data[n]);
    if (set.loading[n]) return;
    set.loading[n] = true;
    // The number of the block makes a browser that has yesterday's file ask again.
    load(set.dir + n + ".js?" + set.index.block, function () {
      delete set.loading[n];
      var d = set.data[n];
      if (d && wanted.set === set && wanted.n === n) show(d);
      return d;
    }, function () {
      delete set.loading[n];
      if (wanted.set !== set || wanted.n !== n) return;
      if (set.newer > set.index.block) return renew(set, go);
      if (now) { wanted = { set: from, n: now.netuid, more: {} }; $("subnet").value = String(now.netuid); }
      fail("The data of subnet " + n + " did not load, or are being replaced. Load the page again in a few minutes.");
    });
  }
  // The data have been replaced since this list was read, or the browser kept yesterday's list: get today's, then the subnet.
  function renew(set, go) {
    var block = set.newer;
    function failed() { set.newer = 0; fail("The data were replaced a moment ago. Load the page again in a few minutes."); }
    load(set.dir + "index.js?" + block, function () {
      var x = reading;
      reading = null;
      if (!x || x.block < block) return false;
      set.index = x; set.data = {}; set.newer = 0;
      lists();
      if (wanted !== go) return true;
      if (has(set, go.n)) start(set, go.n, go.wish, go.more);
      else fail("There is no subnet " + go.n + " in the data of " + x.when + ". It may have been removed from the network.");
      return true;
    }, failed);
  }
  subnetlintData = function (d) { [LATEST, KEPT].forEach(function (x) { 
    if (!x.loading[d.netuid]) return;
    if (x.index.block === d.block) x.data[d.netuid] = d; else x.newer = d.block;
  }); };
  subnetlintIndex = function (x) { reading = x; };
  function lists() {
    var subnets = LATEST.index.subnets, names = {};
    var out = LATEST.index.out || [];
    $("when").textContent = subnets.length + " subnets as they were on " + LATEST.index.when +
      (out.length ? ". Not shown: " + out.map(function (x) { return "subnet " + x[0] + ", " + x[1]; }).join("; ") : "");
    fill($("subnet"), subnets.map(function (s) { var o = el("option", "", s[0] + (s[1] ? "  " + s[1] : "")); o.value = s[0]; names[s[0]] = s[1]; return o; }));
    $("subnet").disabled = false;
    function button(set, e) {
      var b = el("button", "", e.text + " (" + e.sn + ")");
      b.type = "button";
      b.setAttribute("data-of", set.dir + e.sn);
      b.onclick = function () { start(set, e.sn, e.set); if (e.set) document.querySelector(innerWidth > 760 ? "#whatif" : ".answer").scrollIntoView(); };
      return b;
    }
    fill($("examples"), [el("span", "", "What would Yuma3 change on")].concat(FIRST.filter(function (n) { return has(LATEST, n); }).map(function (n) {
      return button(LATEST, { text: names[n] || "subnet", sn: n, set: SWITCH }); }),
      [el("span", "", "Examples from " + day(KEPT) + ":")], EXAMPLES.map(function (e) { return button(KEPT, e); })));
  }
  function ready() {
    var first = FIRST.filter(function (n) { return has(LATEST, n); })[0];
    lists();
    if (!fromAddress()) start(LATEST, first || LATEST.index.subnets[0][0], SWITCH, { quiet: true });
  }
  function day(set) { return set.index.when.split(",")[0]; }
  function byScore(set) { return set.index.subnets.slice().sort(function (a, b) { return a[2] - b[2] || a[0] - b[0]; }); }
  function kept(d, block) {                           // which day this is, when it is not the latest one
    var p = $("kept"), link = el("button", "link", "See subnet " + d.netuid + " on " + LATEST.index.when), old = from === KEPT && LATEST.index.block !== d.block;
    var note = block && block !== d.block ? "The link was made with other data (block " + count(block) + "). This is subnet " + d.netuid + " as it was on " + from.index.when + ", so the numbers can differ." : "";
    p.hidden = !old && !note;
    p.textContent = old ? "An example: this is subnet " + d.netuid + " as it was on " + from.index.when + ". It does not change. " : note;
    if (!old || !has(LATEST, d.netuid)) return;
    link.type = "button";
    link.onclick = function () { start(LATEST, d.netuid); };
    p.appendChild(link);
  }

  /* ---- the address holds the subnet and the settings, so that a view can be passed on ---- */
  function fromAddress() {
    var q = {};
    location.hash.slice(1).split("&").forEach(function (x) { var i = x.indexOf("="); if (i > 0) q[x.slice(0, i)] = x.slice(i + 1); });
    function share(x) { var v = Number(x); return x && v >= 0 && v <= 1 ? Math.round(v * 100) / 100 : null; }
    var n = Number(q.subnet), e = Number(q.epochs), block = Number(q.block), old = block === KEPT.index.block && has(KEPT, n);
    if (!q.subnet) return false;
    if (!old && !has(LATEST, n)) {
      fail("There is no subnet " + (n > 0 ? n + " " : "of that number ") + "in the data of " + LATEST.index.when + ". It may have been removed from the network.");
      return false;
    }
    start(old ? KEPT : LATEST, n, { rule: Object.keys(RULES).indexOf(q.rules) >= 0 ? q.rules : null, kappa: share(q.kappa), miners: share(q.miners),
               epochs: e >= 1 && e <= FAR ? Math.round(e) : 1 }, { quiet: true, link: old ? 0 : block });
    return true;
  }
  function toAddress(isNew) {
    var h = "#subnet=" + now.netuid + "&rules=" + rule() + (state.miners === null ? "" : "&miners=" + state.miners) +
      (state.kappa === null ? "" : "&kappa=" + state.kappa) + (state.epochs === 1 ? "" : "&epochs=" + state.epochs) + "&block=" + now.block;
    if (h === location.hash) return;
    try { if (isNew) history.pushState(null, "", h); else history.replaceState(null, "", h); } catch (e) { /* some browsers refuse this for a file from disk */ }
  }

  /* ---- first card: what is wrong ---- */
  function pill(node, severity, more) { node.className = "pill " + severity; node.textContent = SEVERITY[severity] + (more || ""); return node; }
  function toFix(node, text) { node.textContent = ""; node.appendChild(el("b", "", "What to change: ")); node.appendChild(document.createTextNode(text)); return node; }
  function show(d) {
    var given = wanted, first = d.findings[0], split = d.emission_split, index = given.set.index;
    from = given.set; now = d; subnet = Yuma.load(d); runs = {};
    $("subnet").value = String(d.netuid);
    d.raters.sort(function (a, b) { return subnet.stake[b] - subnet.stake[a] || a - b; });
    state = fresh(given.wish);
    // Where the owner keeps most of the miners' share back, open with the default share, so that there is something to see at once.
    if (!given.wish && split[4] < DEFAULT.miners / 2 && pots(split).all >= 1 && mostForMiners() >= DEFAULT.miners) state.miners = DEFAULT.miners;
    tidy();
    if (!given.more.quiet) fail("");
    kept(d, given.more.link);
    $("when2").textContent = index.when + ", block " + index.block;
    $("content").hidden = false;
    document.title = title(d) + ": what is wrong, and what a new setting would do";
    $("who").textContent = title(d);
    pill($("worst"), first.severity, (first.severity === "info" ? "" : " severity") + ", seen on " + index.found[first.code + " " + first.severity] + " of " + index.subnets.length + " subnets");
    $("headline").textContent = first.head;
    $("numbers").textContent = first.numbers;
    toFix($("fix"), first.fix);
    flow(d);
    list(d);
    ruleButtons();
    calculate(!given.more.quiet);
    kappaRange();
  }
  function flow(d) {
    $("flow").hidden = !d.flows;
    if (!d.flows) return;
    var day = pots(d.emission_split).all, parts = FLOWS.filter(function (f) { return d.flows[f[0]] >= 0.0005 || DEFAULT[f[0]]; });
    $("flowcap").textContent = day >= 1 ? "Where this subnet's " + count(day) + " new tokens (alpha) a day go" : "Where this subnet's new tokens (alpha) would go. At this moment it was getting none.";
    [["flowbar", d.flows], ["flowusual", DEFAULT]].forEach(function (x) {
      fill($(x[0]), FLOWS.filter(function (f) { return x[1][f[0]] >= 0.0005; }).map(function (f) {
        var s = el("span", "f-" + f[0]);
        s.style.flex = x[1][f[0]] + " 1 0";
        return s;
      }));
    });
    fill($("flowlegend"), parts.map(function (f) {
      var li = el("li");
      li.appendChild(el("i", "f-" + f[0]));
      li.appendChild(document.createTextNode(f[1] + " "));
      li.appendChild(el("b", "", rough(d.flows[f[0]])));
      if (DEFAULT[f[0]]) li.appendChild(el("small", "", " default " + rough(DEFAULT[f[0]])));
      return li;
    }));
  }
  function list(d) {
    var worst = byScore(from), rest = d.findings.slice(1), shown = state.more ? rest : rest.filter(function (f) { return f.severity !== "info"; });
    $("morehead").textContent = (rest.length ? "Also found" : "Nothing else found") + "";
    $("score").textContent = "Health score " + d.score + " of 100: each kind of finding costs 12 points if its severity is high, 5 if medium, 2 if low. Half of all subnets score " + worst[Math.floor(worst.length / 2)][2] + " or less.";
    fill($("findings"), shown.map(function (f) {
      var li = el("li");
      li.appendChild(pill(el("span"), f.severity));
      li.appendChild(el("b", "", f.head));
      if (state.more) {
        li.appendChild(el("p", "", f.numbers));
        li.appendChild(toFix(el("p", "fix"), f.fix));
      }
      return li;
    }));
    $("more").hidden = !rest.length;
    $("more").textContent = state.more ? "Show only the headlines" : "Show the numbers and what to change";
  }

  /* ---- second card: controls ---- */
  function ruleButtons() {
    var ids = now.params.consensus_mode === "null" ? ["null", "yuma", "yuma3"] : ["yuma", "yuma3"];
    fill($("rules"), ids.map(function (id) {
      var l = el("label"), i = el("input"), s = el("span", "", RULES[id] + (id === today() ? " (as set)" : ""));
      i.type = "radio"; i.name = "rules"; i.value = id;
      i.onchange = function () { state.rule = id; tidy(); soon(); };
      l.appendChild(i); l.appendChild(s);
      return l;
    }));
  }
  function slider(id, value, text) { $(id).value = value; $(id).setAttribute("aria-valuetext", text); $(id + "out").textContent = text; }
  function controls() {
    var p = now.params, off = rule() === "null", kappa = state.kappa === null ? p.kappa / Yuma.U16 : state.kappa;
    var part = state.miners === null ? now.emission_split[4] : state.miners;
    each($("rules").querySelectorAll("input"), function (i) { i.checked = i.value === rule(); });
    $("rulehint").textContent = "Set by the owner. " + { "null": "Null: one validator's votes decide, and validators are paid by stake.",
      yuma: "Yuma: votes above what the majority backs are cut. Validators build up their pay with the stake behind their votes.",
      yuma3: "Yuma3: the same majority vote, but each validator builds up its pay at its own pace, whatever its size." }[rule()] +
      (today() === "null" && !off ? " Under Null only one validator needs to vote. After a switch more would, but nobody knows how." :
        today() === "yuma" && rule() === "yuma3" ? " What was built up under Yuma already contains the stake and now counts it twice, until it has faded." : "");
    $("miners").max = mostForMiners();
    slider("miners", part, aside(part) + (state.miners === null ? " (as set)" : " (set: " + aside(now.emission_split[4]) + ")"));
    slider("kappa", kappa, Math.round(100 * kappa) + "%" + (state.kappa === null ? " (as set)" : " (set: " + Math.round(100 * p.kappa / Yuma.U16) + "%)"));
    $("kappa").disabled = off;
    var blocks = Yuma.nextEpochBlock(subnet) - subnet.block + (state.epochs - 1) * p.tempo;
    slider("epochs", state.epochs, state.epochs === 1 ? "the next payout" : state.epochs + " payouts");
    $("epochshint").textContent = "About " + duration(blocks) + " after the snapshot. There is a payout every " + duration(p.tempo) + " (an epoch).";
    each($("examples").querySelectorAll("button"), function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-of") === from.dir + now.netuid)); });
  }

  /* Between which values does kappa make no difference here? Tried out step by step, a few at a time. */
  function kappaRange() {
    var base = run([], 1), d = now, from = Math.round(100 * d.params.kappa / Yuma.U16), lo = from, hi = from, down = true;
    var intro = "Set by the network's root account, not the owner. A vote counts only as far as this much of the voting stake backs it.";
    clearTimeout(scan);
    $("kappahint").textContent = intro;
    if (today() === "null") { $("kappahint").textContent = intro + " It does nothing while the subnet runs Null."; return; }
    function same(k) {
      var r = Yuma.run(Yuma.withSettings(subnet, { kappa: Yuma.toU16(k / 100) }), 1);
      return ["incentive", "dividends"].every(function (f) { return base[f].every(function (x, u) { return exact(x) === exact(r[f][u]); }); });
    }
    function step() {
      if (now !== d) return;
      for (var i = 0; i < 5; i++) {
        if (down) { if (lo > 0 && same(lo - 1)) lo--; else down = false; }
        else if (hi < 100 && same(hi + 1)) hi++;
        else {
          $("kappahint").textContent = intro + (lo === 0 && hi === 100 ? " It changes nothing in the next payout here: all votes that count are practically the same." :
            lo === hi ? "" : " Here it changes nothing in the next payout between " + lo + "% and " + hi + "%.");
          return;
        }
      }
      scan = setTimeout(step, 0);
    }
    scan = setTimeout(step, 300);
  }

  /* ---- the comparison in words ---- */
  function biggest(uids, a, b, sign, text) {         // whose value moves most in one direction, if the text shows it at all
    var best = null;
    uids.forEach(function (u) { var x = sign * (b(u) - a(u)); if (x > 0 && text(a(u)) !== text(b(u)) && (best === null || x > sign * (b(best) - a(best)))) best = u; });
    return best;
  }
  function silent(set, epochs) {                     // a large validator that counts in the next payout and no longer in this one
    var first = run(set, 1).active_stake, then = run(set, epochs).active_stake, u = now.raters.filter(function (u) { return first[u] >= BIG && then[u] === 0; })[0];
    return u === undefined ? "" : "uid " + u + ", with " + rough(first[u]) + " of the voting stake, had not voted in the last epoch before the snapshot";
  }
  function uncounted(u) {                            // why a validator's votes do not count
    var last = Math.max.apply(null, now.mechanisms.map(function (m) { return m.last_update[u] || 0; })), quiet = now.block - last;
    return now.permit.indexOf(u) < 0 && u !== now.owner_uid ? "not counted: no permit to vote" :
      quiet > now.params.activity_cutoff ? "not counted: silent for " + duration(quiet) : "votes not counted";
  }
  function unpaid(base, next) {                      // contests that would pay nobody any more, and why
    var out = [];
    next.mechanisms.forEach(function (m, k) {
      if (next.mechanisms.length > 1 && !(now.split[k] > 0)) return;
      if (total(m.incentive) === 0 && total(base.mechanisms[k].incentive) > 0) out.push({
        part: next.mechanisms.length > 1 ? now.split[k] : 1,
        why: total(m.active_stake) === 0 ? "no validator that counts has voted recently enough" : "no vote has enough stake behind it" });
    });
    return out;
  }
  function answer(base, next, set, miners) {
    var before = pots(now.emission_split), then = pots(split(set)), money = before.all >= 1, when = state.epochs === 1 ? "in the next payout" : "after " + state.epochs + " payouts";
    var out = { big: "", more: [], warn: [], who: null }, dead = unpaid(base, next), gone = state.epochs > 1 ? silent(set, state.epochs) : "";
    var byStake = " The chain then pays validators by their stake and miners nothing. This calculation does not cover that.";
    if (gone) out.warn.push("Careful: " + gone + ". The calculation assumes that it does not vote again, and by then it no longer counts.");
    if (!set.length) { out.big = "These are its own settings."; out.more.push("Move a control to see who would earn more or less."); return out; }
    if (dead.length && dead[0].part === 1) { out.big = cap(when) + ", nobody would get a share: " + dead[0].why + "."; out.more.push(byStake.trim()); return out; }
    dead.forEach(function (x) { out.warn.push("In the contest with " + rough(x.part) + " of the pay, " + x.why + "." + byStake); });

    function va(u) { return base.dividends[u]; } function vb(u) { return next.dividends[u]; }
    function ma(u) { return base.incentive[u] * (money ? before.miners : 1); } function mb(u) { return next.incentive[u] * (money ? then.miners : 1); }
    var mtext = money ? alpha : exact, real = miners.filter(function (u) { return now.owner_uids.indexOf(u) < 0; });
    var v = [biggest(now.raters, va, vb, 1, exact), biggest(now.raters, va, vb, -1, exact)], m = [biggest(real, ma, mb, 1, mtext), biggest(real, ma, mb, -1, mtext)];
    function size(u, a, b) { return u === null ? 0 : Math.abs(b(u) - a(u)); }
    function order(x, a, b) { return size(x[0], a, b) >= size(x[1], a, b) ? x : [x[1], x[0]]; }
    v = order(v, va, vb); m = order(m, ma, mb);
    function validator(u) { var t = pair(va(u), vb(u)); return "Validator " + u + " goes " + (vb(u) > va(u) ? "up" : "down") + " from " + t[0] + " to " + t[1] + " of the validators' pay."; }
    function miner(u) {
      if (money) return "Miner " + u + " gets " + mtext(mb(u)) + " alpha a day instead of " + mtext(ma(u)) + ".";
      var t = pair(ma(u), mb(u));
      return "Miner " + u + " goes " + (mb(u) > ma(u) ? "up" : "down") + " from " + t[0] + " to " + t[1] + " of the miners' score.";
    }
    // One number does not say who pays for another miners' share, so the assumption is named beside the result.
    var same = "Validators: no change" + (state.miners === null ? "." : state.miners > now.emission_split[4] ? ", if it comes out of the burned part." : ", if what miners lose is burned.");
    var pot = count(before.validators) !== count(then.validators) ? "All validators and their stakers share " + count(then.validators) + " alpha a day instead of " + count(before.validators) + "." : "";
    var shares = miners.some(function (u) { return exact(base.incentive[u]) !== exact(next.incentive[u]); });
    if (v[0] === null && m[0] === null && !pot && !shares) {
      out.big = "No difference " + when + ".";
      out.more.push("Every validator and every miner gets the same as with its own settings.");
      return out;
    }
    var fromMiners = size(m[0], ma, mb), fromVals = size(v[0], va, vb) * (money ? then.validators : 1);
    if (m[0] !== null && (fromMiners >= fromVals || v[0] === null)) {
      out.big = miner(m[0]);
      out.who = { what: "incentive", uid: m[0], money: money, pots: money ? [before.miners, then.miners] : [1, 1] };
      if (m[1] !== null) out.more.push(miner(m[1]));
      else if (real.length > 1 && money) { var second = biggest(real.filter(function (u) { return u !== m[0]; }), ma, mb, mb(m[0]) > ma(m[0]) ? 1 : -1, mtext); if (second !== null) out.more.push(miner(second)); }
      out.more.push(pot || (v[0] === null ? same : validator(v[0])));
    } else if (v[0] !== null) {
      out.big = validator(v[0]);
      out.who = { what: "dividends", uid: v[0], money: false, pots: [1, 1] };
      if (v[1] !== null) out.more.push(validator(v[1]));
      if (pot) out.more.push(pot);
      out.more.push(m[0] !== null ? miner(m[0]) : shares && money && then.miners < 1 ? "Miners' shares move, but they are shares of nothing." : "Miners: no change.");
    } else {
      out.big = pot || "The miners' shares move, but they are shares of nothing.";
      if (pot) out.more.push("Miners: no change.");
    }
    if (then.validators < before.validators) out.more.push("The chain refuses this if it leaves validators no more than root's share, which is not checked here.");
    out.big = cap(when) + ", " + out.big.charAt(0).toLowerCase() + out.big.slice(1);
    return out;
  }
  /* The first payout after a switch can differ a lot from the lasting effect, so say what the headline's uid gets later on. */
  function later(set, who) {
    var gone = silent(set, FAR), blocks = Yuma.nextEpochBlock(subnet) - subnet.block + (FAR - 1) * now.params.tempo;
    if (gone) { $("answer3").textContent = "How it goes on cannot be said here: " + gone + "."; return; }
    // With another miners' share the pot itself changes, so a miner is compared by what it gets, not by its part of the pot.
    function gets(set, epochs, pot) { return run(set, epochs)[who.what][who.uid] * who.pots[pot]; }
    var a = gets([], FAR, 0), b = gets(set, FAR, 1), t = who.money ? [alpha(a), alpha(b)] : pair(a, b), top = Math.max(who.pots[0], who.pots[1]);
    var kind = Yuma.whatRemains((gets(set, state.epochs, 1) - gets([], state.epochs, 0)) / top, (b - a) / top);
    var values = kind === "over" ? "back to " + (who.money ? t[1] + " alpha a day" : rough(b)) : t[1] + (who.money ? " alpha a day" : "") + " instead of " + t[0];
    $("answer3").textContent = "After " + FAR + " payouts (" + duration(blocks) + ") " + { over: "that is over, ", turned: "it has turned around: ", little: "most of that is over: ",
      part: "part of that remains: ", all: "that remains: " }[kind] + values + ".";
  }

  /* ---- the comparison in rows ---- */
  function rows(node, uids, a, b, show, extra) {     // show(uid or null, a, b) -> [small text, value before, value after]
    var rest = [], shown = uids, items;
    if (!state.all && uids.length > SHORT + 1) {     // the largest, and whoever moves most
      var keep = uids.slice(0, 3), place = {};
      uids.forEach(function (u, i) { place[u] = i; });
      function add(u) { if (keep.length < SHORT && keep.indexOf(u) < 0) keep.push(u); }
      uids.filter(function (u) { return show(u, a(u), b(u))[1] !== show(u, a(u), b(u))[2]; }).sort(function (x, y) {
        return Math.abs(b(y) - a(y)) - Math.abs(b(x) - a(x)) || place[x] - place[y]; }).slice(0, SHORT).forEach(add);
      uids.slice(0, SHORT).forEach(add);
      shown = uids.filter(function (u) { return keep.indexOf(u) >= 0; });
      rest = uids.filter(function (u) { return keep.indexOf(u) < 0; });
    }
    items = shown.map(function (u) { return { name: "uid " + u, burn: extra === undefined && now.owner_uids.indexOf(u) >= 0, a: a(u), b: b(u), text: show(u, a(u), b(u)) }; });
    function sum(name, f, g) { items.push({ name: name, a: f, b: g, text: show(null, f, g) }); }
    if (rest.length) sum(many(rest.length, "other"), total(rest.map(a)), total(rest.map(b)));
    if (extra && (extra[1] >= 0.00005 || extra[2] >= 0.00005)) sum(extra[0], extra[1], extra[2]);
    var top = items.reduce(function (t, x) { return Math.max(t, x.a, x.b); }, 0) || 1;
    fill(node, items.map(function (x) {
      var same = x.text[1] === x.text[2], li = el("li", same ? "same" : ""), line = el("div", "line"), bars = el("div", "bars"), name = el("span", "", x.name + " ");
      name.appendChild(el("small", "", x.text[0]));
      line.appendChild(name);
      line.appendChild(el("span", "val", same ? x.text[2] : x.text[1] + " → " + x.text[2]));
      [["before", x.a], ["after", x.b]].forEach(function (y) { var i = el("div", "bar " + y[0]); if (x.burn) i.className += " f-burned"; i.style.width = 100 * y[1] / top + "%"; bars.appendChild(i); });
      li.appendChild(line); li.appendChild(bars);
      return li;
    }));
  }
  /* The findings speak of the last payout, the rows of the next one. Where another miner leads by now, say so. */
  function moved(next, pot, money) {
    var last = now.findings.map(function (f) { return f.code === "SL102" && /^Uid (\d+) is the largest/.exec(f.numbers); }).filter(Boolean)[0], u = last && Number(last[1]);
    var most = Math.max.apply(null, next.incentive.map(function (x, i) { return now.owner_uids.indexOf(i) < 0 ? x : 0; }));
    if (!last || !(most - next.incentive[u] >= 0.00005)) return "";
    return "Miner " + u + " was the largest in the last payout, see above. With the votes on chain at the snapshot it gets " +
      (money ? alpha(next.incentive[u] * pot) + " alpha a day" : exact(next.incentive[u]) + " of the score") + " in the next one, with the subnet's own settings.";
  }
  function split(set) { return set.length && set[0][0] === "miners_share" ? Yuma.withMinersShare(now.emission_split, set[0][1]) : now.emission_split; }
  function calculate(isNew) {
    var set = changes(), base = run([], state.epochs), next = run(set, state.epochs), before = pots(now.emission_split), then = pots(split(set)), money = before.all >= 1;
    controls();
    var miners = [], u;
    for (u = 0; u < now.n; u++) if (base.incentive[u] > 0 || next.incentive[u] > 0) miners.push(u);
    miners.sort(function (x, y) { return base.incentive[y] - base.incentive[x] || next.incentive[y] - next.incentive[x] || x - y; });

    var text = answer(base, next, set, miners);
    $("change").textContent = changed();
    $("answer").textContent = text.big;
    $("answer2").textContent = text.more.join(" ");
    $("answer3").textContent = "";
    $("warn").textContent = text.warn.join(" ");
    $("warn").hidden = !text.warn.length;
    clearTimeout(timer);
    var further = text.who && votesChange(set).length && state.epochs < FAR && !text.warn.length;
    $("answer3").hidden = !further;
    if (further) timer = setTimeout(function () { later(set, text.who); }, 250);
    $("key").hidden = !set.length;
    $("lists").className = set.length ? "lists" : "lists single";

    function pot(a, b) { return count(a) === count(b) ? count(a) : count(a) + " → " + count(b); }
    $("valpot").textContent = "Share of " + (money ? "about " + pot(before.validators, then.validators) + " alpha a day for validators and their stakers" : "the validators' pay");
    var burnt = total(now.owner_uids.map(function (u) { return next.incentive[u] || 0; })) * then.miners;
    $("minpot").textContent = (money ? "Alpha a day, out of about " + pot(before.miners, then.miners) + " set aside for miners" + (burnt >= 0.5 ? "; " + count(burnt) + " of that goes to the owner's uid and is burned" : "") : "Share of the miners' score") +
      (now.mechanisms.length > 1 ? ", all contests together" : "");
    $("moved").textContent = moved(run([], 1), before.miners, money);
    $("moved").hidden = !$("moved").textContent;
    var held = total(now.raters.map(function (u) { return subnet.stake[u]; })) || 1;
    var others = [base, next].map(function (r) { return Math.max(0, total(r.dividends) - total(now.raters.map(function (u) { return r.dividends[u]; }))); });
    rows($("validators"), now.raters, function (u) { return base.dividends[u]; }, function (u) { return next.dividends[u]; }, function (u, a, b) {
      return [u === null ? "together" : key(u) + (now.raters.length === 1 ? "the only voter" : rough(subnet.stake[u] / held) + " of stake") + (next.active_stake[u] > 0 || !(subnet.stake[u] > 0) ? "" : ", " + uncounted(u)),
              exact(a), exact(b)];
    }, ["everybody else with stake", others[0], others[1]]);
    rows($("miners-list"), miners, function (u) { return base.incentive[u] * (money ? before.miners : 1); }, function (u) { return next.incentive[u] * (money ? then.miners : 1); }, function (u, a, b) {
      if (u === null) return ["together", money ? alpha(a) : exact(a), money ? alpha(b) : exact(b)];
      var x = exact(base.incentive[u]), y = exact(next.incentive[u]);
      return [key(u) + (money ? " " + (x === y ? x : x + " → " + y) : "") + (now.owner_uids.indexOf(u) >= 0 ? ", the owner's: burned" : ""),
              money ? alpha(a) : x, money ? alpha(b) : y];
    });
    $("all").hidden = now.raters.length <= SHORT + 1 && miners.length <= SHORT + 1;
    $("all").textContent = state.all ? "Show fewer" : "Show everybody (" + many(now.raters.length, "validator") + ", " + many(miners.length, "miner") + ")";

    var at = " --netuid " + now.netuid + " --block " + now.block;
    $("cmdscan").textContent = "subnetlint scan" + at;
    $("cmdlabel").textContent = set.length ? "What your change would do" : "What the next payouts bring with its own settings";
    $("cmdforecast").textContent = "subnetlint forecast" + at + set.map(function (c) { return " --set " + c[0] + "=" + c[2]; }).join("") + (state.epochs > 1 ? " --epochs " + state.epochs : "");
    var own = ownerCommands(set);
    $("owner").hidden = !own.length;
    $("noowner").hidden = state.miners === null || own.some(function (x) { return x.indexOf(" emission ") > 0; });
    $("cmdowner").textContent = own.join("\n");
    toAddress(isNew);
  }
  function soon() {                                  // the control moves at once, the calculation follows at most once per frame
    controls();
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { setTimeout(function () { queued = false; calculate(); }, 0); });
  }
  function copied(b, text) {
    var was = b.textContent;
    function done(ok) { b.textContent = ok ? "Copied" : "Select and copy it"; b.disabled = true; setTimeout(function () { b.textContent = was; b.disabled = false; }, 1500); }
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
    else done(false);
  }

  $("subnet").onchange = function () { start(LATEST, Number(this.value)); };
  $("miners").oninput = function () { state.miners = Number(this.value); tidy(); soon(); };
  $("kappa").oninput = function () { state.kappa = Number(this.value); tidy(); soon(); };
  $("epochs").oninput = function () { state.epochs = Number(this.value); soon(); };
  $("reset").onclick = function () { state.rule = state.kappa = state.miners = null; calculate(); };
  $("all").onclick = function () { state.all = !state.all; calculate(); };
  $("more").onclick = function () { state.more = !state.more; list(now); };
  $("jump").onclick = function (e) { e.preventDefault(); $("whatif").scrollIntoView(); };   // the address holds the subnet, not a place
  each(document.querySelectorAll('a[href="#checked"]'), function (a) { a.onclick = function (e) { e.preventDefault(); $("checked").scrollIntoView(); }; });
  $("tolimits").onclick = function (e) { e.preventDefault(); $("limits").scrollIntoView(); };
  $("link").onclick = function () { copied(this, location.href); };
  window.addEventListener("hashchange", function () { if (LATEST.index && KEPT.index && !fromAddress() && now) toAddress(); });
  each(document.querySelectorAll("[data-copy]"), function (b) {
    b.onclick = function () {
      var code = $(b.getAttribute("data-copy")), range = document.createRange();
      range.selectNodeContents(code);
      getSelection().removeAllRanges(); getSelection().addRange(range);
      copied(b, code.textContent);
    };
  });
  [LATEST, KEPT].forEach(function (x) {              // scripts run in any order, but each one's onload follows it at once
    load(x.dir + "index.js", function () { x.index = reading; reading = null; if (LATEST.index && KEPT.index) ready(); return x.index; },
      function () { fail("The list of subnets did not load. Check the connection and load the page again."); });
  });
})();
