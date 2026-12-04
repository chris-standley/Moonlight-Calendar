import { CSSProperties, ReactNode, RefObject, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Api, ApiError, BAR_MAX, DEFAULT_SCREENS, Display, Person, Section, Settings, Theme } from "./api/types";
import { AppProvider, Layout, useApp, useNow } from "./state";
import { clockTime, fmtDayMonth, fmtDow, fmtFull, today } from "./dates";
import { PinPad, Sheet } from "./components/ui";
import {
  IconBolt, IconCalendar, IconChores, IconHome, IconLists, IconMeals, IconMore, IconMusic, IconNursery, IconRecipes, IconSettings, IconShield, IconStar, Logo, WeatherIcon,
} from "./components/icons";
import { CalendarView } from "./views/CalendarView";
import { ChoresView } from "./views/ChoresView";
import { RewardsView } from "./views/RewardsView";
import { MealsView } from "./views/MealsView";
import { ListsView } from "./views/ListsView";
import { TodayView } from "./views/TodayView";
import { CountdownChips } from "./views/Countdowns";
import { Screensaver } from "./views/Screensaver";
import { SettingsView } from "./views/SettingsView";
import { SyncBanner } from "./views/SyncBanner";
import { ConnectionBanner } from "./views/ConnectionBanner";
import { MediaProvider, NowPlayingPill } from "./views/NowPlaying";
import { MusicView } from "./views/MusicView";
import { TimerTray } from "./views/recipes/TimerTray";
import { RecipesView } from "./views/RecipesView";
import { NurseryButton, NurseryFeed, NurseryView, useNurseryFeed } from "./views/NurseryView";

import { SecurityView } from "./views/SecurityView";
import { EnergyView } from "./views/EnergyView";
import { SecurityAlerts } from "./views/SecurityAlerts";
import { ScreenAlerts } from "./views/ScreenAlerts";
import { VOICE_GO, VoiceButton, VoiceProvider } from "./views/Voice";

type Tab = "today" | "calendar" | "chores" | "rewards" | "meals" | "recipes" | "lists" | "music" | "nursery" | "security" | "energy" | "settings";
const NAV: { key: Tab; label: string; icon: (p: { size?: number }) => ReactNode }[] = [
  { key: "today", label: "Today", icon: IconHome },
  { key: "calendar", label: "Calendar", icon: IconCalendar },
  { key: "chores", label: "Chores", icon: IconChores },
  { key: "rewards", label: "Rewards", icon: IconStar },
  { key: "meals", label: "Meals", icon: IconMeals },
  { key: "recipes", label: "Recipes", icon: IconRecipes },
  { key: "lists", label: "Lists", icon: IconLists },
  { key: "music", label: "Music", icon: IconMusic },
  { key: "nursery", label: "Nursery", icon: IconNursery },
  { key: "security", label: "Security", icon: IconShield },
  { key: "energy", label: "Energy", icon: IconBolt },
  { key: "settings", label: "Settings", icon: IconSettings },
];
const THEME_KEY = "moonlight-theme";
/** Light or dark, from Settings > Display > Appearance; "auto" follows the device and changes with it. The last
 * choice is remembered on the device so the screen doesn't flash light while settings load. */
function useTheme(theme: Theme | undefined) {
  useEffect(() => {
    let want = theme;
    if (want) { try { localStorage.setItem(THEME_KEY, want); } catch { /* private mode */ } }
    else { try { want = (localStorage.getItem(THEME_KEY) as Theme | null) ?? "auto"; } catch { want = "auto"; } }
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => { document.documentElement.dataset.theme = want === "auto" ? (media.matches ? "dark" : "light") : want; };
    apply();
    if (want !== "auto") return;
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme]);
}

/** A compact screen mounted upright (taller than wide) gets its own arrangement of every section, and a small landscape
 * screen (a 5.5in kiosk at 960x480) a slimmer one: `short`. Both follow the screen's own box rather than the window,
 * so the preview can show them too, and they change live when the screen turns. The small style (a 5.5in kiosk) is a
 * compact screen that is always `short` in landscape. */
export const SHORT_MAX = 540;
function useShape(root: RefObject<HTMLDivElement | null>, layout: Layout) {
  const [shape, setShape] = useState<"portrait" | "short" | null>(null);
  useLayoutEffect(() => {
    const el = root.current;
    if ((layout !== "compact" && layout !== "small") || !el) { setShape(null); return; }
    const check = () => setShape(el.offsetHeight > el.offsetWidth ? "portrait"
      : layout === "small" || el.offsetHeight < SHORT_MAX ? "short" : null);
    check();
    const ro = new ResizeObserver(check);
    ro.observe(el);
    return () => ro.disconnect();
  }, [root, layout]);
  return shape;
}

