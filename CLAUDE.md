# MyGeoSim — iOS GPS Location Simulator

Flask web app yang mensimulasikan lokasi GPS pada iPhone asli via USB, di atas
`pymobiledevice3`. Frontend satu halaman (Leaflet + Tailwind), backend Python
async, live status via SSE. Untuk app yang di-host di cloud, ada **Local
Companion Bridge** (`bridge.py`, FastAPI + WebSocket) yang berjalan di komputer
pengguna dan menjembatani browser → iPhone.

> **Baca file ini dulu sebelum menjelajah repo.** Repo ini kecil, tapi
> `templates/index.html` besar (~76 KB). Jangan membacanya utuh — pakai
> grep/offset + tool knowledge graph (lihat bagian bawah).

---

## 1. Tech Stack

| Lapisan | Teknologi |
|---|---|
| Backend | Python 3.10+, Flask 3.x, flask-cors (cloud) + FastAPI/uvicorn (bridge lokal) |
| Device I/O | `pymobiledevice3` 11.66+ (lockdown transport iOS 16, DVT/RSD iOS 17+) |
| Concurrency | asyncio loop di thread terpisah + `LoopRunner` bridge (Flask sync → async device layer) |
| Frontend | Satu file: Leaflet.js + Tailwind CSS + Lucide icons (CDN, tanpa build step) |
| Live update | Server-Sent Events (`/api/events`) untuk Flask; WebSocket (`/ws`) untuk bridge |
| Testing | Script test mandiri `test_device.py` (fake iPhone) + `test_bridge.py` (bridge HTTP/WS) |
| MCP | `code-review-graph` 2.4.0 (knowledge graph AST, tree-sitter) |

**Tidak ada Node/npm di runtime aplikasi.** Node hanya dipakai untuk tooling
(Vercel CLI, MCP). Tidak ada bundler, tidak ada `package.json`.

## 2. Struktur Direktori

```
d:\MyGeoSim\
├── app.py            # Flask app: routes, SSE, job orchestration  (entry point cloud)
├── bridge.py         # FastAPI + WebSocket: backend lokal companion (entry point bridge)
├── MyGeoSim.bat      # Launcher Windows: menu install / bridge / lokal / panduan
├── Mulai-Bridge.bat  # Shortcut Windows: sekali klik -> install + bridge + buka browser
├── device.py         # Device layer: pymobiledevice3 wrapper, Job/JobRegistry
├── templates/
│   └── index.html    # Seluruh UI (Leaflet, panel, SSE/WS client) — file besar
├── docs/
│   ├── panduan-awam.html # Panduan pemula (bahasa sederhana) — served di /panduan
│   └── panduan-iphone.html # Panduan lanjutan
├── test_device.py    # Test runner: fake lockdown + fake DVT devices
├── test_bridge.py    # Test runner bridge: REST + WebSocket handshake (wsproto)
├── requirements.txt  # flask, flask-cors, pymobiledevice3, requests
├── requirements-bridge.txt # fastapi, uvicorn, wsproto, pymobiledevice3
├── vercel.json       # Konfigurasi deploy Vercel (serverless)
├── README.md         # Dokumentasi user-facing lengkap
├── logs/             # mygeosim-audit.jsonl (audit trail) — jangan dibaca
├── uploads/          # GPX yang diupload user — jangan dibaca tanpa diminta
├── .claudeignore     # Exclusion list untuk hemat token
├── CLAUDE.md         # File ini
├── .mcp.json         # MCP server: code-review-graph
└── .claude/          # settings.json + skills dari code-review-graph
```

## 3. Peta Entry Point & Fungsi Utama

