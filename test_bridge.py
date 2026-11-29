"""End-to-end tests for the local companion bridge against a fake iPhone.

The bridge is what the hosted app talks to when it cannot reach USB itself.
These tests drive it over real HTTP and a real WebSocket handshake, so the
routing, the CORS rules and the live status stream are covered without any
hardware.

Run with:  python test_bridge.py
"""

from __future__ import annotations

import json
import pathlib
import socket
import sys
import tempfile
import threading
import time

import requests
import uvicorn
from wsproto import ConnectionType, WSConnection
from wsproto.events import AcceptConnection, CloseConnection, Request, TextMessage

import bridge
import device
from test_device import FakeSimulateLocation, check, install_fakes, make_gpx

HOST = "127.0.0.1"


# ---------------------------------------------------------------------------
# A small WebSocket client, so the test does not need a ws library
# ---------------------------------------------------------------------------

def ws_connect(port: int, path: str = "/ws", origin: str | None = None, timeout: float = 5.0):
    """Open a WebSocket with a raw handshake.

    Returns (socket, connection), or (None, None) when the server refuses
    the handshake.
    """
    sock = socket.create_connection((HOST, port), timeout=timeout)
    conn = WSConnection(ConnectionType.CLIENT)
    headers = []
    if origin:
        headers.append(("Origin", origin))
    sock.sendall(conn.send(Request(host=f"{HOST}:{port}", target=path, extra_headers=headers)))

    sock.settimeout(timeout)
    try:
        raw = sock.recv(4096)
    except Exception:
        raw = b""
    if not raw.startswith(b"HTTP/1.1 101"):
        sock.close()
        return None, None
    try:
        conn.receive_data(raw)
    except Exception:
        sock.close()
        return None, None
    if not any(isinstance(event, AcceptConnection) for event in conn.events()):
        sock.close()
        return None, None
    return sock, conn


def ws_read_text(sock, conn, timeout: float = 5.0) -> str | None:
    """Read the next text frame, skipping pings and other events."""
    sock.settimeout(timeout)
    try:
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                return None
            conn.receive_data(chunk)
            for event in conn.events():
                if isinstance(event, TextMessage):
                    return event.data
                if isinstance(event, CloseConnection):
                    return None
    except socket.timeout:
        return None


def ws_send_text(conn, sock, payload: dict) -> None:
    sock.sendall(conn.send(TextMessage(data=json.dumps(payload))))


# ---------------------------------------------------------------------------
# Server plumbing
# ---------------------------------------------------------------------------

def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]


