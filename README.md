# Signal Lists Bot & Web UI

Turn Signal group chats (like **Groceries** and **To-Do List**) into shared, persistent running lists — managed from a lightweight Docker stack with a built-in Web UI.

Powered by [`bbernhard/signal-cli-rest-api`](https://github.com/bbernhard/signal-cli-rest-api) linked as a companion device to your existing Signal account, so your phone and Signal Desktop stay logged in.

## Features

- **Web UI Setup Wizard:** Link your Signal phone by scanning a QR code directly in your browser — no manual `.env` phone configuration or exposed `signal-api` port required.
- **Dynamic Multi-Group Support:** Toggle any Signal group (or _Note to Self_) ON/OFF in the Web UI. Changes take effect immediately with zero container restarts or rebuilds.
- **Per-Group Customization:** Configure each group independently with its own display title, reply emoji (`🛒`, `✅`, `📝`, etc.), recall/clear/help keywords, add-confirmation toggle, and custom item delimiter:
  - Groups named like **Groceries** default to `🛒` with delimiter `,` (`milk, eggs, bread` → 3 items).
  - Groups named like **To-Do List** default to `✅` with delimiter `-` (`- Mop` / `- Clean microwave` → clean items while keeping commas and hyphenated words like `dry-cleaning` intact) and `todo`/`tasks` recall keywords.
- **Live Browser & Signal Sync:** View, add, check off, clear, or push lists to Signal right from the Web UI, backed by the same SQLite database.
- **Self-Reply Loop Protection:** Safe for linked personal accounts — tracks sent timestamps, in-flight replies, and per-chat reply prefixes so the bot never loops on its own messages.

## Architecture

`docker-compose.yml` runs two containers:

1. **`signal-api`** (`bbernhard/signal-cli-rest-api:latest`) — maintains the linked Signal session in `json-rpc` mode (persisted in the `signal_cli_config` Docker volume). Bound to `127.0.0.1:8080` on the host; accessed internally by the bot.
2. **`grocery-bot`** (Python + `aiohttp` + `websockets` + SQLite) — streams Signal messages over WebSocket and serves the Web UI on port `8090` (persisted in the `grocery_bot_data` Docker volume).

## Prerequisites

- **Docker** and **Docker Compose v2** (`docker compose`)
- A **Signal account** with at least one free linked-device slot (Signal allows up to **5 linked devices** per account)
- A **private/trusted network** (home LAN, Tailscale, WireGuard, or an authenticating reverse proxy) — the Web UI intentionally has no built-in login

---

## Deploy from GitHub

### 1. Clone the Repository

```bash
git clone https://github.com/ashep1337/signal-list-bot
cd signal-grocery-bot
```

### 2. Optional: Customize `.env`

A `.env` file is **not required** for a standard deployment. If you want to change the Web UI port (`8090`), device name, or log level, copy the template first:

```bash
cp .env.example .env
```

### 3. Build and Start the Stack

```bash
docker compose up -d --build
```

Verify both containers are running:

```bash
docker compose ps
```

### 4. Link Your Signal Phone in the Web UI

Open **`http://<your-server-ip>:8090`** in your browser.

1. Enter a linked device name (default: `signal-lists`) and click **Generate QR Code**.
2. On your phone, open **Signal → Settings → Linked Devices → Link New Device** and scan the QR code.
3. Wait a few seconds — the Web UI automatically detects your linked phone number and connects the Signal listener.

> **Note:** Some versions of `signal-cli-rest-api` reject `/v1/qrcodelink` while running in `json-rpc` mode. If the Web UI reports a JSON-RPC mode error when generating the QR code, temporarily switch `signal-api` to `normal` mode to scan, then switch back:
>
> ```bash
> SIGNAL_API_MODE=normal docker compose up -d signal-api
> # Refresh the Web UI, click "Generate QR Code", and scan with your phone.
> docker compose up -d
> ```

### 5. Enable & Configure Your Signal Groups

1. Create your groups in Signal on your phone (for example, **Groceries** and **To-Do List**).
2. In the Web UI, click **↻ Refresh** under **Signal Groups**.
3. Toggle each group **ON** to activate it immediately.
4. Click any group and open the **Settings** tab to customize its title, emoji, item delimiter, confirmation replies, or keywords.

---

## Using the Bot in Signal

Send messages in any enabled Signal group (from your phone, Signal Desktop, or another group member's device):

| Message                                          | Effect                                                                                 |
| :----------------------------------------------- | :------------------------------------------------------------------------------------- |
| `milk`                                           | Adds `milk` to the list                                                                |
| `milk, eggs, bread`                              | Splits on that group's configured delimiter (e.g. `,` for groceries)                   |
| `- Mop`<br>`- Clean microwave`                   | Strips/splits `-` list markers when delimiter is `-` (keeping hyphenated words intact) |
| `list` / `groceries` / `todo` / `tasks` / `show` | Replies with that group's numbered running list (configurable per group)               |
| `remove 2` or `rm 1 3`                           | Removes item(s) by 1-based list number                                                 |
| `remove milk` / `- milk` / `got milk`            | Removes item by name (case-insensitive)                                                |
| `clear` / `done`                                 | Clears all items in that group's list                                                  |
| `add list`                                       | Adds the literal word `list` instead of triggering a recall                            |
| `// heading to store` or `# note`                | Ignored as a side comment (not added)                                                  |
| `help`                                           | Prints a command summary tailored to that group                                        |

---

## Configuration (Optional `.env` Reference)

All runtime list settings are stored in SQLite via the Web UI. These environment variables are optional host/container defaults:

| Variable             | Default          | Description                                                       |
| :------------------- | :--------------- | :---------------------------------------------------------------- |
| `WEB_UI_BIND`        | `0.0.0.0:8090`   | Host interface and port for the Web UI                            |
| `SIGNAL_DEVICE_NAME` | `signal-lists`   | Default name shown in Signal's _Linked Devices_                   |
| `SIGNAL_API_MODE`    | `json-rpc`       | Execution mode for `signal-cli-rest-api` (`json-rpc` or `normal`) |
| `SIGNAL_API_BIND`    | `127.0.0.1:8080` | Localhost-only host bind for `signal-api` debugging               |
| `LOG_LEVEL`          | `INFO`           | Bot logging level (`DEBUG`, `INFO`, `WARNING`)                    |

Legacy seed variables (`SIGNAL_PHONE_NUMBER`, `SIGNAL_GROUP_NAME`, `SIGNAL_GROUP_ID`, `ALLOW_NOTE_TO_SELF`) are also supported and applied once if the SQLite database has no managed chats yet.

---

## Updating & Backups

### Update to the Latest Version

Your Signal credentials (`signal_cli_config`) and lists/settings (`grocery_bot_data`) live in named Docker volumes and survive rebuilds:

```bash
git pull
docker compose pull signal-api
docker compose up -d --build
```

### Migrating to Another Server

- **Simplest:** Run `docker compose down` on the old server, unlink the old device in Signal on your phone, deploy fresh on the new server, and re-scan the QR code in the Web UI.
- **Keeping existing data:** Stop the old stack first (`docker compose down`), then back up and restore the `grocery_bot_data` (and optionally `signal_cli_config`) Docker volumes. **Never run two servers simultaneously with copied `signal_cli_config` keys**, as concurrent sessions will break Signal's encryption state.

---

## Security Notes

- The Web UI has **no authentication** and is intended for a private LAN, Tailscale/WireGuard VPN, or behind a reverse proxy with authentication (such as Caddy, Authelia, or Traefik).
- Do not expose port `8090` directly to the public internet. To restrict it to localhost only, set `WEB_UI_BIND=127.0.0.1:8090` in `.env`.

---

## Troubleshooting

- **Check logs:**
  ```bash
  docker compose logs -f grocery-bot
  docker compose logs -f signal-api
  ```
- **New Signal group doesn't appear:** Send one message in the group from your phone so Signal syncs its metadata to linked devices, then click **↻ Refresh** in the Web UI.
- **Linked device stopped receiving messages after long downtime:** Signal automatically unlinks companion devices if they (or your primary phone) stay offline for ~30 days. Click **Link Phone** in the Web UI and scan a fresh QR code.
- **WebSocket connection error:** Confirm `signal-api` is running in `json-rpc` mode (`docker compose up -d --force-recreate signal-api`).

---

## Development & Tests

The unit test suite runs with the Python standard library (no extra packages required on the host):

```bash
python3 -m unittest discover -s tests -v
```
