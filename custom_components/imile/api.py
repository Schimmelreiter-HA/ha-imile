"""iMile public tracking API client.

The JSON call behind iMile's own tracking page. It needs no account, but it
answers a number it does not know with a captcha request. That request is taken
as "nothing known yet": this integration never answers a captcha.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .const import REQUEST_SPACING_SECONDS, TRACKING_API_URL

_LOGGER = logging.getLogger(__name__)


class ImileApiError(Exception):
    """Raised when an iMile API call returns an unexpected response."""

    def __init__(self, detail: str) -> None:
        """Store the detail that triggered the error."""
        super().__init__(f"iMile API request failed: {detail}")
        self.detail = detail


class ImileApiClient:
    """Client for the public iMile tracking endpoint (no authentication)."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialise the client with an aiohttp session."""
        self._session = session
        self._turn = asyncio.Lock()
        self._captcha_warned = False

    async def async_get_parcel(self, tracking_code: str) -> dict[str, Any] | None:
        """Fetch one parcel, or ``None`` while iMile has nothing to say about it.

        Malformed bodies and refusals raise :class:`ImileApiError`; network
        errors propagate as ``aiohttp.ClientError``.
        """
        # iMile refuses lookups that follow each other within about a second.
        async with self._turn:
            try:
                return await self._fetch(tracking_code)
            finally:
                await asyncio.sleep(REQUEST_SPACING_SECONDS)

    async def _fetch(self, tracking_code: str) -> dict[str, Any] | None:
        async with self._session.post(
            TRACKING_API_URL,
            json={"wayBillNo": tracking_code},
            # Fixes the language of the scan texts, which the mapping reads.
            headers={"lang": "en_US"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            if response.status != 200:
                raise ImileApiError(f"HTTP {response.status}")
            try:
                payload = await response.json(content_type=None)
            except (aiohttp.ClientError, ValueError) as err:
                raise ImileApiError(f"unreadable body ({err})") from err

        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise ImileApiError("unexpected body (no success)")
        parcel = payload.get("resultObject")
        if parcel is None:
            return None
        if not isinstance(parcel, dict):
            raise ImileApiError("unexpected body (resultObject is not an object)")
        if parcel.get("captchaCheck"):
            if not self._captcha_warned:
                self._captcha_warned = True
                _LOGGER.warning(
                    "iMile answered a lookup with a captcha; it does that for a"
                    " number it does not know, but also when it blocks lookups"
                )
            return None
        if not parcel.get("trackInfos"):
            return None
        return parcel
