# Studio

Mac Knowledge Studio job service. It accepts Studio jobs, packs pin-scoped markdown from Dochub, and uploads artifacts to the caller's private `studio/{itemId}/` folder.

Phase 1 types:

- `infographic` — PNG via ComfyUI (pack → blueprint LLM → visual-prompt LLM → ComfyUI → `infographic.png`, plus optional `blueprint.json`).
- `html_poster` — self-contained HTML via the local LLM at `:8003` (pack → generate → validate → `poster.html`).

Other types return 400 `unsupported_type`.

UAT bind is `127.0.0.1:8788`. There is no LAN hatch to `:8788`. Next talks to Studio only through nginx at `http://192.168.1.56/studio`.

## Run on the Mac

```bash
cd ~/studio
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn studio.app:app --host 127.0.0.1 --port 8788
```

Debug-only (not the UAT default): `STUDIO_BIND=0.0.0.0`.

At boot the process copies `studio/skills/infographic/` into `$STUDIO_DATA/skills/infographic/` and writes a structured JSON log line with event `skill_sync` and the `sha256` of those files. Job transitions are also logged as one JSON line each (`service`, `job_id`, `item_id`, `status`, `stage`, …). Source markdown and HTML bodies are never logged.

## Environment

| Variable | Default | Notes |
|----------|---------|-------|
| `STUDIO_BIND` | `127.0.0.1` | Debug-only `0.0.0.0` |
| `STUDIO_DATA` | `~/studio-data/` | SQLite at `$STUDIO_DATA/studio.sqlite` |
| `DOCHUB_BASE_URL` | `http://127.0.0.1:8787` | Loopback; always send `X-User-Id`, never `Authorization` |
| `DOCHUB_TIMEOUT_MS` | `60000` | |
| `DOCHUB_UPLOAD_TIMEOUT_MS` | `120000` | |
| `STUDIO_LLM_BASE_URL` | `http://127.0.0.1:8003/v1` | OpenAI-compatible Chat Completions |
| `STUDIO_LLM_MODEL` | `Qwen3.8-Flash-Next-oQ4e-mtp` | |
| `STUDIO_LLM_API_KEY` | (empty) | Optional Bearer token |
| `STUDIO_LLM_TEMPERATURE` | `0.3` | |
| `STUDIO_LLM_MAX_TOKENS` | `8192` | |
| `STUDIO_HTML_POSTER_TIMEOUT_S` | `180` | HTML poster running timeout, not including queue wait |
| `STUDIO_INFOGRAPHIC_TIMEOUT_S` | `600` | PNG infographic running timeout, not including queue wait |
| `COMFYUI_BASE_URL` | `http://127.0.0.1:8188` | ComfyUI API (`/prompt`, `/history/{id}`, `/view`). Loopback URL is the default; live reachability is unverified. |
| `COMFYUI_POLL_INTERVAL_S` | `1.0` | History poll interval |

## ComfyUI

The MiniMax H3 workflow template is `studio/workflows/minimax_h3_infographic.json`. Each job writes the visual prompt into node `23_24`, picks a new random seed on node `23_7`, and leaves the SaveImage prefix on node `9` unchanged. Node `14` (`ResolutionSelector`) uses only aspect strings that appear in that template: currently `1:1 (Square)`. Landscape/Portrait layout is described in the blueprint, but those ComfyUI ratio strings have not been verified and are not invented. Square remains the default.

Do not point tests at a live ComfyUI or a live LLM; unit tests mock both.

## nginx

Required before Next `studio.enabled` is turned on. `proxy_pass` must include the trailing slash so `/studio/health` reaches Studio `/health`.

```nginx
location /studio/ {
    proxy_pass http://127.0.0.1:8788/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-User-Id $http_x_user_id;
    proxy_read_timeout 60s;
}
```

POST create returns 202 immediately; generation is not on that socket. Do not point Next at `127.0.0.1:8788` from Windows.

Do **not** set Next `studio.enabled: true` until:

```bash
curl -sS http://192.168.1.56/studio/health
```

returns `{ok:true,service:"studio"}` (queue fields may also be present).

## launchd

Install a sibling unit next to Dochub, then restart Studio independently. Example `~/Library/LaunchAgents/studio.plist` (adjust user paths):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>studio</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/YOU/studio/.venv/bin/uvicorn</string>
    <string>studio.app:app</string>
    <string>--host</string>
    <string>127.0.0.1</string>
    <string>--port</string>
    <string>8788</string>
  </array>
  <key>WorkingDirectory</key>
  <string>/Users/YOU/studio</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>STUDIO_DATA</key>
    <string>/Users/YOU/studio-data</string>
    <key>DOCHUB_BASE_URL</key>
    <string>http://127.0.0.1:8787</string>
    <key>STUDIO_LLM_BASE_URL</key>
    <string>http://127.0.0.1:8003/v1</string>
    <key>STUDIO_LLM_MODEL</key>
    <string>Qwen3.8-Flash-Next-oQ4e-mtp</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>/Users/YOU/studio-data/studio.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/YOU/studio-data/studio.err</string>
</dict>
</plist>
```

```bash
mkdir -p ~/studio-data
launchctl load ~/Library/LaunchAgents/studio.plist
```

Watch boot skill SHA in the log:

```bash
grep skill_sync ~/studio-data/studio.log
```

## Remaining ops (not done by this repo checkout)

1. Deploy this process under launchd on the Mac.
2. Add the nginx `/studio/` snippet and reload nginx.
3. Confirm `GET http://192.168.1.56/studio/health` returns `{ok:true,service:"studio"}`.
4. Only then set Next `studio.enabled: true`. Leave the flag off until that health check succeeds.
