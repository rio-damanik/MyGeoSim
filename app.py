"""MyGeoSim -- Flask front end for the device transport in :mod:`device`.

Every route is a thin wrapper around :mod:`device`; the pymobiledevice3
interaction lives there so it can also be driven from a CLI or a test.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

from flask import Flask, Response, jsonify, render_template, request, stream_with_context

from device import (
    IMPORT_ERROR,
    PYMOBILEDEVICE_AVAILABLE,
    UPLOAD_DIR,
    audit,
    haversine_km,
    iter_gpx_track_points,
    jobs,
    manager,
    run_async,
)

try:
    from pymobiledevice3.exceptions import (
        ConnectionFailedToUsbmuxdError,
        NoDeviceConnectedError,
        NotPairedError,
        PyMobileDevice3Exception,
    )
except ImportError:  # pragma: no cover - pymobiledevice3 missing
    ConnectionFailedToUsbmuxdError = NoDeviceConnectedError = NotPairedError = PyMobileDevice3Exception = Exception

from flask_cors import CORS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mygeosim")

APP_VERSION = os.environ.get("MYGEOSIM_VERSION", "1.0.0")

app = Flask(__name__)

# On a public deployment an open CORS policy lets any site drive the API.
# Locally the default stays permissive so the app keeps working as before.
_cors_origins = os.environ.get("MYGEOSIM_CORS_ORIGINS", "").strip()
CORS(app, origins=[o.strip() for o in _cors_origins.split(",") if o.strip()] or "*")

# Serverless platforms kill a request after a fixed wall-clock budget. An
# unbounded SSE stream would hold the instance until that timeout, so the
# stream closes itself and the browser's EventSource reconnects on its own.
SSE_MAX_SECONDS = int(os.environ.get("MYGEOSIM_SSE_MAX_SECONDS", "0"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def unavailable_response(message: str = ""):
    return jsonify({
        "success": False,
        "error": message or f"pymobiledevice3 not available: {IMPORT_ERROR}",
    }), 500


def error_response(message: str, status: int = 500):
    return jsonify({"success": False, "error": message}), status


def requested_udid() -> Optional[str]:
    data = request.get_json(silent=True) or {}
    return data.get("udid") or request.args.get("udid")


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


async def _restore_real_gps(session) -> None:
    """Put the device back on its real GPS after an interrupted playback."""
    try:
        await session.clear_location()
    except Exception as e:
        log.warning("Could not restore real GPS: %s", e)


def _downsample(points: list[tuple[float, float]], limit: int) -> list[list[float]]:
    """Thin a track down to at most *limit* points, for drawing on the map."""
    if len(points) <= limit:
        return [[lat, lng] for lat, lng in points]
    step = len(points) / limit
    thinned = [points[min(len(points) - 1, int(i * step))] for i in range(limit)]
    thinned.append(points[-1])
    return [[lat, lng] for lat, lng in thinned]


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", device_available=PYMOBILEDEVICE_AVAILABLE)


# ---------------------------------------------------------------------------
# Device discovery & status
# ---------------------------------------------------------------------------

@app.route("/api/devices", methods=["GET"])
def devices():
    if not PYMOBILEDEVICE_AVAILABLE:
        return unavailable_response()
    try:
        found = run_async(manager.list_devices(), timeout=10)
        return jsonify({"success": True, "devices": found})
    except ConnectionFailedToUsbmuxdError as e:
        # usbmuxd not running is a normal state, not a server fault.
        return jsonify({"success": False, "devices": [], "error": describe(e)})
    except Exception as e:
        return error_response(f"Could not enumerate USB devices: {describe(e)}")


@app.route("/api/check-device", methods=["POST"])
def check_device():
    if not PYMOBILEDEVICE_AVAILABLE:
        return unavailable_response()

    udid = requested_udid()
    try:
        session = run_async(manager.session(udid), timeout=30)
    except NoDeviceConnectedError as e:
        return jsonify({
            "success": False,
            "error": "No iOS device detected via USB.",
            "checks": {
                "usb_connected": False,
                "pairing": {"passed": False, "message": "No device connected"},
                "developer_mode": {"passed": False, "message": "N/A"},
                "tunnel": {"passed": False, "message": "N/A"},
            },
        })
    except (NotPairedError,) as e:
        return jsonify({
            "success": False,
            "error": f"Device is not paired with this host: {e}",
            "checks": {
                "usb_connected": True,
                "pairing": {"passed": False, "message": str(e)},
                "developer_mode": {"passed": False, "message": "N/A"},
                "tunnel": {"passed": False, "message": "N/A"},
            },
        })
    except Exception as e:
        log.exception("check-device failed")
        return error_response(f"Could not connect to device: {describe(e)}")

    try:
        device_info = run_async(session.info(), timeout=10)
        pairing_ok, pairing_msg = run_async(session.check_pairing(), timeout=15)
        devmode_ok, devmode_msg = run_async(session.check_developer_mode(), timeout=15)
        tunnel_ok, tunnel_msg = run_async(session.check_transport(), timeout=15)
    except Exception as e:
        log.exception("device checks failed")
        return error_response(f"Device check failed: {e}")

    all_passed = pairing_ok and devmode_ok and tunnel_ok
    return jsonify({
        "success": all_passed,
        "device_info": device_info,
        "checks": {
            "usb_connected": True,
            "pairing": {"passed": pairing_ok, "message": pairing_msg},
            "developer_mode": {"passed": devmode_ok, "message": devmode_msg},
            "tunnel": {"passed": tunnel_ok, "message": tunnel_msg},
        },
    })


# ---------------------------------------------------------------------------
# Location control
# ---------------------------------------------------------------------------

@app.route("/api/set-location", methods=["POST"])
def set_location():
    if not PYMOBILEDEVICE_AVAILABLE:
        return unavailable_response()

    data = request.get_json(silent=True) or {}
    lat = data.get("lat")
    lng = data.get("lng")
    if lat is None or lng is None:
        return error_response("Missing lat/lng", 400)
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return error_response("lat/lng must be numbers", 400)
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return error_response("lat/lng out of range", 400)

    try:
        session = run_async(manager.session(data.get("udid")), timeout=30)
        run_async(session.set_location(lat, lng), timeout=30)
    except Exception as e:
        log.exception("set-location failed")
        return error_response(f"Failed to set location: {describe(e)}")

    return jsonify({
        "success": True,
        "message": f"Location set to {lat}, {lng}",
        "transport": session.transport,
    })


@app.route("/api/reset-location", methods=["POST"])
def reset_location():
    if not PYMOBILEDEVICE_AVAILABLE:
        return unavailable_response()

    data = request.get_json(silent=True) or {}
    try:
        session = run_async(manager.session(data.get("udid")), timeout=30)
        run_async(session.clear_location(), timeout=30)
    except Exception as e:
        log.exception("reset-location failed")
        return error_response(f"Failed to reset location: {describe(e)}")

    return jsonify({
        "success": True,
        "message": "Location simulation stopped. Reverted to real GPS.",
        "transport": session.transport,
    })


# ---------------------------------------------------------------------------
# GPX
# ---------------------------------------------------------------------------

@app.route("/api/gpx/upload", methods=["POST"])
def gpx_upload():
    if not PYMOBILEDEVICE_AVAILABLE:
        return unavailable_response()

    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        return error_response("No GPX file uploaded", 400)

    original = Path(uploaded.filename).name
    safe = "".join(c for c in original if c.isalnum() or c in "._-") or "route.gpx"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    target = UPLOAD_DIR / safe
    uploaded.save(target)

    try:
        points = list(iter_gpx_track_points(str(target)))
    except Exception as e:
        target.unlink(missing_ok=True)
        return error_response(f"Could not parse GPX file: {e}", 400)

    if not points:
        target.unlink(missing_ok=True)
        return error_response("GPX file contains no track points", 400)

    audit("gpx_upload", file=safe, points=len(points))
    return jsonify({
        "success": True,
        "file": safe,
        "points": len(points),
        "start": {"lat": points[0].latitude, "lng": points[0].longitude},
        "end": {"lat": points[-1].latitude, "lng": points[-1].longitude},
        "track": _downsample([(p.latitude, p.longitude) for p in points], 400),
    })


@app.route("/api/gpx/play", methods=["POST"])
def gpx_play():
    if not PYMOBILEDEVICE_AVAILABLE:
        return unavailable_response()

    data = request.get_json(silent=True) or {}
    filename = data.get("file")
    if not filename:
        return error_response("Missing 'file'", 400)

    path = (UPLOAD_DIR / Path(filename).name).resolve()
    if not str(path).startswith(str(UPLOAD_DIR.resolve())) or not path.exists():
        return error_response("GPX file not found", 404)

    speed = float(data.get("speed") or 1.0)
    try:
        session = run_async(manager.session(data.get("udid")), timeout=30)
    except Exception as e:
        return error_response(f"Could not connect to device: {describe(e)}")

    from device import Job

    job = Job("gpx", session.udid)

    def factory(j):
        async def runner():
            total = len(list(iter_gpx_track_points(str(path))))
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

    run_async(jobs.start(job, factory), timeout=10)
    return jsonify({"success": True, "job": job.to_dict()})


# ---------------------------------------------------------------------------
# Route playback (server side, so the device gets a smooth stream of points)
# ---------------------------------------------------------------------------

@app.route("/api/route/play", methods=["POST"])
def route_play():
    if not PYMOBILEDEVICE_AVAILABLE:
        return unavailable_response()

    data = request.get_json(silent=True) or {}
    start = data.get("start") or {}
    end = data.get("end") or {}
    try:
        start_lat, start_lng = float(start["lat"]), float(start["lng"])
        end_lat, end_lng = float(end["lat"]), float(end["lng"])
    except (KeyError, TypeError, ValueError):
        return error_response("start and end must each be {lat, lng}", 400)

    speed_kmh = float(data.get("speed_kmh") or 15)
    try:
        session = run_async(manager.session(data.get("udid")), timeout=30)
    except Exception as e:
        return error_response(f"Could not connect to device: {describe(e)}")

    from device import Job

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

    run_async(jobs.start(job, factory), timeout=10)
    distance = haversine_km(start_lat, start_lng, end_lat, end_lng)
    return jsonify({
        "success": True,
        "job": job.to_dict(),
        "distance_km": round(distance, 3),
        "duration_min": round((distance / max(speed_kmh, 0.1)) * 60, 1),
    })


# ---------------------------------------------------------------------------
# Job status
# ---------------------------------------------------------------------------

@app.route("/api/job/<job_id>", methods=["GET"])
def job_status(job_id: str):
    job = run_async(jobs.get(job_id), timeout=10)
    if job is None:
        return error_response("Unknown job", 404)
    return jsonify({"success": True, "job": job.to_dict()})


@app.route("/api/job/<job_id>/pause", methods=["POST"])
def job_pause(job_id: str):
    data = request.get_json(silent=True) or {}
    paused = bool(data.get("paused", True))
    ok = run_async(jobs.set_paused(job_id, paused), timeout=10)
    return jsonify({"success": bool(ok), "paused": paused})


@app.route("/api/job/<job_id>/cancel", methods=["POST"])
def job_cancel(job_id: str):
    cancelled = run_async(jobs.cancel(job_id), timeout=10)
    return jsonify({"success": bool(cancelled)})


# ---------------------------------------------------------------------------
# Server-sent events: live status without polling
# ---------------------------------------------------------------------------

@app.route("/api/events", methods=["GET"])
def events():
    @stream_with_context
    def stream():
        last = None
        deadline = time.monotonic() + SSE_MAX_SECONDS if SSE_MAX_SECONDS else None
        while True:
            found = []
            if PYMOBILEDEVICE_AVAILABLE:
                try:
                    found = run_async(manager.list_devices(), timeout=5)
                except Exception as e:
                    log.debug("device list failed: %s", e)
            try:
                active = run_async(jobs.active(), timeout=5)
                payload = {
                    "devices": found,
                    "jobs": [j.to_dict() for j in active],
                }
                blob = json.dumps(payload, default=str)
                if blob != last:
                    last = blob
                    yield f"data: {blob}\n\n"
                else:
                    yield ": keep-alive\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'error': str(e)})}\n\n"
            if deadline is not None and time.monotonic() >= deadline:
                break
            time.sleep(1.0)

    return Response(
        stream(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ---------------------------------------------------------------------------
# Geocoding
# ---------------------------------------------------------------------------

_search_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

@app.route("/api/search-location", methods=["GET"])
def search_location():
    query = request.args.get("q", "").strip()
    if len(query) < 3:
        return jsonify({"results": []})

    cached = _search_cache.get(query.lower())
    if cached and time.time() - cached[0] < 600:
        return jsonify({"results": cached[1], "cached": True})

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
        results = [
            {
                "lat": float(item["lat"]),
                "lng": float(item["lon"]),
                "display_name": item["display_name"],
                "type": item.get("type", ""),
                "class": item.get("class", ""),
            }
            for item in resp.json()
        ]
        _search_cache[query.lower()] = (time.time(), results)
        return jsonify({"results": results, "cached": False})
    except Exception as e:
        log.warning("search failed: %s", e)
        return jsonify({"results": [], "error": str(e)})


# ---------------------------------------------------------------------------
# Health check (deploy pipeline + uptime monitor)
# ---------------------------------------------------------------------------

@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({
        "success": True,
        "service": "mygeosim",
        "version": APP_VERSION,
        "device_support": PYMOBILEDEVICE_AVAILABLE,
        "time": time.time(),
    })


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    host = os.environ.get("MYGEOSIM_HOST", "127.0.0.1")
    port = int(os.environ.get("MYGEOSIM_PORT", "5000"))
    debug = os.environ.get("MYGEOSIM_DEBUG", "0") == "1"
    print(f"MyGeoSim on http://{host}:{port}")
    if not PYMOBILEDEVICE_AVAILABLE:
        print(f"WARNING: pymobiledevice3 unavailable -> {IMPORT_ERROR}")
    print("Supported: iOS 16.0+ (iPhone X and newer). iOS <17 needs no tunnel.")
    app.run(host=host, port=port, debug=debug, threaded=True)
