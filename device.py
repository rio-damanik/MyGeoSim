"""Device transport layer for MyGeoSim.

pymobiledevice3 exposes two different location-simulation transports, split by
iOS version:

* **iOS < 17** -- the lockdown developer service ``com.apple.dt.simulatelocation``.
  No tunnel and no elevated privileges are needed; only Developer Mode and a
  mounted DeveloperDiskImage. This is the path an iPhone X on iOS 16.7 uses.
* **iOS >= 17** -- Apple moved every developer service behind RemoteXPC, so the
  service is reached over an RSD tunnel through the DVT ``LocationSimulation``
  channel.

This module hides that split behind one interface and runs everything on a
single, long-lived event loop, so lockdown and tunnel connections keep their
socket affinity between requests.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

log = logging.getLogger("mygeosim.device")

iter_gpx_track_points = None  # replaced below when pymobiledevice3 is importable

try:
    from pymobiledevice3.exceptions import (
        NoDeviceConnectedError,
        NotPairedError,
        PyMobileDevice3Exception,
    )
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.remote.rsd_tunnel import PreferredRsdTunnel
    from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
    from pymobiledevice3.services.dvt.instruments.location_simulation import LocationSimulation
    from pymobiledevice3.services.dvt.instruments.location_simulation_base import (
        iter_gpx_track_points,
    )
    from pymobiledevice3.services.simulate_location import DtSimulateLocation
    from pymobiledevice3.usbmux import list_devices

    PYMOBILEDEVICE_AVAILABLE = True
    IMPORT_ERROR = ""
except ImportError as e:  # pragma: no cover - depends on the install
    PYMOBILEDEVICE_AVAILABLE = False
    IMPORT_ERROR = str(e)

BASE_DIR = Path(__file__).resolve().parent
AUDIT_LOG = BASE_DIR / "logs" / "mygeosim-audit.jsonl"
UPLOAD_DIR = BASE_DIR / "uploads"

TRANSPORT_LOCKDOWN = "lockdown"
TRANSPORT_DVT = "dvt"


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------

def audit(action: str, **fields: Any) -> None:
    """Append one JSONL record to the audit trail.

    The trail is the record of what this app told the device to do, which is
    the only thing it can observe about the simulation.
    """
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "action": action,
        **fields,
    }
    try:
        AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with AUDIT_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
    except OSError as e:
        log.warning("Could not write audit log: %s", e)


# ---------------------------------------------------------------------------
# Shared event loop
# ---------------------------------------------------------------------------

class LoopRunner:
    """A single event loop running on its own thread, shared by the whole app.

    Flask is synchronous, so every coroutine has to be handed to this loop.
    The important property is that there is exactly *one* loop: a lockdown
    client or a tunnel created in one loop cannot do IO in another, because
    sockets are bound to the loop that created them.
    """

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="mygeosim-loop", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def run(self, coro: Awaitable[Any], timeout: Optional[float] = None) -> Any:
        """Run *coro* on the shared loop and block for its result."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def spawn(self, coro: Awaitable[Any]) -> "asyncio.Future":
        """Schedule *coro* on the shared loop without waiting for it."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop


loop_runner = LoopRunner()


def run_async(coro: Awaitable[Any], timeout: Optional[float] = None) -> Any:
    return loop_runner.run(coro, timeout)


# ---------------------------------------------------------------------------
# Small geometry helpers
# ---------------------------------------------------------------------------

def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lng / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


def downsample(points: list[tuple[float, float]], limit: int) -> list[list[float]]:
    """Thin a track down to at most *limit* points, for drawing on the map."""
    if len(points) <= limit:
        return [[lat, lng] for lat, lng in points]
    step = len(points) / limit
    thinned = [points[min(len(points) - 1, int(i * step))] for i in range(limit)]
    thinned.append(points[-1])
    return [[lat, lng] for lat, lng in thinned]


def interpolate_great_circle(
    lat1: float, lng1: float, lat2: float, lng2: float, fraction: float
) -> tuple[float, float]:
    """Point at *fraction* along the great circle between two coordinates.

    Interpolating latitude and longitude linearly (what the old front end did)
    cuts a chord across the globe instead of following the shortest path, which
    on a long route drifts by tens of kilometres.
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    lambda1, lambda2 = math.radians(lng1), math.radians(lng2)

    d = 2 * math.asin(
        math.sqrt(
            math.sin((phi2 - phi1) / 2) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin((lambda2 - lambda1) / 2) ** 2
        )
    )
    if d < 1e-12:
        return lat1, lng1

    a = math.sin((1 - fraction) * d) / math.sin(d)
    b = math.sin(fraction * d) / math.sin(d)
    x = a * math.cos(phi1) * math.cos(lambda1) + b * math.cos(phi2) * math.cos(lambda2)
    y = a * math.cos(phi1) * math.sin(lambda1) + b * math.cos(phi2) * math.sin(lambda2)
    z = a * math.sin(phi1) + b * math.sin(phi2)

    return math.degrees(math.atan2(z, math.sqrt(x * x + y * y))), math.degrees(math.atan2(y, x))


