"""Records, the project lock, and the backup of a file while it is mutated."""
import json
import os
import shutil
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from testproof.errors import Refused
from testproof.project import digest, git

# Raise this when evidence is judged differently. Records made under other rules are not used.
RULES = 3

if os.name == "nt":
    import msvcrt

    def _try_lock(handle):
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def _try_lock(handle):
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def write_forward(path: Path, data: bytes) -> None:
    """Write the file and move its modification time at least one second forward.

    Build tools and interpreters compare modification times, some only by the
    whole second. With an unchanged or older time they keep running the previous
    version, and the result then belongs to the wrong code.
    """
    before = path.stat().st_mtime_ns
    path.write_bytes(data)
    moment = max(time.time_ns(), before + 1_000_000_000)
    os.utime(path, ns=(moment, moment))


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.dir = (root / git(root, "rev-parse", "--git-path", "testproof").decode("utf-8").strip()).resolve()
        self.backup = self.dir / "backup"

    @contextmanager
    def lock(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "lock").open("a+b") as handle:  # released by the system if the process dies
            try:
                _try_lock(handle)
            except OSError:
                raise Refused("another testproof is running in this project") from None
            yield

    def _path(self, group: str) -> Path:
        return self.dir / "groups" / (quote(group, safe="") + ".jsonl")

    def events(self, group: str) -> list[dict]:
        try:
            lines = self._path(group).read_text(encoding="utf-8").split("\n")  # not splitlines: it also splits inside texts
        except FileNotFoundError:
            return []
        events = [json.loads(line) for line in lines if line]
        return [e for e in events if e.get("rules") == RULES]

    def append(self, group: str, event: dict) -> None:
        path = self._path(group)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamped = {"rules": RULES, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **event}
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(stamped, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def interrupted(self) -> bool:
        return (self.backup / "meta.json").is_file()

    def refuse_if_interrupted(self) -> None:
        if self.interrupted():
            raise Refused("a mutation is in progress or was interrupted, so the source may be broken on purpose; "
                          "wait for it, or run 'testproof recover'")

    @contextmanager
    def mutated(self, path: str, original: bytes, changed: bytes):
        """Hold the changed content in the file; the original is on disk before the file is touched."""
        target = self.root / path
        shutil.rmtree(self.backup, ignore_errors=True)
        self.backup.mkdir(parents=True)
        meta = {"path": path, "original": digest(original), "changed": digest(changed)}
        for name, data in (("original", original), ("meta.tmp", json.dumps(meta).encode("utf-8"))):
            with (self.backup / name).open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        if not target.is_file() or target.read_bytes() != original:
            shutil.rmtree(self.backup, ignore_errors=True)
            raise Refused(f"{path} was changed while mutate was running; nothing was overwritten. "
                          "Run 'testproof green' and then mutate again", 1)
        os.replace(self.backup / "meta.tmp", self.backup / "meta.json")
        try:
            write_forward(target, changed)
            yield
        finally:
            self.restore()

    def restore(self) -> str | None:
        """Put the original back. Returns the restored path, or None when there is no backup."""
        if not self.interrupted():
            return None
        meta = json.loads((self.backup / "meta.json").read_text(encoding="utf-8"))
        target, original = self.root / meta["path"], (self.backup / "original").read_bytes()
        now = digest(target.read_bytes()) if target.is_file() else None
        if digest(original) != meta["original"] or now not in (meta["original"], meta["changed"]):
            raise Refused(f"{meta['path']} was edited after the mutation, so it is left as it is; "
                          f"the original is in {self.backup / 'original'}. Merge it by hand, then delete {self.backup}", 1)
        write_forward(target, original)
        if digest(target.read_bytes()) != meta["original"]:
            raise Refused(f"{meta['path']} could not be restored; the original is in {self.backup / 'original'}")
        (self.backup / "meta.json").unlink()
        shutil.rmtree(self.backup, ignore_errors=True)
        return meta["path"]
