import asyncio
import json
import unittest

import taskbridge


def _listening_on_all_interfaces(port: int) -> bool:
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name, encoding="utf-8") as handle:
                lines = handle.read().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            local = line.split()[1]
            address, _, hex_port = local.rpartition(":")
            if hex_port.upper() != f"{port:04X}":
                continue
            if address in ("00000000", "00000000000000000000000000000000"):
                return True
    return False


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("0.0.0.0", 0))
            self.port = sock.getsockname()[1]
        self.server = None

    async def asyncTearDown(self):
        if self.server is not None:
            self.server.cancel()
            await asyncio.wait([self.server])

    async def _serve(self, handler):
        self.server = asyncio.create_task(
            taskbridge.serve_forever(handler, self.port)
        )
        for _ in range(50):
            if _listening_on_all_interfaces(self.port):
                return
            await asyncio.sleep(0.05)
        self.fail(f"nothing is listening on 0.0.0.0:{self.port}")

    async def test_server_binds_all_interfaces_and_finishes_with_done(self):
        async def handler(session):
            session.final_message = "wrote /app/out.csv"
            return session.final_message

        await self._serve(handler)
        self.assertTrue(_listening_on_all_interfaces(self.port))
        import websockets

        async with websockets.connect(
            f"ws://127.0.0.1:{self.port}", open_timeout=5
        ) as ws:
            await ws.send(
                json.dumps({
                    "type": "task",
                    "protocol": 1,
                    "instruction": "Write `/app/out.csv`.",
                    "workdir": "/app",
                    "limits": {"agent_timeout_sec": 60},
                    "mcp_servers": [],
                })
            )
            message = json.loads(await asyncio.wait_for(ws.recv(), 5))
        self.assertEqual(message["type"], "done")
        self.assertIn("/app/out.csv", message["final_message"])

    async def test_cancel_still_sends_done(self):
        async def handler(session):
            await session.cancelled.wait()
            return "stopped after cancel"

        await self._serve(handler)
        import websockets

        async with websockets.connect(
            f"ws://127.0.0.1:{self.port}", open_timeout=5
        ) as ws:
            await ws.send(
                json.dumps({
                    "type": "task",
                    "protocol": 1,
                    "instruction": "Write `/app/out.csv`.",
                    "workdir": "/app",
                    "limits": {"agent_timeout_sec": 60},
                    "mcp_servers": [],
                })
            )
            await asyncio.sleep(0.1)
            await ws.send(json.dumps({"type": "cancel", "reason": "timeout"}))
            message = json.loads(await asyncio.wait_for(ws.recv(), 5))
        self.assertEqual(message["type"], "done")
        self.assertIn("stopped after cancel", message["final_message"])


if __name__ == "__main__":
    unittest.main()