/** `?section=energy` on the screen's address opens that section first (a kiosk button can open Moonlight on Energy). */
const ASKED = (() => { try { return new URLSearchParams(location.search).get("section"); } catch { return null; } })();
/** Rail items that fit down a short screen before the rest go under More. */
const SHORT_RAIL = 8;

const IDLE_MS = { large: 5 * 60_000, compact: 3 * 60_000, small: 3 * 60_000, phone: 0 };

interface Burst { id: number; x: number; y: number; color: string }

/** Inside Home Assistant (ingress panel iframe): HA's own frame already keeps clear of the iPhone home indicator. */
const EMBEDDED = (() => { try { return window.self !== window.top; } catch { return true; } })();

/** `onLayout`: the paired screen was given another style in Settings > Screens (the live app re-renders in it). */
export function App({ api, layout: style, onLayout }: { api: Api; layout: Layout; onLayout?: (l: Layout) => void }) {
  // The small style is laid out as a compact screen (with its own `small` tweaks): views see "compact", while settings
  // that belong to a style (sections, speaker, screensaver delay, wake word) use the style itself.
  const small = style === "small";
  const layout: Layout = small ? "compact" : style;
  const [tab, setTab] = useState<Tab>(DEFAULT_SCREENS[style].start);
  const [people, setPeople] = useState<Person[]>([]);
  const [peopleLoaded, setPeopleLoaded] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [screen, setScreen] = useState<Display | null | undefined>(undefined);
  const [pinReq, setPinReq] = useState<{ why: string; resolve: (p: string | null) => void; error?: string; check: boolean } | null>(null);
  const [toasts, setToasts] = useState<{ id: number; msg: string }[]>([]);
  const [bursts, setBursts] = useState<Burst[]>([]);
  const [saver, setSaver] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const nursery = useNurseryFeed(api);
  const shape = useShape(root, style);
  const portrait = shape === "portrait", short = shape === "short";

  useEffect(() => {
    const load = () => {
      api.people().then((p) => { setPeople(p); setPeopleLoaded(true); }).catch((e) => console.error(e));
      api.settings().then(setSettings).catch((e) => console.error(e));
    };
    const loadScreen = () => api.thisScreen().then(setScreen).catch(() => setScreen((s) => s ?? null));
    load();
    loadScreen();
    return api.subscribe((t) => {
      if (t === "people" || t === "settings") load();
      if (t === "displays" || t === "settings") loadScreen();
    });
  }, [api]);
  useEffect(() => {
    const l = screen?.layout;
    if (l && l !== "service" && l !== "app" && l !== style) onLayout?.(l);
  }, [screen?.layout, style, onLayout]);

  useTheme(settings?.theme);

  // Idle -> photo screensaver (minutes per screen, else per style from settings; 0 = never).
  const idleMin = screen?.setup?.idle_minutes ?? settings?.idle_minutes?.[style];
  useEffect(() => {
    const ms = idleMin !== undefined ? idleMin * 60_000 : IDLE_MS[style];
    if (!ms) return;
    const start = () => setSaver(true);
    let t = setTimeout(start, ms);
    const reset = () => { clearTimeout(t); t = setTimeout(start, ms); };
    const el = root.current!;
    el.addEventListener("pointerdown", reset);
    return () => { clearTimeout(t); el.removeEventListener("pointerdown", reset); };
  }, [style, idleMin]);

  const askPin = useCallback((why: string, opts?: { check?: boolean }) =>
    new Promise<string | null>((resolve) => setPinReq({ why, resolve, check: opts?.check ?? true })), []);
  const onPin = useCallback(async (pin: string | null) => {
    if (!pinReq) return;
    if (pin === null) { pinReq.resolve(null); setPinReq(null); return; }
    if (!pinReq.check || await api.verifyPin(pin)) { pinReq.resolve(pin); setPinReq(null); }
    else setPinReq({ ...pinReq, error: "Wrong PIN, try again" });
  }, [api, pinReq]);
  const toast = useCallback((msg: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, msg }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 2600);
  }, []);
  const celebrate = useCallback((cx: number, cy: number, color: string) => {
    const el = root.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const scale = r.width / el.offsetWidth || 1; // the preview shell scales the app
    const id = Date.now() + Math.random();
    setBursts((b) => [...b, { id, x: (cx - r.left) / scale, y: (cy - r.top) / scale, color }]);
    setTimeout(() => setBursts((b) => b.filter((x) => x.id !== id)), 1200);
  }, []);
  const personById = useCallback((id: string | null | undefined) => people.find((p) => p.id === id), [people]);

  // Sections chosen for this screen, else for its style (Settings > Screens); Settings itself is always there.
  const chosen = screen?.setup ?? settings?.screens?.[style] ?? DEFAULT_SCREENS[style];
  // Nursery only once Tapestry is connected (Settings › Nursery).
  const setup = { ...chosen, sections: chosen.sections.filter((x) => x !== "nursery" || nursery.config?.configured) };
  // Music comes with a speaker: it's there whenever this screen has one (Settings > Screens > Set up > Speaker).
  const speaker = screen?.setup?.speaker ?? settings?.media_players?.[style] ?? "";
  // Settings can be left out of a small kiosk's menu (Settings › Screens); holding the menu still opens it.
  const settingsTab = chosen.settings_tab !== false;
  const nav = NAV.filter((n) => (n.key === "settings" ? settingsTab : false) || (n.key === "music" ? !!speaker : setup.sections.includes(n.key as Section)));
  // Stood upright, a compact screen's menu is a bottom bar: the chosen tabs (else the first four), the rest under More.
  const picked = nav.filter((n) => chosen.bar?.includes(n.key));
  // A short screen's rail holds seven; the chosen tabs come first there too.
  const fits = portrait ? BAR_MAX : short ? SHORT_RAIL - 1 : Infinity;
  const bar = nav.length <= fits + 1 ? nav : picked.length ? picked.slice(0, fits) : nav.slice(0, fits);
  const more = nav.filter((n) => !bar.includes(n));
  const topBar = chosen.top_bar !== false;
  const haHeader = chosen.ha_header !== false;
  useEffect(() => hideHomeAssistantHeader(!haHeader), [haHeader]);
  // A kiosk with its own camera viewer (Settings › Screens › Open cameras in): Security opens straight on its camera
  // overview there (smoother video), not Moonlight's Security section.
  const viewer = screen?.setup?.camera_viewer || "";
  const pick = (t: Tab) => {
    if (t === "security" && viewer) {
      api.openInViewer("all").catch((e) => { toast(e instanceof ApiError ? e.message : "Couldn't open the cameras"); setTab(t); });
      return;
    }
    setTab(t);
  };
  const [moreOpen, setMoreOpen] = useState(false);
  // Open on the chosen start section once settings arrive, and leave a section that was just hidden.
  const opened = useRef(false);
  useEffect(() => {
    if (!settings || screen === undefined) return;
    if (!opened.current) {
      opened.current = true;
      setTab(ASKED && nav.some((n) => n.key === ASKED) ? ASKED as Tab : setup.start);
      return;
    }
    setTab((t) => (t === "settings" || (t === "music" && speaker) || setup.sections.includes(t as Section) ? t : setup.start));
  }, [settings, screen, setup.start, setup.sections, speaker]);
  // A new install has nobody yet: still show every view (they point to Settings > Family).
  const ready = peopleLoaded && settings;
  const go = useCallback((t: string) => setTab(t as Tab), []);
  // "Show the calendar" said to Assist: only sections this screen has, and out of the screensaver.
  const navKeys = nav.map((n) => n.key).join(" ");
  useEffect(() => {
    const onGo = (e: Event) => {
      const t = (e as CustomEvent<string>).detail;
      if (!navKeys.split(" ").includes(t) || t === "settings") return;
      setTab(t as Tab);
      setMoreOpen(false);
      setSaver(false);
    };
    window.addEventListener(VOICE_GO, onGo);
    return () => window.removeEventListener(VOICE_GO, onGo);
  }, [navKeys]);

  // On a phone the top bar (clock, date, weather) stays put and the page slides up over it as it scrolls, giving the
  // content the whole screen. Whichever list scrolls inside the page drives it; sheets and sideways scrolling don't.
  const content = useRef<HTMLDivElement>(null);
  const [lift, setLift] = useState(0);
  useEffect(() => {
    setLift(0);
    const el = content.current;
    if (layout !== "phone" || !el) return;
    const onScroll = (e: Event) => {
      const t = e.target as HTMLElement;
      if (!(t instanceof HTMLElement) || t.closest(".scrim")) return;
      const bar = el.parentElement?.querySelector<HTMLElement>(".topbar");
      setLift(Math.min(Math.max(t.scrollTop, 0), bar?.offsetHeight ?? 0));
    };
    el.addEventListener("scroll", onScroll, { capture: true, passive: true });
    return () => el.removeEventListener("scroll", onScroll, { capture: true });
  }, [layout, tab]);

  return (
    <AppProvider value={{ api, layout, style, small, portrait, short, screen: screen ?? null, people, settings, personById, askPin, toast, celebrate, go }}>
      <div className={`app layout-${layout}` + (small ? " small" : "") + (shape ? " " + shape : "") + (topBar ? "" : " no-topbar") + (chosen.menu_right ? " menu-right" : "") + (EMBEDDED ? " embedded" : "")} ref={root}>
       <MediaProvider api={api} layout={style}>
       <VoiceProvider api={api} layout={style}>
        <nav className="rail" {...(settingsTab ? {} : holdFor(() => setTab("settings")))}>
          <div className="rail-logo"><Logo size={layout === "large" ? 44 : 34} /></div>
          {!topBar && <RailClock />}
          {bar.map((n) => (
            <button key={n.key} className={"rail-item" + (tab === n.key ? " on" : "")} onClick={() => pick(n.key)}>
              <n.icon size={layout === "large" ? 30 : layout === "phone" || short ? 21 : 24} />
              {n.key === "nursery" && nursery.unread > 0 && tab !== "nursery" && <i className="rail-dot" aria-label="New" />}
              <span>{n.label}</span>
            </button>
          ))}
          {more.length > 0 && (
            <button className={"rail-item" + (more.some((n) => n.key === tab) ? " on" : "")} onClick={() => setMoreOpen(true)}>
              <IconMore size={short ? 21 : 24} />
              {more.some((n) => n.key === "nursery") && nursery.unread > 0 && tab !== "nursery" && <i className="rail-dot" aria-label="New" />}
              <span>More</span>
            </button>
          )}
        </nav>
        {moreOpen && (
          <Sheet title="More" onClose={() => setMoreOpen(false)}>
            <div className="more-grid">
              {more.map((n) => (
                <button key={n.key} className={"more-item" + (tab === n.key ? " on" : "")} onClick={() => { pick(n.key); setMoreOpen(false); }}>
                  <n.icon size={30} />
                  {n.key === "nursery" && nursery.unread > 0 && tab !== "nursery" && <i className="rail-dot" aria-label="New" />}
                  <span>{n.label}</span>
                </button>
              ))}
            </div>
            <p className="muted connect-note">Choose what's in the bar in Settings › Screens.</p>
          </Sheet>
        )}
        <main className="main">
          {/* A compact screen's Today has its own Now playing card; everywhere else a small pill in the top bar. */}
          {/* Energy on a wall screen fills the screen and carries its own clock. */}
          {/* A screen can do without it (Settings › Screens › Top bar): the small style starts without. */}
          {topBar && !(tab === "energy" && layout !== "phone") &&
            <TopBar familyName={settings?.family_name ?? ""} music={!(layout === "compact" && tab === "today") && tab !== "music" && !short}
              nursery={setup.sections.includes("nursery") ? null : nursery} />}
          {ready && <SyncBanner onOpen={() => setTab("settings")} />}
          <div className={"content" + (lift > 0 ? " lifted" : "")} ref={content} style={lift ? { marginTop: -lift } : undefined}>
            {ready && <>
              {tab === "today" && <TodayView go={go} />}
              {tab === "calendar" && <CalendarView defaultView={layout === "large" ? "week" : "schedule"} />}
              {tab === "chores" && <ChoresView />}
              {tab === "rewards" && <RewardsView />}
              {tab === "meals" && <MealsView />}
              {tab === "recipes" && <RecipesView />}
              {tab === "lists" && <ListsView />}
              {tab === "music" && <MusicView />}
              {tab === "nursery" && <NurseryView feed={nursery} />}
              {tab === "security" && <SecurityView />}
              {tab === "energy" && <EnergyView />}
              {tab === "settings" && <SettingsView onScreensaver={() => setSaver(true)} />}
            </>}
          </div>
        </main>
        {pinReq && <PinPad why={pinReq.why} error={pinReq.error} onDone={onPin} />}
        <TimerTray />
        <div className="toasts">{toasts.map((t) => <div key={t.id} className="toast">{t.msg}</div>)}</div>
        {bursts.map((b) => <Confetti key={b.id} {...b} />)}
        {ready && <SecurityAlerts saver={saver}>{saver && <Screensaver onWake={() => setSaver(false)} />}</SecurityAlerts>}
        <ScreenAlerts />
        <ConnectionBanner />
       </VoiceProvider>
       </MediaProvider>
      </div>
    </AppProvider>
  );
}

