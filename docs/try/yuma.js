/* One consensus epoch in the browser: a port of the part of src/subnetlint/sim/epoch.py that this page needs.
 *
 * Yuma (classic), Yuma3 with and without liquid alpha, Null consensus, and subnets with several mechanisms. The order of the
 * operations is the one of the Python code, so that both round alike. tests/test_web.py runs both on every subnet of the page
 * and compares every uid. Only uids that vote or hold bonds have a row; the Python code has rows of zeros for the others.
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
    function perUid(x) { var a = zeros(n); Object.keys(x).forEach(function (u) { a[u] = x[u]; }); return a; }
    function perRow(x, unit) {
      return rows.map(function (u) {
        var a = zeros(n), r = x[u];
        if (r) r[0].forEach(function (j, k) { a[j] = r[1][k] / unit; });
        return a;
      });
    }
    var permit = new Uint8Array(n);
    d.permit.forEach(function (u) { permit[u] = 1; });
    return {
      n: n, rows: rows, block: d.block, lastEpoch: d.last_epoch, pendingEpoch: d.pending_epoch, owner: d.owner_uid, params: d.params,
      stake: perUid(d.stake), permit: permit, registeredAt: d.registered_at, split: d.split,
      mechanisms: d.mechanisms.map(function (x) {
        return { weights: perRow(x.weights, 1e8), bonds: perRow(x.bonds, 1), lastUpdate: rows.map(function (u) { return x.last_update[u]; }),
                 consensus: perUid(x.consensus) };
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

  /* The arithmetic core. stake: per row, sums to 1; weights: rows sum to 1 or 0; bonds: 0..65535. */
  function consensusStep(weights, stake, bonds, p, previous, n) {
    var voting = [], i, j, R = weights.length;
    for (i = 0; i < R; i++) if (stake[i] > 0) voting.push(i);
    var consensus = voting.length ? weightedMedian(share(voting.map(function (i) { return stake[i]; })),
      voting.map(function (i) { return weights[i]; }), p.kappa / U16, n) : zeros(n);
    var clipped = cells(weights, n, function (x, i, j) { return Math.min(x, consensus[j]); });
    var raw = zeros(n);
    for (i = 0; i < R; i++) for (j = 0; j < n; j++) raw[j] += stake[i] * clipped[i][j];
    var incentive = share(raw), penalty = p.bonds_penalty / U16, alpha = 1 - p.bonds_moving_avg / 1e6;
    var wb = cells(weights, n, function (x, i, j) { return x + penalty * (clipped[i][j] - x); });
    var now, pay = zeros(R), part;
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
    return { consensus: consensus, incentive: incentive, dividends: share(pay), validator_trust: clipped.map(sum),
             bonds: cells(now, n, function (x) { return Math.floor(x * U16 + 1e-6); }) };
  }

  /* Rows that voted within one epoch (or one rate limit, if that is longer) before the last epoch, or since. */
  function regularVoters(s, m) {
    var p = s.params, rhythm = Math.min(Math.max(p.tempo, p.weights_rate_limit), p.activity_cutoff);
    return m.lastUpdate.map(function (b) { return s.lastEpoch ? b + rhythm >= s.lastEpoch : false; });
  }

  /* Weights an epoch looks at: not on oneself (the owner may), not on uids that registered after the vote. */
  function usableWeights(s, m) {
    return cells(m.weights, s.n, function (x, i, j) {
      return (j === s.rows[i] && j !== s.owner) || m.lastUpdate[i] <= s.registeredAt[j] ? 0 : x;
    });
  }

  /* One mechanism's epoch, with every result per uid. Validators that vote every epoch are assumed to do so again. */
  function runMechanism(s, m, block) {
    var p = s.params, n = s.n, rows = s.rows, W = usableWeights(s, m), i, r;
    function perUid(a) { var out = zeros(n); rows.forEach(function (u, i) { out[u] = a[i]; }); return out; }
    if (p.consensus_mode === "null") {
      var first = 0;
      for (i = 1; i < n; i++) if (s.stake[i] > s.stake[first]) first = i;
      var row = W[rows.indexOf(first)], stake = share(s.stake);
      return { consensus: zeros(n), incentive: row.some(function (x) { return x !== 0; }) ? share(row) : zeros(n).fill(1 / n), dividends: stake,
               validator_trust: zeros(n), active_stake: stake, bonds: m.bonds };
    }
    var regular = regularVoters(s, m);
    var active = share(rows.map(function (u, i) {
      var silent = m.lastUpdate[i] + p.activity_cutoff < block && !regular[i], counts = s.permit[u] || u === s.owner;
      var enough = u === s.owner || s.stake[u] >= (p.stake_threshold || 0);
      return counts && enough && !silent ? s.stake[u] : 0;
    }));
    var totals = W.map(sum);
    W = cells(W, n, function (x, i) { return !s.permit[rows[i]] && rows[i] !== s.owner ? 0 : totals[i] > 0 ? x / totals[i] : x; });
    var bonds = !s.lastEpoch ? m.bonds : cells(m.bonds, n, function (x, i, j) { return s.registeredAt[j] >= s.lastEpoch + 1 ? 0 : x; });
    r = consensusStep(W, active, bonds, p, m.consensus, n);
    return { consensus: r.consensus, incentive: r.incentive, dividends: perUid(r.dividends), validator_trust: perUid(r.validator_trust),
             active_stake: perUid(active), bonds: r.bonds };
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
        return { weights: m.weights, bonds: parts[k].bonds, consensus: parts[k].consensus,
                 lastUpdate: m.lastUpdate.map(function (b, i) { return regular[i] ? Math.min(b + passed, block) : b; }) };
      }) });
    }
    var out = parts.length > 1 ? blend(parts, s.split) : Object.assign({}, parts[0]);
    out.bonds = parts.map(function (r) { return r.bonds; });
    return out;
  }

  /* 0.6 -> 39321, a share the way the command line stores it */
  function toU16(x) { return Math.floor(x * U16); }

  return { load: load, run: run, withSettings: withSettings, nextEpochBlock: nextEpochBlock, toU16: toU16, U16: U16 };
})();

if (typeof module !== "undefined") module.exports = Yuma;