### `app.py` — Flask routes (entry point cloud / Vercel)
| Line | Route / Fungsi | Fungsi |
|---|---|---|
| 49 | `app` | Objek Flask, CORS di-setup di sini |
| 66–82 | `unavailable_response`, `error_response`, `requested_udid`, `describe` | Helper error & parsing UDID |
| 91 | `_restore_real_gps` | Kembalikan GPS asli setelah simulasi selesai |
| 107 | `GET /` | Serve `templates/index.html` (pass `device_available` ke template) |
| 116 | `GET /api/devices` | Daftar iPhone terhubung |
| 130 | `POST /api/check-device` | Cek pairing / developer mode / tunnel |
| 190 | `POST /api/set-location` | Set satu koordinat |
| 222 | `POST /api/reset-location` | Hapus lokasi simulasi |
| 246 | `POST /api/gpx/upload` | Simpan file GPX ke `uploads/` (multipart) |
| 282 | `POST /api/gpx/play` | Mulai job replay GPX |
| 332 | `POST /api/route/play` | Mulai job simulasi rute |
| 389 | `GET /api/job/<job_id>` | Status job (progress, error, cancel state) |
| 397 | `POST /api/job/<job_id>/pause` | Pause/resume job |
| 405 | `POST /api/job/<job_id>/cancel` | Batalkan job |
| 415 | `GET /api/events` | **SSE stream** — push status job & device ke browser |
| 459 | `GET /api/search-location` | Geocode via Nominatim (+ cache lokal) |
| 506 | `GET /api/health` | Liveness probe (dipakai deploy script / CI) |
| 521 | `__main__` | Entry: bind `MYGEOSIM_HOST` (default 127.0.0.1), `MYGEOSIM_PORT` (default 5000) |

### `bridge.py` — Local Companion Bridge (entry point lokal, port 8000)
| Line | Simbol / Route | Fungsi |
|---|---|---|
| 60–62 | `APP_VERSION`, `BRIDGE_HOST`, `BRIDGE_PORT` | Config dari env (`MYGEOSIM_BRIDGE_HOST`/`_PORT`) |
| 93 | `origin_allowed()` | Origin browser yang boleh; state-changing dari origin asing → 403 |
| 113 | `device_call()` | **WAJIB** jalanankan coroutine device di `device.loop_runner.loop` (bukan di loop ASGI) |
| 168–381 | `op_*` | Operasi device yang dipakai REST **dan** WebSocket: check/set/reset/route/gpx/upload/pause/cancel |
| 390 | `Hub` | Tracking klien WebSocket |
| 423 | `status_payload()` | Snapshot `{devices, jobs, bridge, status}` |
| 445 | `_broadcast_loop()` | Broadcast snapshot tiap ~1 detik bila berubah |
| 472 | `app` | Objek FastAPI |
| 475 | `guard_origin` middleware | 403 untuk request state-changing dari origin tak dipercaya |
| 517–662 | Routes REST | `/`, `/api/health`, `/api/events`, `/api/devices`, `/api/check-device`, `/api/set-location`, `/api/reset-location`, `/api/gpx/upload`, `/api/gpx/play`, `/api/route/play`, `/api/job/<id>` (+pause/cancel), `/api/search-location` |
| 713 | `_handle_ws_command()` | Perintah WS: `set_location`, `reset_location`, `play_route`, `play_gpx`, `pause`, `cancel`, `check_device` |
| 758 | `WS /ws` | Live status + perintah; jawab `{"action":"result","request":...,"result":...}` |
| 784 | `__main__` | Entry: `uvicorn.run(app, host=BRIDGE_HOST, port=BRIDGE_PORT)` |

Perbedaan penting vs `app.py`:
- `/api/gpx/upload` bridge menerima **raw body** (nama file di query `?filename=` atau header `X-Filename`), bukan multipart — jadi `python-multipart` tidak needed.
- WebSocket `/ws` lewat `wsproto` (uvicorn `ws="wsproto"`), bukan `websockets`.

