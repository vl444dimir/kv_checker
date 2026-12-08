import asyncio
from dataclasses import replace
import json
import unittest
from unittest.mock import AsyncMock, MagicMock

from listing_details import etagi_metadata, read_offer
from sources import Flat


class DetailTests(unittest.TestCase):
    def test_olx_initial_timestamp_and_late_visible_counter(self):
        flat = Flat("OLX.kz", "https://www.olx.kz/d/obyavlenie/test-IDabc.html", "Петропавловск")
        ad = {"url": flat.url, "createdTime": "2025-11-05T10:41:43+05:00",
              "lastRefreshTime": "2026-11-19T16:00:00+05:00"}
        state = json.dumps(json.dumps({"ad":{"ad":ad}}))
        raw = f'<script id="olx-init-config">window.__PRERENDERED_STATE__ = {state};</script>'
        page = MagicMock()
        response = MagicMock(status=200, body=AsyncMock(return_value=raw.encode()))
        page.goto = AsyncMock(return_value=response)
        page.url = flat.url
        footer = page.locator.return_value.first
        counter = footer.locator.return_value.filter.return_value.first
        async def visible_counter(**kwargs):
            footer.scroll_into_view_if_needed.assert_awaited_once()
            return "Просмотров: 0"
        counter.inner_text = visible_counter
        footer.scroll_into_view_if_needed = AsyncMock()
        result, _ = asyncio.run(read_offer(page, flat))
        self.assertEqual(result.published_at, ad["createdTime"])
        self.assertEqual(result.updated_at, ad["lastRefreshTime"])
        self.assertEqual(result.views, 0)
        page.url = "https://www.olx.kz/d/obyavlenie/test-IDother.html"
        self.assertEqual(asyncio.run(read_offer(page, flat))[0], flat)

    def test_etagi_update_belongs_to_correct_listing(self):
        flat = Flat("Этажи", "https://petropavlovsk.etagi.com/realty/14823938/", "Петропавловск")
        data = {"objects":{"flat":{"object_id":14823938,"ad_updated_at":"2026-11-21T11:45:01.719Z"}}}
        html = f'<script>var data = {json.dumps(data)};</script>'
        enriched = etagi_metadata(flat,html)
        self.assertEqual(enriched.updated_at, "2026-11-21T11:45:01.719Z")
        self.assertIsNone(enriched.published_at)
        self.assertIsNone(enriched.views)
        other = replace(flat,url="https://petropavlovsk.etagi.com/realty/99/")
        self.assertEqual(etagi_metadata(other,html),other)
