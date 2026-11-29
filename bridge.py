"""MyGeoSim Local Companion Bridge.

The hosted app on mygeosim.vercel.app has no USB port, so it cannot reach an
iPhone by itself. This bridge runs on the machine the phone is plugged into
and exposes the same device operations over http://localhost:8000 -- REST for
commands, a WebSocket for live status -- so the web app can fall back to it.

Every pymobiledevice3 interaction lives in :mod:`device`, including the
iOS 17+ RSD/DVT tunnel, so the cloud build and the local build drive the
phone through exactly the same code paths.

The bridge binds to 127.0.0.1 by default and only accepts browser requests
from localhost or the deployed domain; see :func:`origin_allowed`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

import device
from device import (
    IMPORT_ERROR,
    PYMOBILEDEVICE_AVAILABLE,
    UPLOAD_DIR,
    Job,
    audit,
    downsample,
    haversine_km,
    iter_gpx_track_points,
    jobs,
    manager,
)

try:
    from pymobiledevice3.exceptions import (
        ConnectionFailedToUsbmuxdError,
        NoDeviceConnectedError,
        NotPairedError,
    )
except ImportError:  # pragma: no cover - pymobiledevice3 missing
    ConnectionFailedToUsbmuxdError = NoDeviceConnectedError = NotPairedError = Exception

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mygeosim.bridge")

APP_VERSION = os.environ.get("MYGEOSIM_VERSION", "1.0.0")
BRIDGE_HOST = os.environ.get("MYGEOSIM_BRIDGE_HOST", "127.0.0.1")
BRIDGE_PORT = int(os.environ.get("MYGEOSIM_BRIDGE_PORT", "8000"))

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# ---------------------------------------------------------------------------
# Origin policy
# ---------------------------------------------------------------------------

# localhost and the deployed domain are trusted by default. Private LAN
# addresses are included so the bridge can be opened from a phone or a second
# machine on the same network.
_DEFAULT_ORIGIN_RE = re.compile(
    r"(https?://(localhost|127\.0\.0\.1|\[::1\]|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(:\d+)?"
    r"|https://([a-z0-9-]+\.)*vercel\.app)"
)


def _configured_origins() -> set[str]:
    raw = os.environ.get("MYGEOSIM_BRIDGE_ORIGINS", "").strip()
    if raw == "*":
        return {"*"}
    return {o.strip().rstrip("/") for o in raw.split(",") if o.strip()}


_EXACT_ORIGINS = _configured_origins()
_ALLOW_ANY_ORIGIN = "*" in _EXACT_ORIGINS


def origin_allowed(origin: Optional[str]) -> bool:
    """Whether a browser is allowed to drive this bridge.

    A missing Origin header means a non-browser client (curl, the test
    harness), which already has local access to the machine.
    """
    if _ALLOW_ANY_ORIGIN:
        return True
    if not origin:
        return True
    origin = origin.rstrip("/")
    if _EXACT_ORIGINS:
        return origin in _EXACT_ORIGINS
    return bool(_DEFAULT_ORIGIN_RE.fullmatch(origin))


# ---------------------------------------------------------------------------
# Device access
# ---------------------------------------------------------------------------

async def device_call(coro, timeout: Optional[float] = None) -> Any:
    """Run a coroutine on device.py's shared loop and await it from here.

    The lockdown client and the RSD tunnel bind their sockets to the loop that
    created them, so every device coroutine has to run on that one loop --
    the same rule the Flask app follows through ``device.run_async``.
    """
    future = asyncio.run_coroutine_threadsafe(coro, device.loop_runner.loop)
    wrapped = asyncio.wrap_future(future)
    if timeout is None:
        return await wrapped
    try:
        return await asyncio.wait_for(wrapped, timeout)
    except asyncio.TimeoutError:
        future.cancel()
        raise


def describe(e: Exception) -> str:
    """Human-readable explanation of a device connection failure."""
    message = str(e)
    if "usbmux" in message.lower():
        if os.name == "nt":
            return (
                f"{message} On Windows, install Apple Devices (or iTunes) so the "
                "Apple Mobile Device service runs, or install libimobiledevice's usbmuxd."
            )
        return f"{message} Is usbmuxd running, and is the device trusted?"
    return message


def _unavailable() -> dict[str, Any]:
    return {
        "success": False,
        "error": f"pymobiledevice3 not available: {IMPORT_ERROR}",
        "status": 503,
    }


async def _restore_real_gps(session) -> None:
    """Put the device back on its real GPS after an interrupted playback."""
    try:
        await device_call(session.clear_location(), timeout=30)
    except Exception as e:
        log.warning("Could not restore real GPS: %s", e)


#: Last known device details per UDID, mirrored to the WebSocket clients.
_status_cache: dict[str, dict[str, Any]] = {}


# ---------------------------------------------------------------------------
# Operations -- shared by the REST routes and the WebSocket commands
# ---------------------------------------------------------------------------

async def op_check_device(udid: Optional[str]) -> dict[str, Any]:
    if not PYMOBILEDEVICE_AVAILABLE:
        return _unavailable()

    try:
        session = await device_call(manager.session(udid), timeout=30)
    except NoDeviceConnectedError:
        return {
            "success": False,
            "error": "No iOS device detected via USB.",
            "checks": {
                "usb_connected": False,
                "pairing": {"passed": False, "message": "No device connected"},
                "developer_mode": {"passed": False, "message": "N/A"},
                "tunnel": {"passed": False, "message": "N/A"},
            },
        }
    except NotPairedError as e:
        return {
            "success": False,
            "error": f"Device is not paired with this host: {e}",
            "checks": {
                "usb_connected": True,
                "pairing": {"passed": False, "message": str(e)},
                "developer_mode": {"passed": False, "message": "N/A"},
                "tunnel": {"passed": False, "message": "N/A"},
            },
        }
    except Exception as e:
        log.exception("check-device failed")
        return {"success": False, "error": f"Could not connect to device: {describe(e)}", "status": 500}

    try:
        device_info = await device_call(session.info(), timeout=10)
        pairing_ok, pairing_msg = await device_call(session.check_pairing(), timeout=15)
        devmode_ok, devmode_msg = await device_call(session.check_developer_mode(), timeout=15)
        tunnel_ok, tunnel_msg = await device_call(session.check_transport(), timeout=15)
    except Exception as e:
        log.exception("device checks failed")
        return {"success": False, "error": f"Device check failed: {e}", "status": 500}

    checks = {
        "usb_connected": True,
        "pairing": {"passed": pairing_ok, "message": pairing_msg},
        "developer_mode": {"passed": devmode_ok, "message": devmode_msg},
        "tunnel": {"passed": tunnel_ok, "message": tunnel_msg},
    }
    _status_cache[session.udid] = {"device_info": device_info, "checks": checks}
    return {
        "success": bool(pairing_ok and devmode_ok and tunnel_ok),
        "device_info": device_info,
        "checks": checks,
    }


async def op_set_location(udid: Optional[str], lat: float, lng: float) -> dict[str, Any]:
    if not PYMOBILEDEVICE_AVAILABLE:
        return _unavailable()
    try:
        session = await device_call(manager.session(udid), timeout=30)
        await device_call(session.set_location(lat, lng), timeout=30)
    except Exception as e:
        log.exception("set-location failed")
        return {"success": False, "error": f"Failed to set location: {describe(e)}", "status": 500}
    return {
        "success": True,
        "message": f"Location set to {lat}, {lng}",
        "transport": session.transport,
    }


async def op_reset_location(udid: Optional[str]) -> dict[str, Any]:
    if not PYMOBILEDEVICE_AVAILABLE:
        return _unavailable()
    try:
        session = await device_call(manager.session(udid), timeout=30)
        await device_call(session.clear_location(), timeout=30)
    except Exception as e:
        log.exception("reset-location failed")
        return {"success": False, "error": f"Failed to reset location: {describe(e)}", "status": 500}
    return {
        "success": True,
        "message": "Location simulation stopped. Reverted to real GPS.",
        "transport": session.transport,
    }


async def op_play_route(
    udid: Optional[str],
    start: dict[str, Any],
    end: dict[str, Any],
    speed_kmh: float,
) -> dict[str, Any]:
    if not PYMOBILEDEVICE_AVAILABLE:
        return _unavailable()
    try:
        start_lat, start_lng = float(start["lat"]), float(start["lng"])
        end_lat, end_lng = float(end["lat"]), float(end["lng"])
    except (KeyError, TypeError, ValueError):
        return {"success": False, "error": "start and end must each be {lat, lng}", "status": 400}

    try:
        session = await device_call(manager.session(udid), timeout=30)
    except Exception as e:
        return {"success": False, "error": f"Could not connect to device: {describe(e)}", "status": 500}

    job = Job("route", session.udid)

    def factory(j):
        async def runner():
            def progress(done, tot, lat, lng):
                j.done, j.total, j.lat, j.lng = done, tot, lat, lng

            try:
                await session.play_route(
                    (start_lat, start_lng),
                    (end_lat, end_lng),
                    speed_kmh,
                    on_progress=progress,
                    pause_gate=j.wait_if_paused,
                )
            except asyncio.CancelledError:
                await _restore_real_gps(session)
                raise

        return runner()

    await device_call(jobs.start(job, factory), timeout=10)
    distance = haversine_km(start_lat, start_lng, end_lat, end_lng)
    return {
        "success": True,
        "job": job.to_dict(),
        "distance_km": round(distance, 3),
        "duration_min": round((distance / max(speed_kmh, 0.1)) * 60, 1),
    }


async def op_play_gpx(udid: Optional[str], filename: str, speed: float) -> dict[str, Any]:
    if not PYMOBILEDEVICE_AVAILABLE:
        return _unavailable()
    if not filename:
        return {"success": False, "error": "Missing 'file'", "status": 400}

    path = (UPLOAD_DIR / Path(filename).name).resolve()
    if not str(path).startswith(str(UPLOAD_DIR.resolve())) or not path.exists():
        return {"success": False, "error": "GPX file not found", "status": 404}

    try:
        session = await device_call(manager.session(udid), timeout=30)
    except Exception as e:
        return {"success": False, "error": f"Could not connect to device: {describe(e)}", "status": 500}

    job = Job("gpx", session.udid)

    def factory(j):
        async def runner():
            total = len(await asyncio.to_thread(list, iter_gpx_track_points(str(path))))
            j.total = total

            def progress(done, tot, lat, lng):
                j.done, j.total, j.lat, j.lng = done, tot, lat, lng

            try:
                await session.play_gpx(
                    str(path), speed=speed, on_progress=progress, pause_gate=j.wait_if_paused
                )
            except asyncio.CancelledError:
                await _restore_real_gps(session)
                raise

        return runner()

    await device_call(jobs.start(job, factory), timeout=10)
    return {"success": True, "job": job.to_dict()}


async def op_gpx_upload(filename: str, body: bytes) -> dict[str, Any]:
    if not PYMOBILEDEVICE_AVAILABLE:
        return _unavailable()
    if not body:
        return {"success": False, "error": "No GPX file uploaded", "status": 400}

    safe = "".join(c for c in Path(filename).name if c.isalnum() or c in "._-") or "route.gpx"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    target = UPLOAD_DIR / safe
    target.write_bytes(body)

    try:
        points = await asyncio.to_thread(list, iter_gpx_track_points(str(target)))
    except Exception as e:
        target.unlink(missing_ok=True)
        return {"success": False, "error": f"Could not parse GPX file: {e}", "status": 400}

    if not points:
        target.unlink(missing_ok=True)
        return {"success": False, "error": "GPX file contains no track points", "status": 400}

    audit("gpx_upload", file=safe, points=len(points))
    return {
        "success": True,
        "file": safe,
        "points": len(points),
        "start": {"lat": points[0].latitude, "lng": points[0].longitude},
        "end": {"lat": points[-1].latitude, "lng": points[-1].longitude},
        "track": downsample([(p.latitude, p.longitude) for p in points], 400),
    }


async def op_job_pause(job_id: str, paused: bool) -> dict[str, Any]:
    ok = await device_call(jobs.set_paused(job_id, paused), timeout=10)
    return {"success": bool(ok), "paused": paused}


async def op_job_cancel(job_id: str) -> dict[str, Any]:
    cancelled = await device_call(jobs.cancel(job_id), timeout=10)
    return {"success": bool(cancelled)}


# ---------------------------------------------------------------------------
# WebSocket hub
# ---------------------------------------------------------------------------

class Hub:
    """The set of connected WebSocket clients."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def add(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.add(ws)

    async def remove(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def broadcast(self, blob: str) -> None:
        async with self._lock:
            targets = list(self._clients)
        dead = []
        for ws in targets:
            try:
                await ws.send_text(blob)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._clients.discard(ws)


hub = Hub()


async def status_payload() -> dict[str, Any]:
    found: list[dict[str, Any]] = []
    if PYMOBILEDEVICE_AVAILABLE:
        try:
            found = await device_call(manager.list_devices(), timeout=5)
        except Exception as e:
            log.debug("device list failed: %s", e)
    try:
        active = await device_call(jobs.active(), timeout=5)
    except Exception:
        active = []
    return {
        "devices": found,
        "jobs": [j.to_dict() for j in active],
        "status": dict(_status_cache),
        "bridge": {
            "version": APP_VERSION,
            "device_support": PYMOBILEDEVICE_AVAILABLE,
        },
    }


async def _broadcast_loop() -> None:
    """Push a status snapshot to every client whenever it changes."""
    last = None
    while True:
        try:
            blob = json.dumps(await status_payload(), default=str)
            if blob != last:
                last = blob
                await hub.broadcast(blob)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.debug("broadcast failed: %s", e)
        await asyncio.sleep(1.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_broadcast_loop())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="MyGeoSim Local Bridge", version=APP_VERSION, lifespan=lifespan)


