import type { AgendaItem } from "./Agenda";

const crlf = "\r\n";
const encoder = new TextEncoder();

function escapeText(value: string) {
  return value.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, "")
    .replace(/[\\,;]/g, "\\$&").replace(/\r\n?|\n/g, "\\n");
}

function fold(line: string) {
  // RFC 5545 counts UTF-8 octets, including the space starting a continuation.
  if (encoder.encode(line).length <= 75) return line;
  let result = "", used = 0;
  for (const character of line) {
    const width = encoder.encode(character).length;
    if (used + width > 75) {
      result += crlf + " ";
      used = 1;
    }
    result += character;
    used += width;
  }
  return result;
}

function utc(date: Date) {
  return date.toISOString().slice(0, 19).replace(/[-:]/g, "") + "Z";
}

export function calendarText(items: AgendaItem[], now = new Date()): string {
  if (!items.length) throw new Error("本周还没有日程。");
  const stamp = utc(now);
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Qiyu//Agenda//ZH"];
  for (const item of items) {
    // The API returns Beijing wall times without an offset, regardless of browser locale.
    lines.push(
      "BEGIN:VEVENT",
      "UID:" + encodeURIComponent(item.id) + "@qiyu.local",
      "SEQUENCE:" + item.version,
      "DTSTAMP:" + stamp,
      "DTSTART:" + utc(new Date(item.start + "+08:00")),
      "DTEND:" + utc(new Date(item.end + "+08:00")),
      "CLASS:PRIVATE",
      "SUMMARY:" + escapeText((item.done ? "已完成 · " : "") + item.title),
    );
    if (item.deadline) {
      lines.push("DESCRIPTION:截止时间 " + escapeText(item.deadline.replace("T", " ")) + "（北京时间）");
    }
    lines.push("END:VEVENT");
  }
  lines.push("END:VCALENDAR");
  return lines.map(fold).join(crlf) + crlf;
}
