"""Read dates and public counters from matched listing pages."""
import asyncio
from collections import deque
from dataclasses import replace
import json
import re

from bs4 import BeautifulSoup, SoupStrainer
from playwright.async_api import Error as BrowserError, TimeoutError as BrowserTimeout, async_playwright

from sources import identity, initial_olx_state, view_count


def olx_metadata(flat, html):
    ad = (initial_olx_state(html).get("ad") or {}).get("ad") or {}
    if not isinstance(ad, dict) or not ad.get("url") or identity(ad["url"]) != identity(flat.url):
        return flat
    return replace(flat, published_at=ad.get("createdTime") or flat.published_at,
                   updated_at=ad.get("lastRefreshTime") or flat.updated_at)


def etagi_metadata(flat, html):
    scripts = BeautifulSoup(html, "html.parser", parse_only=SoupStrainer("script"))
    for script in scripts:
        text = (script.string or "").lstrip()
        match = re.match(r"(?:var|let|const)\s+data\s*=\s*", text)
        if not match:
            continue
        try:
            state = json.JSONDecoder().raw_decode(text[match.end():])[0]
        except ValueError:
            continue
        if not isinstance(state, dict) or not isinstance(state.get("objects"), dict):
            continue
        ad = state["objects"].get("flat")
        if not isinstance(ad, dict):
            continue
        if identity(flat.url) != "Этажи/" + str(ad.get("object_id")):
            continue
        count = view_count(ad.get("views_count"))
        return replace(flat, published_at=ad.get("ad_created_at") or flat.published_at,
                       updated_at=ad.get("ad_updated_at") or flat.updated_at,
                       views=count if count is not None else flat.views)
    return flat


async def read_offer(page, flat):
    response = await page.goto(flat.url, wait_until="domcontentloaded", timeout=15000)
    if not response or response.status >= 400 or identity(page.url) != identity(flat.url):
        return flat, response.status if response else None
    html = (await response.body()).decode("utf-8", errors="replace")
    if flat.source == "Этажи":
        return etagi_metadata(flat, html), response.status
    flat = olx_metadata(flat, html)
    if flat.views is None:
        # OLX loads the offer's public page-view total when its footer enters the viewport.
        footer = page.locator('[data-testid="ad-footer-bar-section"]').first
        counter = footer.locator('[data-testid="page-view-counter"]').filter(has_text=re.compile(r"\d")).first
        try:
            await footer.scroll_into_view_if_needed(timeout=4500)
            text = await counter.inner_text(timeout=8000)
        except BrowserTimeout:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            try:
                text = await counter.inner_text(timeout=3500)
            except BrowserTimeout:
                return flat, response.status
        if identity(page.url) == identity(flat.url):
            count = view_count(re.sub(r"^просмотр(?:ов|ы)?\s*:\s*", "", text.strip(), flags=re.I))
            if count is not None:
                flat = replace(flat, views=count)
    return flat, response.status


async def _read_pages(groups, update, progress, stop):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        try:
            for site, items in groups.items():
                if not items or stop.is_set():
                    continue
                progress(site, f"Проверяю даты и просмотры · 0 из {len(items)}")
                context = await browser.new_context(locale="ru-RU")
                try:
                    pending = deque((flat, False) for flat in items)
                    checked = 0
                    limited = False
                    async def worker():
                        nonlocal checked, limited
                        page = await context.new_page()
                        while pending and not stop.is_set() and not limited:
                            flat, retried = pending.popleft()
                            try:
                                result, status = await read_offer(page, flat)
                                if status in (403, 429):
                                    limited = True
                                update(result)
                                if status == 200 and site == "OLX.kz" and result.views is None and not retried:
                                    pending.append((result, True))
                                    continue
                            except BrowserError:
                                pass
                            checked += 1
                            if checked % 5 == 0 or checked == len(items):
                                progress(site, f"Проверены карточки · {checked} из {len(items)}")
                    await asyncio.gather(*(worker() for _ in range(min(3,len(items)))))
                    if limited:
                        progress(site, f"Сайт ограничил чтение карточек · проверено {checked} из {len(items)}")
                finally:
                    await context.close()
        finally:
            await browser.close()


def enrich(flats, update, progress, stop):
    groups = {"OLX.kz": [], "Этажи": []}
    for flat in flats:
        if flat.source == "OLX.kz" and (flat.views is None or not flat.published_at):
            groups[flat.source].append(flat)
        elif flat.source == "Этажи" and not flat.updated_at:
            groups[flat.source].append(flat)
    if any(groups.values()) and not stop.is_set():
        try:
            asyncio.run(_read_pages(groups, update, progress, stop))
        except BrowserError as error:
            for site, items in groups.items():
                if items:
                    progress(site, f"Карточки недоступны · {str(error).splitlines()[0][:100]}")
