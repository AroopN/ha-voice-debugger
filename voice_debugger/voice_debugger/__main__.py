"""Serve the Home Assistant ingress app or a local synthetic demo."""

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from io import BytesIO
import logging
import math
import os
from pathlib import Path
import re
import struct
import wave

from aiohttp import web

from .recordings import delete_recording, open_clip, scan
from .traces import AssistDebug, TraceUnavailable, infer_matches

LOG = logging.getLogger(__name__)
STATIC = Path(__file__).with_name("static")
RECORDINGS = Path("/share/assist-voice-debug")
SUPERVISOR_INGRESS = "172.30.32.2"
MAX_CLIP_BYTES = 16 * 1024 * 1024
RANGE = re.compile(r"bytes=(\d{0,12})-(\d{0,12})", re.ASCII)


def demo_audio():
    """Produce audible synthetic fixture data without bundling household audio."""
    buffer = BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        levels = []
        for index in range(20000):
            envelope = abs(math.sin(math.pi * index / 3200)) ** 2
            pitch = 190 + 24 * math.sin(index / 2600)
            levels.append(int(4500 * envelope * math.sin(2 * math.pi * pitch * index / 16000)))
        wav.writeframes(struct.pack(f"<{len(levels)}h", *levels))
    return buffer.getvalue()


def demo_runs():
    now = datetime.now(UTC)
    return [
        {
            "id": key,
            "recorded_at": (now - timedelta(minutes=minutes)).isoformat(),
            "pipeline": "Local Assist",
            "device": device,
            "device_id": None,
            "clips": [{"id": "demo-tone", "stage": "stt", "label": "Example audio"}],
            "transcript": transcript,
            "error": error,
            "match": "verified" if transcript else "unmatched",
        }
        for key, minutes, device, transcript, error in [
            ("demo-kitchen", 1, "Kitchen satellite", "Turn the kitchen lights on.", None),
            ("demo-living", 8, "Living room satellite", "Set a timer for ten minutes.", None),
            ("demo-office", 15, "Office satellite", None, "stt-no-text-recognized"),
        ]
    ]


def read_audio(root, clip):
    with open_clip(root, clip) as audio:
        content = audio.read(MAX_CLIP_BYTES + 1)
    if not content or len(content) > MAX_CLIP_BYTES:
        raise FileNotFoundError
    return content


def range_response(content, range_header=None):
    """Serve full or single-range WAV reads for native browser playback."""
    length = len(content)
    headers = {"Accept-Ranges": "bytes"}
    if not range_header:
        return web.Response(body=content, headers=headers, content_type="audio/wav")
    match = RANGE.fullmatch(range_header)
    if match and any(match.groups()):
        first, last = match.groups()
        if first:
            start = int(first)
            end = min(int(last), length - 1) if last else length - 1
        else:
            start = max(0, length - int(last))
            end = length - 1
        if start <= end:
            headers["Content-Range"] = f"bytes {start}-{end}/{length}"
            return web.Response(
                status=206, body=content[start:end + 1], headers=headers,
                content_type="audio/wav",
            )
    headers["Content-Range"] = f"bytes */{length}"
    return web.Response(status=416, headers=headers)


def build_app(recordings=RECORDINGS, debug=None, *, ingress=False, demo=False, can_delete=False):
    async def runs(request):
        if demo:
            return web.json_response({
                "runs": demo_runs(), "metadata_available": True, "demo": True,
                "can_delete": False,
            })
        found = await asyncio.to_thread(scan, recordings)
        traces, devices, available = [], {}, False
        if debug is not None and found:
            try:
                traces, devices, available = await debug.snapshot({run.pipeline for run in found})
            except TraceUnavailable:
                LOG.info("Assist debug metadata unavailable")
        matches = infer_matches(found, traces)
        return web.json_response({
            "runs": [
                {
                    "id": run.id,
                    "recorded_at": datetime.fromtimestamp(run.modified, UTC).isoformat(),
                    "pipeline": run.pipeline,
                    "device": devices.get(run.device_id),
                    "device_id": run.device_id,
                    "clips": [
                        {"id": clip.id, "stage": clip.stage, "label": clip.label}
                        for clip in run.clips
                    ],
                    "transcript": matches[run.id].transcript if run.id in matches else None,
                    "error": matches[run.id].error if run.id in matches else None,
                    "match": "inferred" if run.id in matches else "unmatched",
                }
                for run in found
            ],
            "metadata_available": available,
            "demo": False,
            "can_delete": can_delete,
        })

    async def audio(request):
        clip_id = request.match_info["clip_id"]
        if demo:
            if clip_id != "demo-tone":
                raise web.HTTPNotFound()
            return range_response(demo_audio(), request.headers.get("Range"))
        found = await asyncio.to_thread(scan, recordings)
        clip = next((clip for run in found for clip in run.clips if clip.id == clip_id), None)
        if clip is None:
            raise web.HTTPNotFound()
        try:
            content = await asyncio.to_thread(read_audio, recordings, clip)
        except OSError:
            raise web.HTTPNotFound() from None
        return range_response(content, request.headers.get("Range"))

    async def delete(request):
        if not can_delete or demo or request.headers.get("X-Voice-Debugger") != "1":
            raise web.HTTPForbidden()
        run_id = request.match_info["run_id"]
        found = await asyncio.to_thread(scan, recordings)
        run = next((run for run in found if run.id == run_id), None)
        if run is None:
            raise web.HTTPNotFound()
        try:
            await asyncio.to_thread(delete_recording, recordings, run)
        except OSError:
            return web.json_response({"error": "Recording is in use or could not be deleted."}, status=409)
        return web.json_response({"deleted": True})

    async def static_file(request):
        name = request.match_info.get("name", "index.html")
        if name not in {"index.html", "style.css", "app.js"}:
            raise web.HTTPNotFound()
        return web.FileResponse(STATIC / name)

    @web.middleware
    async def protect(request, handler):
        if ingress and request.remote != SUPERVISOR_INGRESS:
            return web.Response(status=403, text="Home Assistant ingress is required.")
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            response = exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; media-src 'self'; img-src 'self'; "
            "frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
        )
        return response

    app = web.Application(middlewares=[protect])
    app.router.add_get("/", static_file)
    app.router.add_get("/static/{name}", static_file)
    app.router.add_get("/api/runs", runs)
    app.router.add_get("/api/audio/{clip_id}", audio)
    app.router.add_delete("/api/runs/{run_id}", delete)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--ingress", action="store_true", help="serve only through Home Assistant ingress")
    mode.add_argument("--demo", action="store_true", help="serve synthetic data on localhost")
    parser.add_argument("--port", type=int, default=8099, help="listen port (default 8099)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.getenv("SUPERVISOR_TOKEN") if args.ingress else None
    debug = AssistDebug(token) if token else None
    app = build_app(debug=debug, ingress=args.ingress, demo=args.demo, can_delete=args.ingress)
    web.run_app(app, host="0.0.0.0" if args.ingress else "127.0.0.1", port=args.port, access_log=None)


if __name__ == "__main__":
    main()
