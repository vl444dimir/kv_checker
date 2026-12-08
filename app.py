import argparse
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

from bs4 import BeautifulSoup
from desktop import Window, INTERVALS, DEFAULT_INTERVAL
from sources import Filters, SOURCES, saved_olx
from tracker import BOOK, ROOT, SETTINGS, exclusive, flush, open_queue, queue, run


def settings():
    defaults = {"filters": asdict(Filters()), "sources": list(SOURCES), "interval": DEFAULT_INTERVAL,
                "notifications": True}
    if SETTINGS.exists():
        data = json.loads(SETTINGS.read_text("utf-8"))
        defaults.update(data)
        Filters(**defaults["filters"]).validate()
        if defaults["interval"] == 0:
            defaults["interval"] = DEFAULT_INTERVAL
        if not set(defaults["sources"]) <= set(SOURCES) or defaults["interval"] not in INTERVALS:
            raise ValueError("Некорректные источники или интервал.")
    return defaults


def save_settings(data):
    tmp = SETTINGS.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS)
    finally:
        tmp.unlink(missing_ok=True)


def import_pages(paths, f, log):
    with exclusive(BOOK.parent), closing(open_queue(BOOK.parent)) as db:
        for path in paths:
            try:
                soup = BeautifulSoup(Path(path).read_bytes(), "html.parser")
                flat = saved_olx(soup, f)
                if flat.matches(f):
                    queue(db, flat)
                    log("OLX.kz · подходит: " + flat.url)
                else:
                    log("OLX.kz · пропущено: характеристики не подтверждают все фильтры.")
            except (OSError, ValueError) as exc:
                log(str(exc))
        try:
            n, d = flush(db, BOOK)
            log(f"Excel · добавлено {n}, уже было в книге {d}.")
        except PermissionError:
            log("Книга занята. Закройте её и нажмите «Записать в Excel».")


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--once",action="store_true",help="Один проход с сохранёнными настройками")
    args.add_argument("--flush",action="store_true",help="Только запись очереди в Excel")
    opts=args.parse_args()
    if opts.once or opts.flush:
        data=settings()
        def record(msg):
            with (ROOT/"проверка.log").open("a",encoding="utf8") as log:
                log.write(datetime.now().isoformat(timespec="seconds")+" "+msg+"\n")
        run(Filters(**data["filters"]),data["sources"],record,export_only=opts.flush)
    else:
        root=tk.Tk()
        try:
            Window(root, settings(), save_settings, import_pages)
        except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
            messagebox.showerror("Поиск квартир","Не удалось начать мониторинг. "+str(exc))
            root.destroy()
        else:
            root.mainloop()