def start_server(port: int):
    config = uvicorn.Config(
        bridge.app, host=HOST, port=port, log_level="warning", ws="wsproto", access_log=False
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    return server, thread


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def run(base: str, port: int) -> int:
    # -- health ------------------------------------------------------------
    resp = requests.get(f"{base}/api/health", timeout=10)
    body = resp.json()
    check("health responds", resp.status_code == 200, str(resp.status_code))
    check("health names the bridge", body.get("service") == "mygeosim-bridge", body.get("service", ""))

    # -- device discovery --------------------------------------------------
    resp = requests.get(f"{base}/api/devices", timeout=10)
    body = resp.json()
    check("devices listed", body.get("success") is True and len(body.get("devices", [])) == 1,
          json.dumps(body))

    # -- readiness ---------------------------------------------------------
    resp = requests.post(f"{base}/api/check-device", json={}, timeout=30)
    body = resp.json()
    check("check-device succeeds", body.get("success") is True, json.dumps(body.get("checks")))
    check("device name read", body["device_info"]["name"] == "iPhone X", body["device_info"]["name"])
    check("ios version read", body["device_info"]["ios_version"] == "16.7")
    check("transport is lockdown", body["device_info"]["transport"] == "lockdown")
    check("pairing passes", body["checks"]["pairing"]["passed"] is True)
    check("developer mode passes", body["checks"]["developer_mode"]["passed"] is True)

    # -- set / reset -------------------------------------------------------
    resp = requests.post(f"{base}/api/set-location", json={"lat": -6.2, "lng": 106.8}, timeout=30)
    check("set-location succeeds", resp.json().get("success") is True, resp.json().get("error", ""))
    check("device received the point", FakeSimulateLocation.calls[-1] == ("set", -6.2, 106.8),
          str(FakeSimulateLocation.calls[-1]))

    resp = requests.post(f"{base}/api/set-location", json={"lat": 999, "lng": 0}, timeout=10)
    check("out-of-range coords rejected", resp.status_code == 400, str(resp.status_code))

    resp = requests.post(f"{base}/api/reset-location", json={}, timeout=30)
    check("reset-location succeeds", resp.json().get("success") is True, resp.json().get("error", ""))
    check("device received the clear", FakeSimulateLocation.calls[-1][0] == "clear")

    # -- route playback ----------------------------------------------------
    resp = requests.post(f"{base}/api/route/play", json={
        "start": {"lat": -6.2000, "lng": 106.800},
        "end": {"lat": -6.2010, "lng": 106.800},
        "speed_kmh": 100,
    }, timeout=30)
    body = resp.json()
    check("route/play accepted", body.get("success") is True, body.get("error", ""))
    job_id = body["job"]["id"]

    job = {}
    deadline = time.time() + 30
    while time.time() < deadline:
        job = requests.get(f"{base}/api/job/{job_id}", timeout=10).json()["job"]
        if job["status"] != "running":
            break
        time.sleep(0.3)
    check("route job finished", job.get("status") == "done", json.dumps(job))

    # -- GPX replay (raw body, no multipart) -------------------------------
    with tempfile.TemporaryDirectory() as tmp:
        gpx = make_gpx(pathlib.Path(tmp))
        resp = requests.post(
            f"{base}/api/gpx/upload?filename=bridge-test.gpx",
            data=gpx.read_bytes(),
            headers={"Content-Type": "application/octet-stream"},
            timeout=30,
        )
        body = resp.json()
        check("gpx upload succeeds", body.get("success") is True, body.get("error", ""))
        check("gpx points counted", body.get("points") == 3, str(body.get("points")))
        check("gpx track preview returned", len(body.get("track", [])) == 3)
        uploaded = body.get("file")

        resp = requests.post(f"{base}/api/gpx/play", json={"file": uploaded, "speed": 50}, timeout=30)
        body = resp.json()
        check("gpx/play accepted", body.get("success") is True, body.get("error", ""))

        job = {}
        deadline = time.time() + 30
        while time.time() < deadline:
            job = requests.get(f"{base}/api/job/{body['job']['id']}", timeout=10).json()["job"]
            if job["status"] != "running":
                break
            time.sleep(0.3)
        check("gpx job finished", job.get("status") == "done", json.dumps(job))

    # -- job pause / cancel ------------------------------------------------
    resp = requests.post(f"{base}/api/route/play", json={
        "start": {"lat": -6.200, "lng": 106.800},
        "end": {"lat": -6.500, "lng": 106.900},
        "speed_kmh": 5,
    }, timeout=30)
    job_id = resp.json()["job"]["id"]
    resp = requests.post(f"{base}/api/job/{job_id}/pause", json={"paused": True}, timeout=10)
    check("job pause accepted", resp.json().get("success") is True)
    time.sleep(1.0)
    job = requests.get(f"{base}/api/job/{job_id}", timeout=10).json()["job"]
    check("paused job is still running", job["status"] == "running", job["status"])
    check("paused flag visible", job.get("paused") is True)

    resp = requests.post(f"{base}/api/job/{job_id}/cancel", json={}, timeout=10)
    check("job cancel accepted", resp.json().get("success") is True)

    # -- the page ----------------------------------------------------------
    resp = requests.get(f"{base}/", timeout=10)
    check("bridge serves the page", resp.status_code == 200 and "Device Status" in resp.text)
    check("page knows the device layer is present", 'data-device-available="true"' in resp.text)

    resp = requests.get(f"{base}/panduan", timeout=10)
    check("bridge serves the beginner guide", resp.status_code == 200 and "Panduan Pemula" in resp.text,
          str(resp.status_code))

    # -- CORS --------------------------------------------------------------
    resp = requests.options(f"{base}/api/set-location", headers={
        "Origin": "https://mygeosim.vercel.app",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }, timeout=10)
    check("preflight allows the deployed domain",
          resp.headers.get("access-control-allow-origin") == "https://mygeosim.vercel.app",
          str(resp.status_code))

    resp = requests.post(f"{base}/api/set-location", json={"lat": 1, "lng": 2},
                         headers={"Origin": "https://evil.example"}, timeout=10)
    check("a foreign origin is refused", resp.status_code == 403, str(resp.status_code))

    # -- WebSocket ---------------------------------------------------------
    sock, conn = ws_connect(port, origin="http://localhost:8000")
    check("websocket accepted", sock is not None)
    if sock:
        text = ws_read_text(sock, conn, timeout=10)
        payload = json.loads(text) if text else {}
        check("websocket sends a status snapshot", bool(text))
        check("snapshot lists the device", len(payload.get("devices", [])) == 1,
              json.dumps(payload.get("devices")))
        check("snapshot reports device support", payload.get("bridge", {}).get("device_support") is True)
        check("snapshot carries the cached device details",
              payload.get("status", {}).get("00008030-001A2B3C4D5E6F70", {}).get("device_info", {}).get("name") == "iPhone X")

        ws_send_text(conn, sock, {"action": "set_location", "lat": 1.5, "lng": 2.5})
        answer = None
        deadline = time.time() + 15
        while time.time() < deadline and answer is None:
            text = ws_read_text(sock, conn, timeout=3)
            if text is None:
                break
            candidate = json.loads(text)
            if candidate.get("action") == "result":
                answer = candidate
        check("websocket command answered", answer is not None, json.dumps(answer))
        if answer:
            check("websocket command succeeded", answer["result"].get("success") is True,
                  json.dumps(answer["result"]))
        sock.close()

    sock, conn = ws_connect(port, origin="https://evil.example")
    check("websocket refuses a foreign origin", sock is None)

    print()
    if check.failures:
        print(f"{check.failures} check(s) failed")
        return 1
    print("all checks passed")
    return 0


def main() -> int:
    install_fakes()
    # Keep the fake-device records out of the real audit trail.
    real_audit_log = device.AUDIT_LOG
    test_audit_log = pathlib.Path(tempfile.gettempdir()) / "mygeosim-bridge-test-audit.jsonl"
    device.AUDIT_LOG = test_audit_log
    test_audit_log.unlink(missing_ok=True)

    port = free_port()
    server, thread = start_server(port)
    base = f"http://{HOST}:{port}"
    # Uploads go to a scratch directory, so the test never touches the
    # GPX files a user put in uploads/.
    with tempfile.TemporaryDirectory() as scratch:
        real_upload_dir = device.UPLOAD_DIR
        device.UPLOAD_DIR = pathlib.Path(scratch)
        bridge.UPLOAD_DIR = pathlib.Path(scratch)
        try:
            return run(base, port)
        finally:
            device.UPLOAD_DIR = real_upload_dir
            bridge.UPLOAD_DIR = real_upload_dir
            server.should_exit = True
            thread.join(timeout=15)
            device.AUDIT_LOG = real_audit_log
            test_audit_log.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
