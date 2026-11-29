# MyGeoSim - iOS GPS Location Simulator

A local web application that simulates GPS location on a real iPhone over USB.
Built with Flask, Leaflet.js and Tailwind CSS, on top of
[pymobiledevice3](https://github.com/doronz88/pymobiledevice3).

**Supported devices: iPhone X and newer, running iOS 16.0 or later.** The
transport is chosen automatically from the device's own reported iOS version --
see [Supported iOS versions](#supported-ios-versions).

## Documentation

| Document | What it covers |
|---|---|
| [Panduan iPhone](docs/panduan-iphone.html) | Step-by-step, visual guide: USB setup, Developer Mode, fake GPS |
| [SDLC](docs/SDLC.md) | How this project is planned, designed, tested and released |
| [CLAUDE.md](CLAUDE.md) | Architecture map and entry points for contributors |

> **New here?** Open **[docs/panduan-iphone.html](docs/panduan-iphone.html)** in a
> browser -- it walks you from plugging in the iPhone to a spoofed location.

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
├── device.py              # pymobiledevice3 transport, sessions, jobs
├── test_device.py         # End-to-end tests against a fake iPhone
├── requirements.txt
├── templates/
│   └── index.html         # Frontend (Tailwind + Leaflet + Lucide)
├── logs/                  # Audit trail (JSONL)
├── uploads/               # Uploaded GPX files
└── README.md
```

`device.py` owns everything that touches the device, so it can be driven from
the web UI, a CLI, or a test without an iPhone in the loop.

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

### Threading model

Flask is synchronous, so every coroutine is handed to a single, long-lived
event loop running on its own thread (`device.LoopRunner`). There is exactly
one loop on purpose: a lockdown client or an RSD tunnel created in one loop
cannot do IO in another, because its sockets are bound to the loop that made
them. A per-request `asyncio.run` would break the tunnel on the second
request.

## Project layout

```
MyGeoSim/
├── app.py                 # Flask routes (thin wrappers over device.py)
├── device.py              # pymobiledevice3 transport, sessions, jobs
├── test_device.py         # End-to-end tests against a fake iPhone
├── requirements.txt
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
- The audit trail in `logs/mygeosim-audit.jsonl` records every coordinate
  sent to the device; treat it as location data
- Pairing records are credentials and are stored by pymobiledevice3 in the
  system keychain -- do not commit them
- `tunneld` exposes an **unauthenticated** `/connect` endpoint on
  `127.0.0.1:49151`; never bind it to a public interface

## Tests

```bash
python test_device.py
```

Runs the whole stack against a fake iPhone -- both transports (lockdown for
iOS 16, DVT/RSD for iOS 17+), including stale-channel recovery, so no hardware
is needed.

## License

MIT License - free for personal and commercial use.

---

**MyGeoSim** - built for developers who need reliable GPS simulation on real
iOS devices.
