"""One owned loopback server per desktop instance."""
import asyncio
import json
import logging
import socket
import threading
import time
import urllib.request

import uvicorn


class DesktopServer:
    def __init__(self, app, port=8011):
        self.app = app
        self.sock = socket.socket()
        try:
            self.sock.bind(("127.0.0.1", port))
        except OSError as exc:
            self.sock.close()
            raise RuntimeError(f"本机端口 {port} 已被占用，请关闭占用该端口的程序。") from exc
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.pending = 0
        self.server = uvicorn.Server(uvicorn.Config(self.dispatch, interface="asgi3",
            log_config=None, access_log=False, lifespan="on", ws="none"))
        self.thread = threading.Thread(target=self._serve, name="StudyPage HTTP")

    async def dispatch(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if self.server.should_exit:
            await send({"type": "http.response.start", "status": 503, "headers": []})
            return await send({"type": "http.response.body", "body": b""})
        writing = scope["method"] not in ("GET", "HEAD", "OPTIONS")
        self.pending += int(writing)
        try:
            await self.app(scope, receive, send)
        finally:
            self.pending -= int(writing)

    def _serve(self):
        async def serve():
            self.loop = asyncio.get_running_loop()
            await self.server.serve(sockets=[self.sock])
        asyncio.run(serve())

    def start(self):
        self.thread.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 45
        while self.thread.is_alive() and time.monotonic() < deadline:
            if self.server.started:
                try:
                    with opener.open(self.url + "/api/health", timeout=1) as response:
                        if json.load(response).get("app") == "study-local":
                            return
                except OSError:
                    pass
            time.sleep(.1)
        raise RuntimeError("本地服务未能启动，请检查桌面日志。")

    def busy(self):
        state = self.app.state
        return bool(self.pending or state.learning.active_count or state.overview.active
                    or (state.study_plan and state.study_plan.active))

    def stop(self):
        async def shutdown():
            self.server.should_exit = True
            if self.server.started:
                await self.app.state.learning.close()
        if self.thread.is_alive():
            try:
                asyncio.run_coroutine_threadsafe(shutdown(), self.loop).result(timeout=10)
            except Exception:
                logging.exception("Desktop shutdown")
                self.server.should_exit = True
            self.thread.join()
        self.sock.close()