### `device.py` — Device layer
| Line | Simbol | Fungsi |
|---|---|---|
| 69 | `audit()` | Tulis setiap perintah ke `logs/mygeosim-audit.jsonl` |
| 92 | `LoopRunner` | Thread yang menjalankan asyncio loop; bridge Flask(sync) ↔ device(async) |
| 126 | `run_async(coro)` | Jalankan coroutine di `LoopRunner` |
| 134 | `haversine_km()` | Jarak dua titik |
| 145 | `downsample()` | Tipiskan track jadi ≤ N titik (dipakai `app.py` & `bridge.py`) |
| 155 | `interpolate_great_circle()` | Interpolasi titik rute |
| 189 | `DeviceSession` | Sesi satu device: `open/close`, `set_location`, `clear_location`, `play_gpx`, `play_route`, `check_pairing`, `check_developer_mode`, `check_transport`, `info`. Handles fallback DVT↔lockdown & reopen channel |
| 425 | `DeviceManager` | `_devices` cache + session per UDID; `list_devices`, `session`, `invalidate`, `close_all` |
| 482 | `Job` | Satu task replay: status (`running/paused/done/error/cancelled`), progress, `wait_if_paused()` |
| 528 | `JobRegistry` | `start`, `_prune_locked` (bounded, `MAX_FINISHED`), `get`, `cancel`, `set_paused`, `active` |

### `templates/index.html` — Frontend (besar!)
Area penting (cari dengan grep, jangan baca utuh):
- Map Leaflet & tile provider switcher
- Panel device / status / pairing
- SSE client (`EventSource` ke `/api/events`) + Local Bridge client (WS `:8000`)
- Job progress & toast handler
- Search lokasi (Nominatim)
- Route & GPX control

### `test_device.py` — Test harness
`FakeLockdown`, `FakeMuxDevice`, `FakeSimulateLocation`, `FakeDvtSim`,
`FakeDvtProvider`, `FakeTunnel` → `install_fakes()` / `install_ios17_fakes()`.
Menguji kedua transport (iOS 16 lockdown, iOS 17+ DVT) tanpa hardware.

### `test_bridge.py` — Test harness bridge
Menyalakan `bridge.app` via uvicorn di thread, lalu mengendalikannya lewat REST
+ raw WebSocket handshake (`wsproto`, tanpa `websockets`/`httpx`). Memakai fake
iPhone dari `test_device.py`, patch `UPLOAD_DIR` ke temp dir, dan audit log ke
temp. Tidak pernah menyentuh `uploads/` asli.

## 4. Perintah Build, Test, Lint

```bash
# Setup (cloud / lokal)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Run (buka http://127.0.0.1:5000)
.\.venv\Scripts\python.exe app.py

# Run Local Companion Bridge (buka http://127.0.0.1:8000)
pip install -r requirements-bridge.txt
.\.venv\Scripts\python.exe bridge.py

# Test — whole stack vs fake iPhone, tanpa hardware
.\.venv\Scripts\python.exe test_device.py

# Test — bridge (REST + WebSocket) vs fake iPhone
.\.venv\Scripts\python.exe test_bridge.py

# Kill server yang masih jalan di port 5000
netstat -ano | findstr :5000
taskkill /PID <PID> /F

# Graph MCP (mapping) — rebuild / cek status
& "$env:USERPROFILE\.claude\mcp-venvs\code-review-graph\Scripts\code-review-graph.exe" build --repo "d:\MyGeoSim"
& "$env:USERPROFILE\.claude\mcp-venvs\code-review-graph\Scripts\code-review-graph.exe" status --repo "d:\MyGeoSim"
```

Tidak ada linter/formatter yang dikonfigurasi di repo. Jangan tambahkan kecuali diminta.

## 4b. Deploy & Batasan Platform

- **Vercel**: `https://mygeosim.vercel.app` — project `mygeosim` (team
  `rio-damaniks-projects`). Deploy via `vercel deploy --prod --yes`.
- **GitHub**: `https://github.com/rio-damanik/MyGeoSim` (public, branch `main`).
- **Batasan penting**: device control butuh USB lokal. Di Vercel,
  `pymobiledevice3` tidak terinstall (`requirements.txt` memakai marker
  `sys_platform != "linux"` karena dependensi native-nya tanpa wheel Linux),
  jadi `PYMOBILEDEVICE_AVAILABLE = False` dan semua route device mengembalikan
  `unavailable_response()`. Peta, pencarian, dan route planning tetap berfungsi.
