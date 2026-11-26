"""Read recent Assist debug traces without starting a pipeline run."""

import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import count

from aiohttp import ClientError, ClientSession, ClientTimeout

from .recordings import Recording

SUPERVISOR_WEBSOCKET = "ws://supervisor/core/websocket"


@dataclass(frozen=True)
class Trace:
    pipeline: str
    engine: str
    start: float
    end: float
    device_id: str | None
    transcript: str | None
    error: str | None
    unresolved_satellite: bool = False


class TraceUnavailable(Exception):
    """Home Assistant did not return the requested debug data."""


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.timestamp() if parsed.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def parse_trace(pipeline, events, satellite_devices):
    """Use only completed runs whose STT engine and recording window are known."""
    if not isinstance(events, list):
        return None
    started, ended = None, None
    engine, device_id, transcript, error = None, None, None, None
    unresolved_satellite = False
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        data = event.get("data")
        if not isinstance(data, dict):
            data = {}
        if kind == "run-start" and isinstance(satellite := data.get("satellite_id"), str):
            # Keep this trace as a candidate even if the registry can't resolve it.
            # Otherwise a simultaneous run could be paired with the wrong recording.
            device_id = satellite_devices.get(satellite)
            unresolved_satellite = device_id is None
        elif kind == "stt-start":
            if started is not None:
                return None
            started = timestamp(event.get("timestamp"))
            engine = data.get("engine")
        elif kind == "stt-end":
            output = data.get("stt_output")
            if isinstance(output, dict) and isinstance(output.get("text"), str):
                transcript = output["text"]
        elif kind == "error" and isinstance(data.get("code"), str):
            error = data["code"]
        elif kind == "run-end":
            ended = timestamp(event.get("timestamp"))
    if not isinstance(engine, str) or started is None or ended is None or ended < started:
        return None
    return Trace(pipeline, engine, started, ended, device_id, transcript, error, unresolved_satellite)


def infer_matches(recordings: list[Recording], traces: list[Trace]) -> dict[str, Trace]:
    """Pair by pipeline, STT engine, time window and device when known.

    Core uses unrelated IDs for traces and recording folders. Even a unique
    one-to-one candidate is an inference. Leave overlapping candidates unmatched.
    """
    by_run = defaultdict(list)
    trace_counts = Counter()
    by_stage = defaultdict(list)
    for index, trace in enumerate(traces):
        by_stage[trace.pipeline, trace.engine].append((index, trace))
    for run in recordings:
        clips = [clip for clip in run.clips if clip.stage == "stt"]
        if len(clips) != 1:
            continue
        clip = clips[0]
        for index, trace in by_stage[run.pipeline, clip.label]:
            if trace.device_id is not None and trace.device_id != run.device_id:
                continue
            if trace.start <= clip.modified <= trace.end:
                by_run[run.id].append((index, trace))
                trace_counts[index] += 1
    return {
        run_id: matches[0][1]
        for run_id, matches in by_run.items()
        if len(matches) == 1 and trace_counts[matches[0][0]] == 1
        and not matches[0][1].unresolved_satellite
    }


class AssistDebug:
    def __init__(self, token: str):
        self._token = token

    async def snapshot(self, pipelines: set[str]):
        """Return traces and friendly names from the Supervisor's internal proxy."""
        try:
            async with asyncio.timeout(5), ClientSession(
                timeout=ClientTimeout(total=5)
            ) as session, session.ws_connect(SUPERVISOR_WEBSOCKET) as socket:
                return await self._read(socket, pipelines)
        except (ClientError, TimeoutError, ValueError, TypeError) as exc:
            raise TraceUnavailable from exc

    async def _read(self, socket, pipelines: set[str]):
        prompt = await socket.receive_json()
        if not isinstance(prompt, dict) or prompt.get("type") != "auth_required":
            raise TraceUnavailable
        await socket.send_json({"type": "auth", "access_token": self._token})
        auth = await socket.receive_json()
        if not isinstance(auth, dict) or auth.get("type") != "auth_ok":
            raise TraceUnavailable
        ids = count(1)

        async def request(command, **kwargs):
            sequence_id = next(ids)
            await socket.send_json({"id": sequence_id, "type": command, **kwargs})
            response = await socket.receive_json()
            if (not isinstance(response, dict) or response.get("type") != "result"
                    or response.get("id") != sequence_id):
                raise TraceUnavailable
            return response.get("result") if response.get("success") else None

        devices = await request("config/device_registry/list")
        if not isinstance(devices, list):
            devices = []
        names = {
            device["id"]: device.get("name_by_user") or device.get("name")
            for device in devices if isinstance(device, dict) and isinstance(device.get("id"), str)
        }
        entities = await request("config/entity_registry/list")
        if not isinstance(entities, list):
            entities = []
        satellite_devices = {
            entity["entity_id"]: entity["device_id"]
            for entity in entities
            if isinstance(entity, dict)
            and isinstance(entity.get("entity_id"), str)
            and entity["entity_id"].startswith("assist_satellite.")
            and isinstance(entity.get("device_id"), str)
        }
        pipeline_list = await request("assist_pipeline/pipeline/list")
        if not isinstance(pipeline_list, dict) or not isinstance(pipeline_list.get("pipelines"), list):
            return [], names, False
        matching_pipelines = defaultdict(list)
        for pipeline in pipeline_list["pipelines"]:
            if not isinstance(pipeline, dict):
                continue
            name, pipeline_id = pipeline.get("name"), pipeline.get("id")
            if isinstance(name, str) and name in pipelines and isinstance(pipeline_id, str):
                matching_pipelines[name].append(pipeline_id)

        traces = []
        available = True
        for name, pipeline_ids in sorted(matching_pipelines.items()):
            # Recording paths contain the name. Duplicate names cannot identify a pipeline.
            if len(pipeline_ids) != 1:
                continue
            pipeline_id = pipeline_ids[0]
            results = await request("assist_pipeline/pipeline_debug/list", pipeline_id=pipeline_id)
            if not isinstance(results, dict) or not isinstance(results.get("pipeline_runs"), list):
                available = False
                continue
            pipeline_traces = []
            for item in results["pipeline_runs"]:
                if not isinstance(item, dict) or not isinstance(item.get("pipeline_run_id"), str):
                    continue
                trace = await request(
                    "assist_pipeline/pipeline_debug/get",
                    pipeline_id=pipeline_id,
                    pipeline_run_id=item["pipeline_run_id"],
                )
                if not isinstance(trace, dict):
                    # A concurrent run can evict a trace between list and get.
                    available = False
                    break
                parsed = parse_trace(name, trace.get("events"), satellite_devices)
                if parsed:
                    pipeline_traces.append(parsed)
            else:
                traces.extend(pipeline_traces)
        return traces, names, available
