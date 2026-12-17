from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import struct
import time
from dataclasses import dataclass, field

import httpx
import websockets
from websockets.exceptions import ConnectionClosed

SAMPLE_RATE = 16000
CHUNK_SAMPLES = 640
CHUNK_SECONDS = CHUNK_SAMPLES / SAMPLE_RATE
BUSY_CODE = 1013

TONE = struct.pack(
    f"<{CHUNK_SAMPLES}h",
    *[
        int(8000 * math.sin(2 * math.pi * 220 * i / SAMPLE_RATE))
        for i in range(CHUNK_SAMPLES)
    ],
)
SILENCE = bytes(CHUNK_SAMPLES * 2)
CSRF_FIELD = re.compile(r'name="csrf" value="([^"]+)"')


class Busy(Exception):
    pass


@dataclass
class Result:
    finished: bool = False
    rejected: bool = False
    error: str | None = None
    turns: int = 0
    latencies: list[float] = field(default_factory=list)


def cookie_pair(headers: httpx.Headers, name: str) -> str | None:
    for header in headers.get_list("set-cookie"):
        if header.startswith(name + "="):
            return header.split(";", 1)[0]
    return None


async def sign_in(base: str, email: str, password: str) -> str:
    async with httpx.AsyncClient(base_url=base, follow_redirects=False, timeout=15) as client:
        page = await client.get("/login")
        match = CSRF_FIELD.search(page.text)
        pre = cookie_pair(page.headers, "parley_csrf")
        if not match or not pre:
            raise SystemExit("Could not find the login form. Is the server running?")
        response = await client.post(
            "/login",
            data={"email": email, "password": password, "csrf": match.group(1)},
            headers={"Cookie": pre},
        )
        cookie = cookie_pair(response.headers, "parley_session")
        if response.status_code != 303 or not cookie:
            raise SystemExit(
                f"Sign-in failed ({response.status_code}). Check --email and --password."
            )
        return cookie


async def reader(ws, queue: asyncio.Queue) -> None:
    try:
        async for message in ws:
            if isinstance(message, str):
                await queue.put((time.perf_counter(), json.loads(message)))
    except Exception:
        pass
    finally:
        await queue.put(None)


async def wait_for(queue: asyncio.Queue, predicate, timeout: float):
    deadline = time.perf_counter() + timeout
    while True:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            raise asyncio.TimeoutError
        item = await asyncio.wait_for(queue.get(), remaining)
        if item is None:
            raise ConnectionError("connection closed")
        arrived, event = item
        if event.get("type") == "error" and "busy" in str(event.get("message", "")):
            raise Busy
        if predicate(event):
            return arrived, event


def is_mic_open(event: dict) -> bool:
    return event.get("type") == "mic" and bool(event.get("open"))


def closed_as_busy(exc: ConnectionClosed) -> bool:
    for frame in (getattr(exc, "rcvd", None), getattr(exc, "sent", None)):
        if frame is not None and frame.code == BUSY_CODE:
            return True
    return False


async def send_audio(ws, chunk: bytes, seconds: float, pace: bool) -> None:
    for _ in range(int(seconds / CHUNK_SECONDS)):
        await ws.send(chunk)
        await asyncio.sleep(CHUNK_SECONDS if pace else 0)


async def run_client(
    url: str, cookie: str, turns: int, pace: bool, delay: float
) -> Result:
    result = Result()
    await asyncio.sleep(delay)
    queue: asyncio.Queue = asyncio.Queue()
    try:
        async with websockets.connect(
            url,
            max_size=None,
            open_timeout=15,
            additional_headers={"Cookie": cookie},
        ) as ws:
            task = asyncio.create_task(reader(ws, queue))
            try:
                await ws.send(json.dumps({"type": "start"}))
                await wait_for(queue, is_mic_open, 30)
                for _ in range(turns):
                    await send_audio(ws, TONE, 1.0, pace)
                    t0 = time.perf_counter()
                    await send_audio(ws, SILENCE, 1.6, pace)
                    arrived, _ = await wait_for(
                        queue, lambda e: e.get("type") == "agent_text", 20
                    )
                    result.latencies.append(arrived - t0)
                    result.turns += 1
                    _, event = await wait_for(
                        queue,
                        lambda e: is_mic_open(e) or e.get("type") == "ended",
                        20,
                    )
                    if event.get("type") == "ended":
                        break
                await ws.send(json.dumps({"type": "stop"}))
                result.finished = True
            finally:
                task.cancel()
    except Busy:
        result.rejected = True
    except ConnectionClosed as exc:
        if closed_as_busy(exc):
            result.rejected = True
        else:
            result.error = f"{type(exc).__name__}: {exc}"
    except asyncio.TimeoutError:
        result.error = "timeout"
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"
    return result


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


def summarize(results: list[Result], wall: float, pace: bool, health: dict | None) -> int:
    latencies = [v * 1000 for r in results for v in r.latencies]
    finished = sum(r.finished for r in results)
    rejected = sum(r.rejected for r in results)
    errors = [r.error for r in results if r.error]
    print(f"clients:            {len(results)}")
    print(f"finished:           {finished}")
    print(f"rejected (busy):    {rejected}")
    print(f"errors:             {len(errors)}")
    for message in sorted(set(errors)):
        print(f"  {errors.count(message)}x {message}")
    print(f"turns completed:    {sum(r.turns for r in results)}")
    if latencies:
        print(
            f"speech-end to first agent text: p50 {percentile(latencies, 50):.0f} ms, "
            f"p95 {percentile(latencies, 95):.0f} ms, max {max(latencies):.0f} ms"
        )
        if pace:
            print("(paced mode: includes the endpointing wait)")
    print(f"wall time:          {wall:.1f} s")
    if health is not None:
        print(f"server active sessions after run: {health.get('active_sessions')}")
    return 1 if errors else 0


async def main_async(args: argparse.Namespace) -> int:
    base = args.url.replace("ws://", "http://").replace("wss://", "https://")
    base = base.rsplit("/ws", 1)[0]
    cookie = await sign_in(base, args.email, args.password)
    pace = not args.no_pace
    started = time.perf_counter()
    results = await asyncio.gather(
        *[
            run_client(args.url, cookie, args.turns, pace, i * args.ramp)
            for i in range(args.clients)
        ]
    )
    wall = time.perf_counter() - started
    health = None
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            health = (await client.get(base + "/health")).json()
    except Exception:
        pass
    return summarize(list(results), wall, pace, health)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="ws://127.0.0.1:8000/ws")
    parser.add_argument("--email", default="candidate@example.com")
    parser.add_argument("--password", required=True)
    parser.add_argument("--clients", type=int, default=20)
    parser.add_argument("--turns", type=int, default=3)
    parser.add_argument("--ramp", type=float, default=0.05)
    parser.add_argument("--no-pace", action="store_true")
    raise SystemExit(asyncio.run(main_async(parser.parse_args())))


if __name__ == "__main__":
    main()