- **Env var** (`vercel.json` → `env`):
  - `MYGEOSIM_SSE_MAX_SECONDS=45` — membatasi stream SSE agar tidak menahan
    instance function sampai timeout; browser reconnect otomatis via EventSource.
  - `MYGEOSIM_CORS_ORIGINS` — daftar origin yang boleh memanggil API.
- Banner "Device control is unavailable here" di `templates/index.html`
  hanya dirender saat `device_available` false.
- Route `/panduan` menyajikan `docs/panduan-awam.html` (panduan pemula) —
  ada di `app.py` dan `bridge.py`; `docs/**` ikut di bundle Vercel
  (`includeFiles`).
- `bridge.py` **tidak** ikut ter-deploy ke Vercel (entrypoint tetap `app.py`).
  Cloud hanya butuh frontend; bridge dipakai user di komputernya sendiri.

## 4c. Local Companion Bridge

Cloud app tidak punya port USB, jadi perintah device dikirim lewat bridge lokal
yang jalan di komputer tempat iPhone dicolok.

- **Entry point**: `python bridge.py` → FastAPI/uvicorn di `127.0.0.1:8000`.
- **Env var**: `MYGEOSIM_BRIDGE_HOST` (default `127.0.0.1`), `MYGEOSIM_BRIDGE_PORT`
  (default `8000`), `MYGEOSIM_BRIDGE_ORIGINS` (default: localhost + `*.vercel.app`).
- **Aturan event loop (penting)**: bridge async, tapi **tidak boleh** `await`
  coroutine device langsung di loop ASGI. Selalu lewat `bridge.device_call()`
  → `asyncio.run_coroutine_threadsafe` ke `device.loop_runner.loop`. Socket
  lockdown/tunnel terikat ke loop pembuatnya; awaited di loop lain = tunnel putus.
- **Keamanan**: `guard_origin` middleware menolak (403) request state-changing
  dari origin tak dipercaya; CORS hanya untuk origin yang diizinkan.
- **Protokol WS `/ws`**: server push snapshot `{devices, jobs, bridge, status}`;
  client kirim `{action, ...}` dengan `action` ∈ `set_location`, `reset_location`,
  `play_route`, `play_gpx`, `pause`, `cancel`, `check_device`. Jawaban:
  `{"action": "result", "request": ..., "result": ...}`.
- **Frontend** (`templates/index.html`): probe `ws://localhost:8000/ws` saat load,
  lalu ulang tiap 5 detik. Kalau bridge hidup → device command dikirim ke
  bridge (`apiUrl()`), live status lewat WS, SSE dimatikan. Kalau tidak →
  fallback ke server halaman itu sendiri (SSE + REST same-origin).
- **Tanpa elevation**: tunnel iOS 17+ dibuka in-process via
  `PreferredRsdTunnel` (root-free). `sudo`/Administrator hanya untuk
  `usbmuxd`/udev di Linux dan `tunneld` bersama di iOS 17.0–17.3. Di Windows,
  Apple Devices/iTunes wajib terpasang (layanan 127.0.0.1:27015).

## 5. Aturan Kerja untuk Claude Code (WAJIB DIBACA)

### a) Selalu baca `CLAUDE.md` ini di awal sesi
Isi file ini adalah sumber kebenaran untuk arsitektur, entry point, dan perintah.
**Jangan** mengulang-ulang mapping struktur dengan membaca file satu per satu.

### b) Prioritaskan tool mapping/search, jangan baca file utuh
Urutan tool yang benar:

1. **MCP `code-review-graph`** (tool yang tersedia setelah restart MCP):
   - `semantic_search_nodes_tool(include_source=True, expand_neighbors=True)` — cari fungsi/class
   - `query_graph_tool(pattern="callers_of"|"callees_of"|"imports_of"|"tests_for")` — relasi
   - `get_impact_radius_tool` — blast radius sebelum ubah kode
   - `detect_changes_tool` + `get_review_context_tool` — review perubahan
   - `get_architecture_overview_tool` — gambaran umum
2. **Grep** (`Grep` tool) untuk mencari symbol/nama route — selalu pakai `output_mode: "content"` + `glob`.
3. **Read dengan offset/limit** hanya untuk sepotong yang benar-benar perlu.

`templates/index.html` (76 KB) **tidak boleh** di-`Read` penuh. Selalu pakai
grep untuk menemukan lokasi, lalu `Read` dengan `offset`/`limit` sempit.

### c) Hormati `.claudeignore`
File/folder di `.claudeignore` (`node_modules/`, `.git/`, `dist/`, `build/`,
`.next/`, `__pycache__/`, `venv/`, lockfile, binary/media, `logs/`, `uploads/`,
`.env`) tidak perlu dibaca. Kalau memang butuh `logs/` atau `uploads/`, minta
konfirmasi dulu.

### d) Hemat request
- Group beberapa operasi independen dalam **satu** blok tool call paralel.
- Jangan probe file yang sama berulang; hasil grep sudah cukup untuk hampir semua
  pertanyaan struktur.
- Kalau jawaban sudah ada di `CLAUDE.md` + graph, jangan eksplorasi lagi.
- Update `CLAUDE.md` (bukan chat) bila ada perubahan arsitektur atau perintah.

### e) Regex/AST over grep untuk struktur
Untuk "di mana X dipanggil" gunakan `query_graph_tool` (AST), bukan grep-grep
berantai — hasilnya presisi dan 1 request, bukan 5.

<!-- code-review-graph MCP tools -->
## MCP Tools: code-review-graph

**This project has a knowledge graph. Start with the code-review-graph
MCP tools to narrow scope, then read the source.** The graph is cheaper than scanning files and
gives you structural context (callers, dependents, test coverage) that file search cannot.

### When to use graph tools FIRST

- **Exploring code**: `semantic_search_nodes_tool(include_source=True, expand_neighbors=True)`
- **Understanding impact**: `get_impact_radius_tool` instead of manually tracing imports
- **Code review**: `detect_changes_tool` + `get_review_context_tool` instead of reading entire files
- **Finding relationships**: `query_graph_tool` with callers_of/callees_of/imports_of/tests_for
- **Architecture questions**: `get_architecture_overview_tool` + `list_communities_tool`

### Verify in the source

- Answer from `include_source=True, expand_neighbors=True`; read a file only if truncated.
- Do not change code from graph output alone: for any non-trivial change,
  read the implementation and the relevant tests before concluding.
- Verify the exact source when touching behavior, database logic, migrations, retries, fallbacks,
  recovery, or compatibility code.
- When the graph and the source disagree, the source wins. The graph may be stale.
- An empty graph result can mean "not indexed" or "not statically visible", not "does not exist".

### Key Tools

| Tool | Use when |
| ------ | ---------- |
| `detect_changes_tool` | Reviewing code changes — gives risk-scored analysis |
| `get_review_context_tool` | Need source snippets for review — token-efficient |
| `get_impact_radius_tool` | Understanding blast radius of a change |
| `get_affected_flows_tool` | Finding which execution paths are impacted |
| `query_graph_tool` | Tracing callers, callees, imports, tests, dependencies |
| `semantic_search_nodes_tool` | Finding functions/classes by name or keyword |
| `get_architecture_overview_tool` | Understanding high-level codebase structure |
| `refactor_tool` | Planning renames, finding dead code |

### Workflow

1. The graph auto-updates on file changes (via hooks).
2. Use `detect_changes_tool` for code review.
3. Use `get_affected_flows_tool` to understand impact.
4. Use `query_graph_tool` pattern="tests_for" to check coverage.
<!-- /code-review-graph MCP tools -->