@app.middleware("http")
async def guard_origin(request: Request, call_next):
    """Reject state-changing calls from a page the bridge does not trust.

    CORS only hides the response from a foreign page; this stops the request
    from happening at all.
    """
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if not origin_allowed(request.headers.get("origin")):
            return JSONResponse(
                {"success": False, "error": "Origin not allowed"}, status_code=403
            )
    return await call_next(request)


if _ALLOW_ANY_ORIGIN:
    _cors_kwargs: dict[str, Any] = {"allow_origins": ["*"]}
elif _EXACT_ORIGINS:
    _cors_kwargs = {"allow_origins": sorted(_EXACT_ORIGINS)}
else:
    _cors_kwargs = {"allow_origin_regex": _DEFAULT_ORIGIN_RE.pattern}

app.add_middleware(
    CORSMiddleware,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    **_cors_kwargs,
)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _reply(result: dict[str, Any]) -> JSONResponse:
    """Turn an operation result into a response, keeping the error status."""
    status = result.get("status", 200 if result.get("success") else 400)
    payload = {k: v for k, v in result.items() if k != "status"}
    return JSONResponse(payload, status_code=status)


@app.get("/")
async def index(request: Request):
    """Serve the same page as the Flask app, so the bridge alone is usable."""
    return templates.TemplateResponse(
        request, "index.html", {"device_available": PYMOBILEDEVICE_AVAILABLE}
    )


