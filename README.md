# Genealogy agent

A research agent that works on your family tree around the clock, on your own computer, with the AI model you choose. It looks for the parents of each ancestor, reads the records it finds, and proposes one parent link at a time with the evidence beside it. You approve, correct or deny.

You use it in your browser. Everything it learns stays in one folder on your computer.

## Start

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose.

```sh
git clone https://github.com/nckrdgrs/genealogy-agent.git
cd genealogy-agent
mkdir -p data secrets inbox
docker compose up -d --build
```

Open <http://localhost:8080>, choose a password, then:

1. **Choose who to start with.** Type in one person, import a GEDCOM file, or load the sample: John F. Kennedy and his parents.
2. **Add a model** in Settings. It must accept images.
3. **Press "Test reading".** It shows the model two made-up records and scores 12 details. Look for 10 or more.
4. **Add records** you already have. Certificates, family Bible pages and obituaries are the best start.

The agent then works by itself. Home shows what it is doing and what is waiting for you.

A model that already knows the Kennedys can give right answers without reading anything. Use the sample to learn the app, and the reading test or your own records to judge a model.

## Models

| Provider | Address | Notes |
|---|---|---|
| Ollama on this computer | `http://host.docker.internal:11434/v1` | Ollama must accept connections from Docker. On Linux, set `OLLAMA_HOST=0.0.0.0` for Ollama and keep port 11434 closed to your network. |
| Ollama in Docker | `http://ollama:11434/v1` | Start it with `docker compose --profile ollama up -d`, then `docker compose exec ollama ollama pull <model>`. It runs on the processor unless you add GPU access to `compose.yaml`. |
| OpenAI | filled in for you | Needs an API key. |
| Anthropic | filled in for you | Needs an API key. |
| Another endpoint | its `/v1` address | Anything that speaks the OpenAI chat format, such as LM Studio, vLLM or OpenRouter. |

For Ollama outside Docker, set `OLLAMA_CONTEXT_LENGTH=16384`. The usual default is too short for a page of records.

One model can read records and another can check matches. Hosted models have a monthly spending limit, which you set in Settings along with each model's prices.

## Sources

Turn each one on or off under Sources.

| Source | How it works |
|---|---|
| Library of Congress newspapers | The agent searches it |
| National Archives Catalog | The agent searches it with your free key, and you open what it finds |
| WikiTree, Internet Archive books | The agent searches them for clues, which never count as proof |
| 1950 census | The agent searches the names and downloads the pages that fit |
| 1940 census | You look up where the family is listed, and the agent downloads the page |
| Your own papers, FamilySearch, Find a Grave | The agent prepares the search and you bring back the result |
| Ancestry, Newspapers.com, MyHeritage | The same, off until you turn them on |

A login does not make the last two groups automatic, because those sites do not permit programs. FamilySearch and Newspapers.com also bar AI use, so you type in what those records say and it never goes to a model.

To add a source, see [docs/CONNECTORS.md](docs/CONNECTORS.md).

## What it will and will not do

- Each link is marked possible, probable or proven, with the record, the reading, and what counts for and against it.
- A proposed ancestor appears in the tree as proposed. The agent looks one generation past it and then waits for you.
- Clues never place anyone in the tree unless you approve them.
- Denied links are remembered. Approvals and denials can be undone from the research trail.
- It does not search online for people who may be living, and it keeps them from hosted models unless you change that.
- Hosted models do receive the records and family details they are asked about. That includes published pages, such as the 1950 census, which can name strangers who are still living. Local models keep them on your network.

## Your files

| Folder | Holds |
|---|---|
| `data` | The tree, records, settings and daily backups. Keep it on a local disk, not a network share. |
| `secrets` | The key that unlocks your saved API keys. Back it up apart from `data`. |
| `inbox` | Drop scans here and the agent picks them up. It never changes them. |

Daily backups cover the tree and research, not the uploaded files, so copy the whole `data` folder now and then.

**Restore a backup:** run `docker compose down`, delete `data/genealogy.sqlite3-wal` and `data/genealogy.sqlite3-shm` if they exist, replace `data/genealogy.sqlite3` with a file from `data/backups`, and start again.

**Update:** `git pull`, then `docker compose up -d --build`.

## Settings outside the browser

Put these in a file named `.env` beside `compose.yaml`.

| Name | Use |
|---|---|
| `PORT` | Port on your computer. Default 8080. |
| `TZ` | Your time zone, such as `America/New_York`. Used for working hours. |
| `PUID`, `PGID` | The user and group that own the files. Default 1000. |
| `MODEL_PROVIDER`, `MODEL_URL`, `MODEL_NAME` | A first model, used on the first start only. |
| `GENEALOGY_HOSTS` | Names other devices use to reach the app. |

### Open it from another device

The app answers only on this computer. To open it from elsewhere, put it behind something that adds HTTPS, such as Tailscale Serve or Caddy, and set `GENEALOGY_HOSTS` to the name you use, for example `GENEALOGY_HOSTS=tree.example.net`. Avoid opening the port directly, because your password would travel unencrypted.

## If something goes wrong

- **"The app cannot write to…"**: set `PUID` and `PGID` to the numbers from `id -u` and `id -g`, then run `docker compose up -d`.
- **Forgot the password**: `docker compose exec app python -m genealogy_agent reset-password`
- **The model cannot be reached**: inside Docker, `localhost` means the container. Use `host.docker.internal`.
- **Anything else**: `docker compose logs app`

## Work on the code

Python 3.12 or newer.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest && ruff check .
mkdir -p data inbox
GENEALOGY_DATA=data GENEALOGY_INBOX=inbox GENEALOGY_KEY_FILE=secrets/key python -m genealogy_agent
```

The reasoning behind the design is in [docs/REBUILD_PLAN.md](docs/REBUILD_PLAN.md).
