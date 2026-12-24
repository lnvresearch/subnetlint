/* The page: picks a subnet, shows what the check found, and compares two runs of the epoch calculation in yuma.js.
 * Names come from the chain, so text is only ever set as text, never as markup. */
"use strict";

var subnetlintIndex, subnetlintData;

(function () {
  var REPO = "git+https://github.com/lnvresearch/subnetlint";
  var EXAMPLES = [
    { text: "Miners compete for nothing", sn: 60 },
    { text: "Pay set by three-week-old votes", sn: 57 },
    { text: "One miner takes everything", sn: 40 },
    { text: "One setting takes the top miner from 50% to 0%", sn: 28, rule: "today", kappa: 0.95 }
  ];
  var RULES = { "null": "Null", yuma: "Yuma", yuma3: "Yuma3" };
  var SEVERITY = { high: "High", medium: "Medium", low: "Low", info: "For information" };
  var FLOWS = [["miners", "Miners"], ["validators", "Validators and stakers"], ["owner", "Subnet owner"], ["burned", "Burned or recycled"],
               ["elsewhere", "Other subnets (gamma)"], ["unearned", "Miners' share, but no miner has earned any"]];
  var USUAL = { miners: 0.41, validators: 0.41, owner: 0.18 };
  var FAR = 50;                                      // the end of the look-ahead slider
  var SHORT = 5;                                     // rows shown before "show all"

  var index = null, wanted = null, data = {}, waiting = {}, now = null, subnet = null, bases = {}, queued = false, timer = 0;
  var state = { rule: "today", kappa: null, epochs: 1, all: false, more: false };

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function fill(node, children) { node.textContent = ""; children.forEach(function (c) { node.appendChild(c); }); }
  function count(x) { return Math.round(x).toLocaleString("en-US"); }
  // The command line rounds to six digits first, then to two decimals of a percent. Doing the same gives the same text.
  function exact(x) { return (100 * Math.round(x * 1e6) / 1e6).toFixed(2) + "%"; }
  function rough(x) {
    var p = 100 * x;
    return p >= 9.95 || p < 0.005 ? p.toFixed(0) + "%" : p >= 1 ? p.toFixed(1) + "%" : p.toFixed(2) + "%";
  }
  function fromTo(a, b) { return rough(a) !== rough(b) ? [rough(a), rough(b)] : [exact(a), exact(b)]; }
  function duration(blocks) {
    var min = blocks * 12 / 60;
    return min < 90 ? count(min) + " minutes" : min < 48 * 60 ? count(min / 60) + " hours" : count(min / 60 / 24) + " days";
  }
  function title(d) { return "Subnet " + d.netuid + (d.name ? " · " + d.name : ""); }

  /* ---- which settings ---- */
  function today() { var p = now.params; return p.consensus_mode === "null" ? "null" : p.yuma3 ? "yuma3" : "yuma"; }
  function rule() { return state.rule === "today" ? today() : state.rule; }
  function other() { return today() === "yuma3" ? "yuma" : today() === "null" ? "yuma" : "yuma3"; }
  function changes() {
    var out = [], p = now.params, y3 = rule() === "yuma3";
    if (rule() !== today()) {
      if (p.consensus_mode === "null") out.push(["consensus_mode", "yuma", "yuma"]);
      if (y3 !== p.yuma3) out.push(["yuma3", y3, y3 ? "on" : "off"]);
    }
    if (state.kappa !== null && rule() !== "null") out.push(["kappa", Yuma.toU16(state.kappa), String(state.kappa)]);
    return out;
  }

  /* ---- loading: a script per subnet, because a page opened from disk may not fetch files ---- */
  function fail(text) { $("error").textContent = text; $("error").hidden = false; }
  function pick(n) {
    wanted = n;
    $("subnet").value = String(n);
    if (data[n]) return show(data[n]);
    if (waiting[n]) return;
    waiting[n] = true;
    var s = document.createElement("script");
    s.src = "data/" + n + ".js";
    s.onerror = function () { delete waiting[n]; s.remove(); if (wanted === n) fail("The data of subnet " + n + " did not load. Check the connection and pick it again."); };
    document.body.appendChild(s);
  }
  subnetlintData = function (d) { data[d.netuid] = d; delete waiting[d.netuid]; if (wanted === d.netuid) show(d); };
  subnetlintIndex = function (x) {
    index = x;
    $("when").textContent = x.subnets.length + " subnets as they were on " + x.when;
    $("when2").textContent = x.when + ", block " + x.block;
    fill($("subnet"), x.subnets.map(function (s) {
      var o = el("option", "", s[0] + (s[1] ? "  " + s[1] : ""));
      o.value = s[0];
      return o;
    }));
    $("subnet").disabled = false;
    fill($("examples"), EXAMPLES.map(function (e) {
      var b = el("button", "", e.text + " (" + e.sn + ")");
      b.type = "button";
      b.onclick = function () { start(e.sn, e.rule, e.kappa); };
      return b;
    }));
    if (!fromAddress()) start(EXAMPLES[0].sn);
  };

  /* Without a choice of its own, a subnet opens with the other set of rules, so that there is something to compare. */
  function start(n, r, kappa, epochs) {
    state = { rule: r || "other", kappa: kappa === undefined ? null : kappa, epochs: epochs || 1, all: false, more: false };
    pick(n);
  }
  function known(n) { return index.subnets.some(function (s) { return s[0] === n; }); }
  function fromAddress() {
    var q = {};
    location.hash.slice(1).split("&").forEach(function (x) { var i = x.indexOf("="); if (i > 0) q[x.slice(0, i)] = x.slice(i + 1); });
    var n = Number(q.subnet), k = Number(q.kappa), e = Number(q.epochs);
    if (!known(n)) return false;
    start(n, RULES.hasOwnProperty(q.rules) ? q.rules : "today", q.kappa && k >= 0 && k <= 1 ? Math.round(k * 100) / 100 : null,
          e >= 1 && e <= 50 ? Math.round(e) : 1);
    return true;
  }
  function toAddress() {
    var h = "#subnet=" + now.netuid + "&rules=" + rule() + (state.kappa === null ? "" : "&kappa=" + state.kappa) + (state.epochs === 1 ? "" : "&epochs=" + state.epochs);
    try { history.replaceState(null, "", h); } catch (e) { /* some browsers refuse this for a file from disk */ }
  }

  /* ---- first card: what is wrong ---- */
  function pill(node, severity) { node.className = "pill " + severity; node.textContent = SEVERITY[severity]; return node; }
  function toFix(node, text) { node.textContent = ""; node.appendChild(el("b", "", "What to change: ")); node.appendChild(document.createTextNode(text)); return node; }
  function show(d) {
    now = d; subnet = Yuma.load(d); bases = {};
    d.raters.sort(function (a, b) { return subnet.stake[b] - subnet.stake[a] || a - b; });
    if (state.rule === "other") state.rule = other();
    if (state.rule === "null" && today() !== "null") state.rule = "today";
    if (state.kappa !== null && Yuma.toU16(state.kappa) === d.params.kappa) state.kappa = null;
    $("error").hidden = true;
    $("content").hidden = false;
    document.title = title(d) + ": what is wrong, and what a new setting would do";
    var first = d.findings[0];
    $("who").textContent = title(d);
    pill($("worst"), first.severity);
    if (first.severity !== "info") $("worst").textContent += first.severity === "high" ? " severity" : " severity at most";
    $("headline").textContent = first.head;
    $("numbers").textContent = first.numbers;
    toFix($("fix"), first.fix);
    flow(d);
    list(d);
    rules();
    calculate();
  }
  function flow(d) {
    $("flow").hidden = !d.flows;
    if (!d.flows) return;
    var total = d.pay.all, parts = FLOWS.filter(function (f) { return d.flows[f[0]] >= 0.0005 || USUAL[f[0]]; });
    $("flowcap").textContent = total >= 1 ? "Where this subnet's " + count(total) + " new tokens (alpha) a day go" : "Where this subnet's new tokens (alpha) would go. At this moment it was getting none.";
    [["flowbar", d.flows], ["flowusual", USUAL]].forEach(function (x) {
      fill($(x[0]), FLOWS.filter(function (f) { return x[1][f[0]] >= 0.0005; }).map(function (f) {
        var s = el("span", "f-" + f[0]);
        s.style.flex = x[1][f[0]] + " 1 0";
        return s;
      }));
    });
    fill($("flowlegend"), parts.map(function (f) {
      var li = el("li"), share = d.flows[f[0]];
      li.appendChild(el("i", "f-" + f[0]));
      li.appendChild(document.createTextNode(f[1] + " "));
      li.appendChild(el("b", "", rough(share)));
      if (USUAL[f[0]]) li.appendChild(el("small", "", " usually " + rough(USUAL[f[0]])));
      return li;
    }));
  }
  function list(d) {
    var rest = d.findings.slice(1), shown = state.more ? rest : rest.filter(function (f) { return f.severity !== "info"; }).slice(0, 3);
    $("morehead").textContent = rest.length ? "Also found (health score " + d.score + " of 100)" : "Nothing else found (health score " + d.score + " of 100)";
    fill($("findings"), shown.map(function (f) {
      var li = el("li");
      li.appendChild(pill(el("span"), f.severity));
      li.appendChild(el("b", "", f.head));
      li.appendChild(el("p", "", f.numbers));
      li.appendChild(toFix(el("p", "fix"), f.fix));
      return li;
    }));
    $("more").hidden = shown.length === rest.length && !state.more || rest.length <= 3 && state.more;
    $("more").textContent = state.more ? "Show fewer" : "Show " + (rest.length - shown.length) + " more";
  }

  /* ---- second card: controls ---- */
  function rules() {
    var ids = now.params.consensus_mode === "null" ? ["null", "yuma", "yuma3"] : ["yuma", "yuma3"];
    fill($("rules"), ids.map(function (id) {
      var l = el("label"), i = el("input"), s = el("span", "", RULES[id] + (id === today() ? " (today)" : ""));
      i.type = "radio"; i.name = "rules"; i.value = id; i.checked = id === rule();
      i.onchange = function () { state.rule = id; calculate(); };
      l.appendChild(i); l.appendChild(s);
      return l;
    }));
  }
  function controls() {
    var p = now.params, off = rule() === "null", value = state.kappa === null ? p.kappa / Yuma.U16 : state.kappa;
    Array.prototype.forEach.call($("rules").querySelectorAll("input"), function (i) { i.checked = i.value === rule(); });
    $("rulehint").textContent = { "null": "Null: one validator's votes decide, and validators are paid by stake.",
      yuma: "Yuma: votes above what the majority backs are cut. Validators build up their pay with the stake behind their votes.",
      yuma3: "Yuma3: the same majority vote, but each validator builds up its pay by itself, whatever its size." }[rule()] + " The owner can switch this.";
    $("kappa").value = value;
    $("kappa").disabled = off;
    $("kappaout").textContent = Math.round(100 * value) + "%" + (state.kappa === null ? " (today)" : "");
    $("kappahint").textContent = off ? "Has no effect under Null." : "A weight counts only as far as this much of the voting stake backs it. Only the network's root account can change it, not the owner.";
    var blocks = Yuma.nextEpochBlock(subnet) - subnet.block + (state.epochs - 1) * p.tempo;
    $("epochs").value = state.epochs;
    $("epochsout").textContent = state.epochs === 1 ? "the next payout" : state.epochs + " payouts";
    $("epochshint").textContent = "About " + duration(blocks) + " after the snapshot. Validators' pay adapts slowly, so the first and the later effect can differ.";
    Array.prototype.forEach.call($("examples").children, function (b, i) { b.setAttribute("aria-pressed", String(EXAMPLES[i].sn === now.netuid)); });
  }

  /* ---- the comparison ---- */
  function run(settings, epochs) {
    var o = {};
    settings.forEach(function (c) { o[c[0]] = c[1]; });
    return Yuma.run(Yuma.withSettings(subnet, o), epochs || state.epochs);
  }
  function total(a) { return Array.prototype.reduce.call(a, function (x, y) { return x + y; }, 0); }
  function moved(a, b) { var s = 0; for (var i = 0; i < a.length; i++) s += Math.abs(a[i] - b[i]); return s / 2; }
  function biggest(uids, a, b, sign) {
    var best = null;
    uids.forEach(function (u) { var x = sign * (b[u] - a[u]); if (x >= 0.00005 && (best === null || x > sign * (b[best] - a[best]))) best = u; });
    return best;
  }
  function sentence(kind, u, a, b, whose) {
    var ft = fromTo(a[u], b[u]);
    return kind + " " + u + (now.owner_uids.indexOf(u) >= 0 && kind === "Miner" ? " (the owner's, burned)" : "") + (b[u] > a[u] ? " goes up from " : " goes down from ") + ft[0] + " to " + ft[1] + whose + ".";
  }
  function answer(base, next, set, miners) {
    var when = state.epochs === 1 ? "in the next payout" : "after " + state.epochs + " payouts", vals = now.raters, big, who, more = [];
    if (!set.length) return ["These are today's settings.", "Move one of the controls to compare."];
    if (total(next.incentive) === 0 && total(base.incentive) > 0)
      return ["No vote would have enough backing: no miner would get anything " + when + ".",
              "The chain then pays validators by their stake alone. This calculation does not cover that, so it shows 0%."];
    var up = biggest(vals, base.dividends, next.dividends, 1), down = biggest(vals, base.dividends, next.dividends, -1);
    var mup = biggest(miners, base.incentive, next.incentive, 1), mdown = biggest(miners, base.incentive, next.incentive, -1);
    if (up === null && down === null && mup === null && mdown === null)
      return ["No difference " + when + ".", "Every validator and every miner would get the same share as with today's settings."];
    function size(u, a, b) { return u === null ? 0 : Math.abs(b[u] - a[u]); }
    var v1 = size(up, base.dividends, next.dividends) >= size(down, base.dividends, next.dividends) ? up : down, v2 = v1 === up ? down : up;
    var m1 = size(mup, base.incentive, next.incentive) >= size(mdown, base.incentive, next.incentive) ? mup : mdown, m2 = m1 === mup ? mdown : mup;
    var ofV = " of the validators' pay", ofM = now.pay.miners >= 1 ? " of the miners' pay" : " of the miners' score";
    function cap(u) { return u.charAt(0).toUpperCase() + u.slice(1); }
    if (size(m1, base.incentive, next.incentive) > size(v1, base.dividends, next.dividends)) {
      who = { what: "incentive", uid: m1 };
      big = sentence("Miner", m1, base.incentive, next.incentive, ofM);
      if (m2 !== null) more.push(sentence("Miner", m2, base.incentive, next.incentive, ""));
      more.push(v1 === null ? "Validators: no change." : sentence("Validator", v1, base.dividends, next.dividends, ofV));
    } else {
      who = { what: "dividends", uid: v1 };
      big = sentence("Validator", v1, base.dividends, next.dividends, ofV);
      if (v2 !== null) more.push(sentence("Validator", v2, base.dividends, next.dividends, ""));
      more.push(m1 === null ? "Miners: no change." : sentence("Miner", m1, base.incentive, next.incentive, ofM));
    }
    return [cap(when) + ": " + big, more.join(" "), who];
  }
  function rows(node, uids, a, b, note) {
    var shown = uids, rest = [];
    if (!state.all && uids.length > SHORT + 1) {       // the largest before, and whoever moves most
      var byMove = uids.slice().sort(function (x, y) { return Math.abs(b[y] - a[y]) - Math.abs(b[x] - a[x]) || uids.indexOf(x) - uids.indexOf(y); });
      var keep = uids.slice(0, 3);
      byMove.forEach(function (u) { if (keep.length < SHORT && keep.indexOf(u) < 0 && Math.abs(b[u] - a[u]) >= 0.00005) keep.push(u); });
      uids.forEach(function (u) { if (keep.length < SHORT && keep.indexOf(u) < 0) keep.push(u); });
      shown = uids.filter(function (u) { return keep.indexOf(u) >= 0; });
      rest = uids.filter(function (u) { return keep.indexOf(u) < 0; });
    }
    var items = shown.map(function (u) { return { name: "uid " + u, note: note(u), a: a[u], b: b[u] }; });
    if (rest.length) items.push({ name: rest.length + " others", note: "together", a: total(rest.map(function (u) { return a[u]; })), b: total(rest.map(function (u) { return b[u]; })) });
    var top = items.reduce(function (t, x) { return Math.max(t, x.a, x.b); }, 0) || 1;
    fill(node, items.map(function (x) {
      var same = exact(x.a) === exact(x.b), li = el("li", same ? "same" : ""), line = el("div", "line"), bars = el("div", "bars");
      var name = el("span", "", x.name + " ");
      name.appendChild(el("small", "", x.note));
      line.appendChild(name);
      line.appendChild(el("span", "val", same ? exact(x.b) : exact(x.a) + " → " + exact(x.b)));
      [["before", x.a], ["after", x.b]].forEach(function (y) { var i = el("div", "bar " + y[0]); i.style.width = 100 * y[1] / top + "%"; bars.appendChild(i); });
      li.appendChild(line); li.appendChild(bars);
      return li;
    }));
    return uids.length > SHORT + 1;
  }
  function calculate() {
    var set = changes(), base = bases[state.epochs] || (bases[state.epochs] = run([])), next = set.length ? run(set) : base;
    controls();
    var miners = [], u;
    for (u = 0; u < now.n; u++) if (base.incentive[u] > 0 || next.incentive[u] > 0) miners.push(u);
    miners.sort(function (x, y) { return base.incentive[y] - base.incentive[x] || next.incentive[y] - next.incentive[x] || x - y; });
    var text = answer(base, next, set, miners);
    $("answer").textContent = text[0];
    $("answer2").textContent = text[1];
    $("reset").hidden = !set.length;
    var held = total(now.raters.map(function (u) { return subnet.stake[u]; })) || 1;
    function pot(x, who) { return x >= 1 ? "Shares of about " + count(x) + " alpha a day" + who : "Shares of 0 alpha a day: they pay nothing"; }
    $("valpot").textContent = pot(now.pay.validators, ", for validators and their stakers");
    $("minpot").textContent = pot(now.pay.miners, ", for all miners");
    var many = rows($("validators"), now.raters, base.dividends, next.dividends, function (u) {
      return now.keys[u] + "… " + rough(subnet.stake[u] / held) + " of stake" + (next.active_stake[u] > 0 ? "" : subnet.stake[u] > 0 ? ", not voting" : "");
    });
    many = rows($("miners"), miners, base.incentive, next.incentive, function (u) {
      return now.keys[u] + "…" + (now.owner_uids.indexOf(u) >= 0 ? " owner's uid: burned" : "");
    }) || many;
    $("all").hidden = !many;
    $("all").textContent = state.all ? "Show fewer" : "Show all " + now.raters.length + " validators and " + miners.length + " miners";
    var at = " --netuid " + now.netuid + " --block " + now.block, uvx = "uvx --from " + REPO + " subnetlint ";
    $("cmdscan").textContent = uvx + "scan" + at;
    $("cmdlabel").textContent = set.length ? "What your change would do" : "What the next payouts bring with today's settings";
    $("cmdforecast").textContent = uvx + "forecast" + at + set.map(function (c) { return " --set " + c[0] + "=" + c[2]; }).join("") + (state.epochs > 1 ? " --epochs " + state.epochs : "");
    toAddress();
    clearTimeout(timer);
    $("answer3").textContent = "";
    if (set.length && text[2] && state.epochs < FAR) timer = setTimeout(function () { later(set, text[2]); }, 250);
  }
  /* The first payout after a switch can differ a lot from the lasting effect, so say what the headline's uid gets later on. */
  function later(set, who) {
    var a = (bases[FAR] || (bases[FAR] = run([], FAR)))[who.what][who.uid], b = run(set, FAR)[who.what][who.uid];
    var blocks = Yuma.nextEpochBlock(subnet) - subnet.block + (FAR - 1) * now.params.tempo;
    var same = Math.abs(a - b) < 0.005, ft = fromTo(a, b);
    $("answer3").textContent = "After " + FAR + " payouts (" + duration(blocks) + "): " + (same ? "back to about the same, " + exact(b) + " instead of " + exact(a) + "." :
      ft[1] + " instead of " + ft[0] + ", so the difference lasts.");
  }
  function soon() {                                  // at most one calculation per frame while a slider moves
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; calculate(); });
  }

  $("subnet").onchange = function () { start(Number(this.value)); };
  $("kappa").oninput = function () { var k = Number(this.value); state.kappa = Yuma.toU16(k) === now.params.kappa ? null : k; soon(); };
  $("epochs").oninput = function () { state.epochs = Number(this.value); soon(); };
  $("reset").onclick = function () { state.rule = "today"; state.kappa = null; calculate(); };
  $("all").onclick = function () { state.all = !state.all; calculate(); };
  $("jump").onclick = function (e) { e.preventDefault(); $("whatif").scrollIntoView(); };   // the address holds the subnet, not a place
  $("more").onclick = function () { state.more = !state.more; list(now); };
  window.addEventListener("hashchange", function () { if (index) fromAddress(); });
  Array.prototype.forEach.call(document.querySelectorAll("[data-copy]"), function (b) {
    b.onclick = function () {
      var code = $(b.getAttribute("data-copy")), range = document.createRange();
      function done(ok) { b.textContent = ok ? "Copied" : "Selected"; setTimeout(function () { b.textContent = "Copy"; }, 1500); }
      range.selectNodeContents(code);
      getSelection().removeAllRanges(); getSelection().addRange(range);
      if (navigator.clipboard) navigator.clipboard.writeText(code.textContent).then(function () { done(true); }, function () { done(false); });
      else done(false);
    };
  });
})();
