import assert from "node:assert/strict";
import test from "node:test";
import {assignment, correct, csv, key, readTrial, summarize} from "../src/trialRecords.ts";

function pair(id, manualTime, assistedTime) {
  return {protocol: "qiyu-pair-1", id: String(id).padStart(32, "0"), group: "volunteer", rounds:[
    {sample:"creek",mode:"manual",elapsedMs:manualTime,answers:["5月9日","5月19日","4人"],interrupted:false},
    {sample:"bamboo",mode:"assisted",elapsedMs:assistedTime,answers:[...key.bamboo],interrupted:false},
  ]};
}
test("four allocations counterbalance order and task", () => {
  const starts = new Set();
  for (let draw = 0; draw < 256; draw++) {
    const [a,b] = assignment(draw);
    assert.notEqual(a.mode, b.mode);
    assert.notEqual(a.sample, b.sample);
    starts.add(a.mode + a.sample);
  }
  assert.equal(starts.size, 4);
});
test("paired time savings use median of differences and independent keys", () => {
  const rows = [pair(1,20000,10000),pair(2,26000,27000),pair(3,100000,19000)];
  const stats = summarize(rows);
  assert.equal(correct(rows[0].rounds[0]),2);
  assert.equal(stats.manual.score,6);
  assert.equal(stats.assisted.score,9);
  assert.equal(stats.manual.medianMs,26000);
  assert.equal(stats.assisted.medianMs,19000);
  assert.equal(stats.medianSavedMs,10000);
  assert.equal(stats.gain,1/3);
  assert.equal(stats.firstManual,3);
  assert.match(csv(stats),/配对节省时间中位数\(秒\),10.00/);
  assert.equal(summarize(rows.slice(0,2)).medianSavedMs,4500);
});
test("self tests, interruptions, duplicate and conflicting records stay out", () => {
  const a=pair(1,2000,1100), b=pair(2,2000,1050), c=pair(3,4000,3000);
  b.group="practice";c.rounds[1].interrupted=true;
  const stats = summarize([a,a,b,c,null,{}]);
  assert.deepEqual([stats.count,stats.duplicate,stats.practice,stats.interrupted,stats.invalid],[1,1,1,1,2]);
  const changed=pair(1,1500,1300);
  const no=summarize([a,changed,a]);
  assert.equal(no.count,0);
  assert.equal(no.conflicts,1);
  assert.equal(no.medianSavedMs,null);
  assert.equal(no.gain,null);
});
test("reject other formats, extra personal fields, incomplete or out-of-range answers", () => {
  for (const edit of [x=>x.name="private",x=>x.rounds[1].elapsedMs=-1,x=>x.rounds[0].answers.pop(),
    x=>x.rounds[1].mode="manual",x=>x.rounds[0].answers[0]="other",x=>x.protocol="unknown",
    x=>x.rounds[0].extra=true, x=>x.rounds[0].interrupted=0, x=>x.rounds[0].sample="bamboo"]) {
    const item=pair(1,1000,2000);
    edit(item);
    assert.equal(readTrial(item),null);
  }
  assert.equal(summarize([]).manual.accuracy,null);
});
