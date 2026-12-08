"""Read user-saved Krisha sale catalogues without opening the website."""
from datetime import datetime
from email import policy
from email.parser import BytesParser
from pathlib import Path
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from sources import KZ_TIME, catalog, clean, krisha


def read_krisha_page(path, filters):
    path = Path(path)
    origin = None
    saved_day = datetime.fromtimestamp(path.stat().st_mtime, KZ_TIME).date()
    with path.open("rb") as stream:
        if path.suffix.lower() in (".mht", ".mhtml"):
            archive = BytesParser(policy=policy.default).parse(stream)
            document = archive.get_body(preferencelist=("html",))
            if document is None or document.get_content_type() != "text/html":
                raise ValueError("В архиве нет страницы HTML.")
            origin = document.get("Content-Location") or archive.get("Snapshot-Content-Location")
            timestamp = getattr(archive.get("Date"), "datetime", None)
            if timestamp and timestamp.tzinfo:
                saved_day = timestamp.astimezone(KZ_TIME).date()
            html = document.get_payload(decode=True)
        else:
            html = stream.read()
    soup = BeautifulSoup(html, "html.parser")
    canonical = soup.select_one('link[rel~="canonical"][href], meta[property="og:url"][content]')
    if canonical:
        origin = canonical.get("href") or canonical.get("content")
    if not origin:
        # Edge and Chrome include this comment when saving a page as HTML.
        match = re.search(rb"<!--\s*saved from url=\(\d+\)(https?://[^\s<>]+)\s*-->", html[:4096], re.I)
        if match:
            origin = match[1].decode("ascii", errors="replace")
    expected, _ = catalog("Krisha.kz", filters, 1)
    location = urlsplit(origin or "")
    if (location.scheme not in ("https", "http") or location.hostname not in ("krisha.kz", "www.krisha.kz")
            or location.path.rstrip("/") != urlsplit(expected).path.rstrip("/")):
        raise ValueError(f"Нужна страница продажи квартир в городе {filters.city}, сохранённая с Krisha.kz.")
    flats, count = krisha(soup, filters, expected, snapshot_day=saved_day)
    if not count and not re.search(r"ничего не найдено|не нашли объявлений|найдено\s+0 объявлений",
                                   clean(soup.get_text(" ", strip=True)), re.I):
        raise ValueError("Карточки квартир отсутствуют. Сохраните страницу, когда на ней видны объявления.")
    return flats, count
