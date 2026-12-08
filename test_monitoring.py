from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from bs4 import BeautifulSoup
from monitoring import Monitor
from sources import Filters, Flat


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.start = datetime.now(timezone.utc) - timedelta(minutes=5)
        self.session = Monitor(self.tmp.name, self.start)
        self.example = Flat("Krisha.kz", "https://krisha.kz/a/show/1", "Петропавловск", 19000000, 50, 2, 5, 1970)
        self.events = []

    def flat(self, i, **fields):
        return replace(self.example, url=f"https://krisha.kz/a/show/{i}", **fields)

    def tell(self, kind, value):
        self.events.append((kind, value))

    def cycle(self, flats, f=Filters(), failure=False):
        def catalogue(site, filters, matched, page_done, *, newest, on_seen, stop):
            self.assertTrue(newest)
            for flat in flats:
                if flat.matches(filters):
                    matched(flat)
                on_seen(flat)
            if failure:
                raise ValueError("источник недоступен")
            page_done("страница проверена")
            return len(flats), len(flats)
        with patch("monitoring.scan_source", side_effect=catalogue):
            return self.session.cycle(f, ["Krisha.kz"], self.tell, Event())

    def urls(self, book=None):
        with closing(load_workbook(book or self.session.book)) as wb:
            self.assertEqual(wb.sheetnames, ["Квартиры", "Веса", "Ремонт"])
            sheet = wb["Квартиры"]
            result = []
            for row in range(2, sheet.max_row+1):
                if sheet[f"A{row}"].hyperlink:
                    self.assertEqual(sheet[f"W{row}"].data_type, "f")
                    result.append(sheet[f"A{row}"].hyperlink.target)
            return result

    def test_only_new_after_successful_baseline(self):
        old, new = self.flat(1), self.flat(2)
        self.assertEqual(self.cycle([old], failure=True), ["Krisha.kz"])
        self.cycle([old, self.flat(3)])
        self.assertEqual(self.urls(), [])
        self.cycle([old, new, self.flat(3), self.flat(4, floor=1)])
        self.cycle([new])
        self.assertEqual(self.urls(), [new.url])
        # A broader search has its own initial catalogue.
        self.cycle([new, self.flat(5, floor=1)], f=Filters(floor=1))
        self.assertEqual(self.urls(), [new.url])
        self.assertEqual([flat for kind, flat in self.events if kind == "new_flat"], [new])

    def test_published_before_after_and_older_calendar_day(self):
        post = self.flat(7, published_at=(self.start+timedelta(seconds=1)).isoformat())
        bump = self.flat(8, published_at=(self.start-timedelta(seconds=1)).isoformat())
        self.cycle([post, bump])
        self.cycle([post, bump, self.flat(9, listed_on="2000-01-01")])
        self.assertEqual(self.urls(), [post.url])

    def test_recover_original_workbook_after_restart(self):
        self.cycle([])
        book = self.session.book
        busy = book.with_name("~$" + book.name)
        busy.touch()
        self.cycle([self.flat(2)])
        self.assertEqual(self.urls(), [])
        self.assertEqual(self.session.waiting, 1)
        second = Monitor(Path(self.tmp.name), self.start)
        self.assertNotEqual(book, second.book)
        second.retry(self.tell)
        busy.unlink()
        second.retry(self.tell)
        self.assertEqual(self.urls(book), [self.flat(2).url])
        self.assertEqual(self.urls(second.book), [])
        self.session.retry(self.tell)
        self.assertEqual(self.session.waiting, 0)
        self.assertEqual([flat.url for kind, flat in self.events if kind == "new_flat"], [self.flat(2).url])

    def test_empty_etagi_catalogue_can_start_monitoring(self):
        soup = BeautifulSoup('<script>var data={"lists":{"flats":[]}};</script>', "html.parser")
        with patch("sources.reader") as reader:
            reader.return_value.__enter__.return_value.return_value = soup
            self.assertEqual(self.session.cycle(Filters(), ["Этажи"], self.tell, Event()), [])
        self.assertIn(("Этажи", Filters()), self.session.ready)

    def test_unsupported_source_is_skipped_without_error(self):
        with patch("monitoring.scan_source") as scan:
            failed = self.session.cycle(Filters(city="Тараз"), ["Этажи"], self.tell, Event())
        self.assertEqual(failed, [])
        scan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
