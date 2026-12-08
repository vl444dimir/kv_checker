from contextlib import contextmanager, closing
from dataclasses import asdict
from copy import copy
from datetime import date, datetime
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

from openpyxl import load_workbook
from openpyxl.drawing.image import Image
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.workbook.properties import CalcProperties
from openpyxl.formula.translate import Translator
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation
import requests

from sources import KZ_TIME, Flat, identity, photo_link, scan_source, source_supported


ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
TEMPLATE = Path(__file__).resolve().parent / "assets" / "template.xlsx"
BOOK = ROOT / "Квартиры.xlsx"
SETTINGS = ROOT / "настройки.json"
FORMULAS = ("H", "W", "X")


@contextmanager
def exclusive(folder, lock_name=".kv-checker.lock", *, wait=False):
    import msvcrt
    with (folder / lock_name).open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("В этой папке уже идёт проверка. Дождитесь её окончания.") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def open_queue(folder):
    db = sqlite3.connect(folder / ".kv-checker.sqlite3")
    db.execute("CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, data TEXT NOT NULL, found TEXT NOT NULL)")
    db.commit()
    return db


def queue(db, flat):
    key = identity(flat.url)
    if not key:
        return
    with db:
        db.execute("""INSERT INTO pending VALUES (?,?,?)
                      ON CONFLICT(id) DO UPDATE SET data=excluded.data""",
                   (key, json.dumps(asdict(flat), ensure_ascii=False), datetime.now().isoformat(timespec="minutes")))


