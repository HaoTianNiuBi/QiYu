import assert from "node:assert/strict";
import test from "node:test";
import { scenario } from "../src/contestScenario.ts";

const card = {
  id: "a", title: "星帆杯", venue: "onsite_only", timing: "weekday_only", state: "ok",
  checks: [{field: "year", state: "ok", years: [2], rule: "限大二"},
    {field: "team", low: 2, high: 3, rule: "2–3人", state: "ok"}],
};
const base = {team: 3, year: 2};
const check = (next, start = base, row = card) => scenario([row], start, next).rows[0];

test("soft constraints change one at a time, reset is exact and nonmutating", () => {
  const active = {...base, venue: "online_only", timing: "weekend_only"};
  const first = check({...base, timing: "weekend_only"}, active);
  assert.equal(first.state, "blocked");
  assert.equal(first.affected, false);
  assert.match(first.checks.at(-1).label, /工作日/);
  const next = check(base, active);
  assert.equal(next.state, "ok");
  assert.match(next.explanation, /偏好不符 → 已核条件相符.*线下.*工作日/);
  assert.equal(check(active, active).affected, false);
  assert.equal(card.checks.length, 2);
});

test("expired and incomplete evidence cannot be waived", () => {
  const strict = {...base, venue: "online_only"};
  for (const [state, label] of [["no", "报名已截止"], ["unknown", "证书待核实"]]) {
    const gated = {...card, checks: [...card.checks, {state, label}]};
    assert.equal(check(base, strict, gated).state, state);
  }
  assert.equal(check(strict, base, {...card, venue: "unknown"}).state, "unknown");
  assert.equal(check(strict, base, {...card, venue: "both"}).state, "ok");
});

test("grade and team simulations re-evaluate numeric rules only", () => {
  assert.match(check({...base, team: 4}).explanation, /不符合.*2–3人/);
  assert.equal(check({...base, team: 1}).state, "no");
  assert.equal(check({...base, team: 2}).state, "ok");
  assert.equal(check({...base, year: 1}).state, "no");
  assert.equal(check({...base, year: null}).state, "unknown");
  assert.equal(check({...base, team: null}).state, "unknown");
  assert.equal(check({...base, team: 5, timing: "weekend_only"}).state, "no");
});

test("only affected options move and the original order is recoverable", () => {
  const rows = [card, {...card, id: "b", venue: "online_only"}];
  const changed = scenario(rows, base, {...base, venue: "online_only"});
  assert.equal(changed.affected, 1);
  assert.deepEqual(changed.rows.map(x => x.id), ["b", "a"]);
  assert.deepEqual(scenario(rows, base, base).rows.map(x => x.id), ["a", "b"]);
});
