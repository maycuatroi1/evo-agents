# Browser for agents

A run dispatched with a browser gets a real Chromium that the worker's daemon builds and starts for it (see
[workers](workers.md)). A login is kept as a **browser identity**: a Chromium profile held by one worker, sealed on the
hub, with the sites (domains) whose cookies it keeps. The dispatcher sees and drives the run's browser on the run page of
the hub.

## Installing Chromium on a worker

A worker takes runs dispatched with a browser only once its daemon has Chromium: its heartbeat then lists the feature
browser with the version, the display (headless), how many browsers it holds at once and whether Chromium has its own
sandbox. There are two ways to put it there, both without sudo:

- **From the hub**: Install browser on the worker's page (the foot of the Detected runtimes card), or `POST
  /v1/workers/{id}/browser-install`. The worker's owner or a hub admin asks; the daemon installs in the background while
  its runs go on, and the page shows the request until the heartbeat lists the browser, or why the install failed
  ([Install browser](workers.md#install-browser)). It needs a daemon that says the feature `browser_install`.
- **On the machine**: `evo-agents worker browser install [--max N]`, then restart the daemon (a daemon of this version also reads it at
  its next look at the runtimes, every five minutes).

Either way the install downloads Playwright's build of Chromium with `npx`, so the machine needs Node.js 18 or later on
the daemon's PATH. On Linux, the libraries Chromium lacks are fetched with `apt-get download` into the worker's home;
a machine without fontconfig (an Ubuntu server image) gets it, a font and a fontconfig file of its own there too.

## Identities

| Owner | Who makes it | Who may use it |
| --- | --- | --- |
| `member` | a writer of the project | its owner, for runs they dispatch |
| `project` | an admin | every writer of the project |
| `agent` | an admin, for an agent profile (`--agent HANDLE`) | the runs under that profile |

- An identity is held by one worker (`worker`), which a login session or a local login may change. Only a run on that
  worker takes it; a run that names it is pinned there. A run holds it while it runs (`held_by_run`); no second run and no
  local login takes it meanwhile.
- The profile is sealed per version (AES-256-GCM, data key sealed under `EVO_HUB_SECRETS_KEY`) and the hub keeps two
  versions. Every save removes cookies outside the identity's domains first. No answer carries a cookie or a key.
- Status: `active`, `needs_login` (the profile could not be used; log it in again) or `disabled`.

### Identities of an agent profile

`hub browser identity create NAME --owner agent --agent HANDLE --domain HOST --worker W` makes one for a profile. The
first of a profile is its default, and `POST .../browser-identities/{id}/default` changes which one is. A dispatch under
the profile with no `--identity` gets the default identity and a browser, pinned to the identity's worker (422 when the
dispatch pins another worker). Reruns keep it. A dispatcher cannot name an agent's identity, and members who are not
admins do not see them. Deleting the profile retires its identities (409 while a run holds one).

## Logging in

1. **On the web**: `hub browser identity login NAME` (or the Browser page) queues a login session, a run of kind `browser`.
   Open it, sign in through the live view and press Save; cancelling saves nothing.
2. **On the worker's machine**: `evo-agents worker browser login NAME --project P [--owner agent --agent H] --domain HOST`
   opens a Chromium window on that screen with no run. The identity is made, pinned to this worker, when it does not
   exist (it needs `--domain`). Sign in and close the window: a Chromium with no window deletes the cookies outside the
   domains and the profile goes to the hub as the next version. The worker's owner needs the writer role (admin for an
   agent's identity). A stale version, a held identity or a disabled one saves nothing.
3. **Inside a run**: `evo-agents worker browser login --identity NAME --url URL --reason TEXT` asks the dispatcher to sign
   in, as a decision of category `login`. Its **Sign in** action
   (`POST /v1/projects/{p}/decisions/{id}/browser-login`, for whoever may answer the decision) queues a login session of
   the identity on the identity's worker, opening that URL, or returns the one it opened already; a closed decision is
   refused, and a waiting run is parked so the session takes the identity. Save adds the URL's host to the identity's
   domains when it is missing, keeps the profile as the next version and answers the decision Done as the person who
   saved, which resumes the run on the new version. With no unexpired cookie of that host in the browser, Save is
   refused: the session stays open with a notice naming the host, the decision stays open and the version stays.
   Done and Skip on the decision, and Done on the run page while its Chromium runs, work as before. Before it opens the
   decision, the ask checks the URL's host against the identity's domains: the answer carries `covered` and, when the
   host is outside them, a note that no earlier sign-in carries over and that Save adds the host.

A host is added by hand with `evo-agents hub browser identity edit NAME --add-domain HOST` (and dropped with
`--remove-domain HOST`); the cookies already saved stay until the next save.

## Dispatching

`hub run dispatch --browser` gives a Chromium with no login; `--identity NAME` (repeatable) gives one with those
identities, and the web dispatch dialog has the same choice in its Browser field. See the browser pack in
[workers](workers.md#the-browser-pack-and-the-login-decision).

## Live view

The live view joins two websockets in the api's memory, as the web terminal does: the viewer's
(`/v1/projects/{p}/runs/{id}/browser`) and the worker's (`/v1/worker/runs/{id}/browser`). Only the run's dispatcher may
view, one viewer a run (a newer one takes it). The worker screencasts only while someone watches, and a run waiting on
a `login` decision opens in human mode. A view closes after 15 idle minutes or 4 hours in all. The audit records
`browser.view` and `browser.control` start and end with counts of frames and inputs, never a key, text, URL or frame.
The state lives in one process, since the hub runs one api process.

## On the worker

**Chromium's start** (`evo_agents/worker/browser/chromium.py`). The daemon starts the binary itself, never through
Playwright's launch, so none of Playwright's default switches (`--enable-automation` among them) come along, and with
the same flags every time, so a profile one start wrote opens again at the next:

- `--headless=new` on the full binary, not the headless shell, with no screen and no Xvfb;
- `--user-data-dir` in the run's directory (0700), with Chromium's password manager off and the basic password store;
- `--remote-debugging-port=0`: Chromium binds a free port on 127.0.0.1 and writes it to `DevToolsActivePort`;
- `--disable-blink-features=AutomationControlled`, so `navigator.webdriver` is not true, and the user agent of Chrome
  of the same major version, since `--headless=new` says HeadlessChrome;
- `--window-size=1280,943`, a viewport of 1280x800;
- `--no-sandbox` only where the install found Chromium cannot make its own sandbox (no unprivileged user namespaces).

Chromium leads a process group of its own, so the daemon stops it and its helpers at once; its output goes to a log
next to the profile. The install holds one browser per core, but one per 1.5 GiB of memory available (`--max`
overrides it).

**A run's browser** (`session.py`). It counts in the run's slot, and the daemon never holds more browsers than its
heartbeat's max. When the run ends, is parked or the daemon stops, Chromium is asked to close over DevTools
(`Browser.close`) so it ends writing its profile, then what is left of its process group is killed and
`runs/<run>/browser` goes; `browser/chromium.json` names the group, so a daemon that starts after one that died stops
it.

**Identities on a run** (`profiles.py`). The first identity's profile is the run's; each other identity's profile is
opened by a Chromium of its own just long enough to read its cookies of the identity's domains, which are set in the
run's Chromium. A profile saved by a later Chromium major version (`newer_chromium`: nothing of it is saved after the
run) or one that does not open (`unopenable`: the run starts empty and saves over it) sets the identity `needs_login`
and the run goes on without it. At the end, cookies outside each identity's domains are deleted, Chromium closes, and
each profile goes back packed without caches, with the version it started from; a hub where the identity moved on
refuses it. No cookie, profile or archive is ever logged.

**The live view's broker** (`live.py`). It holds one websocket to the hub and reconnects with a doubling delay; a
refusal (close 4401, 4403, 4409, 4426, or a handshake answered 401, 403, 404 or 426) ends it. It watches one tab at a
time: the first, then a tab a popup or link opens, then the one the viewer picks; when it closes, its opener or the
last one left. It screencasts only while someone views and acks each frame once the viewer drew it; a tab in the
background gets one still (`Page.captureScreenshot`), since Chromium paints none there. The mode is human while the
run is interactive or waits on a login decision, agent otherwise. In agent mode the viewer only watches and picks the
tab; in human mode it drives the tab (mouse, wheel, keys, text, back, forward, reload, an http or https URL), and a tab
on a scheme outside http, https, about, data and blob is closed as soon as the broker sees it, so nothing of the
worker's files reaches the viewer. No URL, key or text is logged.
