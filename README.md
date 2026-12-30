# EPManager

A small inventory for electronic components at home: categories with specs, storage locations,
quantities, prices, photos and datasheets. Runs on a local network; anyone can browse, only the admin can edit.

## Run

With Docker (e.g. on an Orange Pi):

```bash
docker compose pull && docker compose up -d     # http://<host>/
# build the image yourself instead: docker build -t volandoworks/epmanager:latest .
```

Locally for development:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
.venv/bin/uvicorn app.main:app --reload     # http://127.0.0.1:8000
.venv/bin/python -m pytest -q tests
```

On Windows the programs are in `.venv\Scripts\` instead of `.venv/bin/` (`.venv\Scripts\python -m uvicorn app.main:app --reload`).

On first start the site asks you to set an admin password and shows a one-time **recovery code**.

## Languages

The interface is in English (the main one), Spanish, German, French, Portuguese (Brazilian), Polish, Czech, Turkish and Ukrainian. The site's language is chosen in Settings → Language: English after
the install (or `ECM_LANG`, if set). Each visitor can still pick another one at the bottom of the side menu
(remembered in a cookie). The browser's language is not used for pages; the API follows `Accept-Language`.
`ECM_LANG` also sets the language of the starter categories created on the very first start, and of
`app.reset_password`. Set it in `docker-compose.yml` (uncomment `ECM_LANG: uk` under `environment`; the codes are `en`, `es`, `de`, `fr`, `pt`, `pl`, `cs`, `tr`, `uk`).

The time zone (times in the stock log, names of backups) is `TZ` at the top of `docker-compose.yml`: `Europe/Kyiv`
there; change it to yours, e.g. `Europe/Madrid`. Without it the container runs in UTC.

Categories, fields and locations are your data: they stay in the language they were created in.
Units are stored as symbols (Ω, F, V…) and shown in the interface language (Ω or Ом).

Translations live in `app/i18n/<lang>.json` (English text → translation; plural forms are lists).
Strings in code are English: `_("Saved")` in Python and templates, `t("Saved")` in `app.js`.
`python -m app.i18n.extract` lists missing or unused translations; a test checks it too.
To add a language, add it to `LANGUAGES` in `app/i18n/__init__.py`, create its JSON file and, if its
plural rules differ, extend `plural_index` (and `pluralIndex` in `app.js`).

## Forgot the password

- With the recovery code: "Forgot password?" on the login page.
- Without it, run on the machine that hosts the site:
  `docker compose exec web python -m app.reset_password` (or `.venv/bin/python -m app.reset_password`).

## Security

Made for a home network: anyone on it can browse, only the admin can change things. Do not open the port to the internet:
the site uses plain HTTP, so the password could be read on the way; for access from outside use a VPN (e.g. WireGuard, Tailscale).
After 10 wrong passwords from one address it has to wait 5 minutes. Backups hold a hash of the password (not the
password itself), so encrypt them if they leave the house.

## Data and backups

Everything lives in `data/`: `ecm.sqlite3` (database), `media/` (photos, datasheets),
`backups/` (`.tar.gz`, once a day unless Settings → Backups says otherwise: once a week, once a month, or never;
the last 30 are kept, `ECM_BACKUP_KEEP`). Copy backups to another device from time to time.

Restore:

```bash
docker compose down
rm -f data/ecm.sqlite3-wal data/ecm.sqlite3-shm
tar xzf data/backups/ecm-<date>.tar.gz -C data
docker compose up -d
```

## Stock

On a part's page: type how many and press Add, Take or Exactly (after a recount), with a comment if you like
("power supply"); it all goes to the stock log. In any table, "Move several" sends the chosen parts to another
location. When a new part is added, the form says if you already have the same one; new and used parts, other
packages and other values count as different.

## Prices

A price is per piece, with as many decimals as needed (`0.00005`); for a lot, type its price / pieces (`2.5/1000`).
Every part keeps its own currency. The default currency and the exchange rates are in Settings → Prices and
currencies; rates are used only to show
prices in the default currency and to add up the total. They are international rates to the US dollar
(ExchangeRate-API, 160+ currencies, no key), downloaded once a day, or typed by hand as "1 $ = so many".
`ECM_RATES_AUTO=0` in the environment turns the daily download off.

## KiCad

Parts in stock can be placed straight from the KiCad symbol chooser (KiCad 8 or newer, an HTTP library):

1. Download `epmanager.kicad_httplib` from Settings → KiCad and keep it in a permanent folder. It holds the
   address and the language you opened the site with, so open it by the address that will not change.
2. In KiCad: Preferences → Manage Symbol Libraries → add the file to the global libraries.
3. In the schematic editor press `A` and search: `10k 0805`. The description says whether it is in stock, and
   where. Not the count: KiCad 10 keeps the description in the schematic, where a count would grow old; every
   placed part has an `EPManager` field with the link to its page.

Symbols and footprints come from KiCad's own libraries, EPManager only names them. Resistors, capacitors,
inductors, diodes, LEDs and crystals get them automatically; for ICs and transistors only the footprint is
known (from the package), so set the symbol in the part form ("KiCad" section), e.g. `Timer:NE555P`.
The rules are in `app/domain/kicad.py` (all the names are checked against KiCad 10.0). The library is read only:
KiCad does not change the stock; for that, see Production.

## Production

The Production page (admin, side menu) takes the parts of a board from stock for N boards:

1. Upload the KiCad schematic (`.kicad_sch`; for a hierarchical one, all its files) or a BOM as a table (`.csv`,
   `.tsv` from KiCad, EasyEDA, Altium…), or make a list by hand.
2. Check the list: which stock part each line is, how many the boards need, what is short. Parts placed from the
   EPManager library are found by their `EPManager` field; others by the marking (MPN), or by the value and the
   footprint. If the same part is on several cards, the line is filled from all of them: new ones first, used ones
   only if you tick it, one card rather than several, never mixing LEDs; you can change the pieces of each. What only
   looks alike (another package, a lower voltage, a similar marking) is offered with the reason. DNP parts, parts not in the BOM and power symbols
   are left out; a sheet used twice counts twice.
3. Set the number of boards and a comment, and press "Take from stock". All or nothing: if anything is short,
   nothing is taken. Every part goes to the stock log with the comment.

An AI assistant can do the same through MCP (tools `check_parts_list` and `take_parts`). The code is in `app/domain/bom.py`
(reading the files, taking) and `app/domain/pick.py` (which cards fit, how many of each).

## API

A JSON API under `/api` (reference at `/docs`) serves the site's own pages and KiCad. Anyone on the network can
read; changes only for the admin logged in on the site (the session cookie). A password in a request is not
accepted: to change the inventory from a program, use the MCP server below. Messages follow `Accept-Language`
(English by default).

## AI assistants (MCP)

An AI assistant that speaks MCP (Claude, ChatGPT and others) can search and fill in the
inventory itself, on the computer or on the phone: "got 100 pcs 10k 0805, put them in drawer 3".
The MCP server can search, show a part and a category's fields, create and change parts, add, take or recount the
stock, move parts, create and rename locations and change their descriptions, create, rename and move
categories and add or change their fields, attach a datasheet or a photo by a link, and
check a board's parts list and take it from stock for N boards. It cannot delete anything.

A photo from the chat cannot go through MCP as a file. Ask the assistant to add it, and it gives a link that works
once, for 15 minutes, for that one part or location: open it and choose the photo. An assistant that can run commands
(Claude Code) sends a file from the disk there by itself.

**On the computer**, in the home network, a program connects to the site itself: it serves `/mcp` too. Add
`http://<host>/mcp` as an MCP server of the HTTP (Streamable HTTP) type, e.g. in Claude Code
`claude mcp add --transport http epmanager http://<host>/mcp`; the program opens a page of the site in the browser,
where you type the admin password and press Allow.

