import React from "react";
import ReactDOM from "react-dom/client";
import { ConfigProvider, App as AntApp } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import "./style.css";
import "./visual-revision.css";
import "./living-scene.css";
import "./conversation-drawer.css";
import "./memory.css";
import "./select.css";

const Trial = React.lazy(() => import("./StudentTrial"));
function subscribeRoute(update: () => void) {
  window.addEventListener("hashchange", update);
  return () => window.removeEventListener("hashchange", update);
}
const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
function subscribeMotion(update: () => void) {
  reduced.addEventListener("change", update);
  return () => reduced.removeEventListener("change", update);
}

const fieldStates = {
  hoverBorderColor: "#798b65",
  activeBorderColor: "#526f50",
  activeShadow: "0 0 0 2px #637e5633",
};

function Root() {
  // Disable Ant's motion lifecycle too. CSS alone suppresses the animation-end event.
  const trial = React.useSyncExternalStore(subscribeRoute, () => location.hash === "#trial");
  const reduceMotion = React.useSyncExternalStore(subscribeMotion, () => reduced.matches);
  // Ant inserts a motion provider the first time motion is disabled. Mount it
  // before the first paint so changing the OS preference won't remount App.
  const [motionReady, setMotionReady] = React.useState(false);
  React.useLayoutEffect(() => { setMotionReady(true); }, []);
  return (
    <ConfigProvider
      locale={zhCN}
      select={{ className: "qiyu-select", classNames: { popup: { root: "qiyu-select-menu" } } }}
      theme={{
        token: {
          motion: motionReady && !reduceMotion,
          colorPrimary: "#356451",
          colorText: "#253b31",
          // Shared by Ant controls and native fields through --ant-color-*.
          colorBgContainer: "#e9e0cb",
          colorBgContainerDisabled: "#e4ddcb",
          colorBgElevated: "#f2ead6",
          colorBgLayout: "#f2ebdb",
          colorBorder: "#b6a889",
          colorBorderSecondary: "#d4c9ac",
          colorTextPlaceholder: "#62634f",
          colorTextDisabled: "#716f5b",
          colorSuccess: "#355f41",
          colorSuccessBg: "#d5e2c7",
          colorInfoBg: "#e2ead8",
          colorInfoBorder: "#b3c5a8",
          colorWarningBg: "#f3e3bc",
          colorErrorBg: "#f2dfcf",
          colorErrorBorder: "#dbb59d",
          colorSplit: "#d7cbb0",
          fontFamily: '"Microsoft YaHei", "PingFang SC", sans-serif',
          borderRadius: 10,
          controlHeight: 40,
        },
        components: {
          Button: {
            defaultBg: "var(--button-bg)",
            defaultBorderColor: "var(--button-border)",
            defaultHoverBg: "var(--button-hover-bg)",
            defaultHoverBorderColor: "var(--button-hover-border)",
            defaultHoverColor: "#314b37",
            defaultActiveBg: "var(--button-active-bg)",
            defaultActiveBorderColor: "#7e906b",
            defaultActiveColor: "#294632",
            defaultShadow: "none",
          },
          Input: fieldStates,
          InputNumber: { ...fieldStates, handleFontSize: 11, colorIcon: "#52674e" },
          Select: { ...fieldStates, optionSelectedBg: "#d9e0c8" },
          Switch: { handleBg: "#eeecd4" },
          Segmented: {
            trackBg: "#e7dfc9",
            trackPadding: 4,
            itemSelectedBg: "#c9d9b9",
            itemSelectedColor: "#294831",
            itemHoverBg: "#dce1c8",
          },
          DatePicker: {
            ...fieldStates,
            colorPrimary: "#48684f",
            colorLink: "#48684f",
            colorLinkHover: "#34543d",
            colorLinkActive: "#34543d",
            colorText: "#354835",
            colorTextQuaternary: "#7d786b",
            cellHoverBg: "#e5dcc4",
            cellBgDisabled: "transparent",
            cellHeight: 30,
            cellWidth: 33,
            paddingXXS: 2,
            textHeight: 40,
          },
        },
      }}
    >
      <AntApp>
        {trial ? <React.Suspense fallback={<p role="status">正在打开试用…</p>}><Trial /></React.Suspense> : <App />}
      </AntApp>
    </ConfigProvider>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(<React.StrictMode><Root /></React.StrictMode>);
