"""Local grants bind the reviewed transport and executable identity, never a display label."""

import asyncio
import base64
import ctypes
from ctypes import wintypes
import hashlib
import ipaddress
import os
from pathlib import Path
import shutil
import socket
from urllib.parse import urlsplit
import httpx

from backend.domain.models import StudyError
from backend.domain.plugins import require
from backend.domain.skills import digest


def crypt(value, decrypt=False):
    """Windows DPAPI current-user scope, no cleartext fallback."""
    if os.name != "nt":
        raise StudyError("本机缺少 Windows DPAPI，无法保存或使用 Bearer 凭据。")

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    raw = base64.b64decode(value) if decrypt else value.encode()
    buf = ctypes.create_string_buffer(raw)
    src, dst = Blob(len(raw), ctypes.addressof(buf)), Blob()
    api = ctypes.windll.crypt32
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise StudyError("本机凭据保护失败，请重新设置。")
    try:
        out = ctypes.string_at(dst.data, dst.size)
        return out.decode() if decrypt else base64.b64encode(out).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.data))


def local_file(value):
    path = Path(value)
    require(
        path.is_absolute() and not value.startswith(("\\\\", "//")) and "{local-path}" not in value,
        "请选择本机上已安装的程序或脚本的绝对路径。",
    )
    if os.name == "nt":
        require(ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 3, "仅允许本地固定磁盘。")
    path = path.resolve(strict=True)
    require(path.is_file() and not str(path).startswith(("\\\\", "//")), "程序或脚本不可用。")
    with path.open("rb") as f:
        return str(path), hashlib.file_digest(f, "sha256").hexdigest()


def inspect_server(s):
    review = {
        k: s[k]
        for k in ("plugin", "local_name", "transport", "command", "args", "url", "auth", "tools")
        if k in s
    }
    if s["transport"] == "stdio":
        try:
            cmd = s["command"]
            require(not cmd.startswith(("\\\\", "//")) and "{local-path}" not in cmd, "请先配置本机程序。")
            if not Path(cmd).is_absolute():
                require("/" not in cmd and "\\" not in cmd and ":" not in cmd, "请填写程序名或绝对路径。")
                cmd = shutil.which(cmd) or ""
            program, file_hash = local_file(cmd)
            stem = Path(program).stem.lower()
            require(
                (os.name != "nt" or Path(program).suffix.lower() == ".exe")
                and stem
                not in {
                    "cmd",
                    "powershell",
                    "pwsh",
                    "sh",
                    "bash",
                    "zsh",
                    "wsl",
                    "wscript",
                    "cscript",
                    "mshta",
                    "rundll32",
                    "regsvr32",
                    "msiexec",
                    "curl",
                    "wget",
                    "npx",
                    "npm",
                    "pnpm",
                    "pip",
                    "pip3",
                    "uv",
                    "uvx",
                    "deno",
                    "bun",
                    "py",
                },
                "不支持命令解释器、下载器或自动安装命令。",
            )
            args = list(s["args"])
            require(
                not any(
                    a.lower() in ("-c", "-e", "-m", "--eval", "--command", "-command", "-encodedcommand")
                    or "{local-path}" in a
                    for a in args
                ),
                "禁止内联命令，请配置本机入口。",
            )
            if stem.startswith(("python", "node", "ruby", "perl")):
                require(
                    args and Path(args[0]).suffix.lower() in (".py", ".js", ".mjs", ".cjs", ".rb", ".pl"),
                    "解释器需以已安装的本地入口文件作为第一个参数。",
                )
            files = {}
            for i, arg in enumerate(args):
                if Path(arg).suffix.lower() in (".py", ".js", ".mjs", ".cjs", ".rb", ".pl", ".jar", ".dll"):
                    args[i], files[str(i)] = local_file(arg)
            review.update(resolved=program, resolved_args=args, program_hash=file_hash, entry_hashes=files)
        except (OSError, ValueError):
            raise StudyError("未找到本机程序或入口文件，请编辑服务配置。") from None
    return review


def protect(name, server, prefs):
    grant = prefs.get("permissions", {}).get(name, {})
    identity = digest(server)
    # Do not resolve or inspect any imported paths until local review is requested.
    valid = identity == grant.get("identity")
    token = prefs.get("credentials", {}).get(name, {})
    server.update(
        identity=identity,
        authorized=valid,
        enabled=valid,
        credential=token.get("cipher") if token.get("identity") == identity else None,
        approved=grant.get("tools", []) if valid else [],
        review_hash=grant.get("fingerprint") if valid else None,
    )
    if server.get("auth") == "bearer" and not server["credential"]:
        server["enabled"] = False


def verified(server):
    require(server.get("authorized") and server["enabled"], "该服务尚未授权或已停用。")
    review = inspect_server(server)
    require(digest(review) == server["review_hash"], "程序或入口已变化，请重新授权。")
    return review


class PublicTransport(httpx.AsyncBaseTransport):
    """Pin the validated public IP for the request; retain the origin hostname for TLS."""

    def __init__(self, url):
        self.target = httpx.URL(url)
        self.inner = httpx.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request):
        require(request.url == self.target, "禁止访问其他地址。")
        infos = await asyncio.get_running_loop().getaddrinfo(
            request.url.host, request.url.port or 443, type=socket.SOCK_STREAM
        )
        addresses = [ipaddress.ip_address(i[4][0]) for i in infos]
        require(
            addresses and all(a.is_global and not a.is_multicast and not a.is_reserved for a in addresses),
            "远程服务仅允许公网 HTTPS 地址。",
        )
        request.extensions["sni_hostname"] = request.url.host
        request.url = request.url.copy_with(host=str(addresses[0]))
        response = await self.inner.handle_async_request(request)
        if 300 <= response.status_code < 400:
            await response.aclose()
            raise StudyError("远程服务不允许重定向。")
        return response

    async def aclose(self):
        await self.inner.aclose()


def http_factory(server):
    def factory(headers=None, timeout=None, auth=None):
        headers = dict(headers or {})
        if server.get("auth") == "bearer":
            headers["Authorization"] = "Bearer " + crypt(server["credential"], True)
        return httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            transport=PublicTransport(server["url"]),
        )

    return factory
