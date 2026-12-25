import { useState } from "react";
import { useApp, useData } from "../state";
import { ago, IconAlert } from "./CalendarsSettings";
import { IconClose } from "../components/icons";

const KEY = "moonlight-sync-banner";
const SNOOZE_MS = 6 * 3600_000;

function readSnooze(): { key: string; until: number } | null {
  try { return JSON.parse(localStorage.getItem(KEY) ?? "null"); } catch { return null; }
}

/** Shown on every screen once an account's sign-in has been refused for 30 minutes (the server keeps retrying
 *  hourly). Retry tries again now with the saved password; dismissing snoozes it for a few hours. */
export function SyncBanner({ onOpen }: { onOpen: () => void }) {
  const { api, toast } = useApp();
  const [accounts] = useData((a) => a.accounts(), ["accounts"], []);
  const [snooze, setSnooze] = useState(readSnooze);
  const [retrying, setRetrying] = useState(false);
  const failed = (accounts ?? []).filter((a) => a.status === "auth_failed");
  const key = failed.map((a) => a.id).sort().join(",");
  if (!failed.length || (snooze && snooze.key === key && snooze.until > Date.now())) return null;
  function dismiss() {
    const s = { key, until: Date.now() + SNOOZE_MS };
    setSnooze(s);
    try { localStorage.setItem(KEY, JSON.stringify(s)); } catch { /* storage blocked */ }
  }
  async function retry() {
    setRetrying(true);
    try {
      const after = await Promise.all(failed.map((a) => api.syncAccount(a.id).catch(() => a)));
      toast(after.every((a) => a.status === "ok") ? "Syncing again" : "Still refused · try Reconnect with a new password");
    } finally { setRetrying(false); }
  }
  const who = failed.map((a) => a.label).join(", ");
  const since = failed.map((a) => a.auth_failing_since).filter((s): s is string => !!s).sort()[0] ?? null;
  return (
    <div className="sync-banner" role="alert">
      <IconAlert size={24} />
      <div className="sb-text">
        <b>{failed.some((a) => a.kind === "icloud") ? "iCloud sync is failing" : "Calendar sync is failing"}</b>
        <span>{failed.some((a) => a.kind === "icloud") ? "iCloud" : "The calendar server"} keeps refusing the sign-in for {who}{since ? ` (first refused ${ago(since)})` : ""}. Moonlight retries every hour.</span>
      </div>
      <button className="btn small" disabled={retrying} onClick={retry}>{retrying ? "Retrying…" : "Retry"}</button>
      <button className="btn small ghost-on-warn" onClick={onOpen}>Reconnect</button>
      <button className="icon-btn subtle" onClick={dismiss} aria-label="Dismiss for now"><IconClose size={20} /></button>
    </div>
  );
}
