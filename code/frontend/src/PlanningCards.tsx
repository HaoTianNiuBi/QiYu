import { useEffect, useState } from "react";
import { Button } from "antd";
import { planningRequest, register } from "./api";
import type { PlanningHome } from "./api";
import type { PlanningView } from "./PlanningPanel";
import type { Library } from "./store";
import "./planning.css";

export const errorText = (error: unknown) => error instanceof Error ? error.message : "操作失败，请重试";

export function usePlanning<T>(library: string | null, libraries: Library[], path: string, revision: number, poll = false, keepPrevious = false) {
  const [state, setState] = useState<{ library: string; path: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!library) return;
    let alive = true;
    let loading = false;
    async function load() {
      if (loading || !library) return;
      loading = true;
      try {
        await register(libraries);
        const data = await planningRequest<T>(library, path);
        if (alive) setState({ library, path, data });
      } catch (error) {
        if (alive) setState({ library, path, error: errorText(error) });
      } finally { loading = false; }
    }
    void load();
    const timer = poll ? window.setInterval(load, 30000) : undefined;
    if (poll) window.addEventListener("focus", load);
    return () => {
      alive = false;
      if (timer !== undefined) window.clearInterval(timer);
      if (poll) window.removeEventListener("focus", load);
    };
  }, [library, libraries, path, revision, poll]);
  return state?.library === library && (state?.path === path || keepPrevious) ? state : undefined;
}

export function PlanningCards({ library, libraries, revision, disabled, onOpen }: {
  library: string | null; libraries: Library[]; revision: number; disabled: boolean;
  onOpen: (view: PlanningView) => void;
}) {
  const data = usePlanning<PlanningHome>(library, libraries, "home", revision, true)?.data;
  if (!library || !data) return null;
  const { capsules, decisions } = data;
  if (!capsules.length && !decisions.length) return null;
  return <section className="planning-home" aria-label="计划与回看">
    {capsules.length > 0 && <div className="followup-card">
        <h2>时间胶囊到期</h2><p>你有 {capsules.length} 封胶囊可以回看。</p>
        <Button size="small" type="primary" disabled={disabled} onClick={() => onOpen({ kind: "capsules", library, id: capsules[0].id })}>回看胶囊</Button>
      </div>}
    {decisions.length > 0 && <div className="followup-card">
        <h2>待复盘</h2><p>{decisions[0].title}{decisions.length > 1 && ` 等 ${decisions.length} 项`}</p>
        <Button size="small" disabled={disabled} onClick={() => onOpen({ kind: "decisions", library, id: decisions[0].id })}>填写结果</Button>
      </div>}
  </section>;
}
