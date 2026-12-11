"""Course folder confirmation, synchronization and verified evidence snapshots."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PureWindowsPath
from threading import Lock
from time import monotonic

from backend.domain.models import Course, Document, StudyError, default_category, material_fingerprint, new_id, now


@dataclass(frozen=True)
class Access:
    versions: dict
    offline: bool = False
    synced_at: str = ""
    incomplete: bool = False

    @property
    def fingerprint(self):
        return material_fingerprint([{"id": key, "sha256": value} for key, value in self.versions.items()])

    @property
    def notice(self):
        if self.offline:
            return "正在使用上次同步的资料快照（" + self.synced_at + "），当前无法读取原件。"
        return "部分资料缺失、无法读取或尚未同步，本次只使用已验证的资料。" if self.incomplete else ""


class FolderService:
    def __init__(self, store, files, parser, limit):
        self.store, self.files, self.parser, self.limit = store, files, parser, limit
        self._guard = Lock()
        self._active = {}
        self._previews = {}

    def binding(self, course_id):
        return self.store.binding(course_id)

    def lease(self, course_id, *, writing=False):
        if course_id is None or not self.binding(course_id):
            return lambda: None
        with self._guard:
            n = self._active.get(course_id, 0)
            if n < 0 or (writing and n):
                raise StudyError("课程正在同步或生成，请等待完成或停止当前任务。", 409)
            self._active[course_id] = -1 if writing else n + 1
        closed = False
        def release():
            nonlocal closed
            with self._guard:
                if closed:
                    return
                closed = True
                n = self._active[course_id]
                if n <= 1:
                    self._active.pop(course_id)
                else:
                    self._active[course_id] = n - 1
        return release

    @contextmanager
    def hold(self, course_id, *, writing=False):
        release = self.lease(course_id, writing=writing)
        try:
            yield
        finally:
            release()

    def _online(self, binding):
        try:
            return self.files.root_identity(binding["root"]) == binding["identity"]
        except (OSError, StudyError):
            return False

    def status(self, course_id):
        binding = self.binding(course_id)
        if binding is None:
            return None
        return {"label": binding["label"], "online": self._online(binding), "synced_at": binding["synced_at"]}

    def preview(self, course_id=None, select=True):
        binding = self.binding(course_id) if course_id else None
        if course_id and not binding:
            raise StudyError("该课程不是文件夹课程。", 404)
        root = self.files.select() if select else binding["root"]
        if not root:
            return {"cancelled": True}
        try:
            identity = self.files.root_identity(root)
            if not select and identity != binding["identity"]:
                raise StudyError("课程目录已经替换，请重新绑定。", 409)
            owner = self.store.owner(identity)
            if owner and owner != course_id:
                if not course_id:
                    return {"existing_course_id": owner}
                raise StudyError("该文件夹已绑定其他课程。", 409)
            found = self.files.scan(root, identity)
        except OSError:
            raise StudyError("无法完整扫描目录，请检查磁盘连接和目录权限。", 409) from None
        indexed = self.store.entries(course_id) if course_id else {}
        candidates = {}
        seen = {path.casefold() for path in found}
        if len(seen) != len(found):
            raise StudyError('发现仅大小写不同的资料路径，请在资源管理器中区分后重试。', 409)
        for relative, stamp in sorted(found.items(), key=lambda pair: pair[0].casefold()):
            old = indexed.get(relative.casefold())
            if old and old["state"] == "hidden":
                continue
            candidates[new_id()] = (relative, stamp, old)
        label = PureWindowsPath(root).name[:100]
        token = new_id()
        with self._guard:
            deadline = monotonic()
            self._previews = {k: v for k, v in self._previews.items() if v[0] > deadline}
            if len(self._previews) >= 24:
                self._previews.pop(next(iter(self._previews)))
            self._previews[token] = (deadline + 600, course_id, root, identity, label, binding, candidates, indexed,
                                     seen)
        return {"token": token, "label": label, "existing": bool(binding),
                "rebind": bool(binding and select),
                "files": [{"id": key, "relative": rel, "known": bool(old), "size": stamp[1] if stamp else None}
                          for key, (rel, stamp, old) in candidates.items()],
                "missing": [old["relative"] for key, old in indexed.items() if key not in seen
                            and old["state"] not in {"hidden", "missing"}]}

    def cancel(self, token):
        with self._guard:
            self._previews.pop(token, None)

    def confirm(self, token, name, selected):
        with self._guard:
            preview = self._previews.pop(token, None)
        if not preview or preview[0] < monotonic():
            raise StudyError("目录预览已过期，请重新打开。", 409)
        _, course_id, root, identity, label, binding, candidates, indexed, seen = preview
        selected = set(selected)
        if not selected <= candidates.keys():
            raise StudyError("包含不在本次预览中的资料。", 403)
        create = course_id is None
        course = Course.create(name or label) if create else course_id
        actual_course = course.id if create else course_id
        failures, changes, statuses = [], [], {}
        with self.hold(course_id, writing=True):
            if binding and self.binding(course_id)["generation"] != binding["generation"]:
                raise StudyError("目录记录已变化，请重新打开预览。", 409)
            if not self._online({"root": root, "identity": identity}):
                raise StudyError("课程目录已移动或离线，未更改原有记录。", 409)
            for key, (relative, stamp, old) in candidates.items():
                if key not in selected and not old:
                    continue
                try:
                    if stamp is None:
                        raise StudyError("预览时无法读取文件，请检查权限或解除占用后重试。", 409)
                    raw = self.files.read(root, identity, relative, self.limit, stamp)
                    digest = sha256(raw).hexdigest()
                    filename = relative.rsplit("/", 1)[-1]
                    extension = PureWindowsPath(filename).suffix.lower()
                    if old and digest == old["sha256"]:
                        parsed = None
                    else:
                        parsed = self.parser.parse_bytes(raw, extension)
                    changes.append((old, relative, Document(old["id"] if old else new_id(), actual_course,
                        filename, extension, old["category"] if old else default_category(extension), len(raw), digest,
                        len(parsed.pages) if parsed else old["pages"], parsed.warning if parsed else old["warning"],
                        old["created_at"] if old else now()), parsed.pages if parsed else None))
                except (OSError, StudyError, ValueError) as error:
                    if old:
                        statuses[old["id"]] = "failed"
                    failures.append({"relative": relative, "detail": str(error) if isinstance(error, (StudyError, ValueError))
                                     else "文件已移走、正被占用或没有读取权限。"})
                except Exception:
                    if old:
                        statuses[old["id"]] = "failed"
                    failures.append({"relative": relative, "detail": "无法解析文件，请检查资料格式或是否损坏。"})
            if create and not changes:
                return {"course_id": None, "created": False, "indexed": 0, "failures": failures}
            if not self._online({"root": root, "identity": identity}):
                raise StudyError("同步期间目录断开，未更改原有记录。", 409)
            for key, old in indexed.items():
                if key not in seen and old["state"] != "hidden":
                    statuses[old["id"]] = "missing"
            self.store.apply(course=course, create=create, root=root, identity=identity, label=label,
                             generation=binding["generation"] if binding else None, changes=changes, statuses=statuses)
        return {"course_id": actual_course, "created": create, "indexed": sum(p is not None for _, _, _, p in changes),
                "unchanged": sum(p is None for _, _, _, p in changes), "failures": failures}

    def hide(self, course_id, document_id):
        if not self.binding(course_id):
            raise StudyError("仅可隐藏文件夹资料。", 404)
        with self.hold(course_id, writing=True):
            self.store.hide(course_id, document_id)

    def _verified(self, binding, entry):
        try:
            raw = self.files.read(binding["root"], binding["identity"], entry["relative"], self.limit)
        except (OSError, StudyError):
            raise StudyError("原件缺失、已变化或无法读取，请同步文件夹。", 409) from None
        if sha256(raw).hexdigest() != entry["sha256"]:
            raise StudyError("原件已变化，请同步后再阅读或选择文字。", 409)
        return raw

    def evidence(self, course_id, offline=False, strict=False, document_id=None, only_current=False):
        binding = self.binding(course_id)
        if binding is None:
            if offline:
                raise StudyError("该课程不支持离线资料快照。", 409)
            return None
        online = self._online(binding)
        entries = self.store.entries(course_id).values()
        active = [row for row in entries if row["state"] == "ready"]
        if not online:
            if not offline or strict:
                raise StudyError("课程文件夹离线。请恢复连接，或明确选择使用上次同步的快照。", 409)
            return Access({row["id"]: row["sha256"] for row in active}, True, binding["synced_at"])
        if offline:
            raise StudyError("课程文件夹已恢复连接，请退出离线快照模式。", 409)
        versions, incomplete = {}, any(row['state'] in {'failed', 'missing'} for row in entries)
        needs_sync = any(row['state'] == 'failed' for row in entries)
        if strict:
            try:
                found = self.files.scan(binding["root"], binding["identity"])
            except (OSError, StudyError):
                raise StudyError("无法核对课程资料，请先同步文件夹。", 409) from None
            # Unapproved files do not supply evidence. Known paths, including unavailable
            # ones, may not silently become eligible again until the next sync.
            found_keys = {key.casefold() for key in found}
            needs_sync |= any(row['state'] == 'missing' and row['path_key'] in found_keys for row in entries)
        for row in active:
            if only_current and row["id"] != document_id:
                continue
            try:
                self._verified(binding, row)
                versions[row["id"]] = row["sha256"]
            except StudyError:
                incomplete = needs_sync = True
        if not self._online(binding):
            raise StudyError("读取资料期间课程文件夹已断开，请重试。", 409)
        if strict and needs_sync:
            raise StudyError("部分资料已变化或无法读取，请先同步文件夹后再生成。", 409)
        if document_id and document_id not in versions:
            raise StudyError("当前资料不可用，请同步文件夹并重新选择来源。", 409)
        return Access(versions, incomplete=incomplete)

    def verify_versions(self, course_id, versions):
        binding = self.binding(course_id)
        entries = {row['id']: row for row in self.store.entries(course_id).values()}
        for document_id, revision in versions.items():
            row = entries.get(document_id)
            if not row or row['state'] != 'ready' or row['sha256'] != revision:
                raise StudyError('资料版本已变化，请同步后重试。', 409)
            self._verified(binding, row)

    def read_document(self, course_id, document, version, offline=False, original=False):
        binding = self.binding(course_id)
        if not binding or document.get("state") != "ready":
            raise StudyError("此文件夹资料不可用。", 404)
        if version != document["sha256"]:
            raise StudyError("资料版本已变化，请重新打开文件。", 409)
        if offline:
            if original or self._online(binding):
                raise StudyError("当前不能使用离线原件，请刷新课程状态。", 409)
            return None
        raw = self._verified(binding, document)
        return raw if original else None
