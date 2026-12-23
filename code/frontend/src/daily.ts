import { useEffect, useRef, useState } from "react";
import { register, request } from "./api";
import type { Library } from "./store";
import type { AgendaItem } from "./Agenda";

export type BriefItem = {
  key: string; kind: "deadline" | "reminder" | "followup" | "tracker" | "decision" | "capsule";
  id: string; title: string; label: string; detail: string; deadline?: string; dueDay?: string; version?: number;
};
export type WatchSummary = {
  id: string; title: string; intervalHours: 0 | 6 | 24; checkedAt: number; version: number; unread: boolean; error: string;
};
type Brief = { day: string; school: string; items: BriefItem[]; summary: string; watches: WatchSummary[] };
export const watchPath = (id: string) => "/api/planning/" + encodeURIComponent(id) + "/watches";
type Snapshot = { key: string; brief?: Brief; today: AgendaItem[]; error?: string };
const beijing = () => new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 16);
export const dailyPath = (id: string) => "/api/daily/" + encodeURIComponent(id);

// The brief itself is a local read. Only explicitly scheduled pages can trigger a check.
export function useDaily(library: Library | undefined, workspace: string | undefined, revision: number, onChanged: () => void) {
  const [registered, setRegistered] = useState("");
  const registration = useRef("");
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [now, setNow] = useState(beijing);
  const [attempt, setAttempt] = useState(0);
  const id = library?.id, name = library?.name;
  const libraryKey = JSON.stringify([workspace, id, name]);
  const key = JSON.stringify([libraryKey, revision, now.slice(0, 10)]);
  useEffect(() => {
    if (!id || !workspace) return;
    setNow(beijing());
    function wake() {
      if (document.hidden) return;
      setNow(beijing());
      setAttempt(n => n + 1);
    }
    const timer = window.setInterval(() => { if (!document.hidden) setNow(beijing()); }, 20000);
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("focus", wake);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("focus", wake);
    };
  }, [id, workspace]);
  useEffect(() => {
    if (!id || !name || !workspace) { setSnapshot(undefined); return; }
    const controller = new AbortController();
    const {signal} = controller;
    async function load(library: Library) {
      try {
        if (registration.current !== libraryKey) {
          await register([library]);
          if (signal.aborted) return;
          registration.current = libraryKey;
          setRegistered(libraryKey);
        }
        const brief = await request<Brief>(dailyPath(library.id), {signal});
        const agenda = await request<AgendaItem[]>("/api/planning/" + encodeURIComponent(library.id)
          + "/agenda?week=" + brief.day, {signal});
        if (!signal.aborted) setSnapshot({key, brief, today: agenda.filter(a => a.start.startsWith(brief.day))});
      } catch (e) {
        if (!signal.aborted) setSnapshot({key, today: [], error: e instanceof Error ? e.message : "今日安排读取失败"});
      }
    }
    void load({id, name});
    return () => controller.abort();
  }, [id, name, workspace, libraryKey, key, now, attempt]);
  const data = snapshot?.key === key ? snapshot : undefined;
  const watches = data?.brief?.watches;
  useEffect(() => {
    if (!id || !watches?.length || document.hidden) return;
    const due = watches.find(w => w.intervalHours > 0 && Date.now() - w.checkedAt >= w.intervalHours * 3600000);
    if (!due) return;
    const controller = new AbortController();
    // One at a time. A fresh snapshot after each check re-evaluates version, scope and frequency.
    const timer = window.setTimeout(async () => {
      if (document.hidden) return;
      try {
        const updated = await request<WatchSummary>(watchPath(id) + "/" + encodeURIComponent(due.id) + "/check", {
          method: "POST", signal: controller.signal, body: JSON.stringify({ version: due.version, auto: true }),
        });
        if (!controller.signal.aborted && updated.version !== due.version) {
          onChanged();
          setAttempt(n => n + 1);
        }
      } catch {
        // A concurrent edit or service outage is reconciled on the next local refresh.
      }
    }, 450);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [id, watches, onChanged]);
  const today = data?.today ?? [];
  const next = today.find(a => !a.done && a.end > now);
  const first = data?.brief?.items[0];
  const unread = watches?.find(w => w.unread);
  const headline = next
    ? (next.start <= now ? "进行中" : next.start.slice(11)) + " · " + next.title
    : unread ? "网页有更新 · " + unread.title : first ? first.label + " · " + first.title + "　" + first.detail : "";
  const headlineView = !next && unread ? "watch" as const : "today" as const;
  return {ready: registered === libraryKey, brief: data?.brief, today, headline, headlineView, error: data?.error, now, retry: () => setAttempt(n => n + 1)};
}
