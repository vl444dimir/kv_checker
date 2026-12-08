from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from bs4 import BeautifulSoup
from PIL import Image

from parsing import collect, is_recent_publication
from krisha_import import read_krisha_page
from sources import Filters, Flat, KZ_TIME, krisha, olx, photo_link
from tracker import publication


class ParsingTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.stop = Event()
        self.filters = replace(Filters(), price=17000000, pages=1)
        self.flat = Flat("Krisha.kz", "https://krisha.kz/a/show/134", self.filters.city,
                         16900000, 54, 2, 5, 1980)

    def search(self, sites):
        return collect(self.folder, self.filters, sites, lambda *_: None, self.stop)

    def test_saved_krisha_pages_share_filters_and_dedup_without_live_catalog(self):
        url = "https://krisha.kz/prodazha/kvartiry/petropavlovsk/"
        card = """<div class="a-card" data-id="134">
            <a class="a-card__title" href="/a/show/134">2-комнатная квартира · 54 м² · 2/5 этаж</a>
            <div class="a-card__price">16 000 000 ₸</div>
            <div class="a-card__text-preview">Панельный дом, 1980 г.п.</div>
            <div><span class="a-card__stats-item">Петропавловск</span>
            <span class="a-card__stats-item">Вчера</span></div></div>"""
        html = f'<meta charset="utf-8"><link rel="canonical" href="{url}">' + card + card.replace("134", "135").replace("54 м²", "33 м²")
        first = self.folder / "1.html"
        first.write_text(html, encoding="utf-8")
        second = self.folder / "2.mhtml"
        archive = EmailMessage()
        archive["Date"] = "Thu, 01 Jan 2026 16:05:00 +0500"
        archive.add_related(html, subtype="html", charset="utf-8")
        second.write_bytes(archive.as_bytes())
        flats, count = read_krisha_page(second, self.filters)
        self.assertEqual((count, flats[0].listed_on), (2, "2025-12-31"))
        wrong = self.folder / "rent.html"
        wrong.write_text(html.replace("/prodazha/", "/arenda/"), encoding="utf-8")
        sites = ["Krisha.kz", "KN.kz"]
        with patch("parsing.scan_source", return_value=(0, 0)) as online:
            result = collect(self.folder, self.filters, sites, lambda *_: None, self.stop,
                             include_photos=False, krisha_files=[first, wrong, second])
            self.assertEqual(online.call_count, 1)
            self.assertEqual(online.call_args.args[0], "KN.kz")
            fresh = collect(self.folder, self.filters, ["Krisha.kz"], lambda *_: None, self.stop,
                            only_new=True, krisha_files=[second])
            invalid = collect(self.folder, self.filters, ["Krisha.kz"], lambda *_: None, self.stop, krisha_files=[wrong])
            self.assertEqual(online.call_count, 1)
        self.assertEqual((fresh.found, fresh.undated, fresh.failed), (0, 1, []))
        self.assertIsNone(invalid.book)
        self.assertEqual((result.found, result.failed), (1, ["Krisha.kz"]))
        with closing(load_workbook(result.book)) as wb:
            sheet = wb["Квартиры"]
            self.assertEqual(sheet["A2"].hyperlink.target, "https://krisha.kz/a/show/134")
            self.assertEqual(sheet["W2"].data_type, "f")
            self.assertIsNone(sheet["AC2"].value)

    def test_recent_publication_boundaries_in_kazakhstan(self):
        now = datetime(2026, 1, 2, 1, 30)
        for stamp, expected in (
            (now, True), (now - timedelta(hours=72), True),
            (now - timedelta(hours=72, seconds=1), False), (now + timedelta(seconds=1), False),
            (date(2025, 12, 31), True), (date(2025, 12, 30), False), (date(2026, 1, 3), False),
            (None, False),
        ):
            with self.subTest(stamp=stamp):
                self.assertEqual(is_recent_publication(stamp, now), expected)
        boundary = replace(self.flat, published_at="2025-12-29T20:30:00Z")
        self.assertTrue(is_recent_publication(publication(boundary), now))

    def test_only_new_checks_detail_date_and_ignores_promotions(self):
        now = datetime.now(KZ_TIME)
        fresh = (now-timedelta(days=1)).isoformat()
        old = (now-timedelta(days=10)).isoformat()
        def offer(i, **fields):
            return replace(self.flat,url=f"https://krisha.kz/a/show/{i}",**fields)
        records = [offer(1,published_at=fresh), offer(2,published_at=old,updated_at=fresh),
                   offer(3), offer(4,listed_on=now.date().isoformat(),updated_at=fresh),
                   offer(5), offer(6,publication_date=now.date().isoformat())]
        def catalog(site, filters, matched, progress, **opts):
            for flat in records:
                matched(flat)
            return len(records),len(records)
        def details(flats, update, progress, stop):
            for flat in flats:
                if flat.url == records[2].url:
                    update(replace(flat,published_at=fresh))
                elif flat.url == records[4].url:
                    update(replace(flat,published_at=old))
        with patch("parsing.scan_source",side_effect=catalog), patch("parsing.enrich",side_effect=details):
            filtered = collect(self.folder,self.filters,["Krisha.kz"],lambda *_:None,self.stop,only_new=True)
            regular = self.search(["Krisha.kz"])
        self.assertEqual((filtered.found, filtered.dated, filtered.undated), (3,3,1))
        self.assertIn("_за_3_дня",filtered.book.stem)
        with closing(load_workbook(filtered.book)) as wb:
            sheet = wb["Квартиры"]
            self.assertEqual([sheet[f"A{r}"].hyperlink.target for r in range(2,sheet.max_row+1)],
                             [records[i].url for i in (0,2,5)])
        self.assertEqual(regular.found,len(records))

    def test_selected_sources_existing_listings_partial_and_deduplication(self):
        calls = []
        def catalog(site, filters, matched, progress, *, newest, stop, listing_stats):
            calls.append(site)
            self.assertEqual(filters, self.filters)
            self.assertTrue(newest)
            self.assertTrue(listing_stats)
            if site == "OLX.kz":
                raise ValueError("Источник недоступен")
            matched(self.flat)
            matched(self.flat)
            return 2, 2
        with patch("parsing.scan_source", side_effect=catalog):
            result = self.search(["OLX.kz", "Krisha.kz"])
            other = self.search(["Krisha.kz"])
        self.assertEqual(calls, ["OLX.kz","Krisha.kz","Krisha.kz"])
        self.assertEqual(result.failed, ["OLX.kz"])
        self.assertEqual((result.found, other.found), (1, 1))
        self.assertNotEqual(result.book, other.book)
        with closing(load_workbook(result.book)) as wb:
            sheet = wb["Квартиры"]
            self.assertEqual(sheet["A2"].hyperlink.target, self.flat.url)
            self.assertEqual(sheet["W2"].data_type, "f")
            self.assertTrue(sheet.column_dimensions["B"].hidden)
        self.assertFalse((self.folder/"Квартиры.xlsx").exists())
        self.assertFalse((self.folder/".kv-checker.sqlite3").exists())

    def test_empty_results_and_failed_source_are_distinct(self):
        with patch("parsing.scan_source", return_value=(5, 0)):
            empty = self.search(["KN.kz"])
            another = self.search(["KN.kz"])
        self.assertEqual(empty.found, 0)
        self.assertTrue(empty.book.is_file())
        self.assertNotEqual(another.book, empty.book)
        with patch("parsing.scan_source", side_effect=ValueError("Источник недоступен")):
            self.assertIsNone(self.search(["KN.kz"]).book)

    def test_stop_keeps_already_found_listings(self):
        def interrupted(site, filters, matched, progress, *, newest, stop, listing_stats):
            matched(self.flat)
            stop.set()
            raise InterruptedError()
        with patch("parsing.scan_source", side_effect=interrupted) as scan:
            result = self.search(["Krisha.kz","OLX.kz"])
        self.assertEqual(scan.call_count, 1)
        self.assertTrue(result.stopped)
        self.assertTrue(result.book.is_file())
        self.assertEqual(result.found, 1)

    def test_site_values_stay_distinct(self):
        card = BeautifulSoup("""<div class="a-card" data-id="134">
            <a class="a-card__title" href="/a/show/134">2-комнатная квартира</a>
            <div><span class="a-card__stats-item">Петропавловск</span>
            <span class="a-card__stats-item">22.11.2026</span>
            <span class="a-view-count">1 234</span></div>
            <img class="a-image__img" src="/static/nophoto/flat.png"></div>""","html.parser")
        flats, _ = krisha(card, self.filters, "https://krisha.kz/")
        self.assertEqual((flats[0].listed_on, flats[0].views), ("2026-11-22", 1234))
        self.assertIsNone(flats[0].published_at)
        self.assertIsNone(flats[0].photo_url)
        ad = {"isActive": True, "url":"https://www.olx.kz/d/obyavlenie/flat-IDabc.html",
              "category":{"id":2982}, "price":{"regularPrice":{"currencyCode":"KZT","value":16000000}},
              "createdTime":"2025-12-31T21:30:00Z", "lastRefreshTime":"2026-09-21T05:00:00Z",
              "photosSet":["https://cdn.olxcdn.com/files/abc/image.jpg 1x,https://cdn.olxcdn.com/files/abc/big.jpg 2x"]}
        state = {"listing":{"listing":{"ads":[ad]}}}
        html = f'<script id="olx-init-config">window.__PRERENDERED_STATE__ = {json.dumps(json.dumps(state))};</script>'
        flats,_ = olx(BeautifulSoup(html,"html.parser"), self.filters, "https://www.olx.kz/")
        self.assertEqual(flats[0].published_at, ad["createdTime"])
        self.assertIsNone(flats[0].views)
        self.assertEqual(flats[0].photo_url, "https://cdn.olxcdn.com/files/abc/image.jpg")
        photo = "https://cdn.esoft.digital/content/cluster/ecoobjects26/11/04/abc.jpeg"
        self.assertEqual(photo_link("Этажи", "https://petropavlovsk.etagi.com/", photo),
                         photo.replace("/content/", "/640480/"))

    def test_workbook_metadata_images_and_links(self):
        image = BytesIO()
        Image.new("RGB",(160,104),"blue").save(image,"JPEG")
        url = "https://krisha-photos.kcdn.online/example.jpg"
        first = replace(self.flat, views=0, published_at="2025-12-31T21:30:00Z", photo_url=url)
        second = replace(self.flat,url="https://krisha.kz/a/show/135",listed_on="2026-11-22",photo_url=url)
        def catalog(site, filters, matched, progress, **opts):
            matched(first)
            matched(second)
            return 2,2
        def photo(flat):
            if flat == second:
                raise OSError("Снимок недоступен")
            return image.getvalue()
        with patch("parsing.scan_source",side_effect=catalog), patch("thumbnails.thumbnail",side_effect=photo) as get:
            with_images = self.search(["Krisha.kz"])
            without = collect(self.folder,self.filters,["Krisha.kz"],lambda *_:None,self.stop,include_photos=False)
            self.assertEqual(get.call_count,2)
        with closing(load_workbook(with_images.book)) as wb:
            s = wb["Квартиры"]
            self.assertEqual(s["AC2"].value,datetime(2026,1,1,2,30))
            self.assertEqual(s["AD2"].value,0)
            self.assertIsNone(s["AC3"].value)
            self.assertIsNone(s["AD3"].value)
            self.assertEqual(s["AF3"].value.date().isoformat(),"2026-11-22")
            self.assertEqual(s["AE3"].hyperlink.target,url)
            self.assertEqual(s.auto_filter.ref,"A1:AG3")
            self.assertEqual(len(s._images),1)
            anchor = s._images[0].anchor
            self.assertEqual((anchor.editAs,anchor._from.row,anchor.to.row),("twoCell",1,1))
        with closing(load_workbook(without.book)) as wb:
            self.assertEqual(len(wb["Квартиры"]._images),0)
            self.assertEqual(wb["Квартиры"]["AE2"].hyperlink.target,url)

    def test_unsupported_source_for_city_is_skipped_without_partial(self):
        filters = replace(self.filters, city="Тараз")
        flat = replace(self.flat, city="Тараз")
        def catalog_scan(site, f, matched, progress, **opts):
            matched(flat)
            return 1, 1
        with patch("parsing.scan_source", side_effect=catalog_scan):
            result = collect(self.folder, filters, ["Этажи", "Krisha.kz"], lambda *_: None, self.stop, include_photos=False)
        self.assertEqual(result.failed, [])
        self.assertNotIn("_частично", result.book.stem)
        self.assertEqual(result.found, 1)
