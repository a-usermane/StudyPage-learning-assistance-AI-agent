"""Short-lived preview tickets; confirmation never fetches remote files again."""
import json
import secrets
from threading import Lock
import time

from backend.domain.models import StudyError


class PreviewTickets:
    def __init__(self, cache):
        self.cache = cache
        self.lock = Lock()
        self.tickets = {}
        self.cache.mkdir(parents=True, exist_ok=True)
        self._expire()

    def _expire(self):
        for path in self.cache.glob("*.json"):
            if path.stat().st_mtime < time.time() - 900:
                self.tickets.pop(path.stem, None)
                path.unlink(missing_ok=True)

    def _put(self, kind, payload):
        with self.lock:
            self._expire()
            if len(self.tickets) >= 16:
                raise StudyError("待处理的预览过多，请取消旧预览。")
            token = secrets.token_hex(24)
            path = self.cache / (token + ".json")
            path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
            self.tickets[token] = (kind, path)
            return token

    def _get(self, token, kind):
        with self.lock:
            self._expire()
            if token not in self.tickets or self.tickets[token][0] != kind:
                raise StudyError("预览已失效，请重新导入。", 409)
            return json.loads(self.tickets[token][1].read_text("utf-8"))

    def cancel(self, token):
        with self.lock:
            row = self.tickets.pop(token, None)
            if row:
                row[1].unlink(missing_ok=True)
        return {"ok": True}


class SkillImportService(PreviewTickets):
    def __init__(self, skills, cache, local, github):
        super().__init__(cache)
        self.skills, self.local, self.github = skills, local, github

    def preview(self, files, url, token, root):
        try:
            if files:
                item, ignored = self.local(files)
            else:
                listing = self._get(token, "tree") if token else self.github.discover(url)
                if not token and len(listing["roots"]) > 1:
                    return {"token": self._put("tree", listing), "choices": listing["roots"], "sha": listing["sha"]}
                item, ignored = self.github.read(listing, root if token else listing["roots"][0])
                if token:
                    self.cancel(token)
        except StudyError:
            raise
        except Exception:
            raise StudyError("导入失败，请检查文件或 GitHub 链接。") from None
        snapshot = self.skills.list()
        return {"token": self._put("skill", item), "version": snapshot["version"], "skill": item,
                "ignored": ignored, "conflict": any(s["id"] == item["id"] for s in snapshot["skills"])}

    def confirm(self, token, version, name):
        item = self._get(token, "skill")
        content = {k: item[k] for k in ("display_name", "description", "instructions")}
        content["references"] = {k: v for k, v in item["files"].items() if k != "SKILL.md"}
        result = self.skills.save(version, name, operation="create", mode="manual", content=content, origin=item["origin"])
        self.cancel(token)
        return result
