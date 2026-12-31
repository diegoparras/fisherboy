# Deploying Fisherboy

Three ways to run it, from easiest to most controlled:

1. [Docker Desktop](#1-docker-desktop-windows--mac) — local, with the web UI.
2. [EasyPanel](#2-easypanel) — one‑click‑ish on your own server.
3. [Plain Docker / Compose](#3-plain-docker--compose) — any host.

Then: [environment reference](#environment-reference) and the
[production checklist](#going-to-production).

---

## 1. Docker Desktop (Windows / Mac)

**Step by step, from zero:**

1. **Install Docker Desktop** — <https://www.docker.com/products/docker-desktop/>. Open it and
   wait until it says **"Engine running"** (bottom‑left whale is green).
2. **Get the code:**
   ```bash
   git clone https://github.com/diegoparras/fisherboy.git
   cd fisherboy
   ```
3. **Create your `.env`:**
   ```bash
   cp .env.example .env
   ```
   Open `.env` and set at least:
   ```ini
   APP_MODE=standalone
   SECRET_KEY=<a long random string>
   GOD_PASSWORD=<your admin password>
   ANGEL_PASSWORD=<optional>
   HUMAN_PASSWORD=<optional>
   COOKIE_SECURE=0          # 0 because Docker Desktop serves http://localhost (no HTTPS)
   ```
   > Generate a key quickly: `python -c "import secrets; print(secrets.token_hex(32))"`.
4. **Start it:**
   ```bash
   docker compose -f docker-compose.standalone.yml up -d --build
   ```
   First build takes a few minutes (it installs the converters). Later starts are instant.
5. **Open** <http://localhost:8000>. You'll get the login screen — enter your `GOD_PASSWORD`.
6. **Logs / stop:**
   ```bash
   docker compose -f docker-compose.standalone.yml logs -f       # follow logs
   docker compose -f docker-compose.standalone.yml down          # stop
   ```

**Just want to try it, no login?** For a throwaway local run you can open it without
passwords by setting `FISHERBOY_OPEN_GOD=1` in `.env` (enters as `dios` automatically). Never
do this on anything reachable by others.

> **Docker Desktop won't start on Windows?** A known issue corrupts its AF_UNIX sockets under
> `AppData`. Quitting Docker Desktop, deleting the stale socket files and restarting usually
> fixes it.

---

## 2. EasyPanel

EasyPanel can either **build from the repo** or **pull the prebuilt image**. The prebuilt
image is simplest.

### Option A — pull the image (recommended)

1. In EasyPanel, **Create → App → Docker Image**.
2. Image: `ghcr.io/diegoparras/fisherboy:latest`
   *(published automatically by GitHub Actions; for a private repo, add a GHCR registry
   credential in EasyPanel first).*
3. **Command** (this service = the API): `uvicorn app.main:app --host 0.0.0.0 --port 8000`
4. **Port:** container `8000` → expose / map to your domain. EasyPanel terminates HTTPS for you.
5. **Environment** (see the [reference](#environment-reference)):
   ```ini
   APP_MODE=standalone
   SECRET_KEY=<random>
   GOD_PASSWORD=<...>
   REDIS_URL=redis://fisherboy-redis:6379/0
   COOKIE_SECURE=1
   TRUSTED_PROXIES=private
   ```
   `TRUSTED_PROXIES=private` makes the per‑person limits (logins, jobs per minute) see each
   visitor's address instead of EasyPanel's own. Set it only if the container's port is not
   published directly: whoever reaches the app without the proxy could make up an address.
6. Add a **Redis** service in the same project (EasyPanel has a Redis template) and point
   `REDIS_URL` at it.
7. Add a **second service from the same image** for the worker, with command
   `python -m app.worker` and the **same env** — including the **same `SECRET_KEY`**.
8. Add the **PO Token provider** — see below. Without it, YouTube downloads fail.
9. On the **API service only**, add a **volume mounted at `/data`** — see
   [AI model](#ai-model-env-vars-or-the-ui) and
   [saved browser sessions](#saved-browser-sessions-what-keeps-your-login) below. Without it,
   what you set from the UI and the logins you saved are lost on the next redeploy.

### YouTube downloads: the PO Token provider (bgutil)

YouTube (SABR) hands out **no downloadable formats** unless the request carries a
proof‑of‑origin token — the thing a real browser produces by running BotGuard. Without it
yt‑dlp dies with `Requested format is not available`, and audio (mp3) is the first thing to
go. `docker-compose*.yml` ships this as the `fisherboy-bgutil` sidecar; **on EasyPanel you
have to add it as its own service**, because EasyPanel doesn't read the compose file.

1. **Create → App → Docker Image** in the *same project*.
2. Image — **pin it by digest**, not `latest` (see the security note below):
   ```
   brainicism/bgutil-ytdlp-pot-provider:1.3.1@sha256:1aaa43a0ca72dfca6a6d2129a0fb4a23465c25adb1b043f8aff829a20825646b
   ```
   The current digest lives in `docker-compose.yml`; Dependabot bumps it there via PR, so
   check that file for the latest one.
3. **No domain, no exposed port.** Only the API and the worker talk to it, over the project's
   internal network. It's stateless — no volume.
4. On the **API and the worker**, add the env var pointing at it:
   ```ini
   YT_POT_URL=http://<project>_<service>:4416
   ```
   EasyPanel's internal hostname is `<projectName>_<serviceName>` — e.g. a service named
   `bgutil` in project `fisherboy` is `http://fisherboy_bgutil:4416`. Check the exact name in
   the service's own page.
5. **Auto‑deploy on** for the API and worker (yt‑dlp is nightly + a weekly rebuild — standing
   still is what breaks YouTube downloads). Leave the **bgutil** service on its digest and bump
   it through the Dependabot PR instead.

> **Why pin bgutil but not yt‑dlp?** This container is third‑party code that runs Google's
> BotGuard VM, and the plugin hands it **your proxy credentials** on every request (the token
> has to be minted from your exit IP). With `latest` + auto‑deploy, a compromise of the
> upstream account would flow into your next redeploy on its own. A **digest is immutable** —
> nothing can change what sits behind that hash — and Dependabot keeps you current through a
> reviewable PR rather than a blind pull. yt‑dlp is different: it's yours (baked into your own
> image, rebuilt by your own Actions), so freshness wins there.
>
> On the compose files this service also sits on its **own network**, reachable by the API and
> worker but **not** by Redis. EasyPanel doesn't give you per‑service networks the same way, so
> the digest pin is your main lever there — keep the service without a public domain so it's
> only reachable inside the project.

### Saved browser sessions: what keeps your login

A login you do by hand in the browser window is saved under the name you gave it. It is kept
in two places:

- **The original, on the `/data` volume of the API** — inside `fisherboy.db`, **encrypted**
  with a key derived from `SECRET_KEY`. This is what survives a restart or a redeploy.
- **A working copy in Redis** — the only one the worker sees. If Redis comes back empty, the
  API puts the copy back the next time the session is used (a job, a video download, the
  browser window).

So a login survives when two things are true — the same two the AI model needs:

1. **A volume mounted at `/data` on the API service** (not on the worker).
2. **A fixed `SECRET_KEY`.**

When either is missing nothing breaks: sessions live in Redis only, and the UI says so under
the session field.

Things worth knowing:

- Your session cookies are **written to the server's disk**, encrypted. Whoever has both the
  volume and `SECRET_KEY` can read them. For personal use that's the right trade; just know
  it's a trade. The file keeps the session **name** readable and the owner as a plain hash:
  that hides the identifier from a casual look, it is not a secret.
- If your Redis persists to disk (the compose files do), its working copy of the session is
  on disk too, **not encrypted** — that part is Redis's, not Fisherboy's.
- A login done **by a job** (`actions` + `session`) is saved by the worker in Redis; it
  reaches the encrypted file when the API sees that job finished or the session is used again.
- **Change `SECRET_KEY` and the saved sessions can no longer be opened**: log in on screen
  again.
- Sessions expire after `BROWSER_SESSION_TTL_S` (**30 days** by default) without being used.
- The worker needs nothing new: no volume, the same `SECRET_KEY` as always.
- **Redis persistence is no longer what keeps your login.** The compose files still run Redis
  with `--appendonly yes` and a volume, which spares you re-queuing jobs after a Redis
  restart. On EasyPanel, where you create the Redis service by hand, that is now optional —
  and a Redis that comes back from an old snapshot doesn't undo a newer login: the copy with
  the latest date wins.

### Saved proxies and cookies

Both live in the same `fisherboy.db`, encrypted with the same key, and need the same two things:
the `/data` volume on the API and a fixed `SECRET_KEY`.

- **Proxies** («guardar» under the proxy field): up to 50 per person, each under a name. A job
  refers to one as `guardado:<name>`, on screen and in the API; its user and password are never
  sent back to the browser. Without a volume or `SECRET_KEY` they are kept in the browser, as
  before. Ones saved in the browser by an older version keep working; «Pasar al servidor» moves
  them.
- **Cookies** («guardar» next to the cookies field): what you pasted becomes a saved session with
  the name you choose, for the site in the address field. Only that site's cookies that have not
  expired are kept. From then on it behaves like any other saved session.

### Proton VPN: choose the country and the server per job

One extra service, whatever the number of countries. It holds your Proton key, opens a WireGuard
tunnel to the server a job asks for, and closes it after 10 minutes without use (10 seconds if
another one is open). It runs in user space ([wireproxy](https://github.com/windtf/wireproxy)):
no `NET_ADMIN`, no `/dev/net/tun`.

1. **Get the key** (once). At <https://account.protonvpn.com> → *Downloads* → *WireGuard
   configuration*, create one for any country (platform: *Router* or *GNU/Linux*) and keep its
   `PrivateKey` line. The country you pick there does not matter: Fisherboy brings the list of servers.
2. **Create the service** `fisherboy-vpn` in the same project, same image, command
   `python -m app.vpn`, no domain and no published port:
   ```
   PROTON_CLAVE=<the PrivateKey, or the whole file>
   VPN_TOKEN=<openssl rand -hex 24>
   ```
3. **On the API** add, and redeploy:
   ```
   VPN_URL=http://fisherboy-vpn:8888
   VPN_TOKEN=<the same one>
   ```
   The worker needs nothing new.

«Opciones avanzadas» now shows a country and a server above the proxy field. «Cambiar IP» moves to
another server of the same country and tests it. Through the API, MCP, batches and scheduled jobs it
is a proxy value: `proton:AR` (a country, by code or English name) or `proton:AR-53` (Proton's `AR#53`).

- A country keeps the same server, so a job does not change IP halfway. If that server stops
  answering, another one of the country takes over. A server you chose by name is never replaced.
- DNS also goes through the tunnel. Addresses of your internal network are refused.
- These are datacenter IPs, shared by many people: good for another country's version of a site or
  when your server's IP is blocked; sites that reject VPNs will still reject them.
- Each open tunnel may count as a connected device in your Proton plan. `VPN_MAX_TUNELES` (6) is the
  limit of tunnels open at once.
- One key on several servers at the same time works, but Proton drops some requests (measured: 5 of 49
  with three countries, none with one). A page that hits one moves on to the next tier; for a big
  batch, use one country.
- Other services of the project can use it too, without anything else to install: their HTTP proxy is
  `http://AR:<VPN_TOKEN>@fisherboy-vpn:8888`. Do not run another VPN service with the same key next
  to it: they cut each other off.
- The list of servers comes with each version. To refresh it:
  `python scripts/actualizar-servidores-proton.py protonvpn.json`.

### Pages that cover their own text

Some sites send the whole article and cover it or cut it short a moment later, with JavaScript.
Fisherboy keeps what arrived: the plain tiers (0 and 1) never run that script, and the browser tiers
watch the page while it loads, about eight times per second, and keep the moment with the most text.
It also reads the article body many newspapers publish for search engines (`articleBody`). When any
of that beats the final page, the result says so. If the server only sends a preview, there is
nothing to recover. Jobs with `actions` always get the page as the actions left it.

### Reading without JavaScript

«Sin JavaScript», in the tier list of the advanced options (`sin_js: true` in the API and MCP), tries
tiers 0 and 1 and then the server's own browser with JavaScript turned off. It ignores what
Fisherboy remembers about the site, and it never uses the Cloudflare browser. It cannot be combined
with API capture, social networks, tarantula, actions or a login: the request is refused.

On a single page, Fisherboy also does this by itself when a browser brings a page with no text,
before giving an error. And it looks at the print or AMP version the page announces, on the same
site, when there is no text, when the site marks the page as subscribers only or when you asked for
no JavaScript. That version is used only if it is clearly longer. The result says so in both cases.

Fisherboy remembers for a week which tier worked on each site. A tier you choose by hand wins over
that memory, and choosing it does not change what is remembered.

### Archived copies

«Buscar una copia archivada» asks the Internet Archive (`archive.org`) whether it has a public copy
of the page. «Leer acá» makes a normal job that reads that copy (`web.archive.org`) instead of the
original: same privacy modes, same history, no ads or scripts. So the server needs to reach both
hosts, and the Internet Archive gets to know which address is looked up. archive.today is only
linked, because it usually asks for a CAPTCHA.

### Who owns jobs and saved sessions

A job and a saved browser session belong to an **owner**, and the owner survives logging in
again (the login cookie lasts 12 hours; your work shouldn't vanish with it).

| How you get in | The owner is | So |
|---|---|---|
| Role password (`GOD/ANGEL/HUMAN_PASSWORD`) | the **role** | Everyone who knows the `angel` password shares the `angel` jobs and saved sessions. |
| Federated login (`AUTH_MODE=federado`) | the **person** | Each person sees only their own, whatever their role. A session that doesn't say who the person is stays private to that one login. |
| `API_TOKEN` | the token's role (`API_TOKEN_ROLE`) | Same pool as people logging in with that role's password. |
| MCP | `MCP_ROLE` | Same pool as that role. |
| `HUMAN_OPEN` (anonymous demo) | nobody | A job is fetched by its random id; saved sessions are not available. |

`dios` can fetch any job by its id. If you need to keep people apart, use federated login:
with role passwords there is no "person" to tell them apart by.

Upgrading from 1.17:

- **Update the API and the worker together.** A 1.18 API with an older worker saves sessions
  under the owner while the worker still looks them up under the login: the job runs, but
  logged out.
- Browser sessions saved before the upgrade were tied to the login that saved them and are no
  longer found (role passwords and federated login alike). They expire on their own; log in on
  screen once more to save them again.
- With federated login, whoever was already logged in keeps working, and what they start
  until they log in again stays private to that login.

### History: what Fisherboy keeps of what you scraped

A job lives 24 hours in Redis. With a volume at `/data`, every finished job that has an owner
is also kept in the **history** (in `fisherboy.db`, the same file as the saved sessions). From
**Scrape → History** you can see a result again, download it, run it again or delete it.

How it gets there: the worker has no volume, so when a job ends it leaves a note in Redis and
the API writes the row — within a couple of seconds, and every time someone opens the history.
If the API was down it catches up when it comes back, as long as the job is still in Redis.
The date shown is when the page was scraped, and the days kept count from there.

What is stored:

- **The result exactly as the person received it** (what `GET /api/jobs/{id}` answers),
  compressed: if the job asked for anonymization, what is kept is the anonymized text.
  Screenshots and PDFs made by browser actions are copied to `/data/historial/<job id>/`.
- **The request, to run it again**: a fixed list of options and nothing else — URL, privacy
  mode, format, crawl / pagination / social options, the *name* of the saved session, and the
  browser actions.
- **The secret fields are never written**: proxy, cookies, CAPTCHA key, login data and callback
  URL. Only the fact that the job had them is kept, so the screen can tell you what to load
  again — and **Run again** empties those fields, so cookies or a proxy left in the form for
  another site don't travel with it.
- Two things are stored as they were sent, so keep secrets out of them: **the URL** (a
  `https://user:password@…` or a `?token=…` stays in the history as typed) and **the browser
  actions**, where only the text of a `type` step marked `"secret": true` and the body of an
  `eval` are blanked.
- The owner as a hash, as with saved sessions.

**The history is not encrypted.** It is the scraped content, readable by whoever has the
volume. If that doesn't suit what you scrape, turn it off.

Who sees what: each owner sees only their own (the table above says who the owner is) —
`dios` included, there is no "everyone's history". The anonymous demo (`HUMAN_OPEN`) has none.
Once a job has left Redis, `GET /api/jobs/{id}` and its screenshots keep answering from the
history, for its owner.

With role passwords the owner is the role, so everyone who shares a password sees that role's
list — including what came in through MCP or `API_TOKEN` under the same role. With federated
login nobody on screen belongs to a role's pool: what MCP or the token scraped is listed only
by `GET /api/historial` with that token (when `MCP_ROLE` and `API_TOKEN_ROLE` match), and what
a login without a person id kept can't be reached once that login ends. Both are deleted on
their own after `HISTORIAL_DIAS`.

| Variable | Default | What it limits |
|---|---|---|
| `HISTORIAL_DIAS` | `30` | Days a result is kept. **`0` turns the history off.** |
| `HISTORIAL_MAX` | `2000` | Results kept per owner; past that, the oldest go first. `0` also turns the history off (it is not "no limit"). |
| `HISTORIAL_MAX_MB` | `20` | Size of one result. A bigger one keeps its row (URL, date, options to run it again) without the content, and the screen says so; screenshots that don't fit in what is left are skipped. |

Deleting and turning it off:

- **Delete** on a row, or **Delete all**, removes the row, its screenshots and the job's copy
  in Redis. Each person deletes only their own.
- **`HISTORIAL_DIAS=0` (API only) turns it off and empties it**: nothing more is saved, the
  screen disappears from the menu, and what was saved — everybody's — is deleted when the API
  starts. Set it back to a number of days to start keeping results again. `HISTORIAL_MAX=0`
  does the same.
- No volume at `/data`: nothing is saved and the screen says why. Nothing else changes. If the
  volume shows up later, the API starts saving without a restart; while the disk can't be
  written (full, read-only), the jobs that finish in the meantime are not kept.

### Batches: many URLs with the same options

From **Scrape → Batch** you paste a list of URLs (or upload a `.txt` / `.csv` — of a CSV, the
first column is read), choose the options once and launch them together. The screen shows the
progress and the state of each URL, and downloads everything at once: a **ZIP** with one file
per URL plus an `indice.csv`, and — when the jobs brought records — a **CSV** with all of
them, with the source URL in the first column.

How it works:

- **One job per URL, one page each.** A batch doesn't crawl, paginate or scrape social
  networks. Everything else applies to every URL: privacy mode, format, tier, proxy, cookies,
  saved session, browser actions, API capture, and a `callback_url` (called once per URL).
- **The options go through the same gate as a single job**, once: what a role can't ask for
  one URL, it can't ask for a batch, and something wrong in the options rejects the whole
  batch. A badly written or repeated URL is simply left out and reported — **Check the list**
  tells you before launching.
- **It doesn't flood the queue.** The API keeps `LOTE_TANDA` jobs of each batch in the queue
  at a time and feeds the next ones as they finish, so a single job sent meanwhile doesn't
  wait behind 500 URLs. The worker needs no changes. (With several API replicas feeding at
  once, one job more can slip in for a moment.)
- **A worker crash doesn't freeze a batch.** If a job left the queue more than `LOTE_CORTE_S`
  seconds ago and still hasn't finished — the worker died holding it — the batch marks it as
  an error (*stopped before finishing*) and moves on to the next URL. Time spent waiting in
  the queue doesn't count. If that job does finish later, its row corrects itself.
- **A batch lives 24 hours in Redis**, like its jobs; nothing of it goes to the volume. Each
  finished job is in the [history](#history-what-fisherboy-keeps-of-what-you-scraped) like any
  other (listed there as *Batch*), so the results outlive the batch. The downloads use the
  history for the jobs that have already left Redis.
- **Each owner sees only their own batches** — `dios` included. The anonymous demo
  (`HUMAN_OPEN`) has none.
- **Cancel and delete** stops what hasn't started and removes the batch. What is already
  running finishes, and what finished stays as single jobs (and in the history).

| Limit | Value | Notes |
|---|---|---|
| URLs per batch | `humano` 20 · `angel` 100 · `dios` 500 | After cleaning. The list sent can have up to 2000 lines. |
| `LOTE_TANDA` | `3` | Jobs of one batch in the queue at the same time. Raise it if you run several workers. API only. |
| `MAX_LOTES_PER_HOUR` | `20` | Batches per IP per hour (`0` = no limit). A rejected batch doesn't count. API only. |
| `LOTE_CORTE_S` | `1800` | Seconds after leaving the queue at which an unfinished job of a batch is given up for lost (`0` = never). Raise it if single pages legitimately take longer. API only. |
| `MAX_JOBS_PER_MIN` | `60` | A batch counts as one request. |

The ZIP and the CSV are built from what the person can already see of each job. In the CSV, a
cell or a column name that starts like a formula (`=`, `+`, `-`, `@`) gets a leading
apostrophe, so opening it in a spreadsheet runs nothing. The file names inside the ZIP come
from the URLs, without the `user:password@` part if a URL carries one.

From the API: `POST /api/lotes/revisar` (cleans a list, launches nothing), `POST /api/lotes`
(`{"urls": [...], ...the options of a job}` → `{"lote_id", "total", "descartadas"}`),
`GET /api/lotes`, `GET /api/lotes/{id}`, `GET /api/lotes/{id}/descarga?formato=zip|csv` and
`DELETE /api/lotes/{id}`.

### Scheduled jobs: a saved job that repeats on its own

From **Scrape → Scheduled** a job runs again by itself — every so many hours, every day or
one day a week — and tells you when what it brings back has changed. A scheduled job is
created from one you already ran: in the **History**, *Schedule this job* on its row. You give
it a name, how often, whether to notify, an optional webhook, and texts to ignore when
comparing (a date, a visit counter).

**What it needs.** `SECRET_KEY` (the same value on the API **and** the worker) and the data
volume (`DATA_DIR`, API only). Without one of them the screen says which is missing and the
routes answer `503`. Nothing else changes in the deployment: there is no new service.

How it works:

- **The API launches them.** Every `PROGRAMADO_CADA_S` seconds it looks at what is due and
  puts those jobs in the queue, in the name of their owner. Each one goes through **the same
  gate as a job sent by hand**, with the role it was saved with: what that role can't ask
  today, the schedule can't run (it counts as a failed run, with that reason). With several
  API replicas on the same volume a schedule is still launched once.
- **The time is the server's.** *Every day at 08:30* means 08:30 in the container's time zone
  (`TZ`; UTC if you don't set it).
- **How it compares.** The worker reduces each result to a fingerprint — one keyed digest
  (HMAC with `SECRET_KEY`) per line, or per field of each record — **before anonymizing**, and
  compares it with the one from the previous run. The schedule stores those digests, never the
  content. The first run is the reference. Lines are compared regardless of their order;
  records, by what they bring (new, gone, changed, and which fields changed); a job with API
  capture compares its records, a tarantula both the records and the text of the pages, and a
  JSON extraction compares the page it was extracted from (the model's wording doesn't count
  as a change). A line or a field that contains one of the *ignore* texts is left out. The
  order in which the site shows things doesn't count. If you edit what is compared — the
  request or the *ignore* texts — it starts over: the next run is the reference again.
- **Notifying.** With a webhook, the worker calls it when the result changed (or on every
  run, or never — your choice per schedule); the first run never notifies, and *every run*
  also tells you about failed runs. The body is the same public envelope a `callback_url`
  gets, plus `meta.programado_id` and `meta.cambio`
  (`{primera, cambio, nuevos, se_fueron, cambiaron, campos, lineas_mas, lineas_menos}`).
  Without a webhook the changes still show on the screen: the menu carries the number of
  changes you haven't looked at.
- **No secrets are stored.** A request with a proxy, cookies, login data, a CAPTCHA solver
  key, a `callback_url` or browser actions with secret texts is rejected, saying which one
  and what to use instead (a saved session, the server's proxy, the schedule's webhook). The
  webhook is checked like any `callback_url` (no internal addresses; `CALLBACK_ALLOWLIST`),
  stored encrypted and never returned by the API. Who the schedule belongs to is stored
  encrypted too.
- **When things go wrong.** Three failed runs in a row pause the schedule (*paused after
  failures*); resume it from the screen once it is fixed. A run that hasn't come back after
  `PROGRAMADO_CORTE_S` seconds — or that vanished from Redis because the worker restarted — is
  counted as a failure and the schedule is freed. If the previous run is still going when the
  next one is due, that turn is skipped. A run that brought the page but **can't be
  compared** — the worker has no `SECRET_KEY`, or not the same one as the API — is also a
  failed run and says so: otherwise the schedule would run forever without telling you anything.
- **Run now** launches it without waiting (also when paused) and doesn't move its next time.
  It counts for `MAX_JOBS_PER_MIN`.
- **Each owner sees only their own schedules** — `dios` included. The anonymous demo
  (`HUMAN_OPEN`), and a hub session that doesn't say who the person is, can't schedule: what
  they saved would keep running with nobody able to see it again.
- **A schedule runs with the role it was saved with.** If that person's role later stops
  allowing schedules, theirs are paused the next time they open Fisherboy (they are still
  there if the role comes back). The schedules of someone who never signs in again keep
  running until they fail: there is no screen to manage other people's schedules.
- **The results are ordinary jobs**: each run is in the
  [history](#history-what-fisherboy-keeps-of-what-you-scraped). Deleting a schedule removes
  its list of runs, not those results. If you change `SECRET_KEY`, existing schedules can't be
  read any more: delete them and create them again.

| Limit | Value | Notes |
|---|---|---|
| Schedules per owner | `humano` 0 · `angel` 10 · `dios` 50 | `humano` can't schedule. |
| Runs kept per schedule | 500 | The list of runs keeps the latest 500; older ones drop off the list (their results stay in the history for as long as it keeps them). |
| `PROGRAMADO_MIN_MINUTOS` | `60` | Minimum time between two runs of one schedule. API only. |
| `PROGRAMADO_CADA_S` | `30` | How often the API looks for schedules that are due. API only. |
| `PROGRAMADO_CORTE_S` | `7200` | Seconds after which a run that hasn't finished is given up for lost (minimum 60). Raise it if your jobs legitimately take longer. API only. |

From the API: `GET` and `POST /api/programados` (`{"nombre", "cada", "avisar", "webhook",
"ignorar", "pedido": {...the fields of a job}}`; `cada` is `{"tipo": "horas", "n": 6}`,
`{"tipo": "diario", "hora": "08:30"}` or `{"tipo": "semanal", "dia": 0, "hora": "08:30"}`, with
`0` = Monday), `GET`, `PUT` and `DELETE /api/programados/{id}` (pausing is
`PUT {"activo": false}`), `POST /api/programados/{id}/correr`,
`GET /api/programados/{id}/corridas` and `GET /api/programados/novedades`.

### Chrome extension: scrape what your browser already has open

From the user menu → **Extension** you download a Chrome extension built for your server. It
sends Fisherboy the page you are looking at (with what only your browser sees: your login,
what you clicked) and can lend a site's cookies to a saved session. Every action takes a
click; the extension talks to your Fisherboy and to no one else.

**What it needs.** The data volume (`DATA_DIR`, API only) and a fixed `SECRET_KEY`: each
browser is linked with its own token, signed with a key derived from `SECRET_KEY` and
revocable from the screen. Without them the screen says so and the routes answer `503`. The
worker needs nothing new. A link lasts its days even if that person never logs in again: when
you take someone's access away (or change a shared role password), revoke their links from
**Extension** as `dios` («Show everyone's»). Set **`PUBLIC_URL`** if Fisherboy is reached by more than one
address: the zip carries the address it talks to.

Install, link, permissions, what it sends and the routes: [docs/EXTENSION.md](EXTENSION.md).

### AI model: env vars or the UI

LLM extraction (`output_format=json`) and the AI agent need a model. There are two ways to
set it, and the UI wins over the env vars:

**Env vars** — set them on **both** the API and the worker:

| Provider | Variables |
|---|---|
| OpenRouter | `LLM_API_BASE_URL=https://openrouter.ai/api/v1`, `LLM_API_KEY`, `LLM_MODEL=<vendor>/<model>` |
| OpenAI | `LLM_API_BASE_URL=https://api.openai.com/v1`, `LLM_API_KEY`, `LLM_MODEL=<model>` |
| Anthropic | `LLM_PROVIDER=anthropic`, `LLM_API_KEY`, `LLM_MODEL=claude-opus-5-5` (no URL) |
| Any other OpenAI‑compatible API | its URL in `LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` |

**The UI** — menu → **AI model**, visible to the `dios` role only. Pick the provider, the
model and the key, press **Test**, then **Save**. It applies from the next job; nothing needs
a restart. **Back to the server settings** deletes what was saved.

For the UI path to survive a redeploy, two things have to be true:

1. **A volume mounted at `/data` on the API service** (not on the worker). The API writes
   `ajustes.json` there; the key inside is encrypted with `SECRET_KEY`. The compose files
   already declare it. **EasyPanel doesn't read the compose file**: add it by hand under the
   API service → *Mounts* → *Add volume mount*, mount path `/data`. Use a **volume**, not a
   bind mount to a host folder — the container runs as an unprivileged user (uid 10001) and a
   host folder owned by root isn't writable.
2. **The same `SECRET_KEY` on the API and on the worker.** The worker has no volume: it gets
   an encrypted copy through Redis and opens it with `SECRET_KEY`.

What happens when something is missing — the UI shows each of these as a warning:

| Missing | What you get |
|---|---|
| The volume | Everything works until the next redeploy; then the saved model is gone and Fisherboy — API, agent and worker alike — falls back to the env vars. |
| `SECRET_KEY` on the API | A key can't be saved from the UI (the model alone still can, reusing the env key). |
| The same `SECRET_KEY` on the worker | Jobs that use the AI fail with a clear error instead of silently using a different provider. The warning clears on the first job after you fix it. |
| `SECRET_KEY` changed later (on both) | The saved key becomes unreadable; API, agent and worker fall back to the env vars until you type it again. |

The worker never ends up on a different provider than the one the UI shows: the copy it reads
from Redis is brought in line with what the API is using every time you save, delete, queue a
job (REST or MCP) or open the UI — so a Redis outage or a wiped Redis fixes itself.

What is and isn't stored: the file holds the provider, the model and the key **encrypted**,
bound to its destination — editing the provider or the address in the file or in Redis makes
the key unusable instead of sending it somewhere else.
The key from `LLM_API_KEY` is never copied into it, and no API response returns a key — the UI
only shows its last four characters. Changing the provider or the address always requires
typing the key again. An *other compatible* address must be `https` and can't point at your
internal network, unless it is the one already set in `LLM_API_BASE_URL`.

### Is it working?

`GET /api/download/pot/health` (role ángel/dios) answers without you having to fail a
download first:

```json
{"ok": true, "server": "1.3.1", "plugin": "1.3.1", "mismatch": false, "error": ""}
```

- `ok: false` → the sidecar is down, or `YT_POT_URL` points at the wrong hostname.
- `mismatch: true` → **the one thing to watch with `latest`.** The plugin lives *inside the
  Fisherboy image* and the server is *its own container*; they're deployed separately, so a
  new major on one side and not the other means they stop understanding each other. You don't
  have to guess: the download fails saying exactly that, and `mismatch` flags it here.
  The fix is a **redeploy of both** — never a version pin, which rots just the same.

Two more things worth knowing:

- **It does not replace cookies.** The PO token proves "a real client asked"; it says nothing
  about *who*. If YouTube answers `Sign in to confirm you're not a bot`, that's your
  datacenter IP being burned — the fix there is session cookies (`YT_COOKIES`, or the
  Advanced panel in the UI) plus a residential `YT_PROXY`. You can hit both walls at once.
  When the provider is healthy and a download still finds no formats, Fisherboy tells you so
  and points you at the IP instead of sending you back to bgutil.
- **`latest` everywhere is the point.** YouTube breaks extraction every few weeks; a frozen
  image is a downloader that dies on its own. Redeploy to pick up the weekly rebuild.

### Option B — build from source

1. **Create → App → GitHub repo**, point it at `diegoparras/fisherboy`.
2. Build type: **Dockerfile** (the repo has one). Same env / port / Redis / worker as above,
   **plus the bgutil service** described above.

> EasyPanel sits behind HTTPS, so keep `COOKIE_SECURE=1`. Don't set `FISHERBOY_OPEN_GOD`.

---

## 3. Plain Docker / Compose

**Standalone (UI + worker + Redis), self‑contained:**

```bash
cp .env.example .env      # set SECRET_KEY + passwords
docker compose -f docker-compose.standalone.yml up -d --build
```

**Sidekick (behind Escriba, headless)** — joins the external `escriba_internal` network to
reach Anonimal/Escriba:

```bash
docker network create escriba_internal   # if it doesn't exist
docker compose up -d --build              # uses docker-compose.yml
```

**Single image, by hand:**

```bash
docker build -t fisherboy .
docker run -d --name fisherboy-redis redis:7-alpine
docker run -d --name fisherboy-api  --env-file .env \
  -e REDIS_URL=redis://fisherboy-redis:6379/0 -p 8000:8000 \
  --link fisherboy-redis fisherboy
docker run -d --name fisherboy-worker --env-file .env \
  -e REDIS_URL=redis://fisherboy-redis:6379/0 \
  --link fisherboy-redis fisherboy python -m app.worker
```

Optional add‑ons: `docker-compose.observability.yml` (Prometheus + Loki + Grafana) and the
`persist` profile in `docker-compose.yml` (Postgres + pgvector).

---

## Environment reference

| Variable | Default | What it does |
|---|---|---|
| `APP_MODE` | `sidekick` | `standalone` (mounts the web UI) or `sidekick` (headless). |
| `SECRET_KEY` | — | **Required with auth.** Signs the session cookie, encrypts the AI key saved from the UI and is what scheduled jobs are compared and stored with; use the same value on every replica **and on the worker**. |
| `GOD_PASSWORD` / `ANGEL_PASSWORD` / `HUMAN_PASSWORD` | — | Role passwords. Set at least one to enable login. |
| `FISHERBOY_OPEN_GOD` | off | Dev only: open access as `dios` with no login. **Never in production.** |
| `COOKIE_SECURE` | `1` | Send the session cookie only over HTTPS. Set `0` for local http. |
| `REDIS_URL` | `redis://fisherboy-redis:6379/0` | Queue + envelope store. |
| `ANONIMAL_URL` | — | Anonimal (inside Escriba) for full NER. **Empty → built‑in regex anonymizer.** |
| `MAX_JOBS_PER_MIN` | `60` | Rate‑limit of job submissions per IP. |
| `TRUSTED_PROXIES` | — | Reverse proxies whose `X-Forwarded-For` is believed, so per‑IP limits count each visitor: `private` (internal networks) or a comma list of IPs/CIDRs. Empty = none. API only. Only when the app can't be reached around the proxy. |
| `CRAWL_MAX_PAGES` | `100` | Hard cap of pages per job. |
| `MAX_FETCH_TIER` | `3` | Escalation ceiling (0 static · 1 TLS · 2 stealth · 3 browser). |
| `PROXIES` | — | Comma/line‑separated proxy pool. |
| `VPN_URL` / `VPN_TOKEN` | — | The Proton VPN service and the token it shares with the API (16+ characters). API only; the service takes `VPN_TOKEN` too. |
| `PROTON_CLAVE` / `VPN_MAX_TUNELES` / `VPN_PUERTO` | — / `6` / `8888` | On the VPN service only: your WireGuard `PrivateKey`, tunnels open at once, and its port. |
| `YT_POT_URL` | `http://fisherboy-bgutil:4416` | PO Token provider (bgutil). **YouTube hands out no formats without it** — mp3 is the first to go. On EasyPanel point it at your own service name. Empty = off. |
| `YT_COOKIES` / `YT_PROXY` | — | Session cookies file + proxy for yt‑dlp. The answer to `Sign in to confirm you're not a bot` (burned datacenter IP) — a different wall than the PO token. |
| `LLM_API_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | — | The AI model, for `output_format=json` (LLM extraction) and the AI agent. Set on API **and** worker. The UI setting overrides them — see [AI model](#ai-model-env-vars-or-the-ui). |
| `LLM_MAX_PARTES` | `8` | JSON output of a long page: at most how many calls the model reads it in. Past that, the result says how much was left unread. Worker. |
| `LLM_PROVIDER` | — | Empty = OpenAI format at `LLM_API_BASE_URL`. `anthropic` = the Anthropic API (no URL needed). |
| `DATA_DIR` | `/data` | Where the API stores what has to survive a restart: what is set from the UI, the saved browser sessions (encrypted) and the history. Mount a volume there, API only. |
| `HISTORIAL_DIAS` / `HISTORIAL_MAX` / `HISTORIAL_MAX_MB` | `30` / `2000` / `20` | The history of what was scraped: days kept (`0` = off), results per owner, size of one result. API only — see [History](#history-what-fisherboy-keeps-of-what-you-scraped). |
| `LOTE_TANDA` / `MAX_LOTES_PER_HOUR` / `LOTE_CORTE_S` | `3` / `20` / `1800` | Batches: jobs of one batch in the queue at a time, batches per IP per hour, and seconds before an unfinished job is given up for lost. API only — see [Batches](#batches-many-urls-with-the-same-options). |
| `PROGRAMADO_MIN_MINUTOS` / `PROGRAMADO_CADA_S` / `PROGRAMADO_CORTE_S` | `60` / `30` / `7200` | Scheduled jobs: minimum minutes between runs, how often the API looks for what is due, and seconds before an unfinished run is given up for lost. They need `SECRET_KEY` and the data volume. API only — see [Scheduled jobs](#scheduled-jobs-a-saved-job-that-repeats-on-its-own). |
| `BROWSER_SESSION_TTL_S` | `2592000` | How long a saved browser session lives without being used (30 days). |
| `AGENT_ALLOWED_DOMAINS` | — | The agent session: empty = off, a list of domains = only those, `*` = each session declares its own. See [docs/AGENT.md](AGENT.md#seguridad). |
| `RECETAS_MAX` | `200` | Agent recipes saved per owner (the «Recetas» screen and `/api/recetas`). Past that, saving a new one is refused. They need the data volume. API only. |
| `EXTENSION_TOKEN_DIAS` | `90` | Days a Chrome extension link lasts before it has to be linked again. Needs the data volume and `SECRET_KEY`. API only — see [docs/EXTENSION.md](EXTENSION.md). |
| `EXTENSION_MAX_MB` | `8` | Largest page (its HTML) the extension can send. API only. |
| `PUBLIC_URL` | — | The address Fisherboy is reached at (`https://fisherboy.example.com`). The extension zip carries it; when empty it is taken from the request (`X-Forwarded-Proto`/`X-Forwarded-Host`). API only. |
| `ALLOW_PRIVATE_TARGETS` | `0` | Dev/test only — **disables SSRF protection**. Never in prod. |

Full list with comments: [`.env.example`](../.env.example).

---

## Going to production

Before exposing Fisherboy to anyone but you:

- [ ] Set `SECRET_KEY` (same on all replicas **and the worker**) and `GOD/ANGEL/HUMAN_PASSWORD`.
- [ ] A volume at `/data` on the API service: it keeps the saved browser sessions, proxies and
      cookies, the AI model set from the UI and the history of what was scraped.
- [ ] Decide whether you want the history: it keeps scraped content on disk, unencrypted
      (`HISTORIAL_DIAS=0` turns it off).
- [ ] **Do not** set `FISHERBOY_OPEN_GOD` or `HUMAN_OPEN`.
- [ ] `TRUSTED_PROXIES=private` (or your proxy's address) if it sits behind a reverse proxy.
- [ ] `COOKIE_SECURE=1` behind HTTPS (EasyPanel/your reverse proxy terminates TLS).
- [ ] `ALLOW_PRIVATE_TARGETS=0`.
- [ ] An **egress firewall** blocking internal ranges (RFC1918 + `169.254.0.0/16`) — the only
      real mitigation for DNS‑rebinding on the browser tiers.
- [ ] In **sidekick**, don't publish the port (internal network only). In **standalone**, sit
      behind a reverse proxy.
- [ ] Tune `MAX_JOBS_PER_MIN` / `CRAWL_MAX_PAGES` to your use.
- [ ] Keep secrets in a secret manager, not in a committed `.env`.