@app.get("/panduan")
async def panduan():
    """The beginner guide, served from the bridge itself."""
    guide = Path(__file__).resolve().parent / "docs" / "panduan-awam.html"
    if not guide.is_file():
        return JSONResponse({"success": False, "error": "Guide not found"}, status_code=404)
    return FileResponse(guide, media_type="text/html")


@app.get("/api/health")
async def health():
    return {
        "success": True,
        "service": "mygeosim-bridge",
        "version": APP_VERSION,
        "device_support": PYMOBILEDEVICE_AVAILABLE,
        "time": time.time(),
    }


@app.get("/api/events")
async def events():
    """The same live status the WebSocket pushes, as server-sent events.

    The page falls back to this stream when the WebSocket drops, so it has to
    speak the same payload.
    """

    async def stream():
        last = None
        while True:
            blob = json.dumps(await status_payload(), default=str)
            if blob != last:
                last = blob
                yield f"data: {blob}\n\n"
            else:
                yield ": keep-alive\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/devices")
async def devices():
    if not PYMOBILEDEVICE_AVAILABLE:
        return _reply(_unavailable())
    try:
        found = await device_call(manager.list_devices(), timeout=10)
        return {"success": True, "devices": found}
    except ConnectionFailedToUsbmuxdError as e:
        # usbmuxd not running is a normal state, not a server fault.
        return {"success": False, "devices": [], "error": describe(e)}
    except Exception as e:
        return _reply({"success": False, "error": f"Could not enumerate USB devices: {describe(e)}", "status": 500})


