import asyncio
import json
import socket
import unittest

from aiohttp.web import AppRunner
from voice_debugger.__main__ import build_app


async def get(runner, path, extra=""):
    server, client = socket.socketpair()
    transport = None
    try:
        transport, _ = await asyncio.get_running_loop().connect_accepted_socket(runner.server, server)
        reader, writer = await asyncio.open_connection(sock=client)
        try:
            writer.write((f"GET {path} HTTP/1.1\r\nHost: localhost\r\n"
                          f"Connection: close\r\n{extra}\r\n").encode())
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), 3)
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        if transport:
            transport.close()
        else:
            server.close()
        client.close()
    return response.split(b"\r\n\r\n", 1)


class HTTPTests(unittest.IsolatedAsyncioTestCase):
    async def test_demo_over_http(self):
        runner = AppRunner(build_app(demo=True), access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)

        headers, body = await get(runner, "/")
        self.assertTrue(headers.startswith(b"HTTP/1.1 200"))
        self.assertIn(b"static/app.js", body)

        headers, body = await get(runner, "/static/style.css")
        self.assertTrue(headers.startswith(b"HTTP/1.1 200"))
        self.assertIn(b"text/css", headers)

        headers, body = await get(runner, "/static/app.js")
        self.assertTrue(headers.startswith(b"HTTP/1.1 200"))
        self.assertIn(b"api/runs", body)

        headers, body = await get(runner, "/api/runs")
        self.assertTrue(headers.startswith(b"HTTP/1.1 200"))
        clip = json.loads(body)["runs"][0]["clips"][0]["id"]
        headers, body = await get(runner, f"/api/audio/{clip}", "Range: bytes=0-3\r\n")
        self.assertTrue(headers.startswith(b"HTTP/1.1 206"))
        self.assertIn(b"Content-Range: bytes 0-3/", headers)
        self.assertEqual(body, b"RIFF")
