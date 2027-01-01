# Feature plan: A browser container for pages that need JavaScript

- **Tag:** webscrape-fd73
- **Date:** 2027-01-01
- **Based on:** claude/keen-goodall-hpzl6n @ a2ed93c (clean)
- **Status:** Ready
- **Run with:** ask a new session to "carry out phase <n> of `web-scrape/plan/initial_plan.md`", one phase per session. The `/feature-apply` command looks only in `plan/`, so it does not find this file by its tag.

> Self-contained: carry it out in order without the conversation that produced it. Tick a step only after its Verify check passes. If the code no longer matches a step, stop and revise the plan first.

## Goal

An optional container, run beside the app as SearXNG is, that runs a web page's JavaScript in headless Chromium and hands back the finished HTML. The app uses it only when a page it has already fetched lacks what was looked for and has scripts. Today such a page ends as "The person is not named on this page."

**Done when:**
- [ ] `docker compose --profile web-scrape up -d --build` starts the container, and without the profile nothing changes.
- [ ] One switch in Settings, off by default, connects the app to the container. Turning it off takes effect at once, with no restart.
- [ ] With the switch on, a page whose text is filled in by JavaScript is read by web search, by an overridden source, by the DPLA's library pages and by a pasted link.
- [ ] A page that already has what was looked for, or has no scripts, never goes to the browser.
- [ ] No page can make the browser reach the home network, this computer or another container.
- [ ] `robots.txt`, source rules, sign-in pages, puzzles and refusals stop the browser as they stop the app.
- [ ] With the switch off, the app does exactly what it does today and never contacts the container. With it on and the container down, pages are read as they are today.
- [ ] All code, tests and documents of the container are in `web-scrape/`.

**Out of scope:**
- Signing in, solving CAPTCHAs, proxies, stealth, or a user-agent that hides the program. `CLAUDE.md` forbids getting around these.
- Crawling whole sites, clicking, scrolling, typing into forms, and screenshots.
- Text inside iframes and shadow DOM. `page.content()` leaves both out.
- Trying again the pages that failed before the browser was turned on. Their rows in `lead` stay `failed`.
- An outbound proxy for the container itself.

## Start here

**Read first:**
1. `CLAUDE.md`: the rules, above all "Source terms are kept" and "A new setting".
2. `genealogy_agent/connectors/pages.py`: how a page is opened, checked and turned into text. The container copies the rules of `_addresses()` and `Robots`.
3. `genealogy_agent/connectors/web.py`, `WebSearch.fetch()`: the main user of `open_page()`.
4. `compose.yaml`, service `searxng`: the pattern for an optional container.

**Setup:** Python 3.12 or newer and Node. Phase 1 also needs Chromium for its tests, and a running Docker daemon for steps 1.5 and 1.6. The cloud container this was planned in has the Docker client but no daemon. Without a daemon, finish everything else, leave the Docker checks unticked and tell the user which ones remain.

**Commands**, from the repository root:

| For | Command |
|---|---|
| Install the app | `pip install -e '.[dev]'` |
| Lint | `ruff check .` and `npx --yes eslint@10.16.0 genealogy_agent/static` |
| Types | `mypy genealogy_agent` |
| Test the app | `pytest -q` |
| Run the app | `GENEALOGY_DATA=data GENEALOGY_INBOX=inbox GENEALOGY_KEY_FILE=secrets/key python -m genealogy_agent` |
| Test the container's code (from step 1.4) | `pytest -q web-scrape/tests` |

## How the code works today

`open_page(http, url, allowed)` in `connectors/pages.py` downloads a page with httpx. It calls `allowed(url)` for the first address and for each redirect, which checks private addresses (`public`), `robots.txt` (`Robots.check`) and the source's own rules. Sign-in redirects, refusals and puzzles raise `TurnedAway`. HTML goes through `parse()`, which fills `text`, `links`, `title` and `cells` of a `Page`. Nothing runs JavaScript.

An **overridden** source is one whose rule against programs the user set aside. `Registry` (`connectors/__init__.py`) holds every source, and each has its own `Http` at `connector.http`.

| File | Role | Change |
|---|---|---|
| `web-scrape/guard.py` | The only way out for the browser | new |
| `web-scrape/rules.py` | `robots.txt` for what a page loads | new |
| `web-scrape/render.py` | Chromium | new |
| `web-scrape/server.py` | The container's HTTP interface | new |
| `web-scrape/requirements.txt`, `Dockerfile`, `.dockerignore`, `seccomp_profile.json`, `README.md` | The image and its guide | new |
| `web-scrape/conftest.py`, `web-scrape/tests/` | Tests | new |
| `genealogy_agent/connectors/browser.py` | The app's client for the container | new |
| `genealogy_agent/connectors/base.py` | `Http` | edit |
| `genealogy_agent/connectors/pages.py` | `open_page()`, `parse()` | edit |
| `genealogy_agent/connectors/__init__.py` | `Registry` | edit |
| `genealogy_agent/connectors/web.py`, `assisted.py`, `world.py`, `genealogy_agent/routes/records.py` | Callers of `open_page()` | edit |
| `genealogy_agent/settings.py`, `genealogy_agent/routes/system.py`, `genealogy_agent/static/manage.js` | The setting and its test button | edit |
| `compose.yaml`, `.env.example`, `README.md`, `CLAUDE.md`, `.github/workflows/ci.yml`, `genealogy_agent/__init__.py` | Setup, docs, version | edit |

