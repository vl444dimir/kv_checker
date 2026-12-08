"""Public apartment sale catalogues. A missing active filter value never matches."""
from dataclasses import dataclass, replace
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import math
import re
import time
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, SoupStrainer
import requests
from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout, sync_playwright


# Each portal uses its own city directory; None means the portal has no catalogue for that city.
CITIES = {
    "Абай": ("karagandinskaja-oblast-abaj", None, "abay_4197", "abaj", "Абае"),
    "Акколь": ("akkol", None, "akkol_431", None, None),
    "Аксай": ("aksaj", None, "aksay_3843", None, None),
    "Аксу": ("aksu", "aksu", "aksu_5689", None, None),
    "Актау": ("aktau", "aktau", "aktau_5633", "aktau", "Актау"),
    "Актобе": ("aktobe", "aktobe", "aktobe", "aktobe", "Актобе"),
    "Алатау": ("zhetygen", None, "zhetigen", None, None),
    "Алга": ("alga", None, "alga", None, None),
    "Алматы": ("almaty", "almaty", "alma-ata", "almaty", "Алматы"),
    "Алтай": ("altai", None, "zyryanovsk", None, None),
    "Аральск": ("aralsk", None, "aralsk", None, None),
    "Аркалык": ("arkalyk", None, "arkalyk", None, None),
    "Арысь": ("arys", None, "arys", None, None),
    "Астана": ("astana", "astana", "astana", "astana", "Астане"),
    "Атбасар": ("atbasar", None, "atbasar", None, None),
    "Атырау": ("atyrau", "atyrau", "atyrau", "atyrau", "Атырау"),
    "Аягоз": ("ajagoz", None, "ayagoz", None, None),
    "Байконур": ("bajkonur", None, "baykonur", None, None),
    "Балхаш": ("balhash", None, "balhash", "balhash", "Балхаше"),
    "Боралдай": ("boroldaj-burundaj", None, "boralday", None, None),
    "Булаево": ("bulaevo", None, "bulaevo", None, None),
    "Державинск": ("derzhavinsk", None, "derjavinsk", None, None),
    "Ерейментау": ("erejmentau", None, "ereymentau", None, None),
    "Есик": ("esik", None, "esik", None, None),
    "Есиль": ("esil", None, "esil", None, None),
    "Жанаозен": ("zhanaozen", None, "janaozen", None, None),
    "Жанатас": ("zhanatas", None, "janatas", None, None),
    "Жаркент": ("zharkent", None, "zharkent", None, None),
    "Жезказган": ("zhezkazgan", None, "jezkazgan", "zhezkazgan", "Жезказгане"),
    "Жетысай": ("zhetysaj", None, "jetysay", None, None),
    "Житикара": ("zhitikara", None, "zhitikara_4899", None, None),
    "Зайсан": ("zajsan", None, "zaysan", None, None),
    "Казалинск": ("kazalinsk", None, "kazalinsk", None, None),
    "Кандыагаш": ("kandyagash", None, "kandyagash", None, None),
    "Караганда": ("karaganda", None, "karaganda", "karaganda", "Караганде"),
    "Каражал": ("karazhal", None, "karajal", None, None),
    "Каратау": ("karatau", None, "karatau", None, None),
    "Каркаралинск": ("karkaralinsk", None, "karkaralinsk", None, None),
    "Каскелен": ("kaskelen", None, "kaskelen", None, None),
    "Кентау": ("kentau", None, "kentau_7139", None, None),
    "Кокшетау": ("kokshetau", "kokshetau", "kokshetau", "kokshetau", "Кокшетау"),
    "Конаев": ("konaev", None, "kapshagay_1485", None, None),
    "Костанай": ("kostanaj", "kostanay", "kostanay", "kostanay", "Костанае"),
    "Косшы": ("kosshy", None, "kosshy", None, None),
    "Кульсары": ("kulsary", None, "kulsary", None, None),
    "Курчатов": ("kurchatov", None, "kurchatov", None, None),
    "Кызылорда": ("kyzylorda", None, "kyzylorda", None, None),
    "Ленгер": ("lenger", None, "lenger", None, None),
    "Лисаковск": ("lisakovsk", None, "lisakovsk", None, None),
    "Макинск": ("makinsk", None, "makinsk", None, None),
    "Мамлютка": ("mamljutka", None, "mamlyutka", None, None),
    "Павлодар": ("pavlodar", "pavlodar", "pavlodar", "pavlodar", "Павлодаре"),
    "Петропавловск": ("petropavlovsk", "petropavlovsk", "petropavlovsk", "petropavlovsk", "Петропавловске"),
    "Приозёрск": ("priozjorsk", None, "priozersk", None, None),
    "Риддер": ("ridder", None, "ridder", None, None),
    "Рудный": ("rudnyj", None, "rudnyy", None, None),
    "Сарань": ("saran", None, "saran", "saran", "Сарани"),
    "Сарканд": ("sarkand", None, "sarkan_1839", None, None),
    "Сарыагаш": ("saryagash", None, "saryagash_7035", None, None),
    "Сатпаев": ("satpaev", None, "satpaev_4425", None, None),
    "Семей": ("semej", "semey", "semey", "semey", "Семее"),
    "Сергеевка": ("sergeevka", None, "sergeevka_6673", None, None),
    "Серебрянск": ("serebrjansk", None, "serebryansk", None, None),
    "Степногорск": ("stepnogorsk", None, "stepnogorsk", None, None),
    "Степняк": ("stepnjak", None, "stepnyak", None, None),
    "Тайынша": ("tajynsha", None, "tayynsha", None, None),
    "Талгар": ("talgar", None, "talgar", None, None),
    "Талдыкорган": ("taldykorgan", None, "taldykorgan", None, None),
    "Тараз": ("taraz", None, "taraz", "taraz", "Таразе"),
    "Текели": ("tekeli", None, "tekeli", None, None),
    "Темир": ("temir", None, "temir", None, None),
    "Темиртау": ("temirtau", None, "temirtau", "temirtau", "Темиртау"),
    "Тобыл": ("tobol", None, "zatobolsk", None, None),
    "Туркестан": ("turkestan", None, "turkestan", None, None),
    "Уральск": ("uralsk", "uralsk", "uralsk", "uralsk", "Уральске"),
    "Усть-Каменогорск": ("ust-kamenogorsk", "ust-kamenogorsk", "ust-kamenogorsk", "ust-kamenogorsk", "Усть-Каменогорске"),
    "Ушарал": ("usharal", None, "usharal_1155", None, None),
    "Уштобе": ("ushtobe", None, "ushtobe", None, None),
    "Форт-Шевченко": ("fort-shevchenko", None, "fort-shevchenko", None, None),
    "Хромтау": ("hromtau", None, "hromtau", None, None),
    "Шалкар": ("shalkar", None, "shalkar_1007", None, None),
    "Шар": ("shar", None, "shar", None, None),
    "Шардара": ("shardara", None, "shardara_7227", None, None),
    "Шахтинск": ("shahtinsk", None, "shahtinsk", "shahtinsk", "Шахтинске"),
    "Шемонаиха": ("shemonaixa", None, "shemonaiha", None, None),
    "Шу": ("shu", None, "shu", None, None),
    "Шымкент": ("shymkent", "shymkent", "shymkent", "shymkent", "Шымкенте"),
    "Щучинск": ("shhuchinsk", None, "schuchinsk", None, None),
    "Экибастуз": ("ekibastuz", "ekibastuz", "ekibastuz", None, None),
    "Эмба": ("jemba", None, "emba", None, None),
}
CITY_ALIASES = {
    "Алатау": ("Жетыген", "Алатау (Жетыген)"),
    "Алтай": ("Зыряновск", "Алтай (Зыряновск)"),
    "Арысь": ("Арыс",),
    "Астана": ("Нур-Султан",),
    "Боралдай": ("Боралдай (Бурундай)", "Бурундай"),
    "Конаев": ("Конаев (Капчагай)", "Капшагай", "Капчагай"),
    "Тобыл": ("Затобольск", "Тобыл (Затобольск)"),
}
SOURCES = ("Krisha.kz", "Этажи", "OLX.kz", "KN.kz")
KZ_TIME = timezone(timedelta(hours=5))


