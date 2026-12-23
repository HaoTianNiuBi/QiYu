import { useEffect, useState } from "react";
import { App, Button, Space } from "antd";
import { actOnFollowup, readFollowups, readReminders } from "./api";
import type { FollowupAction, Memory, Reminder, ReminderAction } from "./api";
import type { Library } from "./store";

export function ReminderCards({ library, libraries, revision, disabled, onChanged, onStart, onReminder }: {
  library: string | null;
  libraries: Library[];
  revision: number;
  disabled: boolean;
  onChanged: () => void;
  onStart: (memory: Memory) => void;
  onReminder: (id: string, action: ReminderAction) => Promise<void>;
}) {
  const [data, setData] = useState<{ library: string | null; memories: Memory[]; reminders: Reminder[] }>();
  const [busy, setBusy] = useState(false);
  const { message } = App.useApp();
  useEffect(() => {
    let live = true;
    let loading = false;
    async function load() {
      if (loading) return;
      loading = true;
      try {
        const memories = library ? await readFollowups(library, libraries) : [];
        const reminders = await readReminders(library);
        if (live) setData({ library, memories, reminders });
      } catch {
        if (live) setData(undefined);
      } finally {
        loading = false;
      }
    }
    void load();
    const timer = window.setInterval(load, 30_000);
    window.addEventListener("focus", load);
    return () => {
      live = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", load);
    };
  }, [library, libraries, revision]);
  async function act(memory: Memory, action: FollowupAction) {
    setBusy(true);
    try {
      const result = await actOnFollowup(memory.id, action);
      setData((previous) => previous && { ...previous, memories: previous.memories.filter((item) => item.id !== memory.id) });
      onChanged();
      if (result.memory) onStart(result.memory);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "提醒操作失败");
      onChanged();
    } finally {
      setBusy(false);
    }
  }
  async function actReminder(reminder: Reminder, action: ReminderAction) {
    setBusy(true);
    try {
      await onReminder(reminder.id, action);
      setData((previous) => previous && { ...previous, reminders: previous.reminders.filter((item) => item.id !== reminder.id) });
    } catch (error) {
      message.error(error instanceof Error ? error.message : "提醒操作失败");
      onChanged();
    } finally {
      setBusy(false);
    }
  }
  if (!data || data.library !== library) return null;
  const [reminder] = data.reminders;
  if (reminder) return (
    <section className="followup-card followup-list" aria-label="待办提醒">
      <h2>提醒</h2>
      <p>{reminder.content}</p>
      <Space size={6} wrap>
        <Button type="primary" size="small" disabled={busy || disabled} onClick={() => void actReminder(reminder, "done")}>完成</Button>
        <Button type="text" size="small" disabled={busy || disabled} onClick={() => void actReminder(reminder, "later")}>明天再提醒</Button>
      </Space>
    </section>
  );
  const [memory] = data.memories;
  if (!memory) return null;
  return (
    <section className="followup-card followup-list" aria-label="记忆提醒">
      <h2>记忆提醒</h2>
      <p>{memory.content}</p>
      <Space size={6} wrap>
        <Button type="primary" size="small" disabled={busy || disabled} onClick={() => void act(memory, "start")}>接着聊</Button>
        <Button type="text" size="small" disabled={busy || disabled} onClick={() => void act(memory, "later")}>以后再说</Button>
        <Button type="text" size="small" disabled={busy || disabled} onClick={() => void act(memory, "stop")}>不再提醒</Button>
      </Space>
    </section>
  );
}