**Pattern to follow:** SearXNG, from the `searxng` service in `compose.yaml` to `Settings.web_address`, `ENV_SETTINGS["SEARXNG_URL"]` and `webSearch()` in `manage.js`.

**Conventions:** a first-line docstring in every module, lines of 120 at most, type hints, plain words in the log and on screens, fixed values as constants at the top of the file, invented names in tests, no network in tests.

**Not read:** the agent's judging and matching code, the trees and people modules, and `atlas/`. None of them opens web pages.

## Approach

The app stays in charge and the container only runs scripts:

1. The app fetches the page as it does now, with every check.
2. If the page is HTML, has a `<script`, and the caller says it lacks what was wanted, the app posts the address **and the HTML it already has** to the container.
3. The container gives that HTML to Chromium as the answer to the first navigation, so the page itself is not requested twice. Its scripts then load their data.
4. Every further navigation of the page is stopped. If the page tried to go elsewhere, the container answers with that address. The app opens it through `open_page()`'s own checks, so a script cannot lead the browser past them.
5. The app runs the returned HTML through the existing `parse()`.

All of Chromium's traffic goes through a small proxy in the same container, which refuses any address that is not public and connects only to the address it checked.

**Tried during planning** with Playwright 1.63, and again in the review with Playwright 1.66.1 for Python, on a made-up local site:

| Question | Result |
|---|---|
| Does answering the first navigation with given HTML work, with the right origin? | Yes. A relative `fetch` went to the page's own host |
| Do script and `<meta>` redirects reach the route handler? | Yes, as navigation requests. Stopping one leaves the page blank, so its HTML is useless and only the address is returned |
| Do requests to `localhost`, `127.0.0.1` and `192.168.1.1` go through the proxy? | Yes, WebSockets included |
| Do scripts from `blob:` and `data:` addresses work, and do requests of a worker reach the handler? | Yes to both. The scripts themselves do not reach it |
| Does a page survive an endless script? | Yes, with the browser closed after the time limit (0.1 s) and started again |
| Does a redirect of a script's own request reach the route handler? | No, only the first address does. The proxy still sees every one |

**Not tried:** building the image, and Chromium's sandbox inside Docker. Step 1.5 settles both.

**Considered instead:**
- *Chromium inside the app's image:* much larger for everyone, and it runs strangers' scripts next to the tree and the keys.
- *`playwright run-server` with a Playwright client in the app:* ties the app to one Playwright version, and the network guard would have no home.
- *Crawl4AI:* has its own fetching, rules and extraction, which the app already has, and its server had several serious security flaws in 2026.
- *Firecrawl:* five services, and AGPL.
- *Having the browser fetch the page itself:* asks the site twice, and redirects would need checks in two places.

**Interface.** The container listens on port 8090, which is not published on the host.

| Request | Answer |
|---|---|
| `GET /healthz` | `200 {"ok": true, "sandbox": true}` once Chromium has started, else `503 {"ok": false, "sandbox": false}` |
| `POST /render` with `{"url": str, "html": str, "user_agent": str}` | `200 {"html": str, "moved": ""}`, or `200 {"html": "", "moved": str}` if the page tried to go elsewhere |
| A bad body, or a page over a limit | `422 {"error": str}` |
| Chromium failed or took too long | `502 {"error": str}` |

**App settings:** `browser` (true or false, **false by default**), from `BROWSER` in `.env`, is the switch. `browser_address` (text, `http://web-scrape:8090` by default), from `BROWSER_URL`, says where the container is, and changes only for someone who runs it elsewhere. **New endpoint of the app:** `POST /api/browser/test`. **Database:** no change. **New dependencies of the app:** none.

## Decisions

