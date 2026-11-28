"""End-to-end tests for MyGeoSim against a fake iPhone.

The real device is replaced by a stand-in that mimics an iPhone X on iOS 16.7
(the lockdown transport, no tunnel). The point is to exercise the whole path --
Flask route -> device.py -> pymobiledevice3 API shape -> device -- without
requiring hardware.

Run with:  python test_device.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time

import device
import app as app_module

UPLOAD_DIR = device.UPLOAD_DIR


class FakeLockdown:
    """Mimics the parts of LockdownClient that MyGeoSim uses."""

    def __init__(self, version="16.7", name="iPhone X", model="iPhone10,3"):
        self.udid = "00008030-001A2B3C4D5E6F70"
        self.product_version = version
        self.all_values = {
            "DeviceName": name,
            "ProductVersion": version,
            "ProductType": model,
            "UniqueDeviceID": self.udid,
        }
        self.closed = False

    async def get_value(self, domain=None, key=None):
        if domain == "com.apple.mobile.iTunes" and key == "DeviceCertificate":
            return b"certificate"
        return self.all_values.get(key)

    async def get_developer_mode_status(self):
        return True

    async def close(self):
        self.closed = True


class FakeMuxDevice:
    """Mimics pymobiledevice3.usbmux.MuxDevice."""

    def __init__(self, serial="00008030-001A2B3C4D5E6F70"):
        self.devid = 1
        self.serial = serial
        self.connection_type = "USB"


class FakeSimulateLocation:
    """Records what was sent to the device."""

    calls: list[tuple[str, float, float]] = []

    def __init__(self, lockdown):
        self.lockdown = lockdown

    async def set(self, latitude, longitude):
        FakeSimulateLocation.calls.append(("set", latitude, longitude))

    async def clear(self):
        FakeSimulateLocation.calls.append(("clear", 0.0, 0.0))


def install_fakes():
    FakeSimulateLocation.calls = []
    device.create_using_usbmux = _fake_create
    device.DtSimulateLocation = FakeSimulateLocation
    device.list_devices = _fake_list_devices
    # The fake lockdown is not a real LockdownServiceProvider, so the DVT
    # transport is never selected for it.
    device.PreferredRsdTunnel = _fail_if_tunnel_used


async def _fake_create(serial=None, **kwargs):
    return FakeLockdown()


async def _fake_list_devices(usbmux_address=None):
    return [FakeMuxDevice()]


async def _fail_if_tunnel_used(*args, **kwargs):
    raise AssertionError("iOS < 17 must not open an RSD tunnel")


def make_gpx(directory: pathlib.Path) -> pathlib.Path:
    path = directory / "route.gpx"
    path.write_text(
        """<?xml version="1.0"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1">
 <trk><name>Test</name><trkseg>
  <trkpt lat="-6.200" lon="106.800"><time>2024-01-01T00:00:00Z</time></trkpt>
  <trkpt lat="-6.210" lon="106.810"><time>2024-01-01T00:00:05Z</time></trkpt>
  <trkpt lat="-6.220" lon="106.820"><time>2024-01-01T00:00:10Z</time></trkpt>
 </trkseg></trk>
