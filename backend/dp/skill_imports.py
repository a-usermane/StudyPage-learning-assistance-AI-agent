"""Read Markdown only, never extract archives or follow user-supplied URLs."""
import base64
import json
from io import BytesIO
import re
import stat
from urllib.parse import quote, unquote, urlsplit
from zipfile import ZipFile, BadZipFile

import httpx

from backend.domain.models import StudyError
from backend.domain.skills import safe_path
from .extensions import parse_skill

LIMIT = 1024 * 1024


def collect(entries, origin):
    files, ignored, seen = {}, [], set()
    total = 0
    for path, size, read in entries:
        safe_path(path)
        if path.casefold() in seen or len(seen) >= 512:
            raise StudyError("存在重复文件或文件数量超过 512。")
        seen.add(path.casefold())
        if not path.lower().endswith(".md"):
            ignored.append(path)
            continue
        total += size
        if len(files) >= 32 or total > LIMIT:
            raise StudyError("最多允许 32 个 Markdown 文件，合计 1 MB。")
        data = read()
        if len(data) != size:
            raise StudyError("文件长度与清单不符。")
        try:
            files[path] = data.decode("utf-8-sig")
        except UnicodeError:
            raise StudyError("Markdown 文件必须使用 UTF-8 编码。") from None
    roots = [p[:-8] for p in files if p.split("/")[-1] == "SKILL.md"]
    if len(roots) != 1:
        raise StudyError("请提供只包含一个 SKILL.md 的文件或目录。")
    prefix = roots[0]
    ignored.extend(p for p in files if not p.startswith(prefix))
    item = parse_skill({k[len(prefix):]: v for k, v in files.items() if k.startswith(prefix)}, origin)
    return item, ignored


def archive_entries(package):
    entries = package.infolist()
    if len(entries) > 512 or sum(e.file_size for e in entries) > 10 * LIMIT:
        raise StudyError("压缩包文件过多或解压后过大。")
    for e in entries:
        safe_path(e.orig_filename.removesuffix("/"))
        kind = stat.S_IFMT(e.external_attr >> 16)
        if (kind not in (0, stat.S_IFREG, stat.S_IFDIR) or e.flag_bits & 1
                or e.file_size > max(e.compress_size * 200, 65536)):
            raise StudyError("不接受链接、加密或异常压缩文件。")
        if not e.is_dir():
            yield e.filename, e.file_size, lambda: package.read(e)


def local_import(files):
    if len(files) == 1 and files[0][0].lower().endswith(".zip"):
        try:
            with ZipFile(BytesIO(files[0][1])) as package:
                return collect(archive_entries(package), "local")
        except (BadZipFile, RuntimeError, OSError, ValueError, EOFError, NotImplementedError):
            raise StudyError("ZIP 文件损坏或不支持该压缩格式。") from None
    return collect(((path, len(data), lambda: data) for path, data in files), "local")


class GitHubReader:
    def get(self, path, limit=2 * LIMIT):
        try:
            with httpx.stream("GET", "https://api.github.com/repos/" + path, timeout=12,
                              follow_redirects=False, trust_env=False) as response:
                if response.status_code in (404, 422):
                    return None
                response.raise_for_status()
                body = bytearray()
                for chunk in response.iter_bytes(65536):
                    if len(body) + len(chunk) > limit:
                        raise StudyError("GitHub 返回内容过大，请改为本地导入。")
                    body.extend(chunk)
                return json.loads(body)
        except (httpx.HTTPError, ValueError):
            raise StudyError("无法读取 GitHub，请检查网络、公开访问权限或 API 频率限制。") from None

    def discover(self, url, *, package=False):
        parsed = urlsplit(url)
        parts = unquote(parsed.path).strip("/").split("/")
        if (parsed.scheme != "https" or parsed.netloc != "github.com" or len(parts) < 2
                or any(not re.fullmatch(r"[a-zA-Z0-9_.-]+", s) or s in (".", "..") for s in parts[:2])
                or (len(parts) > 2 and (parts[2] not in ("tree", "blob") or len(parts) < 4))):
            raise StudyError("请输入公开 GitHub 仓库、目录或 SKILL.md 的 HTTPS 链接。")
        repo = "/".join(parts[:2]).removesuffix(".git")
        if repo.split("/")[-1] in ("", ".", ".."):
            raise StudyError("GitHub 仓库名称无效。")
        tail = parts[3:] or ["HEAD"]
        if parts[2:3] == ["blob"]:
            if tail[-1] not in (("plugin.yaml", "SKILL.md") if package else ("SKILL.md",)):
                raise StudyError("文件链接必须指向受支持的清单。")
            tail.pop()
        if not tail or any(p in ("", ".", "..") for p in tail):
            raise StudyError("GitHub 地址无效。")
        commit = None
        for end in range(1, min(len(tail), 6) + 1):
            commit = self.get(repo + "/commits/" + quote("/".join(tail[:end]), safe=""))
            if commit:
                break
        if not commit:
            raise StudyError("未找到公开仓库或指定版本。")
        sha = commit["sha"]
        tree = self.get(repo + "/git/trees/" + sha + "?recursive=1", 12 * LIMIT)
        if not tree or tree.get("truncated"):
            raise StudyError("GitHub 文件清单不完整，请使用本地导入。")
        prefix = "/".join(tail[end:])
        rows = [r for r in tree["tree"] if r["type"] != "tree"]
        if package:
            return repo, sha, prefix + "/" if prefix else "", rows
        roots = [r["path"][:-8] for r in rows if r["path"].split("/")[-1] == "SKILL.md"
                 and (not prefix or r["path"].startswith(prefix + "/"))]
        if prefix and prefix + "/" in roots:
            choices = [prefix + "/"]
        else:
            choices = roots
        if not roots:
            raise StudyError("没有找到 SKILL.md。")
        return {"repo": repo, "sha": sha, "roots": choices, "all_roots": roots, "rows": rows}

    def read(self, listing, root):
        if root not in listing["roots"]:
            raise StudyError("请选择清单中的 Skill。")
        repo = listing["repo"]

        def entries():
            nested = tuple(p for p in listing["all_roots"] if p != root and p.startswith(root))
            for row in listing["rows"]:
                path = row["path"]
                if not path.startswith(root) or path.startswith(nested):
                    continue
                if row["mode"] not in ("100644", "100755"):
                    raise StudyError("GitHub Skill 不支持链接或子模块。")

                def read():
                    blob = self.get(repo + "/git/blobs/" + row["sha"])
                    if not blob or blob.get("encoding") != "base64":
                        raise StudyError("无法读取 Markdown 文件。")
                    return base64.b64decode(blob["content"])
                yield path[len(root):], row["size"], read
        return collect(entries(), f"github:{repo}@{listing['sha']}:{root}")