**Two ways to connect: an access key, or a login through the site.** Apps that log in by themselves (ChatGPT, Codex,
Claude Code in a terminal) just get `http://<host>/mcp`, open the site and ask for the admin password. For the rest:

**An access key.** On the site's MCP page (as the admin) make a key for each app; the page then shows
the app's ready command or config with the personal address `http://<host>/mcp/<key>` (or send the key as
`Authorization: Bearer <key>` to `/mcp`). No login in a browser; a key ends alone on the MCP page, and every key ends
when the admin password changes. Keys are kept only as hashes and hidden in the access log.

**Claude Desktop in the home network** can also reach the site without the internet through the `mcp-remote` bridge
(needs Node.js): the MCP page of the site gives the ready config for Settings → Developer → Edit Config.

**A site on a hosting server** with its own HTTPS address needs nothing more: add a custom connector with
`https://<your-domain>/mcp`; the MCP page shows this address when it is opened there.

**On the phone and in cloud apps** (Claude on claude.ai, in its desktop and phone apps, ChatGPT) the app reaches the
server from its company's cloud, so the server must be on the internet. The `mcp` service in
`docker-compose.yml` is the MCP server alone (`app/mcp/public.py`): no catalog, no API, no files; the site stays
in the home network. It listens on `127.0.0.1:8001`, and Tailscale Funnel gives it an HTTPS address:

```bash
docker compose up -d                  # the image must include app/mcp: rebuild and push it after updating
sudo tailscale funnel --bg 8001       # the first time it gives a link to allow Funnel in the tailnet
tailscale funnel status               # https://<machine>.<tailnet>.ts.net
```

Then add a custom connector in the app (in Claude: Settings → Connectors → Add custom connector),
URL `https://<machine>.<tailnet>.ts.net/mcp/<key>` with an access key (no login), or `…/mcp` and then type the admin
password on the page the app opens and press Allow. The connector then works in the same app on the phone too.

- The site's MCP page (side menu) has the same steps, and for the admin every working connection and key, each with
  a "Disconnect" button, and "Disconnect all".
- Access ends when the admin password is changed: every login and every key; each app has to be connected again.
- The login page is on the internet, so wrong passwords are limited twice: 10 from one address within 5 minutes,
  and 30 from all addresses together within 10 minutes. The client's address is taken from `X-Forwarded-For` only when the
  connection comes from Docker's networks (`--forwarded-allow-ips` in `docker-compose.yml`); never set it to `*`,
  or anybody could write any address there.
- Only Claude's own callbacks (claude.ai, claude.com and the app's `claude://` link) and programs that take the login
  back at `http://localhost` on their own computer (e.g. Claude Code) can receive a login, see `app/mcp/oauth.py`;
  a refused address is written to the server log.
  If another app reports "Not allowed" with an address, add it to `ECM_MCP_REDIRECTS` (comma-separated) in
  `docker-compose.yml`: for the `web` service when the app connects at home, for `mcp` when it comes through Funnel.
- If the app cannot log in, set `ECM_PUBLIC_URL` to the address from `tailscale funnel status`. `ECM_SITE_URL`
  (the site at home) makes the links to parts in the assistant's answers open.

## Code

`app/domain/` holds all logic and validation; `app/web/` (HTML) and `app/api/` (JSON) are thin layers on top.
`app/i18n/` holds the translations. Code, comments and documentation are in English.