def _city_key(name):
    return clean(name).split(",")[0].strip().casefold().replace("ё", "е")


def same_city(actual, expected):
    key = _city_key(actual)
    if not key:
        return False
    accepted = {_city_key(expected), *(_city_key(alias) for alias in CITY_ALIASES.get(expected, ()))}
    return key in accepted


def source_supported(source, city):
    entry = CITIES.get(city)
    if not entry:
        return False
    index = {"Krisha.kz": 0, "Этажи": 1, "OLX.kz": 2, "KN.kz": 3}.get(source)
    return index is not None and bool(entry[index])


@dataclass(frozen=True)
class Filters:
    city: str = "Петропавловск"
    price: int = 19_000_000
    area: float = 50
    floor: int = 2
    floors: int = 5
    year: int = 1970
    pages: int = 2

    def validate(self):
        if self.city not in CITIES or not 1 <= self.pages <= 50:
            raise ValueError("Выберите город и глубину поиска от 1 до 50 страниц.")
        if any(not math.isfinite(v) or v < 0 for v in (self.price, self.area, self.floor, self.floors, self.year)):
            raise ValueError("Введите положительные числа или 0 для отключения фильтра.")
        if self.year and not 1800 <= self.year <= 2200:
            raise ValueError("Укажите четырёхзначный год постройки или 0.")


