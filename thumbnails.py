from concurrent.futures import ThreadPoolExecutor, wait
from io import BytesIO
from time import monotonic

import requests
from PIL import Image, ImageOps

from sources import photo_link


def thumbnail(flat):
    url = photo_link(flat.source, flat.url, flat.photo_url)
    if not url:
        return None
    limit = 1_500_000
    until = monotonic() + 5
    try:
        with requests.get(url, headers={"Referer": flat.url}, stream=True, allow_redirects=False,
                          timeout=(2, 2)) as response:
            if response.status_code != 200 or int(response.headers.get("Content-Length") or 0) > limit:
                return None
            raw = BytesIO()
            for chunk in response.iter_content(32768):
                if raw.tell() + len(chunk) > limit or monotonic() > until:
                    return None
                raw.write(chunk)
        raw.seek(0)
        with Image.open(raw) as source:
            if min(source.size) < 32 or source.width * source.height > 8_000_000:
                return None
            source.draft("RGB", (240, 156))
            source.thumbnail((240, 156))
            small = ImageOps.contain(ImageOps.exif_transpose(source).convert("RGB"), (160, 104))
            canvas = Image.new("RGB", (160, 104), "#F4F3F2")
            canvas.paste(small, ((160-small.width)//2, (104-small.height)//2))
            output = BytesIO()
            canvas.save(output, "JPEG", quality=79)
            return output.getvalue()
    except (requests.RequestException, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


class Thumbnails:
    def __init__(self, enabled, stop):
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="kv-photo") if enabled else None
        self.pending = {}
        self.stop = stop

    def add(self, key, flat):
        if self.pool and flat.photo_url and not self.stop.is_set():
            self.pending[self.pool.submit(thumbnail, flat)] = key

    def finish(self):
        # Downloads overlap the catalogue scan. Slow CDNs get a short grace period at the end.
        remaining = set(self.pending)
        deadline = monotonic() + 4
        while remaining and not self.stop.is_set() and monotonic() < deadline:
            _, remaining = wait(remaining, timeout=min(0.2, max(0, deadline-monotonic())))
        images = {}
        for future, key in self.pending.items():
            if future.done() and not future.cancelled() and future.exception() is None:
                data = future.result()
                if data:
                    images[key] = data
        return images

    def close(self):
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)