@app.post("/api/check-device")
async def check_device(request: Request):
    body = await _json_body(request)
    return _reply(await op_check_device(body.get("udid")))


@app.post("/api/set-location")
async def set_location(request: Request):
    body = await _json_body(request)
    lat, lng = body.get("lat"), body.get("lng")
    if lat is None or lng is None:
        return _reply({"success": False, "error": "Missing lat/lng", "status": 400})
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return _reply({"success": False, "error": "lat/lng must be numbers", "status": 400})
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return _reply({"success": False, "error": "lat/lng out of range", "status": 400})
    return _reply(await op_set_location(body.get("udid"), lat, lng))


@app.post("/api/reset-location")
async def reset_location(request: Request):
    body = await _json_body(request)
    return _reply(await op_reset_location(body.get("udid")))


@app.post("/api/gpx/upload")
async def gpx_upload(request: Request):
    """Accept the GPX bytes as the raw request body.

    The bridge avoids python-multipart, so the file name travels in a query
    parameter instead of a multipart field.
    """
    filename = request.query_params.get("filename") or request.headers.get("x-filename") or "route.gpx"
    body = await request.body()
    return _reply(await op_gpx_upload(filename, body))


@app.post("/api/gpx/play")
async def gpx_play(request: Request):
    body = await _json_body(request)
    try:
        speed = float(body.get("speed") or 1.0)
    except (TypeError, ValueError):
        return _reply({"success": False, "error": "speed must be a number", "status": 400})
    return _reply(await op_play_gpx(body.get("udid"), body.get("file"), speed))


