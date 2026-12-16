"""Small encrypted SQLite snapshots. Plaintext is only opened in memory."""
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet
from filelock import FileLock


KEY = Path.home() / ".warframebot" / "storage.key"
HEADER = b"Gribochelik-v1\n"


def cipher(existing):
    if not KEY.exists():
        if existing:
            raise RuntimeError("Восстановите ключ базы из резервной копии.")
        KEY.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(os.open(KEY, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(Fernet.generate_key())
            f.flush()
            os.fsync(f.fileno())
    return Fernet(KEY.read_bytes())


def save(path, box, data):
    payload = HEADER + box.encrypt(data)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as f:
        temp = Path(f.name)
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    try:
        if box.decrypt(temp.read_bytes()[len(HEADER):]) != data:
            raise RuntimeError("Ошибка проверки зашифрованной базы")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def execute(path, query, args=()):
    with FileLock(str(path) + ".lock", timeout=3), closing(sqlite3.connect(":memory:")) as db:
        raw = path.read_bytes() if path.exists() else b""
        legacy = raw.startswith(b"SQLite format 3\0")
        if path.exists() and not legacy and not raw.startswith(HEADER):
            raise RuntimeError("Неизвестный формат базы. Файл оставлен без изменений.")
        box = cipher(raw.startswith(HEADER))
        if legacy:
            if any(Path(str(path) + ext).exists() for ext in ("-wal", "-journal", "-shm")):
                raise RuntimeError("Перед переносом закройте прежнюю SQLite-базу.")
            db.deserialize(raw)
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("Ошибка целостности SQLite")
        elif raw:
            db.deserialize(box.decrypt(raw[len(HEADER):]))
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA secure_delete=ON")
        with db:
            result = db.execute(query, args).fetchall()
        if legacy or not query.lstrip().upper().startswith("SELECT"):
            save(path, box, db.serialize())
        return result
