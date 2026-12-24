"""Tests for iMile diagnostics."""

from unittest.mock import MagicMock

from custom_components.imile.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redacts_and_counts(hass):
    """Nothing identifying may survive in what users paste into issues."""
    entry = MagicMock()
    entry.options = {"parcels": [{"tracking_code": "TYZRB0000000001YQ"}]}
    entry.runtime_data.coordinator.data = [
        {
            "barcode": "TYZRB0000000001YQ",
            "sender": None,
            "receiver": None,
            "contents": "Running shoes",
            "status": "out_for_delivery",
            "raw": {
                "waybillNo": "TYZRB0000000001YQ",
                "lmWaybillNo": "00340434161094000001",
                "country": "DEU",
                "trackInfos": [{"content": "Signed by X", "trackStage": 2060}],
            },
        }
    ]
    entry.runtime_data.coordinator.delivered = []
    entry.runtime_data.coordinator.delivered_codes = set()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["counts"] == {
        "incoming_active": 1,
        "delivered": 0,
        "skipped_from_fetch": 0,
    }
    # tracking codes and payload PII are redacted, at every nesting level
    assert result["entry_options"]["parcels"][0]["tracking_code"] == "**REDACTED**"
    assert result["incoming"][0]["barcode"] == "**REDACTED**"
    assert result["incoming"][0]["contents"] == "**REDACTED**"
    raw = result["incoming"][0]["raw"]
    assert raw["waybillNo"] == raw["lmWaybillNo"] == "**REDACTED**"
    assert raw["trackInfos"] == [{"content": "**REDACTED**", "trackStage": 2060}]
    assert result["incoming"][0]["status"] == "out_for_delivery"
    assert raw["country"] == "DEU"