| Decision | Decided by | If wrong |
|---|---|---|
| A separate container, with everything for it in `web-scrape/` | user | - |
| The container is optional, what the app does today stays as it is, and one switch in the app connects the two | user | - |
| The switch is off by default, and the address is filled in already | planner | Someone who runs the app outside Docker has to change the address as well |
| The app's own client and settings stay in `genealogy_agent/`, because only that folder is in the app's image | planner | Nothing else can work without changing how the app is built |
| One container, with the guard inside it, not two on separate networks | planner | A flaw in Chromium that escapes its sandbox could reach the home network. Move `guard.py` into a second service and put the browser on a network with `internal: true` |
| The browser is used when the caller lacks what it wanted, not by page length | planner | More pages are rendered than need it. The cost is time, not correctness |
| `robots.txt` is also followed for the scripts and data a page loads | planner | Some pages stay empty. It is what `CLAUDE.md` asks for |
| Only scripts, stylesheets, `fetch` and XHR load. Images, fonts, media, iframes and WebSockets do not | planner | A page that waits for an image stays empty |
| One page at a time | planner | A pasted link may wait for the agent's page. Raise it only with a larger memory limit |
| If the container fails, the app goes on with the plain page and logs a warning | planner | A page that needed the browser is marked failed while it is down. The other choice would rest all of web search |
| If the sandbox cannot start, Chromium runs without it, with a warning and `"sandbox": false` | planner | Hosts that bar user namespaces could not use the container at all |
| Cookies and security headers of the first answer are not passed on | planner | A page that ties its data to a cookie stays empty |

## Open questions

none

## Action plan

### Phase 1: The container

It can be built, run and tested alone. The app does not use it yet.

- [x] **1.1** Add the network guard in `web-scrape/guard.py` (new)
  - Details: standard library only. Constants: `PORTS = (80, 443)`, `CONNECT_SECONDS = 15`, `HEAD_BYTES = 64 * 1024`.
    - `class Refused(Exception)`.
    - `async def addresses(host: str, port: int) -> list[str]`: raise `Refused` if the port is not in `PORTS`. Look the host up with `loop.getaddrinfo(..., type=socket.SOCK_STREAM)`, and raise `Refused` if it fails. Apply the test in `_addresses()` of `genealogy_agent/connectors/pages.py`: unwrap `ipv4_mapped`, then refuse the whole host if **any** address is not `is_global` or is multicast.
    - `class Guard` with `async start()`, `async stop()` and `address` (such as `http://127.0.0.1:40123`). It uses `asyncio.start_server` on `127.0.0.1`, port 0.
    - For each connection, read up to the blank line, and answer `400` if that is over `HEAD_BYTES` or malformed. Pass `limit=HEAD_BYTES` to `asyncio.start_server`. For `CONNECT host:port` (IPv6 in brackets), check, connect to one of the **checked IP addresses**, answer `HTTP/1.1 200 Connection Established`, and copy bytes both ways until either side ends. For `GET http://host/path` and other methods, check and connect the same way, rewrite the first line to `METHOD /path HTTP/1.1`, drop every `Proxy-*` and `Connection` header and add `Connection: close`. Pass on only as much body as `Content-Length` says, and nothing the browser sends after it. In the head of the answer, drop `Connection`, `Keep-Alive` and `Proxy-*`, add `Connection: close`, then copy the rest. Pass any 1xx head on as it is and read the next one. Without that header Chromium reuses the connection, and its next request goes to the wrong host (seen in the review). A `Refused` is answered with `403`, and a failed connection with `502`. Close both sides at the end, and in `stop()` end the connections still open.
    - `async def connect(ip: str, port: int)` is a module function that wraps `asyncio.open_connection` with `CONNECT_SECONDS`, and is the only place that opens a connection, so that tests can replace it.
    - Log a refusal at `info` with the host only, never the path.
  - Depends on: none
  - Verify: `web-scrape/tests/test_guard.py` from 1.4 -> passes

- [x] **1.2** Add `robots.txt` for what a page loads in `web-scrape/rules.py` (new)
  - Details: `class Rules` with `__init__(self, fetch)`, where `fetch` is `async (url: str, user_agent: str) -> tuple[int, str]`, and `async def allows(self, url: str, user_agent: str) -> bool`.
    - An address that is not `http` or `https` is not allowed. Keep one `RobotFileParser` per scheme and host, at most 500, cleared when full, as `Robots` in `pages.py` does. Use one `asyncio.Lock` for each site, so that a slow one holds up no other, and so that parallel requests to one host read the file once.
    - As `Robots._read()` does: cut the text at 500 KB at a line break. A status of 429 or 500 and above, or a failed fetch, means nothing may be opened there, and that answer is not kept. Any other status than 200, or text that starts with `<`, means there are no rules.
    - Return true only if both `user_agent` and `genealogy-agent` may fetch the address.
  - Depends on: none
  - Verify: `web-scrape/tests/test_rules.py` from 1.4 -> passes

