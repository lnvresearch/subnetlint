/* One consensus epoch in the browser: a port of the part of src/subnetlint/sim/epoch.py that this page needs.
 *
 * Yuma (classic), Yuma3 with and without liquid alpha, Null consensus, and subnets with several mechanisms. The order of the
 * operations is the one of the Python code, so that both round alike. tests/test_web.py runs both on every subnet of the page
 * and compares every uid. Only uids that vote or hold bonds have a row, and only uids that somebody votes for or holds bonds of
 * have a column; the Python code has zeros for the others. withMinersShare is split_with_miners in src/subnetlint/forecast.py.
 */
"use strict";

var Yuma = (function () {
  var U16 = 65535;

  function zeros(n) { return new Float64Array(n); }
  function sum(a) { var s = 0; for (var i = 0; i < a.length; i++) s += a[i]; return s; }
  function share(a) {
    var s = sum(a), out = zeros(a.length);
    if (s > 0) for (var i = 0; i < a.length; i++) out[i] = a[i] / s;
    return out;
  }
  function clip(x, lo, hi) { return Math.min(Math.max(x, lo), hi); }
  function columnSums(m, n) {
    var s = zeros(n);
    m.forEach(function (row) { for (var j = 0; j < n; j++) s[j] += row[j]; });
    return s;
  }
  /* fn(value, row, column) for every cell, as a new table */
  function cells(m, n, fn) {
    return m.map(function (row, i) { var out = zeros(n); for (var j = 0; j < n; j++) out[j] = fn(row[j], i, j); return out; });
  }
  function normalizeColumns(m, n) {
    var s = columnSums(m, n);
    return cells(m, n, function (x, i, j) { return s[j] > 0 ? x / s[j] : x; });
  }

  /* A data file of the page, as arrays. Weights are whole numbers there, in units of 1e-8. */
  function load(d) {
    var n = d.n, rows = Object.keys(d.mechanisms[0].last_update).map(Number).sort(function (a, b) { return a - b; });
    var cols = [], place = {};
    function use(j) { if (!(j in place)) { place[j] = 1; cols.push(Number(j)); } }
    d.mechanisms.forEach(function (x) {
      [x.weights, x.bonds].forEach(function (t) { Object.keys(t).forEach(function (u) { t[u][0].forEach(use); }); });
      Object.keys(x.consensus).forEach(use);
    });
    cols.sort(function (a, b) { return a - b; });
    cols.forEach(function (j, k) { place[j] = k; });
    function perUid(x) { var a = zeros(n); Object.keys(x).forEach(function (u) { a[u] = x[u]; }); return a; }
    function perRow(x, unit) {
      return rows.map(function (u) {
        var a = zeros(cols.length), r = x[u];
        if (r) r[0].forEach(function (j, k) { a[place[j]] = r[1][k] / unit; });
        return a;
      });
    }
    var permit = new Uint8Array(n);
    d.permit.forEach(function (u) { permit[u] = 1; });
    return {
      n: n, rows: rows, cols: cols, block: d.block, lastEpoch: d.last_epoch, pendingEpoch: d.pending_epoch, owner: d.owner_uid, params: d.params,
      stake: perUid(d.stake), permit: permit, registeredAt: cols.map(function (j) { return d.registered_at[j]; }), split: d.split,
      mechanisms: d.mechanisms.map(function (x) {
        return { weights: perRow(x.weights, 1e8), bonds: perRow(x.bonds, 1), lastUpdate: rows.map(function (u) { return x.last_update[u]; }),
                 consensus: cols.map(function (j) { return x.consensus[j] || 0; }) };
      })
    };
  }

  function withSettings(s, settings) { return Object.assign({}, s, { params: Object.assign({}, s.params, settings) }); }

  function nextEpochBlock(s) {
    var due = (s.lastEpoch || s.block) + s.params.tempo;
    return Math.max(s.block + 1, s.pendingEpoch ? Math.min(due, s.pendingEpoch) : due);
  }

  /* Per column: the smallest weight w such that validators above w hold less than kappa of the stake. */
  function weightedMedian(stake, weights, kappa, n) {
    var out = zeros(n), need = (1 - kappa) + 1e-9, k = weights.length;
    for (var j = 0; j < n; j++) {
      var order = [], any = false, i;
      for (i = 0; i < k; i++) if (weights[i][j] > 0) any = true;
      if (!any) continue;
      for (i = 0; i < k; i++) order.push(i);
      order.sort(function (a, b) { return weights[a][j] - weights[b][j] || a - b; });
      var held = 0, pos = k - 1;
      for (i = 0; i < k; i++) { held += stake[order[i]]; if (held > need) { pos = i; break; } }
      out[j] = weights[order[pos]][j];
    }
    return out;
  }

  function liquidAlpha(p, consensus, w, bond) {
    var lo = p.alpha_low / U16, hi = p.alpha_high / U16;
    var diff = w >= bond ? clip(w - consensus, 0, 1) : clip(bond - w, 0, 1);
    var sig = 1 / (1 + Math.exp(clip(-p.alpha_steepness / 100 * (diff - 0.5), -20, 20)));
    return clip(lo + sig * (hi - lo), lo, hi);
  }

  function equal(a, b) { for (var i = 0; i < a.length; i++) if (a[i] !== b[i]) return false; return a.length === b.length; }

  /* What the votes alone decide: the same in every epoch until somebody drops out or a new uid starts to count. */
  function count(weights, stake, p, n) {
    var voting = [], i, j, R = weights.length;
    for (i = 0; i < R; i++) if (stake[i] > 0) voting.push(i);
    var consensus = voting.length ? weightedMedian(share(voting.map(function (i) { return stake[i]; })),
      voting.map(function (i) { return weights[i]; }), p.kappa / U16, n) : zeros(n);
    var clipped = cells(weights, n, function (x, i, j) { return Math.min(x, consensus[j]); });
    var raw = zeros(n);
    for (i = 0; i < R; i++) for (j = 0; j < n; j++) raw[j] += stake[i] * clipped[i][j];
    var penalty = p.bonds_penalty / U16;
    return { weights: weights, stake: stake, consensus: consensus, incentive: share(raw), trust: clipped.map(sum),
             wb: cells(weights, n, function (x, i, j) { return x + penalty * (clipped[i][j] - x); }) };
  }

  /* Bonds and dividends. votes: from count(); bonds: 0..65535. */
  function consensusStep(votes, bonds, p, previous, n) {
    var stake = votes.stake, consensus = votes.consensus, incentive = votes.incentive, wb = votes.wb, i, j, R = wb.length;
    var alpha = 1 - p.bonds_moving_avg / 1e6, now, pay = zeros(R), part;
    if (p.yuma3) {
      var ref = consensus;
      if (p.liquid_alpha && (p.liquid_alpha_mode === "previous" || (p.liquid_alpha_mode === "auto" && p.bonds_penalty === U16))) ref = previous;
      var liquid = p.liquid_alpha && ref.some(function (x) { return x !== 0; });
      now = cells(wb, n, function (x, i, j) {
        var old = bonds[i][j] / U16;
        if (!liquid) return alpha * x + (1 - alpha) * old;
        if (!(x > 0)) return 0;
        var a = liquidAlpha(p, ref[j], x, old);
        return Math.min((1 - a) * old + a * x, 1);
      });
      part = normalizeColumns(now, n);
      for (i = 0; i < R; i++) { for (j = 0; j < n; j++) pay[i] += part[i][j] * incentive[j]; pay[i] *= stake[i]; }
    } else {
      var delta = normalizeColumns(cells(wb, n, function (x, i) { return x * stake[i]; }), n);
      var before = normalizeColumns(bonds, n);
      now = normalizeColumns(cells(delta, n, function (x, i, j) { return alpha * x + (1 - alpha) * before[i][j]; }), n);
      for (i = 0; i < R; i++) for (j = 0; j < n; j++) pay[i] += now[i][j] * incentive[j];
      var top = zeros(n);
      now.forEach(function (row) { for (j = 0; j < n; j++) if (row[j] > top[j]) top[j] = row[j]; });
      now = cells(now, n, function (x, i, j) { return top[j] > 0 ? x / top[j] : x; });
    }
    return { consensus: consensus, incentive: incentive, dividends: share(pay), validator_trust: votes.trust,
             bonds: cells(now, n, function (x) { return Math.floor(x * U16 + 1e-6); }) };
  }

  /* Rows that voted within three epochs (or rate limits, if those are longer) before the last epoch, or since. */
  function regularVoters(s, m) {
    var p = s.params, rhythm = Math.min(3 * Math.max(p.tempo, p.weights_rate_limit), p.activity_cutoff);
    return m.lastUpdate.map(function (b) { return s.lastEpoch ? b + rhythm >= s.lastEpoch : false; });
  }

  /* Weights an epoch looks at: not on oneself (the owner may), not on uids that registered after the vote. */
  function usableWeights(s, m) {
    return cells(m.weights, s.cols.length, function (x, i, j) {
      return (s.cols[j] === s.rows[i] && s.cols[j] !== s.owner) || m.lastUpdate[i] <= s.registeredAt[j] ? 0 : x;
    });
  }

  /* One mechanism's epoch, with every result per uid. Validators that vote every epoch are assumed to do so again. */
  function runMechanism(s, m, block) {
    var p = s.params, n = s.n, c = s.cols.length, rows = s.rows, W = usableWeights(s, m), i, r;
    function perUid(a, uids) { var out = zeros(n); uids.forEach(function (u, i) { out[u] = a[i]; }); return out; }
    if (p.consensus_mode === "null") {
      var first = 0;
      for (i = 1; i < n; i++) if (s.stake[i] > s.stake[first]) first = i;
      var row = W[rows.indexOf(first)], stake = share(s.stake);
      return { consensus: zeros(n), incentive: row.some(function (x) { return x !== 0; }) ? perUid(share(row), s.cols) : zeros(n).fill(1 / n),
               dividends: stake, validator_trust: zeros(n), active_stake: stake, bonds: m.bonds, next: zeros(c) };
    }
    var regular = regularVoters(s, m);
    var active = share(rows.map(function (u, i) {
      var silent = m.lastUpdate[i] + p.activity_cutoff < block && !regular[i], counts = s.permit[u] || u === s.owner;
      var enough = u === s.owner || s.stake[u] >= (p.stake_threshold || 0);
      return counts && enough && !silent ? s.stake[u] : 0;
    }));
    var totals = W.map(sum);
    W = cells(W, c, function (x, i) { return !s.permit[rows[i]] && rows[i] !== s.owner ? 0 : totals[i] > 0 ? x / totals[i] : x; });
    var bonds = !s.lastEpoch ? m.bonds : cells(m.bonds, c, function (x, i, j) { return s.registeredAt[j] >= s.lastEpoch + 1 ? 0 : x; });
    var votes = m.votes;
    if (!votes || !equal(votes.stake, active) || !W.every(function (row, i) { return equal(row, votes.weights[i]); })) votes = count(W, active, p, c);
    r = consensusStep(votes, bonds, p, m.consensus, c);
    return { consensus: perUid(r.consensus, s.cols), incentive: perUid(r.incentive, s.cols), dividends: perUid(r.dividends, rows),
             validator_trust: perUid(r.validator_trust, rows), active_stake: perUid(active, rows), bonds: r.bonds, next: r.consensus, votes: votes };
  }

  /* Several mechanisms: stored u16 values, weighted, rounded down after every addition, like the runtime. */
  function blend(parts, split) {
    function mix(name) {
      var acc = zeros(parts[0][name].length);
      parts.forEach(function (r, k) {
        var w = split[k], slack = k && w < 1 ? -1e-6 : 1e-6;
        acc = acc.map(function (a, u) { return Math.floor(Math.max(0, a + Math.floor(r[name][u] * U16 + 1e-6) * w + slack)); });
      });
      return acc.map(function (a) { return a / U16; });
    }
    function add(name) {
      var acc = zeros(parts[0][name].length);
      parts.forEach(function (r, k) { acc = acc.map(function (a, u) { return a + split[k] * r[name][u]; }); });
      return acc;
    }
    return { consensus: mix("consensus"), incentive: add("incentive"), dividends: mix("dividends"), validator_trust: mix("validator_trust"),
             active_stake: add("active_stake") };
  }

  /* The last of `epochs` epochs in a row, everybody repeating the present votes in the present rhythm. */
  function run(s, epochs) {
    var parts;
    for (var e = 0; e < epochs; e++) {
      var block = nextEpochBlock(s), passed = block - (s.lastEpoch || s.block);
      parts = s.mechanisms.map(function (m) { return runMechanism(s, m, block); });
      s = Object.assign({}, s, { lastEpoch: block, pendingEpoch: null, block: block, mechanisms: s.mechanisms.map(function (m, k) {
        var regular = regularVoters(s, m);
        return { weights: m.weights, bonds: parts[k].bonds, consensus: parts[k].next, votes: parts[k].votes,
                 lastUpdate: m.lastUpdate.map(function (b, i) { return regular[i] ? Math.min(b + passed, block) : b; }) };
      }) });
    }
    var out = parts.length > 1 ? blend(parts, s.split) : Object.assign({}, parts[0]);
    out.bonds = parts.map(function (r) { return r.bonds; });
    out.mechanisms = parts;
    return out;
  }

  /* The owner's split (burned, recycled, owner, validators, miners) with another part for the miners. What they gain comes out of the
   * burned part first, then the recycled part, then the validators' and the owner's in proportion. What they lose is burned. */
  function withMinersShare(split, share) {
    var burn = split[0], recycle = split[1], owner = split[2], vals = split[3], gain = share - split[4], part;
    if (gain <= 0) return [burn - gain, recycle, owner, vals, share];
    part = Math.min(gain, burn); burn -= part; gain -= part;
    part = Math.min(gain, recycle); recycle -= part; gain -= part;
    if (gain > 0) { var left = owner + vals > 0 ? Math.max(0, 1 - gain / (owner + vals)) : 0; owner *= left; vals *= left; }
    return [burn, recycle, owner, vals, share];
  }

  /* What is left in the end of a difference made at first. Both as parts of the same amount, so that the words mean the same thing. */
  function whatRemains(first, last) {
    var f = Math.abs(first), l = Math.abs(last);
    return l < 0.005 ? "over" : last * first < 0 ? "turned" : l < f / 3 ? "little" : l < 0.8 * f ? "part" : "all";
  }

  /* 0.6 -> 39321, a share the way the command line stores it */
  function toU16(x) { return Math.floor(x * U16); }

  return { load: load, run: run, withSettings: withSettings, nextEpochBlock: nextEpochBlock, withMinersShare: withMinersShare, whatRemains: whatRemains, toU16: toU16, U16: U16 };
})();

if (typeof module !== "undefined") module.exports = Yuma;
