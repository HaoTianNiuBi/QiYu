// Run with Node 22.18+ using node --test scripts/test-calendar.mjs.
import assert from "node:assert/strict";
import test from "node:test";
import { calendarText } from "../src/calendar.ts";

const now = new Date("2026-12-25T15:03:10.900Z");
const first = {
  id: "spring", version: 1, done: false, title: "报名",
  start: "2027-01-01T00:10", end: "2027-01-01T00:55", deadline: null,
};

test("Beijing wall times convert to UTC across year boundaries", () => {
  const text = calendarText([first], now);
  assert.match(text, /^BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:/);
  assert.match(text, /END:VEVENT\r\nEND:VCALENDAR\r\n$/);
  assert.ok(text.includes("DTSTAMP:20261225T150310Z\r\n"));
  assert.ok(text.includes("DTSTART:20261231T161000Z\r\nDTEND:20261231T165500Z\r\n"));
  assert.ok(!text.includes("DESCRIPTION:"));
  assert.throws(() => calendarText([]), /本周还没有日程/);
});

test("export includes completed events and deadlines, with stable UIDs but no unrelated data", () => {
  const second = {
    ...first, id: "winter", done: true, version: 7, title: "提交作品",
    start: "2027-01-02T09:00", end: "2027-01-02T11:30", deadline: "2027-01-05T17:00",
    owner: "private-owner", source: "private-notice",
  };
  const text = calendarText([first, second], now);
  const revised = calendarText([{ ...first, title: "报名调整", version: 2 }]);
  assert.ok(revised.includes("UID:spring@qiyu.local\r\nSEQUENCE:2\r\n"));
  assert.ok(text.includes("UID:spring@qiyu.local\r\nSEQUENCE:1\r\n"));
  assert.ok(text.includes("UID:winter@qiyu.local\r\nSEQUENCE:7\r\n"));
  assert.equal(text.match(/BEGIN:VEVENT/g)?.length, 2);
  assert.equal(text.match(/CLASS:PRIVATE/g)?.length, 2);
  assert.ok(text.includes("SUMMARY:已完成 · 提交作品\r\n"));
  assert.ok(text.includes("DESCRIPTION:截止时间 2027-01-05 17:00（北京时间）\r\n"));
  assert.doesNotMatch(text, /private-owner|private-notice|VALARM|STATUS:COMPLETED/);
});

test("long titles retain UTF-8 characters, escaped text, and literal newlines after unfolding", () => {
  const long = "青禾🌱".repeat(17);
  const title = long + ":A,B;C\\D\r\nBEGIN:VALARM\n测试\r结束\0";
  const text = calendarText([{ ...first, title }], now);
  assert.ok(text.includes("\r\n "));
  assert.doesNotMatch(text, /(?<!\r)\n|\r(?!\n)|\r\nBEGIN:VALARM/);
  for (const line of text.split("\r\n")) assert.ok(Buffer.byteLength(line) <= 75);
  const unfolded = Buffer.from(text).toString("utf8").replaceAll("\r\n ", "");
  assert.ok(unfolded.includes("SUMMARY:" + long + ":A\\,B\\;C\\\\D\\nBEGIN:VALARM\\n测试\\n结束\r\n"));
});