/** Press and hold for 1.5 seconds (Settings, when it's left out of the menu). */
let holdTimer: ReturnType<typeof setTimeout> | undefined;
let holdFired = false; // kept outside the render, which the hold itself triggers
function holdFor(fn: () => void) {
  const stop = () => { clearTimeout(holdTimer); holdTimer = undefined; };
  return {
    onPointerDown: () => { stop(); holdFired = false; holdTimer = setTimeout(() => { holdTimer = undefined; holdFired = true; fn(); }, 1500); },
    onPointerUp: stop, onPointerLeave: stop, onPointerCancel: stop,
    // The tap that ends a hold doesn't also pick the menu item under the finger.
    onClickCapture: (e: { stopPropagation(): void }) => { if (holdFired) { holdFired = false; e.stopPropagation(); } },
    onContextMenu: (e: { preventDefault(): void }) => e.preventDefault(),
  };
}

/** Moonlight opened from Home Assistant's sidebar sits in an iframe under Home Assistant's own header (a menu button
 * and "Moonlight"), which shows whenever the sidebar is hidden, as kiosk apps hide it. Ingress is the same origin, so
 * a screen that asks (setup `ha_header` false) hides that header and lets the frame fill the page. Returns the undo. */
function hideHomeAssistantHeader(hide: boolean): (() => void) | undefined {
  if (!hide || !EMBEDDED) return;
  try {
    const frame = window.frameElement as HTMLElement | null;
    const root = frame?.getRootNode() as (Document | ShadowRoot) | undefined;
    if (!frame || !root || !("host" in root)) return; // only inside Home Assistant's panel (a shadow root)
    const head = frame.previousElementSibling as HTMLElement | null;
    const style = frame.ownerDocument.createElement("style");
    style.textContent = ".header { display: none !important; } iframe { height: 100% !important; }";
    root.appendChild(style);
    const was = head?.style.display;
    if (head && head.querySelector("ha-icon-button, ha-menu-button, mwc-icon-button")) head.style.display = "none";
    const h = frame.style.height;
    frame.style.height = "100%";
    return () => { style.remove(); if (head) head.style.display = was ?? ""; frame.style.height = h; };
  } catch { return; /* another origin, or Home Assistant changed: leave its header alone */ }
}

