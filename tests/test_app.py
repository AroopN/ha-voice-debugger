import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock
import wave

from aiohttp.test_utils import make_mocked_request

from voice_debugger.__main__ import build_app
from voice_debugger.traces import AssistDebug, Trace, TraceUnavailable, infer_matches
from voice_debugger.recordings import scan


DEVICE = "a" * 32


class VoiceDebuggerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "assist-voice-debug"

    def write_clip(self, run_id, device=DEVICE):
        path = self.root / device / "Local Assist" / run_id / "01_stt-stt.whisper.wav"
        path.parent.mkdir(parents=True)
        with wave.open(str(path), "wb") as handle:
            handle.setparams((1, 2, 16000, 0, "NONE", ""))
            handle.writeframes(struct.pack("<8h", *range(8)))
        modified = time.time() - 20
        os.utime(path, (modified, modified))
        return path

    async def call(self, app, method, path, **kwargs):
        app.freeze()
        return await app._handle(make_mocked_request(method, path, app=app, **kwargs))

    async def test_demo_serves_assets_and_seekable_audio(self):
        app = build_app(demo=True)
        index = await self.call(app, "GET", "/")
        self.assertEqual(index.status, 200)
        html = index._path.read_text()
        for asset in ("app.js", "style.css"):
            self.assertIn(f'"static/{asset}"', html)
            result = await self.call(app, "GET", f"/static/{asset}")
            self.assertTrue(result._path.is_file())
        response = await self.call(app, "GET", "/api/runs")
        body = json.loads(response.body)
        self.assertTrue(body["demo"])
        self.assertEqual(len(body["runs"]), 3)
        clip = body["runs"][0]["clips"][0]["id"]
        audio = await self.call(app, "GET", f"/api/audio/{clip}")
        self.assertEqual(audio.body[:4], b"RIFF")
        self.assertEqual(audio.headers["Cache-Control"], "no-store")
        partial = await self.call(app, "GET", f"/api/audio/{clip}", headers={"Range": "bytes=0-3"})
        self.assertEqual((partial.status, partial.body), (206, b"RIFF"))
        suffix = await self.call(app, "GET", f"/api/audio/{clip}", headers={"Range": "bytes=-4"})
        self.assertEqual(suffix.body, audio.body[-4:])
        invalid = await self.call(app, "GET", f"/api/audio/{clip}", headers={"Range": "bytes=999999999-"})
        self.assertEqual(invalid.status, 416)
        self.assertEqual((await self.call(app, "GET", "/static/recordings.wav")).status, 404)

    async def test_real_layout_playback_inferred_transcript_and_delete(self):
        clip = self.write_clip("123")
        modified = clip.stat().st_mtime
        trace = Trace("Local Assist", "stt.whisper", modified - 0.5, modified + 0.5,
                      DEVICE, "Turn the kitchen lights on.", None)
        debug = AsyncMock()
        debug.snapshot.return_value = ([trace], {DEVICE: "Kitchen"}, True)
        app = build_app(self.root, debug=debug, can_delete=True)
        result = json.loads((await self.call(app, "GET", "/api/runs")).body)
        run, = result["runs"]
        self.assertEqual((run["device"], run["match"], run["transcript"]),
                         ("Kitchen", "inferred", trace.transcript))
        self.assertNotIn(str(self.root), json.dumps(result))
        audio = await self.call(app, "GET", f'/api/audio/{run["clips"][0]["id"]}')
        self.assertEqual(audio.body, clip.read_bytes())
        delete_path = f'/api/runs/{run["id"]}'
        self.assertEqual((await self.call(app, "DELETE", delete_path)).status, 403)
        response = await self.call(app, "DELETE", delete_path, headers={"X-Voice-Debugger": "1"})
        self.assertTrue(json.loads(response.body)["deleted"])
        self.assertFalse(clip.exists())
        self.assertEqual(json.loads((await self.call(app, "GET", "/api/runs")).body)["runs"], [])

    async def test_trace_outage_keeps_recordings_available(self):
        self.write_clip("123")
        debug = AsyncMock()
        debug.snapshot.side_effect = TraceUnavailable
        app = build_app(self.root, debug)
        result = json.loads((await self.call(app, "GET", "/api/runs")).body)
        self.assertFalse(result["metadata_available"])
        self.assertEqual(result["runs"][0]["match"], "unmatched")
        self.assertIsNone(result["runs"][0]["transcript"])

    async def test_ingress_rejects_direct_access_and_ignores_forwarded_peer(self):
        app = build_app(self.root, ingress=True)
        app.freeze()
        request = make_mocked_request("GET", "/api/runs", app=app, headers={
            "X-Forwarded-For": "172.30.32.2",
        })
        request._transport = None
        request._transport_peername = ("192.0.2.10", 4321)
        self.assertEqual((await app._handle(request)).status, 403)
        request = make_mocked_request("GET", "/api/runs", app=app)
        request._transport_peername = ("172.30.32.2", 4321)
        self.assertEqual((await app._handle(request)).status, 200)

    def test_ambiguous_recordings_traces_and_unresolved_satellites_stay_unmatched(self):
        first = self.write_clip("123")
        second = self.write_clip("456")
        modified = first.stat().st_mtime
        os.utime(second, (modified, modified))
        start, end = modified - 1, modified + 1
        trace = Trace("Local Assist", "stt.whisper", start, end, DEVICE, "Example", None)
        self.assertEqual(infer_matches(scan(self.root), [trace]), {})
        second.unlink()
        runs = scan(self.root)
        self.assertEqual(infer_matches(runs, [trace, trace]), {})
        unresolved = Trace("Local Assist", "stt.whisper", start, end, None, "Example", None, True)
        self.assertEqual(infer_matches(runs, [unresolved]), {})
        wrong_device = Trace("Local Assist", "stt.whisper", start, end, "b" * 32, "Example", None)
        self.assertEqual(infer_matches(runs, [wrong_device]), {})

    async def test_supervisor_wire_commands_and_core_response_shape(self):
        socket = AsyncMock()
        commands = []

        async def send(message):
            commands.append(message)

        async def receive():
            if not commands:
                return {"type": "auth_required"}
            message = commands[-1]
            if message["type"] == "auth":
                return {"type": "auth_ok"}
            data = {
                "config/device_registry/list": [{"id": DEVICE, "name": "Kitchen"}],
                "config/entity_registry/list": [{"entity_id": "assist_satellite.kitchen", "device_id": DEVICE}],
                "assist_pipeline/pipeline/list": {"pipelines": [{"id": "p1", "name": "Local Assist"}]},
                "assist_pipeline/pipeline_debug/list": {"pipeline_runs": [{"pipeline_run_id": "r1"}]},
                "assist_pipeline/pipeline_debug/get": {"events": [
                    {"type": "run-start", "timestamp": "2026-11-26T00:00:00+00:00",
                     "data": {"satellite_id": "assist_satellite.kitchen"}},
                    {"type": "stt-start", "timestamp": "2026-11-26T00:00:01+00:00",
                     "data": {"engine": "stt.whisper"}},
                    {"type": "stt-end", "timestamp": "2026-11-26T00:00:03+00:00",
                     "data": {"stt_output": {"text": "Hello."}}},
                    {"type": "run-end", "timestamp": "2026-11-26T00:00:04+00:00", "data": None},
                ]},
            }[message["type"]]
            return {"type": "result", "success": True, "id": message["id"], "result": data}

        socket.send_json.side_effect = send
        socket.receive_json.side_effect = receive
        traces, devices, ready = await AssistDebug("fixture-only")._read(socket, {"Local Assist"})
        trace, = traces
        self.assertTrue(ready)
        self.assertEqual(devices, {DEVICE: "Kitchen"})
        self.assertEqual((trace.transcript, trace.device_id), ("Hello.", DEVICE))
        self.assertEqual(commands[-1]["pipeline_run_id"], "r1")