def atomic_save(wb, path, original):
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".xlsx", prefix=".kv-", delete=False) as handle:
        tmp = Path(handle.name)
    try:
        wb.save(tmp)
        if (path.parent / ("~$" + path.name)).exists():
            raise PermissionError("Книга открыта в Excel.")
        if stamp(path) != original:
            raise RuntimeError("Книга изменилась во время записи. Нажмите «Записать в Excel» ещё раз.")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def stamp(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


def init_sheet(sheet):
    sheet.freeze_panes = "B2"
    for col in "DJLMPQRSTUV":
        dv = DataValidation(type="list", formula1='"Да,Нет"', allow_blank=True, showErrorMessage=True)
        dv.errorTitle, dv.error = "Недопустимое значение", "Выберите Да или Нет."
        sheet.add_data_validation(dv)
        dv.add(f"{col}2:{col}1048576")


def write_row(sheet, row, item, found, formulas):
    fields = {"A": item.source + " · " + (str(item.rooms) + "-комн." if item.rooms else "Квартира"),
              "E": item.address or None, "G": item.price, "I": item.year, "J": item.brick,
              "K": item.area, "L": item.agent, "N": item.floors, "O": item.floor, "P": item.bath,
              "Y": item.rooms, "AA": item.city, "AB": datetime.fromisoformat(found)}
    for col, value in fields.items():
        cell = sheet[f"{col}{row}"]
        cell.value = value
        if isinstance(value, str):
            cell.data_type = "s"
    link = sheet[f"A{row}"]
    link.hyperlink = item.url
    link.font = Font(name="Calibri", color="056987", underline="single", size=11)
    for col in FORMULAS:
        dest = f"{col}{row}"
        sheet[dest] = Translator(formulas[col], origin=col + "2").translate_formula(dest)
    for col in "GH":
        sheet[f"{col}{row}"].number_format = "#,##0"
    sheet[f"AB{row}"].number_format = "dd.mm.yyyy hh:mm"
    sheet[f"E{row}"].alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[row].height = 31
    tint = PatternFill("solid", fgColor="EBF5F3")
    for col in ("W", "X"):
        sheet[f"{col}{row}"].fill = tint


def flush(db, path):
    pending = db.execute("SELECT id,data,found FROM pending ORDER BY found,id").fetchall()
    result = write_book(path, pending)
    with db:
        db.executemany("DELETE FROM pending WHERE id=?", ((k,) for k, _, _ in pending))
    return result


def source_datetime(*values):
    for raw in values:
        if not isinstance(raw, str):
            continue
        try:
            if len(raw) == 10:
                return date.fromisoformat(raw)
            moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if moment.tzinfo is not None:
                return moment.astimezone(KZ_TIME).replace(tzinfo=None)
            return moment.date()
        except ValueError:
            continue


def publication(flat):
    return source_datetime(flat.published_at, flat.publication_date)


def export_details(sheet, row, flat, image_data):
    published = publication(flat)
    cell = sheet[f"AC{row}"]
    if published is not None:
        cell.value = published
        cell.number_format = "dd.mm.yyyy hh:mm" if isinstance(published, datetime) else "dd.mm.yyyy"
    sheet[f"AD{row}"] = flat.views
    updated = source_datetime(flat.updated_at)
    if updated is not None:
        cell = sheet[f"AG{row}"]
        cell.value = updated
        cell.number_format = "dd.mm.yyyy hh:mm" if isinstance(updated, datetime) else "dd.mm.yyyy"
    if flat.listed_on and published is None:
        sheet[f"AF{row}"] = date.fromisoformat(flat.listed_on)
        sheet[f"AF{row}"].number_format = "dd.mm.yyyy"
    if image_data:
        image = Image(BytesIO(image_data))
        def point(x, y):
            return AnchorMarker(col=0, row=row-1, colOff=pixels_to_EMU(x), rowOff=pixels_to_EMU(y))
        image.anchor = TwoCellAnchor(editAs="twoCell", _from=point(4,2), to=point(84,54))
        sheet.add_image(image)
        sheet.row_dimensions[row].height = 43.5
        sheet[f"A{row}"].alignment = Alignment(horizontal="right", vertical="center", indent=1)
    if link := photo_link(flat.source, flat.url, flat.photo_url):
        cell = sheet[f"AE{row}"]
        cell.value = "Открыть фото"
        cell.hyperlink = link
        cell.font = copy(sheet[f"A{row}"].font)


def write_book(path, pending, *, compact=False, photos=None):
    original = stamp(path)
    if not pending and original:
        return 0, 0
    if (path.parent / ("~$" + path.name)).exists():
        raise PermissionError("Книга открыта в Excel.")
    wb = load_workbook(path if original else TEMPLATE)
    try:
        sheet = wb["Квартиры"]
        expected = {"A1":"Ссылка на объявление", "G1":"Цена в объявлении, ₸", "H1":"Цена за м², ₸",
                    "I1":"Год постройки", "K1":"Общая площадь, м²", "N1":"Этажность дома", "O1":"Этаж",
                    "W1":"Рейтинг", "X1":"Место", "Y1":"Комнат", "AA1":"Город", "AB1":"Найдено"}
        if any(sheet[addr].value != val for addr, val in expected.items()):
            raise ValueError("Столбцы книги отличаются от шаблона. Проверьте расположение заголовков.")
        if not original:
            init_sheet(sheet)
            if compact:
                sheet.column_dimensions["A"].width = 34
                for col, title, width in (("AC", "Дата создания / публикации", 25), ("AD", "Просмотры", 15),
                                          ("AE", "Фото", 16), ("AF", "Дата в выдаче", 19),
                                          ("AG", "Дата обновления", 23)):
                    cell = sheet[col+"1"]
                    cell.value = title
                    cell._style = copy(sheet["G1"]._style)
                    sheet.column_dimensions[col].width = width
                for col in ("B", "C", "D", "F", "J", "L", "M", "P", "Q", "R", "S", "T", "U", "V", "Y", "Z", "AA", "AB"):
                    sheet.column_dimensions[col].outlineLevel = 1
                    sheet.column_dimensions[col].hidden = True
                sheet.sheet_view.zoomScale = 85
        known = set()
        last = 1
        for cells in sheet.iter_rows(min_row=2, max_col=28):
            first = cells[0]
            url = first.hyperlink.target if first.hyperlink else first.value
            if isinstance(url, str):
                known.add(identity(url))
            if any(c.value is not None and c.data_type != "f" for c in cells):
                last = first.row
        with closing(load_workbook(TEMPLATE, read_only=True)) as template:
            formulas = {col: template["Квартиры"][col+"2"].value for col in FORMULAS}
        added = 0
        for key, payload, found in pending:
            if key in known:
                continue
            last += 1
            flat = Flat(**json.loads(payload))
            write_row(sheet, last, flat, found, formulas)
            if compact:
                export_details(sheet, last, flat, (photos or {}).get(key))
            known.add(key)
            added += 1
        if added or not original:
            if wb.calculation is None:
                wb.calculation = CalcProperties()
            wb.calculation.fullCalcOnLoad = True
            wb.calculation.calcMode = "auto"
            last_col = "AG" if compact else "AB"
            sheet.auto_filter.ref = f"A1:{last_col}{max(2,last)}"
            atomic_save(wb, path, original)
        return added, len(pending) - added
    finally:
        wb.close()


def run(filters, sources, progress, book=BOOK, export_only=False):
    filters.validate()
    with exclusive(book.parent), closing(open_queue(book.parent)) as db:
        if not export_only:
            for source in sources:
                if not source_supported(source, filters.city):
                    progress(f"{source} · нет каталога для города {filters.city}")
                    continue
                progress(f"{source} · проверка…")
                try:
                    n, m = scan_source(source, filters, lambda a: queue(db, a), progress)
                    progress(f"{source} · проверено {n}, подходит {m}")
                except (requests.RequestException, ValueError, KeyError) as exc:
                    reason = str(exc)
                    if isinstance(exc, requests.HTTPError):
                        code = exc.response.status_code
                        reason = f"сайт ограничил доступ (HTTP {code})" if code in (403, 423, 429) else f"HTTP {code}"
                    progress(f"{source} · поиск прерван: {reason}")
        try:
            added, duplicates = flush(db, book)
        except PermissionError:
            saved = db.execute("SELECT count(*) FROM pending").fetchone()[0]
            progress(f"Excel недоступен для записи. В очереди {saved}. Закройте книгу и нажмите «Записать в Excel».")
            return
        progress(f"Excel · добавлено {added}, уже было в книге {duplicates}.")
