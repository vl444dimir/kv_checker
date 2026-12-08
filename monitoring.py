"""A dated workbook per launch. Keep pending writes tied to their original workbook."""
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import json
import sqlite3
from zipfile import BadZipFile

import requests

from sources import KZ_TIME, identity, scan_source, source_supported
from tracker import exclusive, write_book


def database(folder):
    db = sqlite3.connect(folder / ".kv-monitor.sqlite3", timeout=8)
    db.execute("""CREATE TABLE IF NOT EXISTS outbox (
        book TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, found TEXT NOT NULL,
        PRIMARY KEY(book,id))""")
    return db


def published_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


class Monitor:
    def __init__(self, folder, started=None):
        self.started = started or datetime.now().astimezone()
        self.folder = Path(folder)
        stem = self.started.strftime("таблица_мониторинг_начало_%Y-%m-%d_%H-%M-%S")
        with exclusive(self.folder, ".kv-monitor.lock", wait=True):
            self.book = self.folder / (stem + ".xlsx")
            suffix = 1
            while self.book.exists():
                suffix += 1
                self.book = self.folder / f"{stem}_{suffix}.xlsx"
            write_book(self.book, [])
        self.ready = set()
        self.seen = set()
        self.recorded = set()
        self.found = 0
        self.waiting = 0

    def remember(self, db, flat, baseline):
        key = identity(flat.url)
        if not key or key in self.recorded:
            return False
        published = published_time(flat.published_at)
        if published is not None:
            if published < self.started or published > datetime.now().astimezone():
                return False
        elif baseline or key in self.seen or (flat.listed_on and flat.listed_on < self.started.astimezone(KZ_TIME).date().isoformat()):
            return False
        now = datetime.now().isoformat(timespec="seconds")
        with db:
            added = db.execute("INSERT OR IGNORE INTO outbox VALUES (?,?,?,?)",
                               (self.book.name, key, json.dumps(asdict(flat), ensure_ascii=False), now)).rowcount
        self.found += added
        self.waiting += added
        self.recorded.add(key)
        return bool(added)

    def deliver(self, db, notify, *, past=False):
        books = [self.book.name]
        if past:
            books += [r[0] for r in db.execute("SELECT DISTINCT book FROM outbox WHERE book<>?", (self.book.name,))]
        for name in books:
            rows = db.execute("SELECT id,data,found FROM outbox WHERE book=? ORDER BY found,id", (name,)).fetchall()
            if not rows:
                continue
            try:
                with exclusive(self.folder, ".kv-monitor.lock"):
                    write_book(self.folder / name, rows)
                    with db:
                        db.executemany("DELETE FROM outbox WHERE book=? AND id=?", ((name,row[0]) for row in rows))
            except PermissionError:
                notify("excel", f"Книга открыта или недоступна для записи · в очереди {len(rows)} · {name}")
                continue
            except (OSError, ValueError, RuntimeError, KeyError, BadZipFile) as exc:
                notify("excel", f"Не удалось записать {name}. {exc}")
                continue
            notify("log", f"Записано в {name} · {len(rows)}")
        self.waiting = db.execute("SELECT COUNT(*) FROM outbox WHERE book=?", (self.book.name,)).fetchone()[0]
        notify("counts", (self.found, self.waiting))
        notify("backlog", bool(db.execute("SELECT 1 FROM outbox LIMIT 1").fetchone()))

    def retry(self, notify):
        with closing(database(self.folder)) as db:
            self.deliver(db, notify, past=True)

    def cycle(self, filters, sources, notify, stop):
        filters.validate()
        failed = []
        with closing(database(self.folder)) as db:
            self.deliver(db, notify, past=True)
            for source in sources:
                if stop.is_set():
                    break
                if not source_supported(source, filters.city):
                    notify("log", f"{source} · нет каталога для города {filters.city}")
                    continue
                scope = (source, filters)
                baseline = scope not in self.ready
                notify("source", (source, baseline))
                def matched(flat):
                    if self.remember(db, flat, baseline):
                        notify("new_flat", flat)
                        notify("log", f"Новая квартира · {flat.source} · {flat.price:,} ₸".replace(",", " "))
                        if self.waiting == 1:
                            self.deliver(db, notify)
                def page_done(message):
                    notify("log", message)
                    if self.waiting:
                        self.deliver(db, notify)
                try:
                    count, _ = scan_source(source, filters, matched, page_done, newest=True,
                                           on_seen=lambda flat: self.seen.add(identity(flat.url)), stop=stop)
                except InterruptedError:
                    break
                except (requests.RequestException, ValueError, KeyError) as exc:
                    reason = str(exc)
                    if isinstance(exc, requests.HTTPError) and exc.response is not None:
                        reason = f"HTTP {exc.response.status_code}"
                    failed.append(source)
                    notify("log", f"{source} · проверка прервана · {reason}")
                    continue
                self.ready.add(scope)
                if baseline:
                    notify("log", f"{source} · исходная выдача запомнена · проверено карточек {count}")
            if self.waiting:
                self.deliver(db, notify)
        return failed
