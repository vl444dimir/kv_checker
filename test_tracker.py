import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import load_workbook

from sources import CITIES, Filters, Flat, SOURCES, catalog, same_city, scan_source, source_supported
from tracker import flush, open_queue, queue


class CheckerTest(unittest.TestCase):
    def setUp(self):
        self.f = Filters()
        self.flat = Flat("Krisha.kz", "https://krisha.kz/a/show/123", self.f.city,
                         19000000, 50, 2, 5, 1970)

    def test_inclusive_and_unknown(self):
        self.assertTrue(self.flat.matches(self.f))
        for field, value in [("price", 19000001), ("area", 49.9), ("floor", 1), ("floors", 4),
                             ("year", 1969), ("city", "Караганда"), ("year", None)]:
            with self.subTest(field=field, value=value):
                self.assertFalse(replace(self.flat, **{field: value}).matches(self.f))
        self.assertTrue(replace(self.flat, year=None).matches(replace(self.f, year=0)))

    def test_etagi_second_page_without_html_buttons(self):
        def page(first, count):
            items = [dict(action_sl="sale", type="flat", price=19000000, square=50, floor=2, floors=5,
                          building_year=1970, object_id=i, meta={"city": self.f.city})
                     for i in range(first, first + count)]
            data = json.dumps({"lists": {"flats": items}})
            return BeautifulSoup(f"<script>var data={data};</script>", "html.parser")
        output = []
        with patch("sources.reader") as reader, patch("sources.time.sleep"):
            reader.return_value.__enter__.return_value.side_effect = [page(1, 30), page(31, 2)]
            result = scan_source("Этажи", self.f, output.append, lambda _: None)
        self.assertEqual(result, (32, 32))

    def test_excel_busy_then_retry_preserves_notes(self):
        with TemporaryDirectory() as tmp, closing(open_queue(Path(tmp))) as db:
            book = Path(tmp) / "Квартиры.xlsx"
            queue(db, self.flat)
            self.assertEqual(flush(db, book), (1, 0))
            with closing(load_workbook(book)) as wb:
                wb["Квартиры"]["Z2"] = "Осмотр назначен"
                wb.save(book)
            queue(db, self.flat)
            queue(db, replace(self.flat, url="https://krisha.kz/a/show/456"))
            busy = book.with_name("~$" + book.name)
            busy.touch()
            with self.assertRaises(PermissionError):
                flush(db, book)
            busy.unlink()
            self.assertEqual(flush(db, book), (1, 1))
            with closing(load_workbook(book)) as wb:
                self.assertEqual(wb["Квартиры"]["Z2"].value, "Осмотр назначен")
                self.assertIn("W3", wb["Квартиры"]["X3"].value)
                self.assertEqual(wb["Квартиры"].max_row, 3)

    def test_all_ninety_cities_and_aliases(self):
        self.assertEqual(len(CITIES), 90)
        for city in CITIES:
            f = Filters(city=city)
            self.assertTrue(source_supported("Krisha.kz", city))
            self.assertTrue(source_supported("OLX.kz", city))
            self.assertTrue(catalog("Krisha.kz", f, 1)[0].startswith("https://krisha.kz/prodazha/kvartiry/"))
            self.assertTrue(catalog("OLX.kz", f, 1)[0].startswith("https://www.olx.kz/nedvizhimost/prodazha-kvartiry/"))
            for site in ("Этажи", "KN.kz"):
                if source_supported(site, city):
                    self.assertTrue(catalog(site, f, 1)[0].startswith("https://"))
                else:
                    with self.assertRaises(ValueError):
                        catalog(site, f, 1)
        self.assertTrue(same_city("Алматы, Бостандыкский р-н", "Алматы"))
        self.assertTrue(same_city("Приозерск", "Приозёрск"))
        for actual, expected in (("Конаев (Капчагай)", "Конаев"), ("Зыряновск", "Алтай"),
                                 ("Затобольск", "Тобыл"), ("Жетыген", "Алатау")):
            self.assertTrue(same_city(actual, expected))
        self.assertFalse(same_city("Астана", "Алматы"))


if __name__ == "__main__":
    unittest.main()
