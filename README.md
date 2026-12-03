# Moonlight

Self-hosted family wall calendar for kitchen and hallway screens, packaged as a Home Assistant add-on.
Version 0.3: demo family data; iCloud calendar sync and read-only calendar links (Settings > Calendars); photo
screensaver from Immich; speaker controls and album art through Music Assistant.

| Folder | What it is |
|---|---|
| `API.md` | The HTTP + WebSocket contract shared by backend and frontend |
| `seed/demo.json` | Demo family (4 people, events, chores, rewards, lists, meals), dates relative to today |
| `backend/` | Python FastAPI + SQLite. `cd backend && python3 -m moonlight` (port 8091). Tests: `python3 -m pytest tests` |
| `frontend/` | React + TypeScript (Vite). `npm ci && npm run build` -> `dist/` served by the backend |
| `addon/` | Home Assistant add-on (config.yaml, multi-stage Dockerfile built from the repo root, DOCS.md). It is listed in [home-assistant-apps](https://github.com/chris-standley/home-assistant-apps) |
| `custom_components/moonlight/` | HACS custom integration: Moonlight people, chores, stars, lists, meals and calendars as HA entities and services. See its [README](custom_components/moonlight/README.md) |
| `tests/` | Tests for the integration (`python3 -m pytest tests`; `tests/ha/` needs pytest-homeassistant-custom-component) |
| `apple/` | Native iPhone, iPad and Apple TV apps (SwiftUI, iOS/tvOS 18). Open `apple/Moonlight.xcodeproj` in Xcode 16+. See its [README](apple/README.md) |
| `screenshots/` | Every view at large (2560x1440), compact (1920x1200 at 2x zoom, landscape and `portrait/`) and phone sizes |

## Install on Home Assistant

Moonlight is listed in [chris-standley/home-assistant-apps](https://github.com/chris-standley/home-assistant-apps),
alongside the other apps there.

1. Settings > Apps > App Store > ⋮ > Repositories, add `https://github.com/chris-standley/home-assistant-apps`.
2. **Moonlight** > Install (⋮ > Check for updates if it is not listed yet), set the options, Start, Show in sidebar.
3. Options: `demo` (seed the demo family into an empty database, default on) and `require_pairing` (default on).
   Weather and speakers are picked in Moonlight's Settings. The household timezone defaults to Home Assistant's.
4. Pair wall screens on port 8091 (below) and connect iCloud in Settings > Calendars.

The app page's Documentation tab ([addon/DOCS.md](addon/DOCS.md)) has the details.

HA doesn't build anything: `config.yaml` names prebuilt public images (`ghcr.io/chris-standley/{arch}-moonlight-addon`),
which `.github/workflows/addon.yml` builds for amd64 and aarch64 and pushes to GHCR on main when `version` in
`addon/config.yaml` is new (or on a manual run). Pull requests build both images and start them without pushing.
home-assistant-apps' `sync-moonlight` workflow then copies `addon/config.yaml`, `addon/DOCS.md` and the translations
into its `moonlight/` folder, so edit them here, not there.

To release: bump `version` in `addon/config.yaml` and `__version__` in `backend/moonlight/__init__.py` (CI checks
they match) and merge to main; HA then offers the update.

The integration releases separately: bump `version` in `custom_components/moonlight/manifest.json` and merge to
main. The `Integration release` workflow then publishes a GitHub release tagged `v<version>`, which is what HACS
offers as the update. Integration changes merged without a version bump are not offered.

Build an image locally from the repo root: `docker build -f addon/Dockerfile --build-arg
BUILD_FROM=ghcr.io/home-assistant/amd64-base-python:3.12-alpine3.20 .` (the Dockerfile builds the frontend itself).
A local add-on copied into `/addons` is not set up: HA builds those from the add-on folder alone, and this image
needs the whole repo.

## Screens

Every screen opens `http://<ha-host>:8091/display`; its style is set when it's paired (and can be changed in
Settings > Screens), guessed from the window size until then. Older `/display/hallway` and `/display/kitchen`
addresses still work.
- Large: a big wall screen, e.g. 27in 2560x1440 at browser zoom 1 (root font 20px). Opens on the week calendar.
- Compact: a small touch screen, e.g. Touch Display 2, 1920x1200, TouchKio at 2x zoom = 960x600 CSS px. Opens on Today.
  Mounted upright (1200x1920, 600x960 CSS px) it switches to a portrait arrangement of every section by itself: the
  `portrait` class on `.app` follows the app's own box, so the demo preview's "Compact portrait" frame shows it too.
  Upright, the menu is a bottom bar: up to four tabs chosen per screen (setup `bar`, else the first four) and More.
  Under 540 CSS px tall and landscape it gets the `short` class instead: a slim rail of up to seven tabs and More (the
  `bar` picks first), a one-line top bar without countdowns or the music pill.
- Small: a 5.5in landscape kiosk such as an Echo Show 5 (960x480 CSS px, root font 14px). Laid out as a compact screen
  that is always `short`, plus the `small` class: Today in two columns (the shopping list keeps its own section),
  recipe filters on one sideways line, camera tiles as stills refreshed every 8 s rather than video. It starts with
  fewer sections and no top bar; the time and day then sit at the top of the menu. The preview's "Small 5.5in" frame
  shows it. Before pairing, a landscape window at least 900x400 but under 560 tall is guessed small, not phone.
- Any screen: Settings › Screens can turn its top bar off (setup `top_bar`), put its menu on the right (`menu_right`,
  landscape only, for a panel whose left edge is faded), and on a kiosk with its own camera viewer
  in Home Assistant (Kiosk Satellite's `select.<kiosk>_camera_view`) open its cameras there (setup `camera_viewer`):
  Security in its menu then opens the viewer's overview straight away instead of Moonlight's Security section.
- Any screen: `/display?section=energy` (or `security`, `today`, ...) opens on that section if the screen has it, so a
  kiosk button can open Moonlight straight on Energy.
- Phone: a phone browser, or the HA sidebar and companion app via ingress.
- iPhone, iPad and Apple TV: the native apps in [`apple/`](apple/README.md) find Moonlight on the network and pair with a code like the other screens.
- Kiosks need an emoji font for chore icons: `sudo apt install fonts-noto-color-emoji` on Raspberry Pi OS.

## Preview build

`npm run build:demo` builds one self-contained HTML file (`dist-demo/index.html`) that runs the whole app
against an in-browser copy of the API (`src/api/demo.ts`) seeded from `seed/demo.json`. Demo PIN: 1234.

## Pairing wall screens

On the add-on's LAN port every screen must be paired (HA users via ingress are already signed in). Open
`http://<ha-host>:8091/display` on the kiosk: it shows a 6-digit code. In Moonlight (HA sidebar or phone)
go to Settings > Screens > Pair, enter the code and the PIN; the kiosk loads the app and remembers its
token (localStorage + an HttpOnly cookie). Revoke a screen there too. For TouchKio you can instead copy a token into
the URL once: `.../display?token=...` (it is stored, then stripped). Add-on option `require_pairing: false`
turns this off. In Settings > Screens each paired screen has a name, a style (large, compact, phone) and its own
choice of menu sections, start section, speaker and screensaver delay. "In the Home Assistant app" sets the same per
style for ingress, and paired screens follow those until they have their own.

The Home Assistant integration (`custom_components/moonlight`, via HACS) doesn't need pairing with the add-on: the
add-on announces itself, so Home Assistant shows Moonlight under Settings > Devices & services > Discovered, and
Configure connects it. It is listed in Moonlight under Settings > Screens > Connections, where it can be
disconnected. Set up by hand (Moonlight not running as an add-on), it pairs with a code like a screen.

## Access from the internet

Turn on the add-on's `ssl` option to serve Moonlight over HTTPS on its own port (8443) with the certificate from the
Let's Encrypt app, set `external_url`, and forward that port on the router. Pairing is always required there, devices
can also "Sign in with Home Assistant", and port 8091 then only answers the home network. Steps: [addon/DOCS.md](addon/DOCS.md#access-from-the-internet).

## Nursery updates (Tapestry)

Updates from nursery on [Tapestry](https://tapestry.info): Settings > Nursery > Connect with your Tapestry email and
password. Large screens and the Apple TV get a Nursery section (the updates down the side, the chosen one in full,
photos full screen); compact screens, phones and the iPhone app's Today get a button with the number of new updates.
Moonlight checks every 30 minutes and keeps the newest 40 with their photos. Tapestry has no public API, so this uses
the website's own sign-in and data, unofficially.

## Photo screensaver (Immich)

The idle screensaver shows photos from your [Immich](https://immich.app) server (for example the Immich add-on on the
same Home Assistant box) with a crossfade and slow zoom; portrait photos on a landscape screen are shown whole over a
blurred copy. Settings > Photo screensaver > Connect Immich: enter Immich's address and an API key (Immich > Account
Settings > API Keys, with `album.read`, `asset.read`, `asset.view`, plus `memory.read` for "on this day"), Test
connection, then pick albums (or show all albums except the ones you leave out) and optionally favourites and "on this
day" memories. Albums named for Christmas (Christmas, Xmas, festive, Yule, Advent, Santa, nativity, carol, Boxing Day)
are hidden until December, and in December only they and winter albums (winter, snow, frost, skiing...) are shown;
turn "Christmas albums only in December" off to treat them like any other album. The screensaver plays one whole album at a time, oldest photo first, with its name shown as it
starts: "on this day" first each day, then recently changed albums most often and older ones now and then. Each screen
carries on where it was up to after it's used or turned off. Moonlight keeps the key in its
database and proxies the preview images, so the screens never see Immich or the key, and only photos in the chosen
albums can be fetched. Photos only (videos are skipped). If Immich is down or nothing is chosen, the screensaver shows
painted landscapes. Moonlight no longer stores photos itself; earlier versions kept uploads in `/data/photos`, which
can be deleted.

## iCloud calendars

Settings > Calendars > Connect iCloud with each adult's Apple ID and an app-specific password
(account.apple.com > Sign-In and Security > App-Specific Passwords). Moonlight talks CalDAV to
`caldav.icloud.com` directly, polls every 2 minutes (`MOONLIGHT_SYNC_SECONDS`), writes touchscreen edits
to iCloud first and maps each calendar to people. Credentials stay in the add-on database. Any other
CalDAV server works too (`kind: "caldav"` via the API). The sync tests run a local Radicale server:
`pip install radicale` before `python3 -m pytest tests`. Details in `API.md`.

## Calendar links (read-only)

Settings > Calendars > Add calendar link shows any published ICS calendar (`webcal://` or `https://`):
a work calendar, school term dates, bin days, public holidays. Paste the link, check it (shows how many
events it found), name it and pick whose calendar it is. Moonlight refreshes it every 15 minutes
(`MOONLIGHT_FEED_SECONDS`) with a conditional GET, keeps events from 60 days back to a year ahead and never
lets them be edited. The link is a secret: it is stored only in the add-on database and the API and
screens only ever show a masked form (`outlook.office365.com/…/calendar.ics`).

Work calendar (Outlook / Microsoft 365): Outlook on the web > Settings > Calendar > Shared calendars >
Publish a calendar, pick the calendar and **Can view when I'm busy** (or **Can view titles and
locations**), Publish, and copy the ICS link. Some workplaces turn publishing off. A free/busy-only
calendar (every event just "Busy", "Tentative", "Away", "Free") is shown automatically as hatched
"Alex – busy" blocks in the calendar's colour: tentative ones lighter, free time hidden. The calendar's
sheet in Settings can force this on or off. Outlook's Windows timezone names ("GMT Standard Time",
"Pacific Standard Time") are resolved by the `icalendar` library, from the feed's VTIMEZONE or its
Windows-to-IANA table. Tests: `backend/tests/test_ics_feed.py` (fixtures in `backend/tests/fixtures/`,
served by `httpx.MockTransport`).

## Home Assistant

- Weather: pick a Home Assistant weather entity in Settings > Display > Weather (it lists them with their current
  conditions); until then the screens show a demo forecast.
- Music: a compact screen shows what's playing on a speaker (album art, progress, play/pause, skip, volume; a
  bigger player with shuffle, repeat and Music Assistant favourites when tapped; album art on the screensaver). Pick a
  speaker per screen in Settings > Screens > Set up. Works with any HA
  `media_player`; Music Assistant (and its HA integration) is the intended route for Sonos. Large screens and phones
  show a small player in the top bar only if given a speaker.
