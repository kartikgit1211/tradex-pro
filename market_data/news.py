"""Real-only attributed financial news module with explicit unavailable fallback."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx


@dataclass(frozen=True, slots=True)
class NewsHeadline:
    """Single real, attributed external headline (never synthetic)."""

    title: str
    source: str
    url: str
    published_at: str


@dataclass(frozen=True, slots=True)
class NewsFeedResult:
    """News feed response strictly enforcing real headlines or explicit UNAVAILABLE state."""

    status: str  # AVAILABLE | UNAVAILABLE
    attribution: str
    fetched_at: str
    reason: str | None
    headlines: tuple[NewsHeadline, ...]


class PublicNewsFeedAdapter:
    """Fetches public RSS headlines when live HTTP is enabled; returns UNAVAILABLE otherwise."""

    def __init__(
        self,
        *,
        feed_url: str = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=AAPL,MSFT&region=US&lang=en-US",
        source_label: str = "Yahoo Finance RSS",
        allow_live_http: bool = False,
        http_client: httpx.Client | None = None,
        timeout_sec: float = 4.0,
    ) -> None:
        self.feed_url = feed_url
        self.source_label = source_label
        self.allow_live_http = allow_live_http
        self.http_client = http_client
        self.timeout_sec = timeout_sec

    def fetch_headlines(self, limit: int = 10) -> NewsFeedResult:
        """Return real attributed headlines, or explicit UNAVAILABLE without fake news."""
        now_iso = datetime.now(UTC).isoformat()
        if not self.allow_live_http and self.http_client is None:
            return NewsFeedResult(
                status="UNAVAILABLE",
                attribution=self.source_label,
                fetched_at=now_iso,
                reason="Live external HTTP disabled in offline mode; synthetic news is prohibited.",
                headlines=(),
            )

        client = self.http_client
        close_after = False
        if client is None:
            client = httpx.Client(
                timeout=self.timeout_sec, headers={"User-Agent": "TRADEX-PRO/1.0"}
            )
            close_after = True

        try:
            resp = client.get(self.feed_url)
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
            items: list[NewsHeadline] = []
            for item in root.findall("./channel/item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or now_iso).strip()
                if title and link:
                    items.append(
                        NewsHeadline(
                            title=title,
                            source=self.source_label,
                            url=link,
                            published_at=pub,
                        )
                    )
                if len(items) >= limit:
                    break
            if not items:
                return NewsFeedResult(
                    status="UNAVAILABLE",
                    attribution=self.source_label,
                    fetched_at=now_iso,
                    reason="Upstream RSS feed returned zero attributed headlines.",
                    headlines=(),
                )
            return NewsFeedResult(
                status="AVAILABLE",
                attribution=self.source_label,
                fetched_at=now_iso,
                reason=None,
                headlines=tuple(items),
            )
        except Exception as exc:
            return NewsFeedResult(
                status="UNAVAILABLE",
                attribution=self.source_label,
                fetched_at=now_iso,
                reason=(
                    f"News feed unreachable ({type(exc).__name__}); synthetic headlines omitted."
                ),
                headlines=(),
            )
        finally:
            if close_after:
                client.close()