# ---------------------------------------------------------------------------
# Device session
# ---------------------------------------------------------------------------

class DeviceSession:
    """One connected iPhone, plus the transport used to drive its location.

    The transport is chosen from the device's own reported iOS version, so the
    same code path serves an iPhone X on 16.7 and an iPhone XS on 18.x.
    """

    def __init__(self, udid: str) -> None:
        self.udid = udid
        self.transport: Optional[str] = None
        self.product_version: Optional[str] = None
        self.model: Optional[str] = None
        self.name: Optional[str] = None

        self._lockdown = None
        self._tunnel = None
        self._rsd = None
        self._dvt = None
        self._sim = None

    # -- lifecycle ---------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self._lockdown is not None

    @property
    def major_version(self) -> int:
        try:
            return int(str(self.product_version).split(".")[0])
        except (TypeError, ValueError):
            return 0

    async def open(self) -> "DeviceSession":
        self._lockdown = await create_using_usbmux(serial=self.udid)
        values = dict(self._lockdown.all_values or {})
        self.name = values.get("DeviceName") or self.name
        self.model = values.get("ProductType") or self.model
        self.product_version = values.get("ProductVersion") or self.product_version
        if not self.product_version:
            self.product_version = await self._lockdown.get_value(key="ProductVersion")

        if self.major_version >= 17:
            self.transport = TRANSPORT_DVT
            await self._open_dvt()
        else:
            self.transport = TRANSPORT_LOCKDOWN
        return self

    async def close(self) -> None:
        await self._close_dvt()
        if self._lockdown is not None:
            try:
                await self._lockdown.close()
            except Exception:
                pass
            self._lockdown = None

    # -- DVT (iOS >= 17) ---------------------------------------------------

    async def _open_dvt(self) -> None:
        self._tunnel = PreferredRsdTunnel(serial=self.udid)
        self._rsd = await self._tunnel.aopen()
        self._dvt = DvtProvider(self._rsd)
        await self._dvt.connect()
        self._sim = LocationSimulation(self._dvt)
        await self._sim.connect()

    async def _close_dvt(self) -> None:
        if self._dvt is not None:
            try:
                await self._dvt.close()
            except Exception:
                pass
            self._dvt = None
        if self._tunnel is not None:
            try:
                await self._tunnel.aclose()
            except Exception:
                pass
            self._tunnel = None
        self._rsd = None
        self._sim = None

    async def _reopen_dvt(self) -> None:
        log.warning("Reopening RSD tunnel for %s", self.udid)
        await self._close_dvt()
        await self._open_dvt()

    async def _dvt_call(self, action: Callable[[Any], Awaitable[None]]) -> None:
        """Run a DVT action, reopening the tunnel once if the channel went stale."""
        for attempt in (1, 2):
            try:
                await action(self._sim)
                return
            except (PyMobileDevice3Exception, OSError, RuntimeError) as e:
                if attempt == 2:
                    raise
                log.warning("DVT call failed (%s), reopening tunnel", e)
                await self._reopen_dvt()

    # -- location commands -------------------------------------------------

    async def set_location(self, lat: float, lng: float) -> None:
        if self.transport == TRANSPORT_DVT:
            await self._dvt_call(lambda sim: sim.set(lat, lng))
        else:
            await DtSimulateLocation(self._lockdown).set(lat, lng)
        audit("set_location", udid=self.udid, transport=self.transport, lat=lat, lng=lng)

    async def clear_location(self) -> None:
        if self.transport == TRANSPORT_DVT:
            await self._dvt_call(lambda sim: sim.clear())
        else:
            await DtSimulateLocation(self._lockdown).clear()
        audit("clear_location", udid=self.udid, transport=self.transport)

    async def play_gpx(self, path: str, speed: float = 1.0, on_progress=None, pause_gate=None) -> int:
        """Replay a GPX track on the device.

        Uses the upstream GPX parser, so pacing follows the timestamps in the
        file; *speed* scales the pacing (2.0 is twice as fast).
        """
        points = list(iter_gpx_track_points(str(path)))
        if not points:
            raise ValueError("GPX file contains no track points")

        audit("gpx_replay_start", udid=self.udid, transport=self.transport, file=os.path.basename(path), points=len(points))

        last_time = None
        sent = 0
        try:
            for index, point in enumerate(points):
                if pause_gate is not None:
                    await pause_gate()
                if last_time is not None and point.time is not None:
                    delay = (point.time - last_time).total_seconds() / max(speed, 0.01)
                    if delay > 0:
                        await asyncio.sleep(delay)
                last_time = point.time

                await self.set_location(point.latitude, point.longitude)
                sent += 1
                if on_progress is not None:
                    on_progress(sent, len(points), point.latitude, point.longitude)
        except asyncio.CancelledError:
            audit("gpx_replay_cancelled", udid=self.udid, points=sent)
            raise
        audit("gpx_replay_done", udid=self.udid, points=sent)
        return sent

    async def play_route(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        speed_kmh: float,
        on_progress=None,
        pause_gate=None,
    ) -> int:
        """Drive the device along the great circle between two points."""
        distance_km = haversine_km(start[0], start[1], end[0], end[1])
        duration_s = (distance_km / max(speed_kmh, 0.1)) * 3600.0
        # One point every ~2 seconds of travel, capped so a long route does not
        # turn into tens of thousands of device commands.
        steps = max(2, min(3600, int(duration_s / 2.0)))

        audit(
            "route_play_start",
            udid=self.udid,
            transport=self.transport,
            start=list(start),
            end=list(end),
            speed_kmh=speed_kmh,
            distance_km=round(distance_km, 3),
            steps=steps,
        )

        sent = 0
        try:
            for index in range(steps + 1):
                if pause_gate is not None:
                    await pause_gate()
                fraction = index / steps
                lat, lng = interpolate_great_circle(start[0], start[1], end[0], end[1], fraction)
                await self.set_location(lat, lng)
                sent += 1
                if on_progress is not None:
                    on_progress(sent, steps + 1, lat, lng)
                if index < steps:
                    await asyncio.sleep(duration_s / steps)
        except asyncio.CancelledError:
            audit("route_play_cancelled", udid=self.udid, points=sent)
            raise
        audit("route_play_done", udid=self.udid, points=sent)
        return sent

    # -- readiness ---------------------------------------------------------

    async def check_pairing(self) -> tuple[bool, str]:
        try:
            await self._lockdown.get_value("com.apple.mobile.iTunes", "DeviceCertificate")
            return True, "Pairing valid"
        except Exception as e:
            return False, f"Pairing invalid: {e}"

    async def check_developer_mode(self) -> tuple[bool, str]:
        try:
            enabled = await self._lockdown.get_developer_mode_status()
            if enabled:
                return True, "Developer Mode is ON"
            return False, "Developer Mode is OFF - enable in Settings > Privacy & Security > Developer Mode"
        except Exception as e:
            return False, f"Cannot read Developer Mode status: {e}"

    async def check_transport(self) -> tuple[bool, str]:
        if self.transport == TRANSPORT_LOCKDOWN:
            return True, "Lockdown service (no tunnel required on iOS < 17)"
        if self._sim is not None:
            return True, "RSD tunnel active (DVT)"
        return False, "RSD tunnel not established"

    async def info(self) -> dict[str, Any]:
        return {
            "udid": self.udid,
            "name": self.name or "Unknown",
            "model": self.model or "Unknown",
            "ios_version": self.product_version or "Unknown",
            "transport": self.transport,
            "tunnel_required": self.transport == TRANSPORT_DVT,
        }


