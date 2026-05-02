from __future__ import annotations
import base64
import re
import time
from dataclasses import dataclass

import requests

API_URL = "https://nano-gpt.com/api/v1/chat/completions"

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
NON_RETRYABLE_STATUS = {400, 401, 403, 404, 413}

_FENCE_RE = re.compile(
    r"^\s*```(?:markdown|md)?\s*\n(.*)\n```\s*$",
    re.DOTALL | re.IGNORECASE,
)


@dataclass
class PageConversionError(Exception):
    page_index: int
    attempts: int
    reason: str

    def __str__(self) -> str:
        return f"page {self.page_index + 1}: {self.reason} (after {self.attempts} attempts)"


def _strip_fences(text: str) -> str:
    m = _FENCE_RE.match(text)
    return m.group(1) if m else text


def convert_image_to_markdown(
    png_bytes: bytes,
    *,
    prompt: str,
    model: str,
    api_key: str,
    page_index: int,
    max_attempts: int = 5,
) -> str:
    """Send a page image to the vision API and return markdown.

    Raises PageConversionError after all retries are exhausted.
    """
    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"
    body = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }],
        "temperature": 0,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    last_reason = "unknown"
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.post(
                API_URL, json=body, headers=headers, timeout=(10, 120),
            )
        except requests.RequestException as e:
            last_reason = f"network: {e.__class__.__name__}"
            if attempt == max_attempts:
                break
            time.sleep(min(2 ** (attempt - 1), 30))
            continue

        if resp.status_code == 413:
            raise PageConversionError(
                page_index, attempt,
                "image too large (try lower DPI)",
            )
        if resp.status_code in NON_RETRYABLE_STATUS:
            raise PageConversionError(
                page_index, attempt,
                f"HTTP {resp.status_code}: {resp.text[:200]}",
            )
        if resp.status_code in RETRYABLE_STATUS:
            last_reason = f"HTTP {resp.status_code}"
            if attempt == max_attempts:
                break
            time.sleep(min(2 ** (attempt - 1), 30))
            continue
        if resp.status_code != 200:
            raise PageConversionError(
                page_index, attempt,
                f"unexpected HTTP {resp.status_code}: {resp.text[:200]}",
            )

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError) as e:
            last_reason = f"bad response: {e}"
            if attempt == max_attempts:
                break
            time.sleep(min(2 ** (attempt - 1), 30))
            continue

        return _strip_fences(content).strip()

    raise PageConversionError(page_index, max_attempts, last_reason)
