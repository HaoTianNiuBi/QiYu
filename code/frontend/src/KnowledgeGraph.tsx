import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import {
  ApartmentOutlined, ArrowLeftOutlined, ArrowUpOutlined, BankOutlined, CloseCircleOutlined,
  FileTextOutlined, LeftOutlined, MessageOutlined, PlusOutlined, ReadOutlined,
  ReloadOutlined, RightOutlined, SearchOutlined, TrophyOutlined,
} from "@ant-design/icons";
import { request } from "./api";
import "./knowledge-graph.css";

const kinds = {
  notice: ["通知", FileTextOutlined],
  award: ["证书", TrophyOutlined],
  other: ["资料", ReadOutlined],
  memory: ["记忆", MessageOutlined],
  school: ["学校", BankOutlined],
} as const;
type Node = { key: string; kind: keyof typeof kinds; id: string; title: string; excerpt: string };
type Graph = { nodes: Node[]; edges: { from: string; to: string; reason: string }[]; limited: boolean };
type Props = {
  library: string;
  onFile: (id: string) => void;
  onMemory: (id: string) => void;
  onSchool: () => void;
  onUpload: () => void;
};

// The same slots in the SVG and the keyboard-accessible HTML overlay. A bounded
// neighbourhood leaves room to read Chinese text on a portrait phone.
const positions = [
  [[26, 32]],
  [[19, 26], [81, 69]],
  [[19, 22], [81, 45], [19, 75]],
  [[19, 19], [81, 16], [19, 75], [81, 75]],
  [[19, 15], [81, 15], [17, 45], [19, 75], [81, 75]],
  [[19, 15], [81, 15], [17, 45], [83, 45], [19, 75], [81, 75]],
];
const pageSize = positions.length;

function Icon({ node }: { node: Node }) {
  const Graphic = kinds[node.kind][1];
  return <Graphic aria-hidden />;
}

function Branches({ places, highlighted, cx }: { places: number[][]; highlighted: number; cx: number }) {
  return <svg aria-hidden className="kg-branches" viewBox="0 0 600 400" preserveAspectRatio="none">
    {places.map(([x, y], i) => {
      const dx = (x - cx) * 6, dy = (y - 45) * 4;
      const sx = Math.sign(dx) || 1, sy = Math.sign(dy) || 1;
      const curve = dy
        ? `q ${dx * 0.55} ${dy * 0.12} ${dx * 0.63} ${dy * 0.52} t ${dx * 0.37} ${dy * 0.48}`
        : `c ${dx * 0.35} -36 ${dx * 0.55} 26 ${dx} 0`;
      return <g key={i} transform={`translate(${cx * 6} 180)`} className={i === highlighted ? "kg-lit" : ""}>
        <path d={`M 0 0 ${curve}`} fill="none" stroke="currentColor" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
        <path d="M0 0 Q 2 13 17 11 Q 11 -2 0 0" fill="currentColor"
          transform={`translate(${dx * (dy ? 0.63 : 0.55)} ${dy ? dy * 0.52 : -1}) scale(${sx} ${-sy})`} />
      </g>;
    })}
  </svg>;
}