@dataclass(frozen=True)
class Flat:
    source: str
    url: str
    city: str
    price: int | None = None
    area: float | None = None
    floor: int | None = None
    floors: int | None = None
    year: int | None = None
    rooms: int | None = None
    address: str = ""
    brick: str | None = None
    agent: str | None = None
    bath: str | None = None
    published_at: str | None = None
    listed_on: str | None = None
    publication_date: str | None = None
    views: int | None = None
    photo_url: str | None = None
    updated_at: str | None = None

    def matches(self, f):
        if not same_city(self.city, f.city) or not self.price or self.price <= 0:
            return False
        if self.floor and self.floors and self.floor > self.floors:
            return False
        return (not f.price or self.price <= f.price) and all(
            not minimum or actual is not None and actual >= minimum
            for minimum, actual in ((f.area, self.area), (f.floor, self.floor),
                                     (f.floors, self.floors), (f.year, self.year)))


def clean(value):
    return " ".join(str(value or "").split())


def listing_day(text, today=None):
    if today is None:
        today = datetime.now(KZ_TIME).date()
    value = clean(text).lower().rstrip(".")
    if value in ("сегодня", "вчера"):
        return (today - timedelta(days=int(value == "вчера"))).isoformat()
    try:
        if re.fullmatch(r"\d{2}\.\d{2}\.\d{2,4}", value):
            return datetime.strptime(value, "%d.%m.%Y" if len(value) == 10 else "%d.%m.%y").date().isoformat()
        match = re.fullmatch(r"(\d{1,2})\s+([а-яё]{3})[а-яё]*", value)
        if match:
            months = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
            name = "май" if match[2] == "мая" else match[2]
            month = months.index(name) + 1
            year = today.year - int((month, int(match[1])) > (today.month, today.day))
            return date(year, month, int(match[1])).isoformat()
    except ValueError:
        pass
    return None


def number(value, integer=True):
    found = re.fullmatch(r"(\d+(?:[.,]\d+)?)", clean(value).replace(" ", ""))
    if not found:
        return None
    n = float(found[1].replace(",", "."))
    if not math.isfinite(n) or n <= 0 or (integer and not n.is_integer()):
        return None
    return int(n) if integer else n