</gpx>""",
        encoding="utf-8",
    )
    return path


def check(label, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}{(' -- ' + detail) if detail else ''}")
    if not condition:
        check.failures += 1


check.failures = 0


# ---------------------------------------------------------------------------
# iOS 17+ : the DVT transport over an RSD tunnel
# ---------------------------------------------------------------------------

class FakeDvtSim:
    """Stands in for the DVT LocationSimulation channel."""

    calls: list[tuple[str, float, float]] = []
    fail_next_set = False
    tunnels_opened = 0

    def __init__(self, dvt):
        self.dvt = dvt

    async def connect(self):
        return None

    async def close(self):
        return None

    async def set(self, latitude, longitude):
        if FakeDvtSim.fail_next_set:
            FakeDvtSim.fail_next_set = False
            raise RuntimeError("channel closed")
        FakeDvtSim.calls.append(("set", latitude, longitude))

    async def clear(self):
        FakeDvtSim.calls.append(("clear", 0.0, 0.0))


class FakeDvtProvider:
    def __init__(self, rsd):
        self.rsd = rsd

    async def connect(self):
        return None

    async def close(self):
        return None


class FakeTunnel:
    def __init__(self, serial=None, autopair=True, prefer_native=False):
        self.serial = serial

    async def aopen(self):
        FakeDvtSim.tunnels_opened += 1
        return object()

    async def aclose(self):
        return None


def install_ios17_fakes():
    FakeDvtSim.calls = []
    FakeDvtSim.fail_next_set = False
    FakeDvtSim.tunnels_opened = 0
    device.create_using_usbmux = _fake_create_ios17
    device.list_devices = _fake_list_devices
    device.PreferredRsdTunnel = FakeTunnel
    device.DvtProvider = FakeDvtProvider
    device.LocationSimulation = FakeDvtSim
    # The lockdown transport must not be used at all on iOS 17+.
    device.DtSimulateLocation = _fail_if_lockdown_used
    device.manager._sessions.clear()


async def _fake_create_ios17(serial=None, **kwargs):
    return FakeLockdown(version="18.1", name="iPhone XS", model="iPhone11,2")


def _fail_if_lockdown_used(*args, **kwargs):
    raise AssertionError("iOS 17+ must not use the lockdown location service")


def run_ios17_checks(client) -> None:
    install_ios17_fakes()

    resp = client.post("/api/check-device", json={})
    body = resp.get_json()
    check("ios17 check-device succeeds", body.get("success") is True, json.dumps(body.get("checks")))
    check("ios17 transport is dvt", body["device_info"]["transport"] == "dvt",
          body["device_info"].get("transport", ""))
    check("ios17 reports tunnel required", body["device_info"]["tunnel_required"] is True)
    check("ios17 tunnel reported active",
          "RSD tunnel" in body["checks"]["tunnel"]["message"],
          body["checks"]["tunnel"]["message"])

    resp = client.post("/api/set-location", json={"lat": 35.6, "lng": 139.7})
    check("ios17 set-location succeeds", resp.get_json().get("success") is True,
          resp.get_json().get("error", ""))
    check("ios17 DVT received the point", FakeDvtSim.calls[-1] == ("set", 35.6, 139.7),
          str(FakeDvtSim.calls[-1]))

    resp = client.post("/api/reset-location", json={})
    check("ios17 reset-location succeeds", resp.get_json().get("success") is True,
          resp.get_json().get("error", ""))
    check("ios17 DVT received the clear", FakeDvtSim.calls[-1][0] == "clear")

    # A stale channel should be recovered by reopening the tunnel.
    opened_before = FakeDvtSim.tunnels_opened
    FakeDvtSim.fail_next_set = True
    resp = client.post("/api/set-location", json={"lat": 1.0, "lng": 2.0})
    check("ios17 recovers from a stale channel", resp.get_json().get("success") is True,
          resp.get_json().get("error", ""))
    check("ios17 reopened the tunnel", FakeDvtSim.tunnels_opened > opened_before,
          f"{opened_before} -> {FakeDvtSim.tunnels_opened}")
    check("ios17 retried the point", FakeDvtSim.calls[-1] == ("set", 1.0, 2.0),
          str(FakeDvtSim.calls[-1]))


def main() -> int:
    install_fakes()
    # Keep the fake-device records out of the real audit trail.
    real_audit_log = device.AUDIT_LOG
    test_audit_log = pathlib.Path(tempfile.gettempdir()) / "mygeosim-test-audit.jsonl"
    device.AUDIT_LOG = test_audit_log
    test_audit_log.unlink(missing_ok=True)
    try:
        client = app_module.app.test_client()
        return run(client)
    finally:
        device.AUDIT_LOG = real_audit_log
        test_audit_log.unlink(missing_ok=True)


def run(client) -> int:
    # -- readiness ---------------------------------------------------------
    resp = client.post("/api/check-device", json={})
    body = resp.get_json()
    check("check-device returns 200", resp.status_code == 200, str(resp.status_code))
    check("check-device reports success", body.get("success") is True, json.dumps(body.get("checks")))
    check("device name read", body["device_info"]["name"] == "iPhone X", body["device_info"]["name"])
    check("ios version read", body["device_info"]["ios_version"] == "16.7")
    check("transport is lockdown", body["device_info"]["transport"] == "lockdown")
    check("tunnel not required", body["device_info"]["tunnel_required"] is False)
    check("pairing passes", body["checks"]["pairing"]["passed"] is True)
    check("developer mode passes", body["checks"]["developer_mode"]["passed"] is True)

    # -- set / reset -------------------------------------------------------
    resp = client.post("/api/set-location", json={"lat": -6.2, "lng": 106.8})
    check("set-location succeeds", resp.get_json().get("success") is True, resp.get_json().get("error", ""))
    check("device received the point", FakeSimulateLocation.calls[-1] == ("set", -6.2, 106.8),
          str(FakeSimulateLocation.calls[-1]))

    resp = client.post("/api/set-location", json={"lat": 999, "lng": 0})
    check("out-of-range coords rejected", resp.status_code == 400)

    resp = client.post("/api/reset-location", json={})
    check("reset-location succeeds", resp.get_json().get("success") is True, resp.get_json().get("error", ""))
    check("device received the clear", FakeSimulateLocation.calls[-1][0] == "clear")

    # -- route playback ----------------------------------------------------
    # A short hop, so the route finishes inside the test's patience: the
    # playback takes as long as the drive would really take.
    before = len(FakeSimulateLocation.calls)
    resp = client.post("/api/route/play", json={
        "start": {"lat": -6.2000, "lng": 106.800},
        "end": {"lat": -6.2010, "lng": 106.800},
        "speed_kmh": 100,
    })
    body = resp.get_json()
    check("route/play accepted", body.get("success") is True, body.get("error", ""))
    job_id = body["job"]["id"]

    deadline = time.time() + 30
    job = {}
    while time.time() < deadline:
        job = client.get(f"/api/job/{job_id}").get_json()["job"]
        if job["status"] != "running":
            break
        time.sleep(0.3)
    check("route job finished", job.get("status") == "done", json.dumps(job))
    sent = len(FakeSimulateLocation.calls) - before
    check("route pushed points to the device", sent >= 3, f"{sent} points")

    # -- GPX replay --------------------------------------------------------
    with tempfile.TemporaryDirectory() as tmp:
        gpx = make_gpx(pathlib.Path(tmp))
        with open(gpx, "rb") as fh:
            resp = client.post("/api/gpx/upload", data={"file": (fh, "route.gpx")},
                               content_type="multipart/form-data")
        body = resp.get_json()
        check("gpx upload succeeds", body.get("success") is True, body.get("error", ""))
        check("gpx points counted", body.get("points") == 3, str(body.get("points")))
        check("gpx track preview returned", len(body.get("track", [])) == 3)
        uploaded_name = body["file"]

        before = len(FakeSimulateLocation.calls)
        resp = client.post("/api/gpx/play", json={"file": body["file"], "speed": 50})
        body = resp.get_json()
        check("gpx/play accepted", body.get("success") is True, body.get("error", ""))
        job_id = body["job"]["id"]

        deadline = time.time() + 30
        job = {}
        while time.time() < deadline:
            job = client.get(f"/api/job/{job_id}").get_json()["job"]
            if job["status"] != "running":
                break
            time.sleep(0.3)
        check("gpx job finished", job.get("status") == "done", json.dumps(job))
        sent = len(FakeSimulateLocation.calls) - before
        check("gpx pushed points to the device", sent == 3, f"{sent} points")

        # The upload endpoint stores the file in uploads/; do not leave it behind.
        (UPLOAD_DIR / uploaded_name).unlink(missing_ok=True)

    # -- job pause / cancel ------------------------------------------------
    resp = client.post("/api/route/play", json={
        "start": {"lat": -6.200, "lng": 106.800},
        "end": {"lat": -6.500, "lng": 106.900},
        "speed_kmh": 5,
    })
    job_id = resp.get_json()["job"]["id"]
    resp = client.post(f"/api/job/{job_id}/pause", json={"paused": True})
    check("job pause accepted", resp.get_json().get("success") is True)
    time.sleep(1.0)
    job = client.get(f"/api/job/{job_id}").get_json()["job"]
    check("paused job is still running", job["status"] == "running", job["status"])
    check("paused flag visible", job.get("paused") is True)

    resp = client.post(f"/api/job/{job_id}/cancel", json={})
    check("job cancel accepted", resp.get_json().get("success") is True)
    time.sleep(1.0)
    job = client.get(f"/api/job/{job_id}").get_json()["job"]
    check("cancelled job leaves the running state", job["status"] != "running", job["status"])

    # -- geometry ----------------------------------------------------------
    d = device.haversine_km(40.6413, -73.7781, 51.4700, -0.4543)
    check("haversine JFK-LHR is ~5540 km", 5500 < d < 5580, f"{d:.1f} km")
    lat, lng = device.interpolate_great_circle(40.6413, -73.7781, 51.4700, -0.4543, 0.0)
    check("great circle starts at the origin", abs(lat - 40.6413) < 1e-6 and abs(lng + 73.7781) < 1e-6)

    # -- iOS 17+ transport (iPhone XS and newer) ---------------------------
    run_ios17_checks(client)

    print()
    if check.failures:
        print(f"{check.failures} check(s) failed")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