- [x] **1.3** Add the browser in `web-scrape/render.py` (new) and the server in `web-scrape/server.py` (new), with `web-scrape/requirements.txt` (new)
  - Details: `requirements.txt` holds `playwright==1.66.1`, `starlette==1.11.2` and `uvicorn==0.58.0`.
    - Constants in `render.py`: `LOAD_SECONDS = 20`, `QUIET_SECONDS = 5`, `WHOLE_SECONDS = 40`, `HTML_BYTES = 12 * 1024 * 1024`, `LOADED = {"script", "stylesheet", "xhr", "fetch"}`.
    - `class RenderError(Exception)`, `class TooLarge(RenderError)`, and a frozen dataclass `Rendered(html: str, moved: str = "")`.
    - `class Renderer` with `async start()`, `async stop()`, `ready: bool`, `sandbox: bool` and `async render(url, html, user_agent) -> Rendered`.
    - `start()` starts the `Guard`, then `chromium.launch(proxy={"server": guard.address}, chromium_sandbox=True, args=["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])`. If that raises, log a warning, launch with `chromium_sandbox=False` and set `sandbox = False`. Create the `Rules` with a `fetch` built on `playwright.request.new_context(proxy={"server": guard.address})`, which sends `user_agent` as the `User-Agent` header of each request, with a 10-second timeout.
    - `render()` holds an `asyncio.Lock`, so there is one page at a time. It starts Chromium again if `browser.is_connected()` is false, and runs the work below under `asyncio.wait_for(..., WHOLE_SECONDS)`. On a timeout or a Playwright error it closes the browser, waiting 5 seconds at most, so the next call gets a new one, and raises `RenderError`.
    - The work: open `browser.new_context(user_agent=user_agent, service_workers="block", accept_downloads=False)`, then `context.route_web_socket("**/*", ...)` closing each socket, and `context.route("**/*", handle)`. Open one page and `goto(url, wait_until="load", timeout=LOAD_SECONDS)`, then `wait_for_load_state("networkidle", timeout=QUIET_SECONDS)`. A timeout in either is not an error. If `moved` is set after either, return `Rendered("", moved)`. An error from `goto` counts only if `moved` is empty. Else return `page.content()`, or raise `TooLarge` over `HTML_BYTES`. Always close the context.
    - `handle(route)` catches Playwright's `Error` around everything it does, because a page may close while it works, and logs it at `debug`. An error that escapes it ends the whole page. In this order:
      1. A navigation that is not in the page's main frame, such as an iframe or a pop-up: abort. `request.frame` **raises** for a pop-up, whose frame does not exist yet, so take that error to mean "not the main frame" (seen in the review: without this, one pop-up loses the page).
      2. The first main-frame navigation: `fulfill(status=200, content_type="text/html; charset=utf-8", body=html)`.
      3. Any later main-frame navigation: set `moved` to its address if that is still empty, and abort.
      4. A `resource_type` not in `LOADED`: abort.
      5. `await rules.allows(...)` is false: abort.
      6. Else `route.continue_()`.
    - `server.py` has the constants `HOST = "0.0.0.0"`, `PORT = 8090` and `BODY_BYTES = 30 * 1024 * 1024`, a Starlette app whose lifespan starts and stops one `Renderer`, and the two routes in the table above. `/render` answers 422 if the body is over `BODY_BYTES`, is not a JSON object, lacks a text `url`, `html` or `user_agent`, has a `url` that is not `http` or `https`, or has `html` over `HTML_BYTES`, and on `TooLarge`. Any other `RenderError` is a 502. Run it with `uvicorn.run(app, host=HOST, port=PORT, access_log=False)` under `if __name__ == "__main__":`.
    - Log the host, the time taken and the outcome of each page at `info`. Never log a full address, because it may hold a name.
  - Depends on: 1.1, 1.2
  - Verify: `web-scrape/tests/test_render.py` and `test_server.py` from 1.4 -> pass