/** Without the top bar, the time and day sit at the top of the menu instead. */
function RailClock() {
  const now = useNow(10_000);
  return (
    <div className="rail-clock">
      <b>{clockTime(now).replace(/\s?[ap]m$/i, "")}</b>
      <span>{fmtDow(today())} {fmtDayMonth(today()).split(" ")[0]}</span>
      <VoiceButton />
    </div>
  );
}

/** `nursery`: a button for the updates, on screens whose menu has no Nursery section. */
function TopBar({ familyName, music, nursery }: { familyName: string; music: boolean; nursery: NurseryFeed | null }) {
  const now = useNow(10_000);
  const [wx, setWx] = useState<{ temp: number; condition: string } | null>(null);
  const { api, settings, portrait, short } = useApp();
  useEffect(() => { api.weather().then((w) => setWx(w.current)); }, [api, settings?.weather_entity, settings?.temp_unit]);
  const time = clockTime(now);
  return (
    <header className="topbar">
      <div className="tb-time">{time}</div>
      <div className="tb-date">{portrait || short ? `${fmtDow(today())} ${fmtDayMonth(today())}` : fmtFull(today())}</div>
      {wx && <div className="tb-wx"><WeatherIcon condition={wx.condition} size={short ? 26 : 34} /> {wx.temp}°</div>}
      {!short && <CountdownChips />}
      {music && <NowPlayingPill />}
      {nursery && <NurseryButton feed={nursery} />}
      <VoiceButton />
      <div className="tb-family">{familyName}</div>
    </header>
  );
}
const CONF_COLORS = ["#FFB938", "#4F7CEC", "#F0679A", "#2FB58A", "#9B6BE0"];
function Confetti({ x, y, color }: Burst) {
  const bits = Array.from({ length: 18 }, (_, i) => {
    const a = (i / 18) * Math.PI * 2 + Math.random() * 0.3;
    const d = 60 + Math.random() * 70;
    return { dx: Math.cos(a) * d, dy: Math.sin(a) * d - 30, c: i % 3 === 0 ? color : CONF_COLORS[i % CONF_COLORS.length], r: Math.random() * 360 };
  });
  return (
    <div className="confetti" style={{ left: x, top: y }}>
      {bits.map((b, i) => <i key={i} style={{ "--dx": `${b.dx}px`, "--dy": `${b.dy}px`, "--r": `${b.r}deg`, background: b.c } as CSSProperties} />)}
    </div>
  );
}
