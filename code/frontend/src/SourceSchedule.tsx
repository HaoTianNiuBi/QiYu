import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { App, Modal } from "antd";
import { RightOutlined } from "@ant-design/icons";
import { planningRequest } from "./api";
import "./agenda.css";

const Editor = lazy(() => import("./Agenda").then(module => ({default: module.AgendaEditor})));

export type AgendaSource = { id: string; version: number; originalDue?: string } & (
  { kind: "file"; quote: string; offset: number } | { kind: "watch" }
);
type Option = {
  label: string; title: string; quote: string; dueDay?: string; deadline?: string; time?: string;
  phase?: string; monthDay?: string;
};
type Plan = { source: AgendaSource; options: Option[]; selection?: Option };

function optionText(option: Option) {
  const day = option.deadline?.slice(0, 10) ?? option.dueDay;
  const [year, month, date] = day?.split("-") ?? [];
  const stamp = option.deadline?.slice(11) ?? option.time;
  return <>
    <strong>{option.phase}{option.label}</strong>
    <time dateTime={option.deadline ?? day}>
      {day ? `${year}年${Number(month)}月${Number(date)}日` : option.monthDay}{stamp && " " + stamp}
    </time>
  </>;
}

// Keep the source outside the agenda record. The server checks it on preview and save.
export function useSourceSchedule(library: string, onSaved: () => void) {
  const { message } = App.useApp();
  const [plan, setPlan] = useState<Plan>();
  const [pending, setPending] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), [library]);

  async function open(source: AgendaSource) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setPending(source.id);
    try {
      const options = await planningRequest<Option[]>(library, "agenda/drafts", "POST", source, controller.signal);
      if (controller.signal.aborted) return;
      if (!options.length) {
        message.info("未找到可安排的截止日期。");
        return;
      }
      setPlan({source, options, selection: options.length === 1 ? options[0] : undefined});
    } catch (e) {
      if (!controller.signal.aborted) message.error(e instanceof Error ? e.message : "读取截止日期失败");
    } finally {
      if (!controller.signal.aborted) setPending("");
    }
  }
  const close = () => setPlan(undefined);
  const panel = plan && (plan.selection
    ? <Suspense fallback={null}>
        <Editor library={library} editing={{auto: true,
          draft: {...plan.selection, key: plan.source.id, source: {
            ...plan.source, originalDue: plan.selection.deadline ?? plan.selection.dueDay,
          }}}}
          close={close} saved={start => {
            close();
            message.success("已安排在 " + start.slice(5, 16).replace("T", " "));
            onSaved();
          }} />
      </Suspense>
    : <Modal open centered width={478} rootClassName="planning-modal agenda-modal" title="选择截止事项"
        footer={null} onCancel={close}>
        <div className="agenda-choices">{plan.options.map((option, i) =>
          <button type="button" key={i} onClick={() => setPlan({...plan, selection: option})}>
            {optionText(option)}<RightOutlined />
          </button>)}</div>
      </Modal>);
  return { open, pending, panel };
}