- [x] **1.4** Add `web-scrape/conftest.py` (new), the tests in `web-scrape/tests/` (new), and a CI job in `.github/workflows/ci.yml`
  - Details: `web-scrape/conftest.py` holds only a docstring. Its place makes pytest put `web-scrape/` on the import path, so that tests can `import guard`. Use `asyncio.run` in the tests, with no pytest plugin. `testpaths` in `pyproject.toml` stays `["tests"]`, so the app's own test run is unchanged. Serve made-up pages from `http.server` on `127.0.0.1`. Where a test needs that server, replace two functions of the module with `monkeypatch`: `guard.addresses`, to give `93.184.216.34` for `family.example` and `data.example` and call the real one for the rest, and `guard.connect`, to open the local server when it is given that address and fail the test for any other. `Guard` calls both through the module, so that this works.
    - `test_guard.py`: refuses `127.0.0.1`, `localhost`, `192.168.1.1`, `169.254.169.254`, `[::1]`, `[::ffff:10.0.0.1]` and port 8080, with `403`, for both `CONNECT` and plain `GET`. Use port 80 for the private addresses, so that the address is what is refused and not the port. Refuses a host with one public and one private address. Connects to the checked IP and does not look the name up again. Passes a plain request and its body on. After an answer with a `Content-Length`, a second request on the same connection is not passed on, and the answer says `Connection: close`.
    - `test_rules.py`: a barred path, a rule that names only `genealogy-agent`, 404, 503, an HTML answer, and one read for two parallel requests.
    - `test_render.py`: text put in by `fetch` appears. A page whose script sets `location.href`, one that does so after 300 ms, and one with `<meta http-equiv="refresh">` each return `moved` and no HTML, and the other address is never asked for. Images and iframes are not asked for. Data barred by `robots.txt` is not asked for. A page that asks for `http://127.0.0.1/` and `http://localhost/` never gets as far as `guard.connect`. A page that opens a pop-up is still read, and the pop-up's address is not asked for. Six requests in a row to three hosts each reach the right one. An endless script raises `RenderError` within `WHOLE_SECONDS` (set to 3 in the test), and the next page works. Whether the sandbox started is not tested, because that depends on the computer. The site receives the user-agent that was given.
    - `test_server.py`: start it with uvicorn in a thread on a free port and use `urllib`. Cover `/healthz`, a good page, and each 422.
    - CI: a second job `web-scrape`, with the same `actions/checkout@v4` and `actions/setup-python@v5` on Python 3.13 as job `test`, then `pip install -r web-scrape/requirements.txt pytest`, `playwright install --with-deps chromium`, `pytest -q web-scrape/tests`. This builds no Docker image, which `CLAUDE.md` forbids in CI.
  - Depends on: 1.1, 1.2, 1.3
  - Verify: `pytest -q web-scrape/tests` -> all pass. `ruff check .` -> no errors. `pytest -q` -> the same number of tests as before

- [x] **1.5** Add the image: `web-scrape/Dockerfile` (new), `web-scrape/.dockerignore` (new), `web-scrape/seccomp_profile.json` (new)
  - Details: copy `seccomp_profile.json` unchanged from `utils/docker/seccomp_profile.json` at tag `v1.66.1` of `microsoft/playwright` (Apache-2.0). It lets Chromium build its sandbox as an ordinary user. `.dockerignore` starts with `*` and lets in `requirements.txt` and the four modules. The `Dockerfile`:

    ```dockerfile
    FROM mcr.microsoft.com/playwright/python:v1.66.1-noble
    ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
    WORKDIR /app
    # The version of playwright here must be the one in the image's name.
    COPY requirements.txt .
    RUN pip install --break-system-packages -r requirements.txt
    COPY guard.py rules.py render.py server.py ./
    USER pwuser
    EXPOSE 8090
    HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
      CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/healthz', timeout=4)"]
    CMD ["python3", "server.py"]
    ```
  - Depends on: 1.3
  - Verify: `docker build -t genealogy-web-scrape web-scrape` -> succeeds. `docker run --rm genealogy-web-scrape id -un` -> `pwuser`

- [x] **1.6** Add the service `web-scrape` to `compose.yaml`, after `searxng`
  - Details:

    ```yaml
      # Optional: docker compose --profile web-scrape up -d --build, then turn it on in Settings, Web search
      # It runs the scripts of pages that are empty without them. See web-scrape/README.md.
      web-scrape:
        build: ./web-scrape
        image: genealogy-web-scrape
        profiles: [web-scrape]
        restart: unless-stopped
        init: true
        mem_limit: 1500m
        pids_limit: 500
        cap_drop: [ALL]
        cap_add: [SYS_CHROOT]
        security_opt:
          - no-new-privileges:true
          - seccomp:./web-scrape/seccomp_profile.json
    ```

    It has no `ports`, no `volumes` and no `extra_hosts`, on purpose.
  - Depends on: 1.5
  - Verify: `docker compose config --services` -> does not list `web-scrape`. `docker compose --profile web-scrape up -d --build web-scrape`, then `docker compose exec web-scrape python3 -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8090/healthz').read())"` -> `"ok":true` and `"sandbox":true`. `"sandbox":false` on a host that bars user namespaces is the fallback at work: note the host in the README from 1.7

- [x] **1.7** Write `web-scrape/README.md` (new)
  - Details: in the plain style of the main README: what it is for, how to start and stop it, the two requests and their answers, what it will not do (the list under Out of scope), how it is kept from the home network, what `"sandbox": false` means, the limits at the top of `render.py`, how to run the tests, and how to raise the Playwright version (the image name and `requirements.txt` together, then `seccomp_profile.json`). Say that the container has no password, so its port must not be published, and that scripts from other companies on a page can see that page's address.
  - Depends on: 1.6
  - Verify: every command in it, run as written -> works

**Phase check:** `ruff check . && mypy genealogy_agent && pytest -q && pytest -q web-scrape/tests` -> all pass, and `git diff main --stat -- genealogy_agent` -> empty

### Phase 2: The app uses it

Needs phase 1 merged: the service `web-scrape` at `http://web-scrape:8090`, and its `POST /render` as in the interface table.

