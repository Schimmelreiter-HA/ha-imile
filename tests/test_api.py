"""Tests for the iMile API client."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.imile.api import ImileApiClient, ImileApiError

from .payloads import ACTIVE_CODE, active_sample, captcha_sample, envelope


@pytest.fixture(autouse=True)
def pause():
    with patch("custom_components.imile.api.asyncio.sleep", AsyncMock()) as sleep:
        yield sleep


def _client(body, status: int = 200) -> ImileApiClient:
    response = MagicMock(status=status)
    response.json = (
        AsyncMock(side_effect=body)
        if isinstance(body, Exception)
        else AsyncMock(return_value=body)
    )
    session = MagicMock()
    session.post.return_value.__aenter__ = AsyncMock(return_value=response)
    session.post.return_value.__aexit__ = AsyncMock(return_value=False)
    return ImileApiClient(session)


async def test_returns_the_parcel_and_spaces_requests(pause):
    client = _client(envelope(active_sample()))
    assert await client.async_get_parcel(ACTIVE_CODE) == active_sample()
    call = client._session.post.call_args.kwargs
    assert call["json"] == {"wayBillNo": ACTIVE_CODE}
    assert call["headers"] == {"lang": "en_US"}
    pause.assert_awaited_once()


@pytest.mark.parametrize(
    "result", [None, captcha_sample(), {**active_sample(), "trackInfos": []}]
)
async def test_nothing_known_is_none(result):
    assert await _client(envelope(result)).async_get_parcel(ACTIVE_CODE) is None


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"status": "failure", "resultCode": "TRACK_QUERY_RATE_LIMIT"},
        {"status": "success", "resultObject": "x"},
        ValueError("no json"),
    ],
)
async def test_malformed_bodies_raise(body, pause):
    with pytest.raises(ImileApiError):
        await _client(body).async_get_parcel(ACTIVE_CODE)
    pause.assert_awaited_once()


async def test_http_error_raises():
    with pytest.raises(ImileApiError):
        await _client({}, 429).async_get_parcel(ACTIVE_CODE)


async def test_a_captcha_answer_warns_once(caplog):
    client = _client(envelope(captcha_sample()))
    await client.async_get_parcel(ACTIVE_CODE)
    await client.async_get_parcel(ACTIVE_CODE)
    assert caplog.text.count("answered a lookup with a captcha") == 1
