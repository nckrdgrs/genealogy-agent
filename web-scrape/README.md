# The web-scrape container

Some web pages are empty until their scripts run. This optional container opens such a page in a real browser, headless Chromium, lets its scripts run, and gives back the finished page. It runs beside the app, as SearXNG can.

Once it runs, turn on **Use the browser container** in the app under Settings, Web search. The same place shows how often it helped, and can have pages that failed earlier tried again. How the two work together is in [the plan](plan/initial_plan.md).

## Start and stop

From the main folder of the repository:

```sh
docker compose --profile web-scrape up -d --build web-scrape
```

The first build downloads a large image with the browser in it, so it takes a while. See whether it runs:

```sh
docker compose exec web-scrape python3 -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8090/healthz').read().decode())"
```

It should say `{"ok":true,"sandbox":true}`. Then let it finish a small page, which needs no internet:

```sh
docker compose exec web-scrape python3 -c "
import json, urllib.request as u
page = {'url': 'https://example.com/', 'user_agent': 'genealogy-agent', 'html': '<body><script>document.body.textContent = 6 * 7</script></body>'}
print(u.urlopen('http://127.0.0.1:8090/render', json.dumps(page).encode()).read().decode())"
```

The answer holds `<body>42</body>`. To see what it does, or to stop and remove it:

```sh
docker compose logs web-scrape
docker compose --profile web-scrape rm -sf web-scrape
```

## What it answers

| Request | Answer |
|---|---|
| `GET /healthz` | `{"ok": true, "sandbox": true}`, or status 503 while the browser is not running |
| `POST /render` with `url`, `html` and `user_agent` as JSON | `{"html": "…", "moved": ""}` |
| The same, for a page that tries to go elsewhere | `{"html": "", "moved": "https://…"}` |
| A request it cannot use, or a page over 12 MB | Status 422 and `{"error": "…"}` |
| A page that fails or takes over 40 seconds | Status 502 and `{"error": "…"}` |

Whoever asks has fetched the page already and sends its HTML along, so the site is not asked for it twice. The browser stays on that page. When a script leads to another address, the address is given back, to be checked like any other.

It finishes one page at a time. The limits are at the top of `render.py`.

## What it will not do

- Sign in, solve puzzles, or hide that it is a program. Sites see the user-agent it is given.
- Load what `robots.txt` bars, for the scripts and data of a page too. Redirects of a script's own request are the exception: only the first address is checked against `robots.txt`.
- Load images, fonts, video or frames, or open WebSockets.
- Click, scroll, fill in forms, or follow links.
- Show the text inside frames and shadow DOM.

## How it is kept apart

- **Your network is out of reach for pages.** All the browser's traffic goes through `guard.py`. It opens only ports 80 and 443, refuses every host that has an address on this computer, the home network or another container, and connects only to the address it checked.
- **The container has nothing to find.** It has no folders of yours, no keys, and does not run as root. Of Docker's special rights it keeps only `SYS_CHROOT`, which Chromium's sandbox needs.
- **It has no password.** Only other containers of this project can reach it. Never give it `ports` in `compose.yaml`.
- **A page's scripts can come from other companies,** and those can see the page's address, as in any browser.
- **Not covered:** a flaw in Chromium that lets a page out of the browser and its sandbox. Code that got that far could reach your network.

### If it says `"sandbox": false`

Chromium's own sandbox did not start, and the log says why. Pages still work, and everything else above still holds, but one layer of protection is missing. If the log mentions `sys_chroot`, `cap_add: [SYS_CHROOT]` is missing from `compose.yaml`. Otherwise the usual cause is a computer that does not let ordinary users make user namespaces. Ubuntu 23.10 and later limit them with AppArmor, and some hardened systems turn them off.

## Work on the code

| File | What it is for |
|---|---|
| `server.py` | The requests above |
| `render.py` | The browser |
| `guard.py` | The only way out for the browser |
| `rules.py` | `robots.txt` |
| `seccomp_profile.json` | Lets Chromium build its sandbox. Unchanged from [Playwright](https://github.com/microsoft/playwright/blob/v1.66.1/utils/docker/seccomp_profile.json) (Apache-2.0) |

The tests use a made-up internet on your computer. From the main folder of the repository:

```sh
pip install -r web-scrape/requirements.txt pytest
playwright install --with-deps chromium
pytest -q web-scrape/tests
```

To raise the version of Playwright, change it in `requirements.txt` and in the first lines of the `Dockerfile` together, take `seccomp_profile.json` from the same version, and run the tests.