- [x] **2.1** Add the switch and the address in `genealogy_agent/settings.py`, class `Settings` and `ENV_SETTINGS`
  - Details: after `web_address`, add `browser: bool = False  # open pages that need their scripts run in the browser container` and `browser_address: str = Field("http://web-scrape:8090", description="Where the browser container answers")`. Add `"browser_address"` to the `field_validator("web_address")` on `_web`. Add `"BROWSER": "browser", "BROWSER_URL": "browser_address"` to `ENV_SETTINGS`. Pass `BROWSER: ${BROWSER:-}` and `BROWSER_URL: ${BROWSER_URL:-}` on in `compose.yaml` after `BRAVE_API_KEY`. In `.env.example`, at the end of the Web search part: `# Let the app use the optional browser container, for pages that are empty until their scripts run. See web-scrape/README.md`, `#BROWSER=false` and `#BROWSER_URL=http://web-scrape:8090`.
  - Depends on: none
  - Verify: a new test in `tests/test_browser.py` (new): with an empty environment `browser` is false. `{"BROWSER": "true", "BROWSER_URL": "http://localhost:8090/"}` gives true and `http://localhost:8090`. `{"BROWSER_URL": "localhost"}` is reported in `env.errors` -> passes

- [x] **2.2** Add the client in `genealogy_agent/connectors/browser.py` (new), and hand it to every source
  - Details: constant `SECONDS = 90`, which covers one page waiting and one being rendered.
    - `class BrowserDown(Exception)`.
    - `class Browser` with `__init__(self, settings: Callable[[], Settings], transport: httpx.BaseTransport | None = None)`, a property `on` (true if `settings().browser` is true and `browser_address` is not empty, read afresh each time so that the switch works at once), `render(self, url: str, html: str, user_agent: str) -> tuple[str, str]` giving the HTML and the address it moved to, and `test(self, user_agent: str) -> str`.
    - `render` posts to `{browser_address}/render`. It does not look at the switch, so that the address can be tested before it is turned on; `_needs_browser()` in 2.3 does. An `httpx.HTTPError`, a status other than 200, or an answer without text in `html` and `moved` raises `BrowserDown` with a plain sentence, including the container's `error` if it gave one.
    - `test` renders `<body><script>document.body.textContent = "It " + "works"</script></body>` at `https://example.com/`, which touches no network. It returns `"Connected. The browser ran a page's scripts."`, or raises `BrowserDown` if `It works` is not in the HTML.
    - It imports `Settings` from `..settings` and nothing from `base.py`, so `base.py` can import it. In `Http.__init__` add `self.browser: Browser | None = None`.
    - In `Registry.__init__` (`connectors/__init__.py`), before the first `self.add`, set `self.browser = Browser(settings.get)`. In `add()` set `connector.http.browser = self.browser`. In `load_own()` do the same for each `OwnSite`, which does not pass through `add()`.
  - Depends on: 2.1
  - Verify: tests in `tests/test_browser.py`: a good answer, a refused connection, a 502 and a malformed answer, with `httpx.MockTransport`, and every connector in `World.registry`, one added by `load_own()` included, has the registry's browser -> pass

- [x] **2.3** Let `open_page()` use it, in `genealogy_agent/connectors/pages.py`
  - Details: the new signature is `open_page(http, url, allowed, lacks: Callable[[Page], bool] | None = None)`. `lacks` says whether a page is without what the caller wanted. Without it the browser is never used.
    - Move the decoding at the top of `parse()` into `def source(page: Page) -> str`, and call it there.
    - `def _needs_browser(http, page, lacks) -> bool`: `lacks` is given, `http.browser` is set and `on`, `page.mime == "text/html"`, `b"<script"` is in `page.body.lower()`, and `lacks(page)` is true, tested in that order.
    - In `open_page()`, after `_open()`, call `_in_browser()` if `_needs_browser()`, and set the action's detail to `"<n> KB, with its scripts run"`.

    ```python
    def _in_browser(http: Http, page: Page, allowed: Callable[[str], None], lacks: Callable[[Page], bool]) -> Page:
        """The page once its scripts have run. Where they lead to another address, that one is checked like any other."""
        assert http.browser
        for _ in range(3):
            host = urlsplit(page.url).hostname or ""
            try:
                html, moved = http.browser.render(page.url, source(page), USER_AGENT)
            except BrowserDown as exc:
                log.warning("The browser could not run the scripts of a page on %s: %s", host, exc)
                return page
            if not moved:
                if _CHALLENGE.search(html[:200_000]):
                    raise TurnedAway(host)
                page = parse(Page(page.url, "text/html", html.encode("utf-8", "replace"), "utf-8"))
                log.info("Ran the scripts of a page on %s, which %s", host,
                         "still lacks what was looked for" if lacks(page) else "then had what was looked for")
                return page
            if _LOGIN.search(urlsplit(moved).path):
                raise TurnedAway(host)
            if urldefrag(moved).url == urldefrag(page.url).url:
                return page  # it only loads itself again
            try:
                page = _open(http, moved, allowed)
            except TurnedAway:
                raise
            except SourceError as exc:
                log.info("A page on %s led to an address that was not opened: %s", host, exc)
                return page
            if not _needs_browser(http, page, lacks):
                return page
        return page
    ```

    Every way out except a sign-in page or a puzzle gives back the plain page, so the caller says what it says today.

    `_CHALLENGE` is a text pattern, so it takes `html` as it is.
  - Depends on: 2.2
  - Verify: tests in `tests/test_browser.py`, with a stand-in browser and the `site()` and `names` helpers copied from `tests/test_reach.py`: not used without `lacks`, with the switch off (the stand-in records no call), without an address, without a script, for a PDF, or when nothing is lacking. Used otherwise, and the new text is returned. `moved` to `/login` and a puzzle in the HTML raise `TurnedAway`. `moved` to a private address or one barred by `robots.txt` is never asked for, and the plain page comes back. A page that loads itself again is rendered once. Three moves in a row end with the last page. `BrowserDown` returns the plain page -> pass

