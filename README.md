# MyGeoSim - iOS GPS Location Simulator

A local web application that simulates GPS location on a real iPhone over USB.
Built with Flask, Leaflet.js and Tailwind CSS, on top of
[pymobiledevice3](https://github.com/doronz88/pymobiledevice3).

It also runs as a hosted app at **https://mygeosim.vercel.app**. That server
has no USB port, so a **local bridge** on the computer the iPhone is plugged
into takes the device commands -- see
[Cloud app + local bridge](#cloud-app--local-bridge).

**Supported devices: iPhone X and newer, running iOS 16.0 or later.** The
transport is chosen automatically from the device's own reported iOS version --
see [Supported iOS versions](#supported-ios-versions).

## Documentation

| Document | What it covers |
|---|---|
| [Panduan Pemula](docs/panduan-awam.html) | **Mulai dari nol** — langkah demi langkah, untuk yang belum pernah pakai aplikasi ini |
| [Panduan iPhone](docs/panduan-iphone.html) | Step-by-step, visual guide: USB setup, Developer Mode, fake GPS |
| [SDLC](docs/SDLC.md) | How this project is planned, designed, tested and released |
| [CLAUDE.md](CLAUDE.md) | Architecture map and entry points for contributors |

> **New here?** Open **[docs/panduan-awam.html](docs/panduan-awam.html)** in a
> browser — it walks you from zero (installing Python, starting the bridge,
> trusting the iPhone) to a spoofed location, in plain language. The
> [illustrated guide](docs/panduan-iphone.html) covers the same ground in more
> technical detail.

## Features

- **Modern glass UI** -- floating left sidebar, tabbed panel
  (Single Location / GPX Replay), collapsible on desktop, slide-in drawer on
  tablet and phone, dark glassmorphism styling
- **Interactive map** with six tile providers (OpenStreetMap, CARTO Voyager,
  CARTO Dark Matter, Esri Street, Esri Satellite, OpenTopoMap), retina tiles and
  proper attribution
- **Location search** via Nominatim, with a local result cache
- **Coordinate selection** by clicking the map or dragging the marker
- **Route simulation** with speed profiles (Walking 5, Cycling 15, Driving 50,
  Fast 100 km/h), played back **server side** so the device gets a smooth
  stream of points instead of one HTTP request per point
- **GPX track replay** with speed multiplier, progress and cancel
- **Live status** over Server-Sent Events -- no polling
- **Cloud app + local bridge** -- the hosted web app drives the iPhone through
  a small bridge service running on the computer the phone is plugged into
- **Device picker** when more than one iPhone is connected
- **Favorites** stored in the browser
- **Audit trail** of every command sent to the device, in
  `logs/mygeosim-audit.jsonl`

## Connect to your iPhone in 5 minutes

1. Install **Apple Devices** (Windows) or **libimobiledevice** (macOS/Linux) so
   `usbmuxd` runs.
2. On the iPhone: **Settings -> Privacy & Security -> Developer Mode -> ON**,
   restart, then confirm.
3. Plug in a **data** USB cable, unlock the phone, tap **Trust**.
4. Start MyGeoSim (`python app.py`) and open <http://127.0.0.1:5000>.
5. Click **Check iPhone Readiness** in the *Device Status* box -- all rows green
   -> search a place -> **Set Location** -> open Maps on the phone.

Full illustrated walkthrough, including fake-GPS tips and troubleshooting:
**[docs/panduan-iphone.html](docs/panduan-iphone.html)**.

## Requirements

- **iPhone** running iOS 16.0 or later (iPhone X, XS, XR, 11, 12, 13, ...)
- **Developer Mode** enabled on the iPhone
- **USB cable** (a data cable, not a charge-only cable)
- **Python 3.10+**
- **Apple Devices / iTunes** (Windows) or **libimobiledevice** (macOS/Linux) so
  that the `usbmuxd` service is available

Administrator / root is **not** required, and no separate tunnel daemon is
needed on iOS 17.4+.

## Quick Start

```powershell
cd D:\MyGeoSim
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5000**.

That is the whole setup -- there is no second terminal to run.

## Running it for the first time (for beginners)

Never used this kind of tool before? Read
**[docs/panduan-awam.html](docs/panduan-awam.html)** -- it is a plain-language
walkthrough: installing Python, starting the bridge, trusting the iPhone, and
putting the phone back to its real GPS afterwards.

**On Windows there is a one-click way.** Download this repository (the *Code*
button -> *Download ZIP*), unzip it, and double-click **`Mulai-Bridge.bat`**.
It installs everything that is missing, starts the bridge, and opens the app in
your browser. Leave the black window open while you use it.

If you would rather type the commands yourself, here is the shortest version
that works:

1. **Install Python** from [python.org](https://www.python.org/downloads/) and
   tick *Add python.exe to PATH* during setup.
2. **Install Apple Devices** (Windows) or `libimobiledevice` (Mac/Linux) so the
   computer can see the iPhone.
3. **Open a terminal** in the project folder and run these three commands:

   ```powershell
   pip install -r requirements-bridge.txt
   python bridge.py
   ```

4. **Plug the iPhone in**, unlock it, tap *Trust*, and turn on
   *Settings -> Privacy & Security -> Developer Mode* (restart once).
5. **Open <https://mygeosim.vercel.app>** -- the *Device Status* panel should
   read *Backend: Local bridge* and every row should be green.
6. Search a place, click **Set Location**, and open Maps on the phone.

Leave the terminal running the whole time. When you are done, press
**Reset to Real GPS** in the app.

### The launcher scripts

| File | What it does |
|---|---|
| `Mulai-Bridge.bat` | One click: installs if needed, starts the bridge, opens the hosted app |
| `MyGeoSim.bat` | Menu: install / run bridge / run local / open the guide |

Both work on Windows only; on macOS and Linux use the commands above.

## Cloud app + local bridge

The hosted app at **https://mygeosim.vercel.app** has no USB port, so it cannot
reach an iPhone by itself. The **local bridge** is the missing half: a small
FastAPI + WebSocket service that runs on the computer the iPhone is plugged
into, and that the web app talks to over `ws://localhost:8000/ws`.

```
browser (mygeosim.vercel.app)  --ws://localhost:8000/ws-->  bridge (this computer)
                                                                |
                                                                +--> USB --> iPhone
```

The page looks for the bridge when it loads, and keeps looking every few
seconds. As soon as the bridge answers, the **Backend** row of the *Device
Status* panel reads "Local bridge", the panel fills in the iPhone's name, iOS
version, pairing, Developer Mode and transport, and **Set Location** /
**Reset GPS** become usable. While no bridge is running, the panel says "Not
running" and the page shows a short install guide instead.

### Install the bridge

```powershell
cd D:\MyGeoSim
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-bridge.txt
python bridge.py
```

macOS / Linux:

```bash
cd ~/MyGeoSim
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-bridge.txt
python bridge.py
```

The bridge prints `MyGeoSim Local Bridge on http://127.0.0.1:8000`. Leave that
terminal open, plug the iPhone in, and open **https://mygeosim.vercel.app** --
or <http://localhost:8000>, which serves the same page straight from the
bridge, so nothing depends on the hosted app at all.

### Does it need Administrator or sudo?

**No.** The bridge opens the iOS 17+ RSD tunnel in-process with
pymobiledevice3's root-free `PreferredRsdTunnel`; there is no separate
`tunneld` daemon and no elevated terminal.

Administrator / sudo is only needed for two things, neither of which is the
bridge itself:

- **Linux**: installing the `usbmuxd` service
  (`sudo apt install usbmuxd libimobiledevice-utils`) and the udev rules that
  let an ordinary user talk to the phone.
- **iOS 17.0--17.3 only**: a shared tunnel daemon --
  `sudo python -m pymobiledevice3 remote tunneld` (macOS/Linux), or the same
  command in an elevated terminal (Windows). iOS 17.4 and later never needs it.

On **Windows** nothing needs elevation, but **Apple Devices** (or iTunes) must
be installed so that the Apple Mobile Device service runs -- that is what
pymobiledevice3 talks to over `127.0.0.1:27015`.

### Bridge configuration

| Variable | Default | Meaning |
|---|---|---|
| `MYGEOSIM_BRIDGE_HOST` | `127.0.0.1` | Interface to bind |
| `MYGEOSIM_BRIDGE_PORT` | `8000` | Port to listen on |
| `MYGEOSIM_BRIDGE_ORIGINS` | localhost + `*.vercel.app` | Browser origins allowed to drive the bridge; `*` allows any |

The bridge refuses state-changing requests from a page it does not trust, so a
random website cannot move your phone.

### Browser notes

Chrome and Firefox allow `ws://localhost` from an `https://` page, because
localhost counts as a secure origin. Safari blocks that mixed content; on
Safari use <http://localhost:8000> (the page the bridge serves) rather than
the hosted app.

## Supported iOS versions

pymobiledevice3 exposes two different location-simulation transports, and
MyGeoSim picks the right one per device.

| iOS | Devices | Transport | Tunnel | Root/admin |
|-----|---------|-----------|--------|------------|
| **16.0 -- 16.x** | iPhone X, 8, 8 Plus | Lockdown service `com.apple.dt.simulatelocation` | Not needed | Not needed |
| **17.0 -- 17.3** | iPhone XS and newer | DVT `LocationSimulation` over an RSD tunnel | Needed | Needed on Windows/Linux |
| **17.4 and later** | iPhone XS and newer | DVT `LocationSimulation` over an RSD tunnel | Needed | Not needed |

On iOS 17.4+ MyGeoSim opens the tunnel itself, in-process, with no elevated
privileges. On iOS 17.0--17.3, or if you prefer a shared daemon, run:

```bash
sudo python -m pymobiledevice3 remote tunneld     # Linux/macOS
# or, on Windows, an elevated terminal:
python -m pymobiledevice3 remote tunneld
```

The status panel tells you which transport your device is using: the
**Transport** row reads "Lockdown service (no tunnel required on iOS < 17)" or
"RSD tunnel active (DVT)".

## iPhone Setup Checklist

1. **Enable Developer Mode**
   - Settings -> Privacy & Security -> Developer Mode -> ON
   - Restart the iPhone when prompted
   - Unlock and accept the "Turn on Developer Mode?" dialog

2. **Trust Computer**
   - Connect the iPhone via USB and unlock it
   - Tap **Trust** on the "Trust This Computer?" prompt

3. **Mount the DeveloperDiskImage** (iOS 16 and older only)
   - Every developer service on iOS < 17 needs the DDI mounted
   - Run `python -m pymobiledevice3 mounter auto-mount`

4. **Verify**
   - `python -m pymobiledevice3 usbmux list` should list your device
   - Open MyGeoSim and click **Check iPhone Readiness** -- every indicator
     should be green

## Usage Guide

### Basic location spoofing

1. Click **Check iPhone Readiness** -- all indicators should be green
2. Search for a place or click the map
3. Click **Set Location**
4. Open Maps on the iPhone to verify
5. Click **Reset to Real GPS** to restore the real location

### Route simulation

1. Set a **Start Point** and an **End Point** by clicking the map or searching
2. Pick a **Speed Profile**
3. Click **Start Simulation** -- the playback runs on the server, so the
   progress bar and the marker follow the device rather than the browser timer
4. **Pause** / **Stop** control the playback; stopping returns the device to
   its real GPS

### GPX track replay

1. Click **Load GPX** and pick a `.gpx` file -- the track is drawn on the map
2. Choose a **speed multiplier** (4x by default)
3. Click **Replay on Device**; the pacing follows the timestamps in the file
4. **Stop** cancels the replay and restores the real GPS

## Architecture

```
MyGeoSim/
├── app.py                 # Flask routes (thin wrappers over device.py)
├── bridge.py              # Local companion bridge: FastAPI + WebSocket on :8000
├── device.py              # pymobiledevice3 transport, sessions, jobs
├── test_device.py         # End-to-end tests against a fake iPhone
├── test_bridge.py         # End-to-end tests for the bridge (HTTP + WebSocket)
├── requirements.txt
├── requirements-bridge.txt
├── templates/
│   └── index.html         # Frontend (Tailwind + Leaflet + Lucide)
├── logs/                  # Audit trail (JSONL)
├── uploads/               # Uploaded GPX files
└── README.md
```

`device.py` owns everything that touches the device, so it can be driven from
the web UI, the bridge, a CLI, or a test without an iPhone in the loop.

### Backend endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Serves the frontend |
| `/api/devices` | GET | List connected iPhones |
| `/api/check-device` | POST | Device readiness check |
| `/api/set-location` | POST | Set simulated coordinates |
| `/api/reset-location` | POST | Stop simulation, restore real GPS |
| `/api/gpx/upload` | POST | Upload a GPX file, returns a preview track |
| `/api/gpx/play` | POST | Replay a GPX track on the device |
| `/api/route/play` | POST | Play a route on the device |
| `/api/job/<id>` | GET | Job status and progress |
| `/api/job/<id>/pause` | POST | Pause / resume a job |
| `/api/job/<id>/cancel` | POST | Cancel a job |
| `/api/events` | GET | Server-Sent Events stream (devices + jobs) |
| `/api/search-location` | GET | Nominatim search |
| `/api/health` | GET | Liveness probe used by CI / deploy script |

The bridge serves the same set of endpoints, plus `/ws` for the live status
and the commands. Two differences: the bridge's `/api/gpx/upload` takes the
raw file bytes (the file name travels in the `X-Filename` header) instead of a
multipart form, and it accepts commands over the WebSocket as well:

```json
{"action": "set_location", "lat": -6.2, "lng": 106.8}
{"action": "reset_location"}
{"action": "play_route", "start": {"lat": -6.2, "lng": 106.8}, "end": {"lat": -6.5, "lng": 106.9}, "speed_kmh": 15}
{"action": "play_gpx", "file": "route.gpx", "speed": 4}
{"action": "pause", "job_id": "abc123", "paused": true}
{"action": "cancel", "job_id": "abc123"}
{"action": "check_device"}
```

Every answer comes back as `{"action": "result", "request": ..., "result": ...}`.

### Threading model

Flask is synchronous, so every coroutine is handed to a single, long-lived
event loop running on its own thread (`device.LoopRunner`). There is exactly
one loop on purpose: a lockdown client or an RSD tunnel created in one loop
cannot do IO in another, because its sockets are bound to the loop that made
them. A per-request `asyncio.run` would break the tunnel on the second
request.

The bridge is async, but it obeys the same rule: it hands its device
coroutines to `device.LoopRunner` (`bridge.device_call`) instead of awaiting
them on the ASGI loop, so the sockets stay on the loop that created them.

## Project layout

```
MyGeoSim/
├── app.py                 # Flask routes (thin wrappers over device.py)
├── bridge.py              # Local companion bridge: FastAPI + WebSocket on :8000
├── device.py              # pymobiledevice3 transport, sessions, jobs
├── test_device.py         # End-to-end tests against a fake iPhone
├── test_bridge.py         # End-to-end tests for the bridge (HTTP + WebSocket)
├── requirements.txt
├── requirements-bridge.txt
├── templates/index.html   # Frontend (Tailwind + Leaflet + Lucide)
├── docs/
│   ├── SDLC.md            # Software development life cycle
│   └── panduan-iphone.html# Illustrated iPhone / fake-GPS guide
├── scripts/
│   └── deploy.ps1         # One-command deploy (checks + service restart)
├── logs/                  # Audit trail (JSONL)
├── uploads/               # Uploaded GPX files
└── README.md
```

## Deployment

Deployment is scripted, idempotent and gated on the tests:

```powershell
# full: sync deps, run tests, smoke-test /api/health, (re)start the service
.\scripts\deploy.ps1

# skip tests (hotfix), or dry-run to see what would happen
.\scripts\deploy.ps1 -SkipTests
.\scripts\deploy.ps1 -WhatIf
```

The script stops with a non-zero exit code if any gate fails, so it is safe to
call from CI. Rollback notes and the release checklist live in
[docs/SDLC.md](docs/SDLC.md#deployment--release).

## Troubleshooting

### "Failed to connect to usbmuxd socket"

The `usbmuxd` service is not running.

- **Windows**: install **Apple Devices** (or iTunes) from the Microsoft Store
- **macOS**: `brew install libimobiledevice` and
  `brew services start libimobiledevice`
- **Linux**: `sudo systemctl start usbmuxd`

### "No iOS devices detected via USB"

- Use a data cable, not a charge-only one
- Unlock the iPhone and tap **Trust** if prompted
- Try another USB port or cable
- Verify with `python -m pymobiledevice3 usbmux list`

### "Pairing invalid"

- Reconnect the USB cable, then re-trust the computer
- On the iPhone: Settings -> General -> Transfer or Reset iPhone ->
  Reset -> Reset Location & Privacy, then re-trust

### "Developer Mode is OFF"

- Settings -> Privacy & Security -> Developer Mode -> ON
- **Restart the iPhone**, then unlock and confirm "Turn on Developer Mode?"

### "Cannot start service ... Make sure DeveloperDiskImage.dmg has been mounted"

- iOS 16 and older: run `python -m pymobiledevice3 mounter auto-mount`
- iOS 17+: check that the tunnel was established (see the Transport row)

### "RSD tunnel" errors on iOS 17

- On iOS 17.4+ MyGeoSim opens the tunnel itself -- make sure no other
  `tunneld` is holding the device
- On iOS 17.0--17.3, run `python -m pymobiledevice3 remote tunneld` as
  Administrator (Windows) or with `sudo` (macOS/Linux), and keep it running
- Some iOS 17.0--17.3 builds need a third-party USB driver; updating the
  device to 17.4+ is the recommended fix

### Map tiles not loading

- Tiles and search both need internet access
- Open the browser console (F12) for the failing request
- Switch providers with the **Map Layer** dropdown

### "Device control needs the local bridge"

The page is served by a machine with no USB device transport (the hosted app),
and no bridge answered on `localhost:8000`.

- Start it: `python bridge.py` in the project folder
- Check the **Backend** row of the *Device Status* panel -- it must read
  "Local bridge"
- Make sure the iPhone is plugged into **that** computer, not another one
- On Safari, mixed content blocks the hosted app from reaching the bridge:
  open <http://localhost:8000> instead

### "Address already in use" on port 5000

```powershell
netstat -ano | findstr :5000
taskkill /PID <PID> /F
```

Or set a different port: `MYGEOSIM_PORT=5001 python app.py`

## Security Notes

- Binds to **127.0.0.1** only, by default. Set `MYGEOSIM_HOST=0.0.0.0` to
  expose it on the LAN -- do that only on a trusted network, and put TLS in
  front of it if you do
- The bridge binds to **127.0.0.1** as well (`MYGEOSIM_BRIDGE_HOST`) and only
  accepts browser requests from localhost or the deployed domain; a
  state-changing request from any other origin is refused with 403
- The audit trail in `logs/mygeosim-audit.jsonl` records every coordinate
  sent to the device; treat it as location data
- Pairing records are credentials and are stored by pymobiledevice3 in the
  system keychain -- do not commit them
- `tunneld` exposes an **unauthenticated** `/connect` endpoint on
  `127.0.0.1:49151`; never bind it to a public interface

## Tests

```bash
python test_device.py    # the whole stack against a fake iPhone
python test_bridge.py    # the bridge, over real HTTP and a real WebSocket
```

`test_device.py` exercises both transports (lockdown for iOS 16, DVT/RSD for
iOS 17+), including stale-channel recovery, so no hardware is needed.
`test_bridge.py` starts the bridge on a free port and drives it with the same
fake iPhone: REST commands, job control, the live WebSocket snapshot and the
CORS rules.

## License

MIT License - free for personal and commercial use.

---

**MyGeoSim** - built for developers who need reliable GPS simulation on real
iOS devices.
