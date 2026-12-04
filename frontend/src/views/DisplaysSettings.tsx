import { useEffect, useState } from "react";
import {
  ApiError, BAR_MAX, BarTab, CameraViewer, DEFAULT_IDLE, DEFAULT_SCREENS, Display, DisplaySetup, ImmichAlbum, ImmichConfig, ImmichMode, Layout, MediaPlayerOption, SECTIONS, STYLE_LABEL,
  Section, Settings, Shortcut, ShortcutEntity, TODAY_CARDS, TODAY_CARD_LABEL, TodayCard, TodaySetup, defaultToday,
} from "../api/types";
import { useApp, useData, useNow } from "../state";
import { Segmented, Sheet } from "../components/ui";
import { IconPhotos } from "../components/icons";


export function ago(isoTime: string | null, now: Date): string {
  if (!isoTime) return "Not seen yet";
  const mins = Math.floor((now.getTime() - new Date(isoTime).getTime()) / 60000);
  if (mins < 1) return "Just now";
  if (mins < 60) return `${mins} min ago`;
  const h = Math.floor(mins / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.floor(h / 24);
  return d === 1 ? "Yesterday" : `${d} days ago`;
}

const STYLES: { layout: Layout; note: string }[] = [
  { layout: "large", note: "Big wall screen" },
  { layout: "compact", note: "10in touch screen" },
  { layout: "small", note: "5.5in kiosk, like an Echo Show 5" },
  { layout: "phone", note: "Held in the hand" },
];
const SECTION_LABEL: Record<Section, string> = {
  today: "Today", calendar: "Calendar", chores: "Tasks", rewards: "Rewards", meals: "Meals", recipes: "Recipes", lists: "Lists", nursery: "Nursery", security: "Security", energy: "Energy",
};
const TAB_LABEL: Record<BarTab, string> = { ...SECTION_LABEL, music: "Music", settings: "Settings" };
/** The menu's order, with Music (there whenever the screen has a speaker) after Lists. */
const MENU_ORDER: BarTab[] = [...SECTIONS.slice(0, 7), "music", ...SECTIONS.slice(7), "settings"];
const SPEAKER_WHERE: Record<Layout, string> = {
  compact: "A Music section, a card on Today, and controls on the screensaver",
  large: "A Music section, a small player in the top bar, and controls on the screensaver",
  small: "A Music section and controls on the screensaver",
  phone: "A Music section and a small player in the top bar",
};
const IDLE_OPTS = [0, 1, 3, 5, 10, 30].map((v) => ({ value: String(v), label: v === 0 ? "Never" : `${v} min` }));
const STYLE_OPTS = STYLES.map((x) => ({ value: x.layout, label: STYLE_LABEL[x.layout] }));

/** What a screen of this style shows without choices of its own (Settings `screens`, `media_players`, `idle_minutes`). */
function styleSetup(settings: Settings | null, layout: Layout): DisplaySetup {
  const s = settings?.screens?.[layout] ?? DEFAULT_SCREENS[layout];
  return { ...s, speaker: settings?.media_players?.[layout] ?? "", idle_minutes: settings?.idle_minutes?.[layout] ?? DEFAULT_IDLE[layout] };
}

/** Settings > Screens: every paired screen (its name, style and what it shows), what each style shows in the
 *  Home Assistant app, and connections such as the Home Assistant integration. */
export function ScreensPanel() {
  const { api, settings, askPin, toast } = useApp();
  const [screens] = useData((a) => a.displays(), ["displays", "settings"], []);
  const [players, setPlayers] = useState<MediaPlayerOption[] | null>(null);
  const [playersError, setPlayersError] = useState<string | null>(null);
  const [pairing, setPairing] = useState(false);
  const [editing, setEditing] = useState<{ display?: Display; layout: Layout } | null>(null);
  const now = useNow(30_000);
  useEffect(() => {
    api.mediaPlayers().then((p) => { setPlayers(p); setPlayersError(null); })
      .catch((e) => setPlayersError(e instanceof ApiError ? e.message : "Couldn't reach Home Assistant"));
  }, [api]);

  async function revoke(d: Display) {
    const pin = await askPin(`Disconnect ${d.name}? It stops getting Moonlight's data.`);
    if (!pin) return;
    try { await api.revokeDisplay(d.id, pin); toast(`${d.name} removed`); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Couldn't remove"); }
  }
  const speakerName = (id: string) => players?.find((p) => p.entity_id === id)?.name ?? id;
  const summary = (s: DisplaySetup) =>
    `Opens on ${SECTION_LABEL[s.start]} · ${s.sections.length} section${s.sections.length === 1 ? "" : "s"} · `
    + `${s.speaker ? speakerName(s.speaker) : "No speaker"} · ${s.idle_minutes ? `Screensaver after ${s.idle_minutes} min` : "No screensaver"}`;
  const devices = (screens ?? []).filter((d) => d.layout !== "service" && d.layout !== "app");
  // Opened inside Home Assistant on a device that isn't a screen yet: it can become one (a kiosk whose start page has to
  // be a Home Assistant page, such as Kiosk Satellite on an Echo Show), with its own name and setup.
  const [claiming, setClaiming] = useState(false);
  const canClaim = IN_HOME_ASSISTANT && screens !== undefined && !(screens ?? []).some((d) => d.current);
  const apps = (screens ?? []).filter((d) => d.layout === "app");
  const services = (screens ?? []).filter((d) => d.layout === "service");

  return (
    <section className="panel screens-panel">
      <div className="panel-head">
        <h2 className="panel-title">Screens</h2>
        <button className="btn small" onClick={() => setPairing(true)}>Pair</button>
      </div>
      <p className="muted screens-help">
        Every screen opens <code>http://&lt;home-assistant&gt;:8091/display</code> and shows a 6-digit code to enter here.
        Name it, pick its style, then choose what it shows.
        Away from home, use Moonlight's https address; with Home Assistant's address set up, the pairing screen also
        offers Sign in with Home Assistant.
      </p>
      <div className="screen-list">
        {devices.map((d) => {
          const l = d.layout as Layout;
          return (
            <button key={d.id} className="screen-row screen-device" onClick={() => setEditing({ display: d, layout: l })}>
              <span className={`screen-ico ${l}`} aria-hidden />
              <span className="screen-main">
                <b>{d.name}{d.current && <em className="screen-this">This screen</em>}</b>
                <span>{STYLE_LABEL[l]} · {d.setup ? summary(d.setup) : ""}</span>
                <span>Seen {ago(d.last_seen, now).toLowerCase()}{d.own_setup ? "" : ` · Uses the ${STYLE_LABEL[l]} settings`}</span>
              </span>
              <span className="btn ghost small">Set up</span>
            </button>
          );
        })}
        {screens && devices.length === 0 && <div className="screen-note muted">No screens paired yet.</div>}
        {canClaim && (
          <div className="screen-row">
            <span className="screen-ico compact" aria-hidden />
            <div className="screen-main">
              <b>This device</b>
              <span>Opened in Home Assistant, so it follows the settings below. Make it a screen to give it its own.</span>
            </div>
            <button className="btn ghost small" onClick={() => setClaiming(true)}>Make it a screen</button>
          </div>
        )}
      </div>
      <h3 className="screens-sub">Phones and tablets</h3>
      <div className="screen-list">
        {apps.map((d) => (
          <div key={d.id} className="screen-row">
            <span className="screen-ico phone" aria-hidden />
            <div className="screen-main">
              <b>{d.name}</b>
              <span>Moonlight app · seen {ago(d.last_seen, now).toLowerCase()}</span>
            </div>
            <button className="btn ghost small danger" onClick={() => revoke(d)}>Disconnect</button>
          </div>
        ))}
        {screens && apps.length === 0 && (
          <div className="screen-note muted">
            The Moonlight app for iPhone and iPad shows a code to enter with Pair, or signs in with Home Assistant.
          </div>
        )}
      </div>
      <h3 className="screens-sub">In the Home Assistant app</h3>
      <p className="muted screens-help">
        What Moonlight shows when it's opened from Home Assistant (the sidebar or the phone app), by screen size. Paired
        screens use these too until they're set up on their own.
      </p>
      <div className="screen-list">
        {STYLES.map(({ layout, note }) => (
          <div key={layout} className="screen-row">
            <span className={`screen-ico ${layout}`} aria-hidden />
            <div className="screen-main">
              <b>{STYLE_LABEL[layout]} <em className="screen-kind-note">{note}</em></b>
              <span>{summary(styleSetup(settings, layout))}</span>
            </div>
            <button className="btn ghost small" onClick={() => setEditing({ layout })}>Set up</button>
          </div>
        ))}
      </div>
      <h3 className="screens-sub">Connections</h3>
      <div className="screen-list">
        {services.map((d) => (
          <div key={d.id} className="screen-row">
            <span className="screen-ico service" aria-hidden />
            <div className="screen-main">
              <b>{d.name}</b>
              <span>Moonlight integration · seen {ago(d.last_seen, now).toLowerCase()}</span>
            </div>
            <button className="btn ghost small danger" onClick={() => revoke(d)}>Disconnect</button>
          </div>
        ))}
        {screens && services.length === 0 && (
          <div className="screen-note muted">
            Install the Moonlight integration in Home Assistant (HACS) and it finds the add-on by itself under
            Settings › Devices &amp; services.
          </div>
        )}
      </div>
      {pairing && <PairSheet onClose={() => setPairing(false)} />}
      {claiming && <ClaimSheet onClose={() => setClaiming(false)} />}
      {editing && <SetupSheet display={editing.display} layout={editing.layout}
        players={players} playersError={playersError} onClose={() => setEditing(null)} />}
    </section>
  );
}

/** One paired screen (name, style, what it shows; remove), or one style's settings for the Home Assistant app. */
function SetupSheet({ display, layout: initialLayout, players, playersError, onClose }: {
  display?: Display; layout: Layout; players: MediaPlayerOption[] | null; playersError: string | null; onClose: () => void;
}) {
  const { api, settings, askPin, toast } = useApp();
  const initial = display?.setup ?? styleSetup(settings, initialLayout);
  const [name, setName] = useState(display?.name ?? "");
  const [layout, setLayout] = useState<Layout>(initialLayout);
  const [sections, setSections] = useState<Section[]>(initial.sections);
  const [start, setStart] = useState<Section>(initial.start);
  const [speaker, setSpeaker] = useState(initial.speaker);
  const [idle, setIdle] = useState(initial.idle_minutes);
  const [bar, setBar] = useState<BarTab[] | null>(initial.bar?.length ? initial.bar : null);
  const initialTop = initial.top_bar ?? DEFAULT_SCREENS[initialLayout].top_bar ?? true;
  const [topBar, setTopBar] = useState(initialTop);
  const [menuRight, setMenuRight] = useState(!!initial.menu_right);
  const [haHeader, setHaHeader] = useState(initial.ha_header !== false);
  const [settingsTab, setSettingsTab] = useState(initial.settings_tab !== false);
  const [kioskAssist, setKioskAssist] = useState(initial.kiosk_assist ?? "");
  const initialToday = initial.today ?? defaultToday(initialLayout);
  const [today, setToday] = useState<TodaySetup>(initialToday);
  const [kiosks, setKiosks] = useState<{ action: string; name: string }[] | null>(null);
  useEffect(() => {
    if (display) api.kioskAssistants().then(setKiosks).catch(() => setKiosks([]));
  }, [api, display]);
  const [viewer, setViewer] = useState(initial.camera_viewer ?? "");
  const [viewers, setViewers] = useState<CameraViewer[] | null>(null);
  useEffect(() => {
    if (display) api.cameraViewers().then(setViewers).catch(() => setViewers([]));
  }, [api, display]);
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState(false);
  const shown = SECTIONS.filter((x) => sections.includes(x));
  const opensOn = shown.includes(start) ? start : shown[0];
  // The bottom bar (compact screens stood upright): the chosen tabs, else the menu's first four.
  const menu = MENU_ORDER.filter((x) => x === "settings" || (x === "music" ? !!speaker : shown.includes(x)));
  const inBar = bar ? menu.filter((x) => bar.includes(x)) : menu.slice(0, BAR_MAX);
  const setup: DisplaySetup = { sections: shown, start: opensOn, speaker, idle_minutes: idle, bar: bar && inBar, top_bar: topBar,
    menu_right: menuRight, ha_header: haHeader, settings_tab: settingsTab, ...(display ? { camera_viewer: viewer, kiosk_assist: kioskAssist, today } : {}) };
  const changed = JSON.stringify(setup) !== JSON.stringify({ sections: initial.sections, start: initial.start, speaker: initial.speaker,
    idle_minutes: initial.idle_minutes, bar: initial.bar?.length ? menu.filter((x) => initial.bar!.includes(x)) : null, top_bar: initialTop,
    menu_right: !!initial.menu_right, ha_header: initial.ha_header !== false, settings_tab: initial.settings_tab !== false,
    ...(display ? { camera_viewer: initial.camera_viewer ?? "", kiosk_assist: initial.kiosk_assist ?? "", today: initialToday } : {}) });
  const title = display ? display.name : `${STYLE_LABEL[initialLayout]} screens`;
  function toggleBar(x: BarTab) {
    if (inBar.includes(x)) { const next = inBar.filter((y) => y !== x); setBar(next.length ? next : null); }
    else if (inBar.length >= BAR_MAX) toast(`Up to ${BAR_MAX}: the rest go under More`);
    else setBar(menu.filter((y) => y === x || inBar.includes(y)));
  }
  function toggle(x: Section) {
    if (sections.includes(x)) { if (sections.length > 1) setSections(sections.filter((y) => y !== x)); }
    else setSections([...sections, x]);
  }
  async function save() {
    if (display && !name.trim()) return;
    const pin = await askPin(`Change ${display ? display.name : `the ${title.toLowerCase()}`}`);
    if (!pin) return;
    setSaving(true);
    try {
      if (display) {
        await api.updateDisplay(display.id, {
          pin, ...(name.trim() !== display.name ? { name: name.trim() } : {}), ...(layout !== display.layout ? { layout } : {}),
          ...(changed ? { setup } : {}),
        });
      } else {
        await api.updateSettings({
          pin, screens: { [layout]: { sections: shown, start: opensOn, bar: bar && inBar, top_bar: topBar, menu_right: menuRight, ha_header: haHeader, settings_tab: settingsTab } },
          media_players: { [layout]: speaker }, idle_minutes: { [layout]: idle },
        });
      }
      toast("Saved");
      onClose();
    } catch (e) { toast(e instanceof ApiError ? e.message : "Couldn't save"); }
    finally { setSaving(false); }
  }
  async function followStyle() {
    if (!display) return;
    const pin = await askPin(`Use the ${STYLE_LABEL[layout].toLowerCase()} settings on ${display.name}`);
    if (!pin) return;
    try { await api.updateDisplay(display.id, { pin, setup: null, ...(layout !== display.layout ? { layout } : {}) }); toast("Saved"); onClose(); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Couldn't save"); }
  }
  async function remove() {
    if (!display) return;
    if (!removing) { setRemoving(true); return; }
    const pin = await askPin(`Remove ${display.name}? It will need pairing again.`);
    if (!pin) return;
    try { await api.revokeDisplay(display.id, pin); toast(`${display.name} removed`); onClose(); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Couldn't remove"); }
  }
  return (
    <Sheet title={title} onClose={onClose} footer={<>
      {display ? <button className="btn ghost danger" onClick={remove}>{removing ? "Tap again to remove" : "Remove"}</button>
        : <button className="btn ghost" onClick={onClose}>Cancel</button>}
      <span style={{ flex: 1 }} />
      <button className="btn" disabled={saving || (!!display && !name.trim())} onClick={save}>{saving ? "Saving…" : "Save"}</button>
    </>}>
      <div className="form">
        {display && (<>
          <label className="field-label">Name</label>
          <input className="input" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} placeholder="e.g. Kitchen" />
          <label className="field-label">Style</label>
          <Segmented value={layout} options={STYLE_OPTS} onChange={(v) => setLayout(v as Layout)} />
          <p className="muted connect-note">
            {layout === "large" ? "For a big wall screen: a week at a glance." : layout === "compact" ? "For a touch screen, like a 10in kitchen display."
              : layout === "small" ? "For a 5.5in kiosk like an Echo Show 5: slimmer menu and sections, no top bar to start with." : "For a phone held in the hand."}
            {layout !== display.layout && " The screen switches as soon as you save."}
          </p>
          {display.own_setup
            ? <p className="muted connect-note">This screen has its own setup. <button type="button" className="link-btn" style={{ display: "inline", margin: 0 }} onClick={followStyle}>Use the {STYLE_LABEL[layout].toLowerCase()} settings instead</button></p>
            : <p className="muted connect-note">Uses the {STYLE_LABEL[display.layout as Layout].toLowerCase()} settings until you change something below.</p>}
        </>)}
        <label className="field-label">Sections in the menu</label>
        <div className="section-toggles">
          {SECTIONS.map((x) => (
            <div key={x} className="set-row"><span>{SECTION_LABEL[x]}</span>
              <button className={"toggle" + (sections.includes(x) ? " on" : "")} aria-pressed={sections.includes(x)}
                aria-label={`Show ${SECTION_LABEL[x]}`} disabled={sections.includes(x) && sections.length === 1}
                onClick={() => toggle(x)}><span /></button>
            </div>
          ))}
          <div className="set-row muted"><span>Settings</span><span>Always shown</span></div>
        </div>
        <label className="field-label">Opens on</label>
        <div className="chip-row">
          {shown.map((x) => (
            <button key={x} type="button" className={"chip-btn" + (opensOn === x ? " on" : "")} onClick={() => setStart(x)}>{SECTION_LABEL[x]}</button>
          ))}
        </div>
        {layout === "compact" && menu.length > BAR_MAX + 1 && (<>
          <label className="field-label">Bottom bar when upright</label>
          <p className="muted connect-note">A compact screen stood on its end has its menu along the bottom. Pick up to {BAR_MAX} tabs for the bar; the rest go under More.</p>
          <div className="chip-row">
            {menu.map((x) => (
              <button key={x} type="button" className={"chip-btn" + (inBar.includes(x) ? " on" : "")} aria-pressed={inBar.includes(x)} onClick={() => toggleBar(x)}>{TAB_LABEL[x]}</button>
            ))}
          </div>
        </>)}
        <div className="set-row"><span>Top bar <em className="muted">clock, date and weather</em></span>
          <button className={"toggle" + (topBar ? " on" : "")} aria-pressed={topBar} aria-label="Show the top bar"
            onClick={() => setTopBar(!topBar)}><span /></button>
        </div>
        <div className="set-row"><span>Settings in the menu <em className="muted">off: hold the menu for a moment to open Settings</em></span>
          <button className={"toggle" + (settingsTab ? " on" : "")} aria-pressed={settingsTab} aria-label="Settings in the menu"
            onClick={() => setSettingsTab(!settingsTab)}><span /></button>
        </div>
        <div className="set-row"><span>Home Assistant's header <em className="muted">its menu button and "Moonlight" above, when opened from the sidebar</em></span>
          <button className={"toggle" + (haHeader ? " on" : "")} aria-pressed={haHeader} aria-label="Show Home Assistant's header"
            onClick={() => setHaHeader(!haHeader)}><span /></button>
        </div>
        {layout !== "phone" && (
          <div className="set-row"><span>Menu on the right <em className="muted">for a screen whose left edge is hard to see</em></span>
            <button className={"toggle" + (menuRight ? " on" : "")} aria-pressed={menuRight} aria-label="Menu on the right"
              onClick={() => setMenuRight(!menuRight)}><span /></button>
          </div>
        )}
        {display && viewers && viewers.length > 0 && (<>
          <label className="field-label">Open cameras in</label>
          <p className="muted connect-note">A kiosk app with its own camera viewer (like Kiosk Satellite) can show the cameras itself, with smoother video: Security in the menu then opens its camera overview straight away.</p>
          <div className="player-list">
            <button type="button" className={"player-row" + (viewer === "" ? " on" : "")} onClick={() => setViewer("")}>
              <span className="player-main"><b>Moonlight</b><span>Live video in Security</span></span>
            </button>
            {viewers.map((v) => (
              <button type="button" key={v.entity_id} className={"player-row" + (viewer === v.entity_id ? " on" : "")} onClick={() => setViewer(v.entity_id)}>
                <span className="player-main"><b>{v.name}</b><span>{v.options.filter((o) => o.toLowerCase() !== "closed").join(", ") || v.entity_id}</span></span>
              </button>
            ))}
          </div>
        </>)}
        {display && kiosks && kiosks.length > 0 && (<>
          <label className="field-label">Assist button</label>
          <p className="muted connect-note">On a kiosk whose app listens for its own wake word (like Kiosk Satellite), the microphone button can start that app's assistant instead of listening in Moonlight.</p>
          <div className="player-list">
            <button type="button" className={"player-row" + (kioskAssist === "" ? " on" : "")} onClick={() => setKioskAssist("")}>
              <span className="player-main"><b>Moonlight</b><span>Listens in this page</span></span>
            </button>
            {kiosks.map((k) => (
              <button type="button" key={k.action} className={"player-row" + (kioskAssist === k.action ? " on" : "")} onClick={() => setKioskAssist(k.action)}>
                <span className="player-main"><b>{k.name}</b><span>{k.action}</span></span>
              </button>
            ))}
          </div>
        </>)}
        {display && shown.includes("today") && <TodayEditor value={today} onChange={setToday} />}
        <label className="field-label">Speaker</label>
        <p className="muted connect-note">{SPEAKER_WHERE[layout]}. Speakers come from Home Assistant; with Music Assistant, Sonos and others appear here.</p>
        {playersError && <div className="form-error">{playersError}</div>}
        {!players && !playersError && <div className="screens-empty">Asking Home Assistant…</div>}
        <div className="player-list">
          <button type="button" className={"player-row" + (speaker === "" ? " on" : "")} onClick={() => setSpeaker("")}>
            <span className="player-main"><b>None</b><span>No Now playing on this screen</span></span>
          </button>
          {(players ?? []).map((p) => (
            <button type="button" key={p.entity_id} className={"player-row" + (speaker === p.entity_id ? " on" : "")} onClick={() => setSpeaker(p.entity_id)}>
              <span className="player-main"><b>{p.name}</b><span>{p.entity_id} · {p.state}</span></span>
              {p.music_assistant && <span className="tag ma">Music Assistant</span>}
            </button>
          ))}
        </div>
        <label className="field-label">Photo screensaver starts after</label>
        <Segmented value={String(idle)} options={IDLE_OPTS} onChange={(v) => setIdle(Number(v))} />
      </div>
    </Sheet>
  );
}

/** Settings › Screens › (a screen) › Today: the cards beside what's coming up, whose tasks, and shortcut buttons. */
function TodayEditor({ value, onChange }: { value: TodaySetup; onChange: (v: TodaySetup) => void }) {
  const { api, people } = useApp();
  const on = value.cards;
  const off = TODAY_CARDS.filter((c) => !on.includes(c));
  const [ents, setEnts] = useState<{ toggles: ShortcutEntity[]; speakers: ShortcutEntity[] } | null>(null);
  const [entsError, setEntsError] = useState("");
  const wantsEnts = on.includes("shortcuts");
  useEffect(() => {
    if (wantsEnts && !ents) api.shortcutEntities().then(setEnts).catch((e) => setEntsError(e instanceof ApiError ? e.message : "Couldn't ask Home Assistant"));
  }, [api, wantsEnts, ents]);
  const set = (patch: Partial<TodaySetup>) => onChange({ ...value, ...patch });
  function move(c: TodayCard, by: number) {
    const i = on.indexOf(c), j = i + by;
    if (j < 0 || j >= on.length) return;
    const next = [...on]; [next[i], next[j]] = [next[j], next[i]];
    set({ cards: next });
  }
  const whose = value.tasks_people;
  return (<>
    <label className="field-label">Today</label>
    <p className="muted connect-note">What sits beside "Coming up" on Today, in this order.</p>
    <div className="section-toggles">
      {[...on, ...off].map((c) => (
        <div key={c} className="set-row"><span>{TODAY_CARD_LABEL[c]}</span>
          <span className="today-card-ctl">
            {on.includes(c) && <>
              <button type="button" className="np-btn small" aria-label={`Move ${TODAY_CARD_LABEL[c]} up`} disabled={on.indexOf(c) === 0} onClick={() => move(c, -1)}>↑</button>
              <button type="button" className="np-btn small" aria-label={`Move ${TODAY_CARD_LABEL[c]} down`} disabled={on.indexOf(c) === on.length - 1} onClick={() => move(c, 1)}>↓</button>
            </>}
            <button className={"toggle" + (on.includes(c) ? " on" : "")} aria-pressed={on.includes(c)} aria-label={`Show ${TODAY_CARD_LABEL[c]}`}
              onClick={() => set({ cards: on.includes(c) ? on.filter((x) => x !== c) : [...on, c] })}><span /></button>
          </span>
        </div>
      ))}
    </div>
    {on.includes("tasks") && people.length > 0 && (<>
      <label className="field-label">Whose tasks</label>
      <div className="chip-row">
        <button type="button" className={"chip-btn" + (whose.length === 0 ? " on" : "")} onClick={() => set({ tasks_people: [] })}>The children</button>
        {people.map((p) => (
          <button key={p.id} type="button" className={"chip-btn" + (whose.includes(p.id) ? " on" : "")}
            onClick={() => set({ tasks_people: whose.includes(p.id) ? whose.filter((x) => x !== p.id) : [...whose, p.id] })}>{p.name}</button>
        ))}
      </div>
    </>)}
    {on.includes("shortcuts") && (<>
      <label className="field-label">Shortcuts</label>
      {value.shortcuts.length === 0 && <p className="muted connect-note">Buttons for lights, switches, scripts and scenes in Home Assistant, or to announce something on your speakers.</p>}
      <div className="player-list">
        {value.shortcuts.map((sc, i) => (
          <div key={sc.id} className="player-row">
            <span className="sc-emoji">{sc.emoji || (sc.kind === "announce" ? "📢" : "💡")}</span>
            <span className="player-main"><b>{sc.label}</b><span>{sc.kind === "announce" ? `Announce on ${nameList(sc.targets ?? [], ents?.speakers)}` : nameList([sc.entity_id ?? ""], ents?.toggles)}</span></span>
            <button type="button" className="np-btn small" aria-label={`Move ${sc.label} up`} disabled={i === 0}
              onClick={() => { const n = [...value.shortcuts]; [n[i - 1], n[i]] = [n[i], n[i - 1]]; set({ shortcuts: n }); }}>↑</button>
            <button type="button" className="link-btn danger" onClick={() => set({ shortcuts: value.shortcuts.filter((x) => x !== sc) })}>Remove</button>
          </div>
        ))}
      </div>
      {entsError && <div className="form-error">{entsError}</div>}
      {ents && value.shortcuts.length < 12 && <AddShortcut ents={ents} onAdd={(sc) => set({ shortcuts: [...value.shortcuts, sc] })} />}
    </>)}
  </>);
}

function nameList(ids: string[], known: ShortcutEntity[] | undefined): string {
  return ids.map((id) => known?.find((k) => k.entity_id === id)?.name ?? id).join(", ");
}

const PICK_GROUPS: { key: string; label: string; domains?: string[] }[] = [
  { key: "light", label: "Lights", domains: ["light"] }, { key: "scene", label: "Scenes", domains: ["scene"] },
  { key: "script", label: "Scripts", domains: ["script"] }, { key: "switch", label: "Switches", domains: ["switch", "input_boolean"] },
  { key: "other", label: "Fans and buttons", domains: ["fan", "button", "input_button"] }, { key: "all", label: "Everything" },
];
const KIND_NAME: Record<string, string> = { light: "Light", scene: "Scene", script: "Script", switch: "Switch", input_boolean: "Toggle helper",
  fan: "Fan", button: "Button", input_button: "Button helper" };

function AddShortcut({ ents, onAdd }: { ents: { toggles: ShortcutEntity[]; speakers: ShortcutEntity[] }; onAdd: (sc: Shortcut) => void }) {
  const [kind, setKind] = useState<"toggle" | "announce">("toggle");
  const [entity, setEntity] = useState("");
  const [targets, setTargets] = useState<string[]>([]);
  const [label, setLabel] = useState("");
  const [emoji, setEmoji] = useState("");
  const [group, setGroup] = useState("light");
  const [q, setQ] = useState("");
  const [lastAuto, setLastAuto] = useState("");
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const inGroup = (id: string) => { const d = id.split(".")[0]; const g = PICK_GROUPS.find((x) => x.key === group)!; return !g.domains || g.domains.includes(d); };
  // Searching looks everywhere; otherwise the chosen kind, by name.
  const found = ents.toggles.filter((t) => (words.length ? true : inGroup(t.entity_id))
    && words.every((w) => t.name.toLowerCase().includes(w) || t.entity_id.includes(w)))
    .sort((a, b) => a.name.localeCompare(b.name));
  const ready = label.trim() && (kind === "toggle" ? !!entity : targets.length > 0);
  function add() {
    onAdd({ id: Math.random().toString(36).slice(2, 10), label: label.trim(), emoji: emoji.trim(), kind,
      ...(kind === "toggle" ? { entity_id: entity } : { targets }) });
    setEntity(""); setTargets([]); setLabel(""); setEmoji(""); setQ(""); setLastAuto("");
  }
  return (
    <div className="add-shortcut">
      <Segmented value={kind} onChange={(v) => setKind(v as "toggle" | "announce")}
        options={[{ value: "toggle", label: "Light, scene or script" }, { value: "announce", label: "Announcement" }]} />
      {kind === "toggle" ? (<>
        <div className="chip-row">
          {PICK_GROUPS.map((g) => (
            <button key={g.key} type="button" className={"chip-btn" + (group === g.key ? " on" : "")} onClick={() => setGroup(g.key)}>{g.label}</button>
          ))}
        </div>
        <input className="input" type="search" placeholder="Search by name" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="player-list pick-list">
          {found.slice(0, 60).map((t) => (
            <button type="button" key={t.entity_id} className={"player-row" + (entity === t.entity_id ? " on" : "")} onClick={() => {
              setEntity(t.entity_id);
              if (!label.trim() || label === lastAuto) { setLabel(t.name.slice(0, 30)); setLastAuto(t.name.slice(0, 30)); }
            }}>
              <span className="player-main"><b>{t.name}</b><span>{KIND_NAME[t.entity_id.split(".")[0]] ?? t.entity_id.split(".")[0]}{t.state && !["unknown", "scening"].includes(t.state) && !t.entity_id.startsWith("scene.") ? ` · ${t.state}` : ""}</span></span>
            </button>
          ))}
          {found.length === 0 && <span className="muted">Nothing matches.</span>}
          {found.length > 60 && <span className="muted">{found.length - 60} more: search to narrow it down.</span>}
        </div>
      </>) : (
        <div className="chip-row">
          {ents.speakers.map((sp) => (
            <button key={sp.entity_id} type="button" className={"chip-btn" + (targets.includes(sp.entity_id) ? " on" : "")}
              onClick={() => { setTargets(targets.includes(sp.entity_id) ? targets.filter((x) => x !== sp.entity_id) : [...targets, sp.entity_id]); if (!label.trim()) setLabel("Announce"); }}>
              {sp.name}
            </button>
          ))}
          {ents.speakers.length === 0 && <span className="muted">No speakers or voice satellites in Home Assistant.</span>}
        </div>
      )}
      <div className="add-shortcut-row">
        <input className="input" style={{ width: "4.5rem", textAlign: "center" }} maxLength={8} placeholder="💡" value={emoji} onChange={(e) => setEmoji(e.target.value)} aria-label="Emoji" />
        <input className="input" maxLength={30} placeholder="Button name" value={label} onChange={(e) => setLabel(e.target.value)} />
        <button type="button" className="btn" disabled={!ready} onClick={add}>Add</button>
      </div>
    </div>
  );
}

function PairSheet({ onClose }: { onClose: () => void }) {
  const { api, askPin, toast } = useApp();
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [layout, setLayout] = useState<Layout | "auto">("auto");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const valid = /^\d{6}$/.test(code);

  async function submit() {
    if (!valid || busy) return;
    const pin = await askPin("Pair a screen or phone");
    if (!pin) return;
    setBusy(true);
    try {
      const d = await api.approveDisplay(code, name.trim(), layout === "auto" ? null : layout, pin);
      toast(`${d.name} paired`);
      onClose();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't pair that screen");
    } finally { setBusy(false); }
  }

  return (
    <Sheet title="Pair a screen or phone" onClose={onClose} footer={<>
      <button className="btn ghost" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={!valid || busy} onClick={submit}>Pair</button>
    </>}>
      <div className="form">
        <div className="field-label">Code shown on the screen or in the app</div>
        <input className="input big pair-code-input" inputMode="numeric" autoComplete="one-time-code" placeholder="000000"
          maxLength={7} value={code} autoFocus
          onChange={(e) => { setCode(e.target.value.replace(/\D/g, "").slice(0, 6)); setError(null); }}
          onKeyDown={(e) => e.key === "Enter" && submit()} />
        <div className="field-label">Name</div>
        <input className="input" placeholder="e.g. Kitchen" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
        <div className="chip-row">
          {["Hallway", "Kitchen", "Living room", "Bedroom"].map((n) => (
            <button key={n} className={"chip-btn" + (name === n ? " on" : "")} onClick={() => setName(n)}>{n}</button>
          ))}
        </div>
        <div className="field-label">Style (screens only)</div>
        <Segmented value={layout} onChange={setLayout} options={[{ value: "auto", label: "By its size" }, ...STYLE_OPTS]} />
        {error && <div className="form-error">{error}</div>}
      </div>
    </Sheet>
  );
}

/** In Home Assistant's frame (ingress), where a device has no pairing of its own until it's made a screen. */
const IN_HOME_ASSISTANT = (() => { try { return window.self !== window.top; } catch { return true; } })();

/** Make the device Moonlight is open on (inside Home Assistant) a screen: a name and style, then it reloads as that screen. */
function ClaimSheet({ onClose }: { onClose: () => void }) {
  const { api, askPin, toast, style } = useApp();
  const [name, setName] = useState("");
  const [layout, setLayout] = useState<Layout>(style === "phone" ? "compact" : style);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit() {
    if (busy) return;
    const pin = await askPin("Make this device a screen");
    if (!pin) return;
    setBusy(true);
    try {
      const d = await api.claimThisDevice(name.trim(), layout, pin);
      toast(`This device is now ${d.name}`);
      onClose();
      setTimeout(() => location.reload(), 800); // reopen as the screen, with its own setup
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't make this device a screen");
    } finally { setBusy(false); }
  }
  return (
    <Sheet title="Make this device a screen" onClose={onClose} footer={<>
      <button className="btn ghost" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy} onClick={submit}>Make it a screen</button>
    </>}>
      <div className="form">
        <p className="muted">It keeps opening through Home Assistant, but gets its own name, style and choice of sections
          under Settings › Screens, like a paired screen.</p>
        <div className="field-label">Name</div>
        <input className="input" placeholder="e.g. Office" value={name} maxLength={60} autoFocus onChange={(e) => setName(e.target.value)} />
        <div className="field-label">Style</div>
        <Segmented value={layout} onChange={setLayout} options={STYLE_OPTS} />
        {error && <div className="form-error">{error}</div>}
      </div>
    </Sheet>
  );
}

function photoCount(n: number) { return `${n} photo${n === 1 ? "" : "s"}`; }

function albumNames(ids: string[], albums: ImmichAlbum[] | undefined): string {
  const names = ids.map((id) => albums?.find((a) => a.id === id)?.name).filter(Boolean) as string[];
  return names.length === ids.length && names.length <= 3 ? names.join(", ") : `${ids.length} album${ids.length === 1 ? "" : "s"}`;
}

function sourceText(c: ImmichConfig, albums: ImmichAlbum[] | undefined): string {
  if (c.festive_now) return "Festive and winter albums (December)";
  const parts = [
    c.mode === "all" ? `All albums${c.excluded_album_ids.length ? ` except ${albumNames(c.excluded_album_ids, albums)}` : ""}`
      : c.album_ids.length ? albumNames(c.album_ids, albums) : "",
    c.favorites ? "favourites" : "", c.memories ? "on this day" : "",
  ].filter(Boolean);
  return parts.length ? parts.join(" + ") : "No albums chosen yet";
}

function statusText(c: ImmichConfig): string {
  if (c.status === "auth_failed") return "Immich stopped accepting the API key · showing landscapes until it's replaced";
  if (c.status === "error") return `Can't reach Immich${c.last_error ? `: ${c.last_error}` : ""} · ${c.photo_count ? "showing the photos it had" : "showing landscapes"}`;
  if (c.status === "pending") return "Checking Immich…";
  return `${photoCount(c.photo_count)}${c.version ? ` · Immich ${c.version}` : ""}`;
}

/** Settings > Photo screensaver: photos from Immich, how long per photo, when to start. */
export function ScreensaverPanel({ onScreensaver }: { onScreensaver: () => void }) {
  const { api, settings, askPin, toast } = useApp();
  const [cfg] = useData((a) => a.immich(), ["photos"], []);
  const [albums] = useData((a) => (cfg?.configured ? a.immichAlbums().catch(() => undefined) : Promise.resolve(undefined)), ["photos"], [cfg?.configured]);
  const [editing, setEditing] = useState(false);
  async function save(patch: Partial<Settings>, why: string) {
    const pin = await askPin(why);
    if (!pin) return;
    try { await api.updateSettings({ ...patch, pin }); toast("Saved"); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Couldn't save"); }
  }
  async function disconnect() {
    const pin = await askPin("Disconnect Immich? The screensaver goes back to painted landscapes (nothing changes in Immich).");
    if (!pin) return;
    try { await api.disconnectImmich(pin); toast("Immich disconnected"); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Couldn't disconnect"); }
  }
  const secs = settings?.screensaver_seconds ?? 10;
  return (
    <section className="panel immich-panel">
      <div className="cal-panel-head">
        <h2 className="panel-title">Photo screensaver</h2>
        {cfg && !cfg.configured && <button className="btn small" onClick={() => setEditing(true)}><IconPhotos size={20} /> Connect Immich</button>}
      </div>
      {cfg && !cfg.configured && (
        <p className="muted cal-intro">
          Show photos from your <b>Immich</b> server: choose albums, favourites or "on this day" memories. Moonlight
          fetches them for the screens, so the screens never need Immich's address or key. Until then the screensaver
          shows painted landscapes.
        </p>
      )}
      {cfg?.configured && (
        <div className="acct">
          <div className="acct-head">
            <span className={`status-dot s-${cfg.status === "pending" ? "ok" : cfg.status}`} aria-label={cfg.status} />
            <div className="acct-name">
              <b>{sourceText(cfg, albums)}</b>
              <span className={cfg.status !== "ok" ? `s-${cfg.status}` : undefined}>Immich at {cfg.server_url} · {statusText(cfg)}</span>
            </div>
            <div className="acct-actions">
              <button className="btn small" onClick={() => setEditing(true)}>{cfg.status === "auth_failed" ? "Replace key" : "Choose photos"}</button>
              <button className="btn ghost small danger" onClick={disconnect}>Disconnect</button>
            </div>
          </div>
        </div>
      )}
      <div className="set-col"><span>Each photo for</span>
        <Segmented value={String(secs)} onChange={(v) => save({ screensaver_seconds: Number(v) }, "Change photo timing")}
          options={[5, 10, 20, 30, 60].map((v) => ({ value: String(v), label: `${v}s` }))} />
      </div>
      <div className="set-col"><span>When and where each photo was taken</span>
        <Segmented value={settings?.photo_details === false ? "hide" : "show"}
          onChange={(v) => save({ photo_details: v === "show" }, "Change photo details")}
          options={[{ value: "show", label: "Show" }, { value: "hide", label: "Hide" }]} />
      </div>
      <div className="set-col"><span>Countdowns on the screensaver</span>
        <Segmented value={settings?.screensaver_countdowns ? "show" : "hide"}
          onChange={(v) => save({ screensaver_countdowns: v === "show" }, "Change screensaver countdowns")}
          options={[{ value: "show", label: "Show" }, { value: "hide", label: "Hide" }]} />
      </div>
      <div className="set-col"><span>While music plays on the screen's speaker</span>
        <Segmented value={settings?.screensaver_music === "card" ? "card" : "full"}
          onChange={(v) => save({ screensaver_music: v as "full" | "card" }, "Change screensaver music")}
          options={[{ value: "full", label: "Album art" }, { value: "card", label: "Small card" }]} />
      </div>
      {cfg?.configured && <HiddenPhotos />}
      <p className="muted connect-note">Places use your Home Assistant zones (like Home) when a photo was taken inside one, otherwise the town.</p>
      <p className="muted connect-note">When each screen starts the screensaver is set per screen under Screens.</p>
      <div className="set-row"><span>Try it</span><button className="btn ghost" onClick={onScreensaver}>Show now</button></div>
      {editing && cfg && <ImmichSheet cfg={cfg} onClose={() => setEditing(false)} />}
    </section>
  );
}

/** Photos hidden with the screensaver's eye button, newest first, each with "Show again" (back into its albums). */
const HIDDEN_PAGE = 12;

/** Photos hidden with the screensaver's eye button: just the count until opened, then newest first a page at a time,
 * each with "Show again" (back into its albums). */
function HiddenPhotos() {
  const { api, askPin, toast } = useApp();
  const [count] = useData((a) => a.hiddenPhotos(0).then((r) => r.total), ["photos"], []);
  const [open, setOpen] = useState(false);
  const [pages, setPages] = useState(1);
  const [page] = useData((a) => (open ? a.hiddenPhotos(pages * HIDDEN_PAGE) : Promise.resolve(null)), ["photos"], [open, pages]);
  if (!count) return null;
  async function restore(id: string) {
    const pin = await askPin("Show this photo on the screensaver again? It goes back into the albums it was taken out of.");
    if (!pin) return;
    try { await api.restorePhoto(id, pin); toast("Photo back on the screensaver"); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Couldn't show it again"); }
  }
  const list = page?.photos ?? [];
  return (
    <div className="set-col hidden-photos">
      <div className="set-row hidden-head"><span>Hidden photos ({count})</span>
        <button className="btn ghost small" aria-expanded={open} onClick={() => { setOpen(!open); setPages(1); }}>{open ? "Hide list" : "Show"}</button>
      </div>
      {open && <div className="hidden-grid">
        {list.map((h) => (
          <div key={h.id} className="hidden-photo">
            <img src={h.url} alt="" loading="lazy" />
            <small>{h.albums.length ? `From ${h.albums.map((a) => a.name).join(", ")}` : "Not in an album"}</small>
            <button className="btn ghost small" onClick={() => restore(h.id)}>Show again</button>
          </div>
        ))}
      </div>}
      {open && page && page.total > list.length && <button className="btn ghost small" onClick={() => setPages(pages + 1)}>Show more</button>}
    </div>
  );
}

/** Connect Immich (address + API key, tested before saving) and choose what the screensaver shows. */
function ImmichSheet({ cfg, onClose }: { cfg: ImmichConfig; onClose: () => void }) {
  const { api, askPin, toast } = useApp();
  const [url, setUrl] = useState(cfg.server_url);
  const [key, setKey] = useState("");
  const [albums, setAlbums] = useState<ImmichAlbum[] | null>(null);
  const [mode, setMode] = useState<ImmichMode>(cfg.mode ?? "albums");
  const [chosen, setChosen] = useState<string[]>(cfg.album_ids);
  const [excluded, setExcluded] = useState<string[]>(cfg.excluded_album_ids ?? []);
  const [festive, setFestive] = useState(cfg.festive ?? true);
  const [favorites, setFavorites] = useState(cfg.favorites);
  const [memories, setMemories] = useState(cfg.memories);
  const [skipCert, setSkipCert] = useState(cfg.skip_cert_check);
  const https = /^https:/i.test(url.trim());
  const [pin, setPin] = useState<string | null>(null);
  const [busy, setBusy] = useState<"test" | "save" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checked, setChecked] = useState<string | null>(null);
  const changedLogin = url.trim() !== cfg.server_url || !!key.trim();
  const canTest = /^https?:\/\/\S+/.test(url.trim()) && (!!key.trim() || cfg.key_set);

  useEffect(() => {
    if (!cfg.configured || cfg.status === "auth_failed") return;
    api.immichAlbums().then(setAlbums).catch((e) => setError(e instanceof ApiError ? e.message : "Couldn't load the albums"));
  }, [api, cfg.configured, cfg.status]);

  async function getPin(why: string) {
    if (pin) return pin;
    const p = await askPin(why);
    if (p) setPin(p);
    return p;
  }
  async function test() {
    if (!canTest || busy) return;
    const p = await getPin("Test the Immich connection");
    if (!p) return;
    setBusy("test"); setError(null); setChecked(null);
    try {
      const r = await api.testImmich({ server_url: url.trim(), api_key: key.trim() || undefined, skip_cert_check: https && skipCert, pin: p });
      setAlbums(r.albums);
      setChecked(`Connected${r.version ? ` to Immich ${r.version}` : ""} · ${r.albums.length} album${r.albums.length === 1 ? "" : "s"}`);
    } catch (e) {
      setAlbums(null);
      setError(e instanceof ApiError ? e.message : "Couldn't reach Immich. Check the address and try again.");
    } finally { setBusy(null); }
  }
  async function save() {
    if (!canTest || busy) return;
    const p = await getPin(cfg.configured ? "Change the screensaver photos" : "Connect Immich");
    if (!p) return;
    setBusy("save"); setError(null);
    try {
      const r = await api.saveImmich({ server_url: url.trim(), api_key: key.trim() || undefined, mode, album_ids: chosen, excluded_album_ids: excluded, festive, favorites, memories, skip_cert_check: https && skipCert, pin: p });
      toast(r.status === "ok" ? `Saved · ${photoCount(r.photo_count)}` : "Saved, but Immich can't be reached right now");
      onClose();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't save");
    } finally { setBusy(null); }
  }
  const flip = (xs: string[], id: string) => (xs.includes(id) ? xs.filter((x) => x !== id) : [...xs, id]);
  const isOn = (id: string) => (mode === "all" ? !excluded.includes(id) : chosen.includes(id));
  const toggle = (id: string) => (mode === "all" ? setExcluded((x) => flip(x, id)) : setChosen((c) => flip(c, id)));
  const nothing = mode === "albums" && !chosen.length && !favorites && !memories;

  return (
    <Sheet title={cfg.configured ? "Screensaver photos" : "Connect Immich"} onClose={onClose} footer={<>
      <button className="btn ghost" onClick={onClose}>Cancel</button>
      <span style={{ flex: 1 }} />
      <button className="btn ghost" disabled={!canTest || !!busy} onClick={test}>{busy === "test" ? "Testing…" : "Test connection"}</button>
      <button className="btn" disabled={!canTest || !!busy || (!cfg.configured && !albums)} onClick={save}>{busy === "save" ? "Saving…" : "Save"}</button>
    </>}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); test(); }}>
        <label className="field-label">Immich address</label>
        <input className="input" placeholder="http://192.168.1.10:2283" value={url} autoCapitalize="off" spellCheck={false}
          onChange={(e) => { setUrl(e.target.value); setChecked(null); }} autoFocus={!cfg.configured} />
        <label className="field-label">API key</label>
        <input className="input" type="password" autoComplete="new-password" value={key}
          placeholder={cfg.key_set ? "Saved · type a new key to replace it" : "Paste the key from Immich"}
          onChange={(e) => { setKey(e.target.value); setChecked(null); }} />
        {https && (
          <div className="set-row"><span>Skip certificate check</span>
            <button type="button" className={"toggle" + (skipCert ? " on" : "")} onClick={() => { setSkipCert(!skipCert); setChecked(null); }}
              aria-pressed={skipCert} aria-label="Skip certificate check"><span /></button>
          </div>
        )}
        {https && skipCert && <p className="muted connect-note">For a self-signed certificate, or one made for a domain name while you enter the IP address. Only use it on your home network.</p>}
        <p className="muted connect-note">
          In Immich: Account Settings › API Keys › New API Key (permissions album.read, asset.read and asset.view;
          memory.read for "on this day"; albumAsset.delete and albumAsset.create so the screensaver's hide button can take a photo
          out of its album). The key stays on this Moonlight add-on and is never sent to the screens.
          {api.mode === "demo" && " (Demo: any address and key work; the key “wrong” is rejected.)"}
        </p>
        {error && <div className="connect-error" role="alert">{error}</div>}
        {checked && <div className="immich-ok" role="status">{checked}</div>}
        {albums && (<>
          <div className="set-col"><span>Show</span>
            <Segmented value={mode} onChange={setMode}
              options={[{ value: "albums", label: "Chosen albums" }, { value: "all", label: "All albums" }]} />
          </div>
          <label className="field-label">{mode === "all" ? "Albums to show (tap one to leave it out)" : "Albums to show"}</label>
          {albums.length === 0 && <p className="muted connect-note">No albums in this Immich account yet.</p>}
          <div className="chip-row immich-albums">
            {albums.map((a) => (
              <button type="button" key={a.id} className={"chip-btn" + (isOn(a.id) ? " on" : mode === "all" ? " off" : "")}
                aria-pressed={isOn(a.id)} onClick={() => toggle(a.id)}>
                {a.name} <span>{a.asset_count}</span>
              </button>
            ))}
          </div>
          {mode === "all" && <p className="muted connect-note">New albums made in Immich are shown too, unless you leave them out here.</p>}
          <div className="set-row"><span>Christmas albums only in December</span>
            <button type="button" className={"toggle" + (festive ? " on" : "")} onClick={() => setFestive(!festive)} aria-pressed={festive}
              aria-label="Christmas albums only in December"><span /></button>
          </div>
          {festive && <p className="muted connect-note">
            Albums with Christmas, Xmas, festive, Yule, Advent, Santa, nativity, carol or Boxing Day in their name are hidden
            until December. In December only those, winter albums (winter, snow, frost, skiing…) and "on this day" are shown.
          </p>}
          <div className="set-row"><span>Also show favourites</span>
            <button type="button" className={"toggle" + (favorites ? " on" : "")} onClick={() => setFavorites(!favorites)} aria-pressed={favorites} aria-label="Also show favourites"><span /></button>
          </div>
          <div className="set-row"><span>Also show "on this day" memories</span>
            <button type="button" className={"toggle" + (memories ? " on" : "")} onClick={() => setMemories(!memories)} aria-pressed={memories} aria-label="Also show on this day memories"><span /></button>
          </div>
          {nothing && <p className="muted connect-note">Choose at least one album (or favourites) to show photos.</p>}
          <p className="muted connect-note">
            The screensaver plays one whole album at a time, choosing recently changed albums most often and "on this day"
            first. Photos only (videos are skipped). New photos added in Immich show up within a few minutes.
          </p>
        </>)}
        {!albums && !cfg.configured && <p className="muted connect-note">Test the connection to choose albums.</p>}
        {changedLogin && cfg.configured && <p className="muted connect-note">A new address or key is checked with Immich when you save.</p>}
        <button type="submit" hidden />
      </form>
    </Sheet>
  );
}
