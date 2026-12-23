// Only the authenticated review server adds this marker. The server authorizes all requests.
const marker = document.querySelector<HTMLMetaElement>('meta[name="qiyu-review"]');
export const review = Boolean(marker);
const logoutKey = "qiyu.review.signedOut";
let leaving = false;

export function requireLogin() {
  if (!review || leaving) return;
  leaving = true;
  document.documentElement.style.visibility = "hidden";
  history.replaceState(null, "", "/");
  location.reload();
}

export async function signOut() {
  const response = await fetch("/auth/logout", {method: "POST"});
  if (!response.ok && response.status !== 401) throw new Error("退出失败");
  try { localStorage.setItem(logoutKey, String(Date.now())); } catch { /* private browsing */ }
  requireLogin();
}

if (marker) {
  const expires = Date.now() + Number(marker.content) * 1000;
  const check = async () => {
    if (Date.now() >= expires) return requireLogin();
    try {
      const response = await fetch("/auth/session", {cache: "no-store"});
      if (response.status === 401) requireLogin();
    } catch { /* A temporary loss of network doesn't sign the user out. */ }
  };
  window.setTimeout(requireLogin, Math.max(0, expires - Date.now()) + 1000);
  window.addEventListener("storage", e => { if (e.key === logoutKey) requireLogin(); });
  window.addEventListener("pagehide", () => { document.documentElement.style.visibility = "hidden"; });
  window.addEventListener("pageshow", e => { if (e.persisted) requireLogin(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) void check(); });
}
