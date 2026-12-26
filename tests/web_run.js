/* Runs the page's calculation outside a browser for tests/test_web.py: jobs in on stdin, one JSON line per result out. */
"use strict";
const fs = require("fs"), path = require("path");
const Yuma = require(path.join(__dirname, "..", "docs", "try", "yuma.js"));

const loaded = {};
for (const job of JSON.parse(fs.readFileSync(0, "utf8"))) {
  if (job.remains) { fs.writeSync(1, JSON.stringify(job.remains.map((x) => Yuma.whatRemains(x[0], x[1]))) + "\n"); continue; }
  if (!loaded[job.file]) global.subnetlintData = (d) => { loaded[job.file] = Yuma.load(d); }, (0, eval)(fs.readFileSync(job.file, "ascii"));
  const r = Yuma.run(Yuma.withSettings(loaded[job.file], job.settings), job.epochs);
  const out = { rows: loaded[job.file].rows, cols: loaded[job.file].cols, bonds: r.bonds.map((m) => m.map((row) => Array.from(row))) };
  for (const k of ["incentive", "dividends", "validator_trust", "consensus", "active_stake"]) out[k] = Array.from(r[k]);
  if (job.miners !== undefined) out.split = Yuma.withMinersShare(job.split, job.miners);
  fs.writeSync(1, JSON.stringify(out) + "\n");
}