- [x] **2.4** Say what is lacking, in the callers of `open_page()`
  - Details:
    - `WebSearch.fetch()` in `web.py`: work out `names` before the call, and pass `lambda p: not passages(p.text, names, whole=WHOLE_PAGE)`.
    - `Assisted.search()` in `assisted.py`: move the loop that fills `leads` into `def _leads(self, page: Page, given: str, surname: str) -> dict[str, Lead]`, importing `Page` from `.pages`, and pass `lambda q: not self._leads(q, p["given"], p["surname"])`. Change its error to `f"{self.name} shows nothing without a sign-in, so this is left for you."` if `self.http.browser` is set and `on`, and keep today's words otherwise.
    - `Assisted.fetch()`: pass `lambda p: not passages(p.text, person.names, whole=WHOLE_PAGE)`.
    - `PublicLibrary._shown()` in `world.py`: the same if `person` is given, else `None`. Leave `PublicLibrary._get()` alone, because it wants files.
    - `from_link()` in `routes/records.py`: work out `who` before the call. Add two inner functions, `drafted(page) -> Draft | None`, which has the `read_page` call, returns only a draft with `details >= 3` and turns `PasteError` into `None`, and `near(page) -> str`, which has the `passages` call. Use both after the call as well, and pass `lambda p: drafted(p) is None and not near(p)`.
  - Depends on: 2.3
  - Verify: one test for each of the five callers in `tests/test_browser.py`, where the plain page has an empty `<div>` and a script and the stand-in browser returns the made-up Hawthorne page -> the record, lead or draft is found. `pytest -q` -> all pass

- [x] **2.5** Add the switch, the address and a test to Settings, in `genealogy_agent/routes/system.py` and `genealogy_agent/static/manage.js`
  - Details: `POST /api/browser/test` in `system.py`, in the router that already needs a sign-in. Without an address it raises `SourceError("Enter the browser's address first.")`. It returns `{"message": s.registry.browser.test(USER_AGENT)}` and turns `BrowserDown` into `SourceError(str(exc))`, which `app.py` already shows to the user.
    - In `manage.js`, `webSearch()` returns an array with its section and a second one: the heading "Pages that need a browser", the text "Some pages are empty until their scripts run. The agent can open those in a browser that runs beside the app. It does not sign in or solve puzzles, and it follows each site's robots.txt. Other companies whose scripts are on a page can see that page's address.", a form that starts with `check("Use the browser container", "browser", s.browser)`, or, where `fixed.browser` is set, the sentence "The browser container is on." or "is off." followed by "Set by BROWSER in .env.", as `guided` does. Then `setting("Browser address", "browser_address", { value: s.browser_address, wide: true, placeholder: "http://web-scrape:8090", hint: "Change it only if the container runs elsewhere. To start it, see web-scrape/README.md." })`, and the buttons **Save** and **Save and test**, made as in the form above it. Both save `{ browser: v.browser ?? s.browser, browser_address: v.browser_address }`. The test works with the switch off too.
  - Depends on: 2.2
  - Verify: a test in `tests/test_browser.py` that the route needs a sign-in, explains a missing address and returns the message -> passes. ESLint -> no errors. In the running app, Settings, Web search -> both forms show and save on their own, the switch is off at first and keeps its state after a reload, and a wrong address gives a readable message