# ---------------------------------------------------------------------------
# Device manager
# ---------------------------------------------------------------------------

class DeviceManager:
    """Keeps one open session per device, so tunnels and pairings are reused."""

    def __init__(self) -> None:
        self._sessions: dict[str, DeviceSession] = {}
        self._lock = asyncio.Lock()

    async def list_devices(self) -> list[dict[str, Any]]:
        devices = await list_devices()
        return [
            {"udid": d.serial, "connection_type": getattr(d, "connection_type", None) or "USB"}
            for d in devices
        ]

    async def session(self, udid: Optional[str] = None) -> DeviceSession:
        """Return the session for *udid*, opening it if needed."""
        async with self._lock:
            if not udid:
                devices = await list_devices()
                if not devices:
                    raise NoDeviceConnectedError("No iOS device connected over USB")
                udid = devices[0].serial

            session = self._sessions.get(udid)
            if session is not None and session.is_open:
                return session

            session = DeviceSession(udid)
            await session.open()
            self._sessions[udid] = session
            return session

    async def invalidate(self, udid: Optional[str] = None) -> None:
        """Drop a session so the next request reconnects from scratch."""
        async with self._lock:
            if udid is None:
                targets = list(self._sessions.items())
            else:
                targets = [(udid, self._sessions[udid])] if udid in self._sessions else []
            for key, session in targets:
                try:
                    await session.close()
                except Exception:
                    pass
                self._sessions.pop(key, None)

    async def close_all(self) -> None:
        await self.invalidate()