function MapView({ data, onMemory, onFile, onSchool, onUpload }: Props & { data: Graph }) {
  const [trail, setTrail] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [hover, setHover] = useState("");
  const centre = useRef<HTMLButtonElement>(null);
  const details = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const selected = data.nodes.find((node) => node.key === trail.at(-1));
  const degrees = new Map<string, number>();
  const reasons = new Map<string, string>();
  for (const edge of data.edges) {
    for (const id of [edge.from, edge.to]) degrees.set(id, (degrees.get(id) ?? 0) + 1);
    if (edge.from === selected?.key) reasons.set(edge.to, edge.reason);
    if (edge.to === selected?.key) reasons.set(edge.from, edge.reason);
  }
  const term = query.trim().toLowerCase();
  const items = data.nodes.filter((node) => {
    if (selected) return reasons.has(node.key);
    return !term || [node.title, node.excerpt, kinds[node.kind][0]].some((v) => v.toLowerCase().includes(term));
  }).sort((a, b) => (degrees.get(b.key) ?? 0) - (degrees.get(a.key) ?? 0));
  const pages = Math.ceil(items.length / pageSize);
  const index = Math.max(0, Math.min(page, pages - 1));
  const visible = items.slice(index * pageSize, (index + 1) * pageSize);
  const places = positions[visible.length - 1] || [];
  const cx = places.length === 1 ? 69 : 50;
  const browse = (keys: string[]) => {
    setTrail(keys);
    setPage(0);
    setHover("");
    details.current?.scrollTo(0, 0);
    centre.current?.focus({ preventScroll: true });
  };
  function open(node: Node) {
    if (node.kind === "memory") onMemory(node.id);
    else if (node.kind === "school") onSchool();
    else onFile(node.id);
  }
  function changeSearch(text: string) {
    setQuery(text);
    setTrail([]);
    setPage(0);
    setHover("");
  }
  if (!data.nodes.length) return <div className="kg-empty">
    <div>
      <h2>这里还没有可关联的内容</h2>
      <p>上传一份通知，或在这个库里聊聊你的计划。资料和记忆里提到同一个主题时，就能看到它们之间的联系。</p>
      <button className="kg-action" onClick={onUpload}><PlusOutlined />上传资料</button>
    </div>
  </div>;
  return <>
    <div className="kg-toolbar">
      <div className="kg-actions">
        {selected ? <button onClick={() => browse(trail.slice(0, -1))}><ArrowLeftOutlined />返回</button>
          : <span>{data.nodes.length} 项内容，{data.edges.length} 处联系</span>}
        {selected && <button onClick={() => { changeSearch(""); browse([]); }}><ApartmentOutlined />全库</button>}
      </div>
      <div className="kg-find">
        <SearchOutlined aria-hidden />
        <input aria-label="搜索资料和记忆" type="text" ref={search} placeholder="搜索资料和记忆" value={query}
          onChange={(e) => changeSearch(e.target.value)} onKeyDown={(e) => {
            if (e.key === "Escape") changeSearch("");
            if (e.key === "Enter" && !e.nativeEvent.isComposing && !selected && visible.length) browse([visible[0].key]);
          }} />
        {query && <button aria-label="清空搜索" onClick={() => { changeSearch(""); search.current?.focus(); }}><CloseCircleOutlined /></button>}
      </div>
    </div>
    <div className="kg-atlas">
      <div className="kg-plot">
        <div className="kg-canopy">
          <Branches places={places} cx={cx} highlighted={visible.findIndex((node) => node.key === hover)} />
          <button ref={centre} className="kg-centre" style={{ left: cx + "%" }} title={selected?.title}
            onClick={() => selected ? open(selected) : search.current?.focus()}>
            <span className="kg-seal">
              {selected ? <Icon node={selected} /> : <img alt="" src="/assets/qiyu-logo.webp" />}
            </span>
            <strong>{selected?.title ?? (term ? "搜索结果" : "本库")}</strong>
            {selected && <small>查看来源</small>}
          </button>
          {visible.map((node, i) => <button key={node.key} className={`kg-bud kg-${node.kind}`}
            style={{ left: places[i][0] + "%", top: places[i][1] + "%" } as CSSProperties}
            title={node.title} data-lit={node.key === hover}
            aria-label={`查看${kinds[node.kind][0]}「${node.title}」的关联`}
            onClick={() => browse([...trail, node.key].slice(-24))}
            onMouseEnter={() => setHover(node.key)} onMouseLeave={() => setHover("")}
            onFocus={() => setHover(node.key)} onBlur={() => setHover("")}>
            <span><Icon node={node} /></span><strong>{node.title}</strong>
          </button>)}
        </div>
        {pages > 1 && <div className="kg-pages">
          <button aria-label="上一组" disabled={!index} onClick={() => setPage(index - 1)}><LeftOutlined /></button>
          <span aria-live="polite">{index + 1} / {pages}</span>
          <button aria-label="下一组" disabled={index + 1 >= pages} onClick={() => setPage(index + 1)}><RightOutlined /></button>
        </div>}
      </div>
      <div className="kg-details" ref={details}>
        {selected && <div className="kg-selected">
          <span>{kinds[selected.kind][0]}</span>
          <h3>{selected.title}</h3>
          {selected.excerpt !== selected.title && <p>{selected.excerpt}</p>}
          <button className="kg-open" onClick={() => open(selected)}>
            {selected.kind === "memory" ? "查看记忆原话" : selected.kind === "school" ? "查看学校信息" : "查看资料原文"}
            <ArrowUpOutlined />
          </button>
        </div>}
        <h3 aria-live="polite">{selected ? "直接关联" : term ? "搜索结果" : "本库内容"}<span>{items.length}</span></h3>
        {!visible.length ? <p>{selected ? "暂未发现共同关键词或相同来源。" : "没找到匹配的内容，换个词试试。"}</p>
          : <ul>{visible.map((node) => <li key={node.key}>
            <button onClick={() => browse([...trail, node.key].slice(-24))} data-lit={hover === node.key}
              onMouseEnter={() => setHover(node.key)} onMouseLeave={() => setHover("")}
              onFocus={() => setHover(node.key)} onBlur={() => setHover("")}>
              <span>{node.title}</span>
              <small>{kinds[node.kind][0]} · {reasons.get(node.key) ?? (degrees.get(node.key) ? `${degrees.get(node.key)} 处联系` : "暂无关联")}</small>
            </button>
          </li>)}</ul>}
      </div>
    </div>
    <details className="kg-about">
      <summary>图谱如何建立{data.limited && "（仅展示近期内容）"}</summary>
      <p>点选一项，查看共用关键词或来自同一条消息的内容。连线是查找线索，不代表因果关系。搜索范围包括标题、类别和摘要。</p>
      <p>只读取当前库的学校名称、近期 72 份已核对资料和 72 条有效记忆。取资料开头的片段做本地比对，略过隐私字段和常见词，部分关系可能未被发现。</p>
    </details>
  </>;
}

export default function KnowledgeGraph(props: Props) {
  const [state, setState] = useState<{ library: string; graph?: Graph; error?: string }>();
  const [attempt, setAttempt] = useState(0);
  const library = props.library;
  useEffect(() => {
    const controller = new AbortController();
    const refresh = () => setAttempt((n) => n + 1);
    window.addEventListener("focus", refresh);
    void request<Graph>(`/api/knowledge/${encodeURIComponent(library)}/graph`, { signal: controller.signal })
      .then((graph) => {
        if (!controller.signal.aborted) setState({ library, graph });
      })
      .catch((error) => {
        if (!controller.signal.aborted) setState({ library, error: error instanceof Error ? error.message : "图谱暂时无法读取。" });
      });
    return () => {
      window.removeEventListener("focus", refresh);
      controller.abort();
    };
  }, [library, attempt]);
  return <section className="kg" aria-label="知识图谱">
    {state?.library === library && state.graph ? <MapView key={library} data={state.graph} {...props} />
      : state?.library === library && state.error ? <div className="kg-status" role="alert">{state.error}
          <button className="kg-action" onClick={() => { setState(undefined); setAttempt((n) => n + 1); }}><ReloadOutlined />重试</button>
        </div> : <p className="kg-status" role="status">正在整理关联…</p>}
  </section>;
}
