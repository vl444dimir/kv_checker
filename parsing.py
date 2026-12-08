"""Collect one search into its own Excel workbook."""
from dataclasses import asdict, dataclass
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path

import requests

from krisha_import import read_krisha_page
from sources import KZ_TIME, SOURCES, identity, scan_source, source_supported
from thumbnails import Thumbnails
from tracker import exclusive, publication, write_book
from listing_details import enrich


@dataclass
class SearchResult:
    book: Path | None
    found: int
    failed: list[str]
    stopped: bool
    photos: int = 0
    dated: int = 0
    counted: int = 0
    undated: int = 0


def is_recent_publication(published, as_of):
    """Compare Kazakhstan-local dates at the precision supplied by the site."""
    if isinstance(published, datetime):
        return as_of - timedelta(days=3) <= published <= as_of
    # Without a time, the third prior date can include offers older than 72 hours.
    today = as_of.date()
    return published is not None and today - timedelta(days=2) <= published <= today


def collect(folder, filters, sites, progress, stop, *, include_photos=True, only_new=False, krisha_files=()):
    filters.validate()
    if not sites or not set(sites) <= set(SOURCES):
        raise ValueError("Выберите площадки для поиска.")
    with closing(Thumbnails(include_photos, stop)) as photos:
        return _collect(Path(folder), filters, sites, progress, stop, photos, only_new, krisha_files)


def _collect(folder, filters, sites, progress, stop, photos, only_new, krisha_files):
    started = datetime.now().astimezone()
    as_of = started.astimezone(KZ_TIME).replace(tzinfo=None)
    matches = {}
    failed = []
    completed = 0

    def remember(flat):
        key = identity(flat.url)
        if key and key not in matches:
            published = publication(flat) if only_new else None
            if only_new and published is not None and not is_recent_publication(published, as_of):
                return
            matches[key] = (flat, datetime.now().isoformat(timespec="seconds"))
            if not only_new or published is not None:
                photos.add(key, flat)

    for site in dict.fromkeys(sites):
        if stop.is_set():
            break
        if site == "Krisha.kz" and krisha_files:
            read_count = checked = 0
            errors = []
            for path in dict.fromkeys(map(Path, krisha_files)):
                if stop.is_set():
                    break
                progress(site, f"Читаю файл {path.name}")
                try:
                    flats, count = read_krisha_page(path, filters)
                except (ValueError, OSError) as exc:
                    errors.append(f"{path.name} — {exc}")
                    continue
                read_count += 1
                checked += count
                for flat in flats:
                    if flat.matches(filters):
                        remember(flat)
            completed += int(read_count > 0)
            status = f"Прочитано файлов {read_count} · карточек {checked}"
            if errors:
                failed.append(site)
                status += f" · ошибок {len(errors)}\n{errors[0]}"
            progress(site, status)
            continue
        if not source_supported(site, filters.city):
            progress(site, f"Нет каталога для города {filters.city}")
            continue
        progress(site, "Открываю каталог…")
        try:
            checked, found = scan_source(site, filters, remember, lambda msg: progress(site, msg),
                                         newest=True, stop=stop, listing_stats=True)
        except InterruptedError:
            break
        except (requests.RequestException, ValueError, KeyError) as exc:
            failed.append(site)
            reason = (f"HTTP {exc.response.status_code}" if isinstance(exc, requests.HTTPError)
                      and exc.response is not None else str(exc))
            if site == "Krisha.kz" and reason == "HTTP 403":
                reason = "HTTP 403. В форме поиска можно выбрать сохранённую страницу Крыши."
            progress(site, "Проверка прервана · " + reason)
        else:
            completed += 1
            matches_label = "по фильтрам квартиры" if only_new else "подходит"
            progress(site, f"Проверено {checked} · {matches_label} {found}")

    def update(flat):
        key = identity(flat.url)
        previous, found = matches[key]
        matches[key] = (flat, found)
        if only_new and publication(previous) is None and is_recent_publication(publication(flat), as_of):
            photos.add(key, flat)

    enrich((flat for flat, _ in matches.values()), update, progress, stop)
    undated = 0
    if only_new:
        undated = sum(publication(flat) is None for flat, _ in matches.values())
        matches = {key: entry for key, entry in matches.items() if is_recent_publication(publication(entry[0]), as_of)}
    images = photos.finish()
    if only_new:
        images = {key: image for key, image in images.items() if key in matches}
    stopped = stop.is_set()
    if not matches and (stopped or not completed):
        return SearchResult(None, 0, failed, stopped)
    stem = started.strftime("Парсинг_квартир_%Y-%m-%d_%H-%M-%S")
    if only_new:
        stem += "_за_3_дня"
    if failed or stopped:
        stem += "_частично"
    with exclusive(folder, ".kv-parsing.lock", wait=True):
        book = folder / (stem + ".xlsx")
        suffix = 1
        while book.exists():
            suffix += 1
            book = folder / f"{stem}_{suffix}.xlsx"
        rows = [(key, json.dumps(asdict(flat), ensure_ascii=False), found)
                for key, (flat, found) in matches.items()]
        count, _ = write_book(book, rows, compact=True, photos=images)
    dated = sum(publication(flat) is not None for flat, _ in matches.values())
    counted = sum(flat.views is not None for flat, _ in matches.values())
    return SearchResult(book, count, failed, stopped, len(images), dated, counted, undated)