- [x] **2.6** Update the docs and the version
  - Details: in `README.md`, add "### Pages that need a browser" after "### Web search": what it does, the start command, the switch, the address, what it will not do, that the container is optional and about 1.5 GB of memory at most, and that pages which failed earlier are not tried again. Add `BROWSER` (default false) and `BROWSER_URL` (default `http://web-scrape:8090`) to the `.env` table. In "Override a source's usage rules", change "Most of these sites need a sign-in or a real browser" to say that the browser container helps with the second only. In `docs/CONNECTORS.md`, after the line on `self.http`, add one on `open_page(self.http, url, allowed, lacks)`. In `CLAUDE.md`, add `web-scrape/` to the table and its test command to Commands. Raise `__version__` in `genealogy_agent/__init__.py` from `4.25.0` to `4.26.0`, or the next minor version if it has moved.
  - Depends on: 2.4, 2.5
  - Verify: `grep -n BROWSER README.md .env.example compose.yaml genealogy_agent/settings.py` -> both variables in each of the four files

**Phase check:** `ruff check . && mypy genealogy_agent && npx --yes eslint@10.16.0 genealogy_agent/static && pytest -q && pytest -q web-scrape/tests` -> all pass. With Docker: start both containers, turn on **Use the browser container** in Settings and press **Save and test** -> "Connected. The browser ran a page's scripts." Turn it off again and open a page from a link -> `docker compose logs web-scrape` shows no new page

## Risks

| Risk | Affects | Mitigation |
|---|---|---|
| A page's script reaches the home network, the app or SearXNG | `web-scrape/guard.py` | All traffic goes through the guard, which connects only to addresses it checked (1.1, and the last tests in 1.4) |
| A flaw in Chromium gets code out of the browser | the container | Sandbox, ordinary user, no capabilities, no volumes, no published port (1.5, 1.6). It could still reach the home network: see Decisions |
| A script leads to a page the app may not open | `pages.py` | Navigations are stopped and go back through `allowed` (1.3, 2.3) |
| A redirect of a script's own request lands on a path that `robots.txt` bars | `render.py` | Not covered: the route handler sees only the first address. The guard still bars private ones |
| A page loads data from a site whose rules bar programs | `render.py` | Not covered: rules go by the address of the page, as they do today |
| Pages take longer, so the agent does less in a day | the agent | Used only when something is lacking, 40 seconds at most, at most five pages a search |
| The image and the `playwright` package drift apart | `web-scrape/` | Both are pinned, and the README says to raise them together (1.7) |

## Rollback

Turn the switch off in Settings, or set `BROWSER=false`, and the app works as before. Then `docker compose --profile web-scrape rm -sf web-scrape`. To remove the code, revert phase 2, then phase 1. No stored data changes. If phase 2 is reverted, the `browser` and `browser_address` lines left in `config.yaml` are ignored, because `Settings` does not forbid extra keys.

## Review

Reviewed on 2027-01-01 after the merge, against `main` at 3d55a91, by the planner, so it is **not independent**. The risky parts of 1.1 and 1.3 were built as a throwaway prototype and run.

| Severity | Step | Found | Fixed by |
|---|---|---|---|
| Blocker | 1.1 | Chromium reused a connection of the guard after an answer, and its next request went down the connection of the earlier host. Seen in the prototype | `Connection: close` in the answer, and nothing passed on after the body. Run again: none reused |
| Blocker | 1.3 | `request.frame` raises for a pop-up, which lost the whole page. Seen in the prototype | That error counts as "not the main frame". Run again: the page is read |
| Gap | 2.3 | A script that led to a refused address, or that loaded the page again, turned a page that is read today into an error | The plain page comes back instead |
| Gap | 1.4 | The test server needed a port the guard refuses, and the plan left the way around it open | `guard.connect`, which tests replace |
| Gap | 1.4 | The test of private addresses used a refused port, so it would pass with a broken address check | Port 80 |
| Minor | 1.2, 1.3 | `robots.txt` was asked for under another user-agent than the page | The page's own is sent |

Checked and found right: the paths, functions and callers named in the plan (five of `open_page()`, and `PublicLibrary._get()` left alone on purpose), the import order of `browser.py` and `base.py`, and `compose.yaml` with the new service, which `docker compose config` accepts and lists only with the profile.

Still open until there is a Docker daemon: the image, the sandbox under the seccomp profile with no capabilities, and whether Compose finds the profile by its relative path. Steps 1.5 and 1.6 check all three.

## Change log

- 2027-01-01: Plan created
- 2027-01-01: Added the switch, off by default, at the user's request
- 2027-01-01: Reviewed, with two blockers, three gaps and a minor point fixed
- 2027-01-01: Phase 1 written. Steps 1.5 and 1.6 wait for the image to be built on the user's computer. Each site now has its own lock in `rules.py`, and a tunnel in `guard.py` ends when either side does
- 2027-01-01: The first build showed `"sandbox": false`. The seccomp profile allows `chroot` only with the right `SYS_CHROOT`, which `cap_drop: [ALL]` takes away, so step 1.6 now gives it back
- 2027-01-01: The sandbox started on the user's Mac. Phase 2 written