def capture(pattern, value):
    m = re.search(pattern, value, re.I)
    return m[1] if m else ""


def label(node, selector):
    item = node.select_one(selector)
    return clean(item.get_text(" ", strip=True)) if item else ""


def view_count(value):
    digits = clean(value).replace(" ", "")
    return int(digits) if re.fullmatch(r"[0-9]{1,12}", digits) else None


def olx_views(ad, card=None):
    count = view_count(ad.get("views"))
    if count is not None or card is None:
        return count
    text = label(card, '[data-testid="ad-views-counter"], [data-testid="page-view-counter"]')
    return view_count(re.sub(r"^просмотр(?:ов|ы)?\s*:\s*", "", text, flags=re.I))


def photo_link(site, base, value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        url = urljoin(base, value)
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
            return None
    except ValueError:
        return None
    host = parts.hostname or ""
    if site == "Krisha.kz" and host in ("krisha-photos.kcdn.online", "krisha-photos.kcdn.kz"):
        return url
    if site == "Этажи" and host == "cdn.esoft.digital" and re.search(r"/cluster/(?:photos|ecoobjects\d+)/", parts.path):
        return url.replace("/content/cluster/", "/640480/cluster/", 1)
    if site == "OLX.kz" and host.endswith(".olxcdn.com") and "/files/" in parts.path:
        return url
    if site == "KN.kz" and host in ("kn.kz", "www.kn.kz") and parts.path.startswith("/uploads/media/"):
        return url
    return None


def card_photo(site, card, base, selector):
    image = card.select_one(selector)
    if image:
        return (photo_link(site, base, image.get("src")) or
                photo_link(site, base, image.get("data-src")))


def olx_photo(ad, base):
    # Each srcset belongs to one photo. Its first variant is the catalogue thumbnail.
    sizes = ad.get("photosSet") or []
    if sizes and isinstance(sizes[0], str):
        link = photo_link("OLX.kz", base, sizes[0].split(",")[0].strip().split(" ")[0])
        if link:
            return link
    photos = ad.get("photos") or []
    return photo_link("OLX.kz", base, photos[0]) if photos else None


def money(value):
    return number(capture(r"^([\d\s]+)\s*(?:₸|тг\.?|тенге)(?:\s*договорная)?$", value))


def floors_of(value):
    m = re.search(r"(\d+)\s*/\s*(\d+)\s*(?:эт|$)", value)
    return (int(m[1]), int(m[2])) if m else (None, None)


def material(value):
    if re.match("кирпич", value, re.I):
        return "Да"
    if re.match("панел|монолит|блоч|дерев", value, re.I):
        return "Нет"


def bathroom(value):
    return {"раздельный": "Да", "совмещенный": "Нет", "совмещённый": "Нет"}.get(value.lower())


PATHS = {
    "Krisha.kz": ("krisha.kz", r"/a/show/(\d+)"),
    "Этажи": ("etagi.com", r"/realty/(\d+)/?"),
    "KN.kz": ("kn.kz", r"/card/(\d+)/?"),
    "OLX.kz": ("olx.kz", r"/d/(?:obyavlenie|uk/obyavlenie)/[^/]+-(ID[a-zA-Z0-9]+)\.html"),
}


def identity(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https"):
        return None
    for source, (domain, path) in PATHS.items():
        m = re.fullmatch(path, parts.path)
        if m and (host == domain or host.endswith("." + domain)):
            return source + "/" + m[1]


def ad_url(base, href):
    p = urlsplit(urljoin(base, href))
    url = urlunsplit(("https", p.netloc.lower(), p.path, "", ""))
    return url if p.hostname == urlsplit(base).hostname and identity(url) else ""


def krisha(soup, f, base, *, snapshot_day=None):
    cards = soup.select(".a-card[data-id]")
    flats = []
    for c in cards:
        title = c.select_one("a.a-card__title[href]")
        if not title or c.get("data-is-layout") == "1":
            continue
        name = clean(title.get_text(" ", strip=True))
        if "квартир" not in name.casefold():
            continue
        preview = label(c, ".a-card__text-preview")
        floor, total = floors_of(name)
        flats.append(Flat("Krisha.kz", ad_url(base, title["href"]), label(c, ".a-card__stats-item"),
                          money(label(c, ".a-card__price")), number(capture(r"(\d+(?:[.,]\d+)?)\s*м²", name), False),
                          floor, total, number(capture(r"\b(\d{4})\s*г\.?\s*п\.", preview)),
                          number(capture(r"(\d+)-комнат", name)), label(c, ".a-card__subtitle"),
                          material(capture(r"\b(кирпичный|панельный|монолитный|блочный) дом", preview)),
                          bath=bathroom(capture(r"санузел (раздельный|совмещ[её]нный)", preview)),
                          listed_on=listing_day(label(c, ".a-card__stats-item:nth-child(2)"), snapshot_day),
                          views=view_count(label(c, ".a-view-count")),
                          photo_url=card_photo("Krisha.kz", c, base, "img.a-image__img")))
    return flats, len(cards)


def etagi(soup, f, base):
    for tag in soup.find_all("script"):
        script = (tag.string or "").lstrip()
        m = re.match(r"(?:var|let|const)\s+data\s*=\s*", script)
        if not m:
            continue
        data = json.JSONDecoder().raw_decode(script[m.end():])[0]
        items = data.get("lists", {}).get("flats")
        if not isinstance(items, list):
            continue
        flats = []
        for item in items:
            if item.get("action_sl") != "sale" or item.get("type") != "flat" or item.get("share_sale"):
                continue
            meta = item.get("meta") or {}
            address = " ".join(str(v) for v in (meta.get("street"), item.get("house_address_number")) if v)
            url = ad_url(base, "/realty/{}/".format(item.get("object_id")))
            flats.append(Flat("Этажи", url, clean(meta.get("city")), number(item.get("price")),
                              number(item.get("square"), False), number(item.get("floor")), number(item.get("floors")),
                              number(item.get("building_year")), number(item.get("rooms")), address,
                              material(clean(meta.get("walls"))), "Да",
                              published_at=item.get("ad_created_at"), views=view_count(item.get("views_count")),
                              photo_url=photo_link("Этажи", base, item.get("main_photo"))))
        return flats, len(items)
    raise ValueError("Каталог «Этажей» открылся без данных о квартирах.")


def kn(soup, f, base):
    cards = soup.select(".kn-container-limit-max > .row > .col-12 > div[data-object-id]")
    flats = []
    heading = label(soup, "h1").casefold()
    expected_name = CITIES[f.city][4]
    if "продажа квартир" not in heading or not expected_name or expected_name.casefold() not in heading:
        raise ValueError("Каталог вернул другую категорию или город.")
    for card in cards:
        a = card.select_one("a[title][href*='/card/']")
        if not a:
            continue
        title = clean(a.get_text(" ", strip=True))
        if "квартира" not in title.casefold():
            continue
        specs = " ".join(clean(n.get_text(" ", strip=True)) for n in card.select("div.text-nowrap"))
        floor, total = floors_of(specs)
        author = label(card, ".object-author")
        published = listing_day(label(card, ".col-auto:last-child > .text-end:last-child"))
        flats.append(Flat("KN.kz", ad_url(base, a["href"]), f.city, money(label(card, ".text-end .kn-fs-18")),
                          number(capture(r"площадь:\s*(\d+(?:[.,]\d+)?)\s*м²", specs), False), floor, total,
                          number(capture(r"год постройки:\s*(\d{4})", specs)), number(capture(r"(\d+)-комнат", title)),
                          title.partition(",")[2].strip(), material(label(card, ".kn-my-10")),
                          "Нет" if author == "Частное лицо" else ("Да" if "агентств" in author.lower() else None),
                          listed_on=published, publication_date=published,
                          views=view_count(label(card, '[title="Количество просмотров"]')),
                          photo_url=card_photo("KN.kz", card, base, 'a[href*="/card/"] picture img')))
    return flats, len(cards)


def olx_state(soup):
    state_tag = soup.select_one("script#olx-init-config")
    raw = (state_tag.string or "") if state_tag else ""
    match = re.search(r"window\.__PRERENDERED_STATE__\s*=\s*", raw)
    if not match:
        return {}
    try:
        encoded, _ = json.JSONDecoder().raw_decode(raw[match.end():])
        state = json.loads(encoded) if isinstance(encoded, str) else encoded
        return state if isinstance(state, dict) else {}
    except ValueError:
        return {}


def initial_olx_state(html):
    scripts = BeautifulSoup(html, "html.parser", parse_only=SoupStrainer("script", id="olx-init-config"))
    return olx_state(scripts)


def olx(soup, f, base):
    state = olx_state(soup)
    if state:
        listing = state.get("listing", {}).get("listing", {})
        if isinstance(listing.get("ads"), list) and (listing["ads"] or not soup.select_one('[data-cy="l-card"], [data-testid="l-card"]')):
            flats = []
            for ad in listing["ads"]:
                if not ad.get("isActive") or str(ad.get("category", {}).get("id")) != "2982":
                    continue
                price = (ad.get("price") or {}).get("regularPrice") or {}
                if price.get("currencyCode") != "KZT":
                    continue
                specs = {p["key"]: clean(p.get("value")) for p in ad.get("params", [])}
                seller = specs.get("tipsobstvennosti", "").lower()
                agent = "Да" if "агентств" in seller or "риелтор" in seller else ("Нет" if "хозяин" in seller or "собственник" in seller else None)
                flats.append(Flat("OLX.kz", ad_url(base, ad.get("url", "")), clean((ad.get("location") or {}).get("cityName")),
                                  number(price.get("value")), number(specs.get("obshayaploshad"), False),
                                  number(specs.get("etazh")), number(specs.get("etazhnost_doma")),
                                  number(specs.get("godpostroiki")), number(specs.get("kolichestvokomnat")),
                                  brick=material(specs.get("tipstroeniya", "")), agent=agent, bath=bathroom(specs.get("sanuzel", "")),
                                  published_at=ad.get("createdTime"), views=olx_views(ad),
                                  photo_url=olx_photo(ad, base), updated_at=ad.get("lastRefreshTime")))
            return flats, len(listing["ads"])
    cards = soup.select('[data-cy="l-card"], [data-testid="l-card"]')
    flats = []
    for card in cards:
        a = card.select_one('a[href*="/d/obyavlenie/"]')
        if not a:
            continue
        location = label(card, '[data-testid="location-date"]').split(" - ")[0].split(",")[0].strip()
        p = money(label(card, '[data-testid="ad-price"]'))
        if same_city(location, f.city) and p and (not f.price or p <= f.price):
            flats.append(Flat("OLX.kz", ad_url(base, a["href"]), location, p, views=olx_views({}, card),
                              photo_url=card_photo("OLX.kz", card, base, "img")))
    return flats, len(cards)


def olx_detail(flat, soup):
    # Match whole parameter labels. Descriptions and recommended ads are free text.
    specs = {}
    for el in soup.select('[data-testid="ad-parameters-container"] p, [data-testid="ad-parameters-container"] li, li p'):
        key, sep, value = clean(el.get_text(" ", strip=True)).partition(":")
        if sep:
            specs[key.casefold().strip()] = value.strip()
    def field(name, integer=True):
        return number(re.sub(r"\s*(?:м²|м2|кв\. м\.?)$", "", specs.get(name, "")), integer)
    detail = olx_state(soup).get("ad", {}).get("ad") or {}
    ad = detail if detail.get("url") and identity(detail["url"]) == identity(flat.url) else {}
    views = olx_views(ad, soup)
    return replace(flat, published_at=ad.get("createdTime") or flat.published_at,
                   updated_at=ad.get("lastRefreshTime") or flat.updated_at,
                   views=views if views is not None else flat.views, photo_url=olx_photo(ad, flat.url) or flat.photo_url,
                   area=field("общая площадь", False), floor=field("этаж"), floors=field("этажность дома"),
                   year=field("год постройки"), rooms=field("количество комнат"),
                   brick=material(specs.get("тип строения", "")), bath=bathroom(specs.get("санузел", "")))


def saved_olx(soup, f):
    """Read a detail page saved by the user in their normal browser."""
    canonical = soup.select_one('link[rel="canonical"][href], meta[property="og:url"][content]')
    url = (canonical.get("href") or canonical.get("content")) if canonical else ""
    key = identity(url)
    if not key or not key.startswith("OLX.kz/"):
        raise ValueError("Нужен HTML-файл отдельного объявления OLX с исходной ссылкой.")
    title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
    crumbs = [clean(a.get_text(" ", strip=True)).casefold() for a in soup.select('a[href*="/prodazha-kvartiry/"]')]
    if "продажа квартир" not in title and not any("продажа квартир" in c for c in crumbs):
        raise ValueError("В сохранённой странице не подтверждена категория «Продажа квартир».")
    texts = [clean(x) for x in soup.stripped_strings]
    if not any(same_city(x, f.city) for x in texts):
        raise ValueError("Город в объявлении не совпадает с городом поиска или не указан.")
    price_text = label(soup, '[data-testid="ad-price-container"]') or label(soup, '[data-testid="ad-price"]')
    price = money(price_text)
    if not price:
        prices = {v for el in soup.select("h2,h3") if (v := money(clean(el.get_text(" ", strip=True))))}
        price = prices.pop() if len(prices) == 1 else None
    return olx_detail(Flat("OLX.kz", url, f.city, price), soup)


def catalog(source, f, page):
    k, e, o, n, _ = CITIES[f.city]
    if source == "Krisha.kz":
        slug = k
        base = f"https://krisha.kz/prodazha/kvartiry/{k}/"
        params = {"das[price][to]": f.price, "das[live.square][from]": f.area,
                  "das[house.year][from]": f.year, "das[house.floor_num][from]": f.floors,
                  "das[flat.floor][from]": f.floor}
    elif source == "Этажи":
        slug = e
        base = f"https://{e}.etagi.com/realty/"
        params = {"price_max": f.price, "square_min": f.area, "floor_min": f.floor,
                  "floors_min": f.floors, "building_year_min": f.year}
    elif source == "KN.kz":
        slug = n
        base, params = f"https://www.kn.kz/{n}/prodazha-kvartir", {}
    else:
        slug = o
        base = f"https://www.olx.kz/nedvizhimost/prodazha-kvartiry/{o}/"
        params = {"search[filter_float_price:to]": f.price, "search[filter_float_obshayaploshad:from]": f.area,
                  "search[filter_float_godpostroiki:from]": f.year, "search[filter_float_etazh:from]": f.floor,
                  "search[filter_float_etazhnost_doma:from]": f.floors}
    if not slug:
        raise ValueError(f"На {source} нет каталога для города {f.city}.")
    if page > 1:
        params["page"] = page
    return base, {k: int(v) if isinstance(v, float) and v.is_integer() else v
                  for k, v in params.items() if v}


def fetch(session, url, params=None):
    response = session.get(url, params=params, timeout=(6, 18))
    response.raise_for_status()
    if urlsplit(response.url).hostname != urlsplit(url).hostname:
        raise ValueError("Сайт перенаправил запрос на другой домен.")
    return BeautifulSoup(response.content.decode("utf-8", errors="replace"), "html.parser")


@contextmanager
def reader(source, *, listing_stats=False):
    if source == "KN.kz":
        with requests.Session() as session:
            yield lambda url, params=None: fetch(session, url, params)
        return
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            try:
                tab = browser.new_page(locale="ru-RU")
                def read(url, params=None):
                    full = requests.Request("GET", url, params=params).prepare().url
                    response = tab.goto(full, wait_until="domcontentloaded", timeout=35000)
                    if not response or response.status >= 400:
                        if response:
                            status = requests.Response()
                            status.status_code = response.status
                            raise requests.HTTPError(f"HTTP {response.status}", response=status)
                        raise ValueError("Сайт не ответил.")
                    if urlsplit(tab.url).hostname != urlsplit(url).hostname:
                        raise ValueError("Сайт перенаправил запрос на другой домен.")
                    if source == "OLX.kz":
                        # The offer state is in the HTTP document. Hydration removes it from the live DOM.
                        initial = BeautifulSoup(response.body().decode("utf-8", errors="replace"), "html.parser")
                        if olx_state(initial):
                            return initial
                    if listing_stats and source == "Krisha.kz":
                        try:
                            tab.locator(".a-card .a-view-count").filter(has_text=re.compile(r"\d")).first.wait_for(
                                state="attached", timeout=2000)
                        except BrowserTimeout:
                            pass
                    return BeautifulSoup(tab.content(), "html.parser")
                yield read
            finally:
                browser.close()
    except BrowserError as exc:
        raise ValueError("Ошибка Microsoft Edge: " + str(exc).splitlines()[0][:220]) from exc


def scan_source(source, f, on_match, progress, *, newest=False, on_seen=None, stop=None, listing_stats=False):
    seen, matched, inspected = set(), 0, 0
    parse = {"Krisha.kz": krisha, "Этажи": etagi, "KN.kz": kn, "OLX.kz": olx}[source]
    with reader(source, listing_stats=listing_stats) as read:
        for page in range(1, f.pages + 1):
            if stop and stop.is_set():
                raise InterruptedError()
            if page > 1:
                time.sleep(0.7)
            url, params = catalog(source, f, page)
            if newest:
                order = {"Krisha.kz": {"sort_by": "add_date-desc"}, "Этажи": {"orderId": "datecreatedesc"},
                         "OLX.kz": {"search[order]": "created_at:desc"}}
                params.update(order.get(source, {}))
            soup = read(url, params)
            flats, count = parse(soup, f, url)
            if not count:
                if source == "Этажи" or re.search(r"ничего не найдено|(?:найдено|нашли)\s+0 объявлений|объявления не найдены|не нашли объявлений|ничего не нашлось|не нашли ничего похожего",
                             soup.get_text(" ", strip=True), re.I):
                    break
                raise ValueError("Страница открылась, но карточки не распознаны.")
            new = [a for a in flats if a.url and a.url not in seen]
            if flats and not new:
                break
            inspected += count
            for flat in new:
                if stop and stop.is_set():
                    raise InterruptedError()
                if flat.url in seen:
                    continue
                seen.add(flat.url)
                if source == "OLX.kz" and flat.area is None and flat.year is None and flat.floor is None:
                    time.sleep(0.7)
                    try:
                        flat = olx_detail(flat, read(flat.url))
                    except requests.HTTPError as err:
                        if err.response.status_code in (404, 410):
                            continue
                        raise
                if flat.matches(f):
                    on_match(flat)
                    matched += 1
                if on_seen:
                    on_seen(flat)
            progress(f"{source} · стр. {page} · карточек {count} · совпадений с начала поиска {matched}")
            if source in ("Krisha.kz", "OLX.kz", "KN.kz") and not soup.select_one(
                f'a[href*="page={page+1}"], a[rel="next"], [data-testid="pagination-forward"]'):
                break
            # Etagi embeds 30 records per full page. Its mobile layout has no pagination buttons.
            if source == "Этажи" and count < 30:
                break
    return inspected, matched