@app.post("/api/route/play")
async def route_play(request: Request):
    body = await _json_body(request)
    try:
        speed_kmh = float(body.get("speed_kmh") or 15)
    except (TypeError, ValueError):
        return _reply({"success": False, "error": "speed_kmh must be a number", "status": 400})
    return _reply(
        await op_play_route(
            body.get("udid"),
            body.get("start") or {},
            body.get("end") or {},
            speed_kmh,
        )
    )


@app.get("/api/job/{job_id}")
async def job_status(job_id: str):
    job = await device_call(jobs.get(job_id), timeout=10)
    if job is None:
        return _reply({"success": False, "error": "Unknown job", "status": 404})
    return {"success": True, "job": job.to_dict()}


@app.post("/api/job/{job_id}/pause")
async def job_pause(job_id: str, request: Request):
    body = await _json_body(request)
    return _reply(await op_job_pause(job_id, bool(body.get("paused", True))))


@app.post("/api/job/{job_id}/cancel")
async def job_cancel(job_id: str):
    return _reply(await op_job_cancel(job_id))


@app.get("/api/search-location")
async def search_location(request: Request):
    """Proxy the geocoder, so the page served by the bridge can search too."""
    query = request.query_params.get("q", "").strip()
    if len(query) < 3:
        return {"results": []}
    try:
        import requests

        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": query,
                "format": "json",
                "limit": 8,
                "addressdetails": 1,
                "accept-language": "en",
            },
            headers={"User-Agent": "MyGeoSim/1.0 (local GPS simulation tool)"},
            timeout=8,
        )
        resp.raise_for_status()
        return {
            "results": [
                {
                    "lat": float(item["lat"]),
                    "lng": float(item["lon"]),
                    "display_name": item["display_name"],
                    "type": item.get("type", ""),
                    "class": item.get("class", ""),
                }
                for item in resp.json()
            ],
            "cached": False,
        }
    except Exception as e:
        log.warning("search failed: %s", e)
        return {"results": [], "error": str(e)}


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


# ---------------------------------------------------------------------------
# WebSocket: live status + commands
# ---------------------------------------------------------------------------

async def _handle_ws_command(websocket: WebSocket, raw: str) -> None:
    try:
        message = json.loads(raw)
    except Exception:
        return
    if not isinstance(message, dict):
        return
    action = str(message.get("action") or "").strip().lower()
    if not action:
        return

    try:
        if action == "set_location":
            result = await op_set_location(
                message.get("udid"), float(message["lat"]), float(message["lng"])
            )
        elif action == "reset_location":
            result = await op_reset_location(message.get("udid"))
        elif action == "play_route":
            result = await op_play_route(
                message.get("udid"),
                message.get("start") or {},
                message.get("end") or {},
                float(message.get("speed_kmh") or 15),
            )
        elif action == "play_gpx":
            result = await op_play_gpx(
                message.get("udid"), message.get("file"), float(message.get("speed") or 1.0)
            )
        elif action == "pause":
            result = await op_job_pause(message.get("job_id"), bool(message.get("paused", True)))
        elif action == "cancel":
            result = await op_job_cancel(message.get("job_id"))
        elif action == "check_device":
            result = await op_check_device(message.get("udid"))
        else:
            result = {"success": False, "error": f"Unknown action: {action}"}
    except Exception as e:
        result = {"success": False, "error": str(e)}

    await websocket.send_text(
        json.dumps({"action": "result", "request": action, "result": result}, default=str)
    )


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    if not origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    await hub.add(websocket)
    try:
        # Send a snapshot straight away, so the UI does not wait for the next tick.
        await websocket.send_text(json.dumps(await status_payload(), default=str))
        while True:
            raw = await websocket.receive_text()
            await _handle_ws_command(websocket, raw)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.debug("websocket closed: %s", e)
    finally:
        await hub.remove(websocket)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    print(f"MyGeoSim Local Bridge on http://{BRIDGE_HOST}:{BRIDGE_PORT}")
    if not PYMOBILEDEVICE_AVAILABLE:
        print(f"WARNING: pymobiledevice3 unavailable -> {IMPORT_ERROR}")
    print("Open the hosted app at https://mygeosim.vercel.app, or this page directly.")
    print("The bridge will drive any iPhone plugged into this machine over USB.")
    uvicorn.run(app, host=BRIDGE_HOST, port=BRIDGE_PORT, log_level="info")