manager = DeviceManager()


# ---------------------------------------------------------------------------
# Background jobs (GPX replay / route playback)
# ---------------------------------------------------------------------------

class Job:
    """A long running device task with a progress counter."""

    def __init__(self, kind: str, udid: str) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.udid = udid
        self.status = "running"
        self.error: Optional[str] = None
        self.done = 0
        self.total = 0
        self.lat: Optional[float] = None
        self.lng: Optional[float] = None
        self.paused = False
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    async def wait_if_paused(self) -> None:
        """Block while the job is paused.

        Reads a plain flag set from another thread, so it polls rather than
        waiting on an event that would have to be signalled across threads.
        """
        while self.paused:
            await asyncio.sleep(0.2)

    @property
    def progress(self) -> float:
        return (self.done / self.total) if self.total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "udid": self.udid,
            "status": self.status,
            "error": self.error,
            "done": self.done,
            "total": self.total,
            "progress": round(self.progress, 4),
            "lat": self.lat,
            "lng": self.lng,
            "paused": self.paused,
            "started_at": self.started_at,
        }


class JobRegistry:
    """In-memory registry of the running device jobs."""

    #: How many finished jobs to keep for status queries before pruning.
    MAX_FINISHED = 50

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, Any] = {}
        self._lock = asyncio.Lock()

    async def start(self, job: Job, coro_factory: Callable[[Callable], Awaitable[Any]]) -> Job:
        async with self._lock:
            self._jobs[job.id] = job
            self._tasks[job.id] = loop_runner.spawn(self._run(job, coro_factory))
            self._prune_locked()
        return job

    def _prune_locked(self) -> None:
        """Drop the oldest finished jobs, so a long session does not grow forever."""
        finished = [j for j in self._jobs.values() if j.status != "running"]
        if len(finished) <= self.MAX_FINISHED:
            return
        finished.sort(key=lambda j: j.started_at)
        for job in finished[: len(finished) - self.MAX_FINISHED]:
            self._jobs.pop(job.id, None)
            self._tasks.pop(job.id, None)

    async def _run(self, job: Job, coro_factory) -> None:
        try:
            await coro_factory(job)
            job.status = "done"
        except asyncio.CancelledError:
            job.status = "cancelled"
        except Exception as e:
            job.status = "error"
            job.error = str(e)
            log.exception("Job %s failed", job.id)
        async with self._lock:
            self._prune_locked()

    async def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    async def cancel(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        if task is None:
            return False
        return task.cancel()

    async def set_paused(self, job_id: str, paused: bool) -> bool:
        job = self._jobs.get(job_id)
        if job is None:
            return False
        job.paused = paused
        return True

    async def active(self) -> list[Job]:
        return [j for j in self._jobs.values() if j.status == "running"]


jobs = JobRegistry()