- Security: a Security section with the alarm (Alarmo), Alarmo's sensors and the cameras (UniFi Protect through
  Home Assistant); a camera that sees a person pops up live (smooth video from Home Assistant) in the corner of the wall screens, or in place of the screensaver photo.
- Energy: an Energy section drawn as a house: solar on the roof (now and today), the home battery's charge and
  whether it's charging or powering the house, buying from or selling to the grid, whether the car is plugged in and
  charging, and what the heat pump is doing and drawing with its COP (worked out from the water flow and
  temperatures), inside and tank temperatures, the car's charge limit and ready time, the solar forecast before
  sunrise, the weather in the sky, and Predbat's plan with Octopus's next cheap and bonus car-charging slots
  underneath, with the power running between them. Sensors are found from Home Assistant's Energy
  dashboard and their names, and can be changed in Settings > Energy.
- Calendars: Settings > Calendars > Home Assistant shows any HA calendar entity (bin collections, Workday,
  energy saving sessions) on Moonlight, read-only and refreshed every 15 minutes.
- Chores from automations: the integration's `moonlight.add_chore` action adds a one-off chore, for example
  the night before bin day or when the dishwasher finishes (examples in its README).
- Notifications and timers: the integration's `moonlight.show_notification` puts a message full screen or as a toast
  on every screen or on chosen ones (by name, or a style such as `compact`), for a set time or until someone taps it
  away or Home Assistant clears it; `moonlight.start_timer` shows a labelled timer, a countdown to a date, or one counting
  up from a moment (how long since the kettle boiled) the same way. The iPhone, iPad and Apple TV apps show them too. Settings > Display > Test a notification shows one on that
  screen.
- Entities and services: install the `moonlight` integration through HACS, see `custom_components/moonlight/README.md`.

## Your family

Settings > Family: add people (name, colour, adult or child), tap someone to edit them, reorder with the arrows,
rename the family. Removing someone needs the PIN and deletes their chores, stars and personal rewards (events and
list items stay). With the add-on option `demo: false` Moonlight starts empty and every screen points here.

## Not built yet

Profile photos for people; drag-to-reorder.
