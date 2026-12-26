"""Tests for the iMile parcel mapping and the suite-wide list helpers."""

from datetime import UTC, datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.imile.const import (
    CAPABILITIES,
    CONF_DELIVERED_FILTER_AMOUNT,
    CONF_DELIVERED_FILTER_TYPE,
    DOMAIN,
    HISTORY_MAX_EVENTS,
    KNOWN_CAPABILITIES,
    ParcelStatus,
)
from custom_components.imile.parcels import (
    apply_delivered_filter,
    build_history,
    carrier_zone,
    event_text,
    map_event_status,
    normalize_parcel,
    parse_iso,
    sort_parcels_by_ts,
    tracking_url,
)

from .payloads import (
    ORDER,
    OUT,
    RECEIVED,
    active_sample,
    delivered_sample,
    event,
    failed_sample,
    out_for_delivery_sample,
    parcel,
    pickup_sample,
    registered_sample,
    returning_sample,
)

T = "2026-12-23 10:00:00"


@pytest.mark.parametrize(
    ("stage", "text", "expected"),
    [
        (1001, "Order submitted, pending to receive.", ParcelStatus.REGISTERED),
        (2005, "Your order has been picked up.", ParcelStatus.IN_TRANSIT),
        (1002, "【CGN】The flight has taken off.", ParcelStatus.IN_TRANSIT),
        (1002, "Flight Schedule ETD【<HKG>】<2026-12-20 01:20:00>.", None),
        (None, "【CGN】 Clearance start.", ParcelStatus.IN_TRANSIT),
        (None, "Out of stores", None),
        (1003, "Your order has arrived at 【Hamburg01】", ParcelStatus.IN_TRANSIT),
        (1003, "Your order has assigned delivery drvier.", ParcelStatus.IN_TRANSIT),
        (1003, "【Hamburg01】Inventory count scan", None),
        (1003, "【DS】Shipment out for delivery.", ParcelStatus.OUT_FOR_DELIVERY),
        (1003, "Shipment is scheduled to [2026-12-24].", None),
        (1003, "<Bad Address>", ParcelStatus.PROBLEM),
        (1003, "WA-Incorrect House Number", ParcelStatus.PROBLEM),
        (1003, "【Contact Error】need to return.", ParcelStatus.PROBLEM),
        (1003, "Invalid number", ParcelStatus.PROBLEM),
        (1003, "Uncontactable-No Answer/Switched off", ParcelStatus.PROBLEM),
        (1003, "The company/store is closed", ParcelStatus.PROBLEM),
        (1003, "Route not completed", ParcelStatus.IN_TRANSIT),
        (1003, "DA Lack of capacity", ParcelStatus.IN_TRANSIT),
        (1003, "Lost order", None),
        (2060, "Package was returned to the sender", ParcelStatus.RETURNING),
        (2060, "Loading completed. LM vendor: X", ParcelStatus.IN_TRANSIT),
        (2060, "【DS】Your package was received.", ParcelStatus.DELIVERED),
        (
            None,
            "【Wuppertal01】Delivered, receiver type:【Self】.",
            ParcelStatus.DELIVERED,
        ),
        (1008, "Order delivery failed, returning to sender.", ParcelStatus.RETURNING),
        (2065, "【Transit】Return signature", ParcelStatus.RETURNING),
        (None, "Something new", None),
    ],
)
def test_event_status(stage, text, expected):
    assert map_event_status(event(stage, T, text)) is expected


@pytest.mark.parametrize(
    ("scan", "expected", "logged"),
    [
        (event(2005, T, "Picked up."), ParcelStatus.IN_TRANSIT, "stage 2005"),
        (event(2067, T, "Done."), ParcelStatus.DELIVERED, "stage 2067"),
        (event(2084, T, "Third attempt."), ParcelStatus.RETURNING, "stage 2084"),
        (
            event(1003, T, "Please use your pickup code"),
            ParcelStatus.AT_PICKUP_POINT,
            "pickup text",
        ),
        (event(2060, T, "Hm."), ParcelStatus.DELIVERED, "stage 2060 with an unfam"),
    ],
)
def test_unconfirmed_mappings_warn_once(scan, expected, logged, caplog):
    assert map_event_status(scan) is expected
    assert map_event_status(scan) is expected
    assert caplog.text.count(f"iMile {logged}") == 1


def test_confirmed_mappings_do_not_warn(caplog):
    for sample in (delivered_sample, out_for_delivery_sample, failed_sample):
        normalize_parcel(sample())
    assert "decided a parcel's status" not in caplog.text


def test_the_requested_number_is_the_barcode_and_raw_stays_untouched():
    raw = active_sample("PARTNER1")
    result = normalize_parcel(raw, tracking_code="ASKED")
    assert result["barcode"] == "ASKED"
    assert result["url"].endswith("waybillNo=ASKED")
    assert result["raw"] == raw


def test_unknown_stage_warns_once_and_uses_the_text(caplog):
    odd = event(4711, T, "Our delivery associate is out for delivery.")
    assert map_event_status(odd) is ParcelStatus.OUT_FOR_DELIVERY
    assert map_event_status(odd) is ParcelStatus.OUT_FOR_DELIVERY
    assert caplog.text.count("Unrecognised iMile stage 4711") == 1


@pytest.mark.parametrize(
    ("sample", "status"),
    [
        (registered_sample, ParcelStatus.REGISTERED),
        (active_sample, ParcelStatus.IN_TRANSIT),
        (out_for_delivery_sample, ParcelStatus.OUT_FOR_DELIVERY),
        (failed_sample, ParcelStatus.PROBLEM),
        (pickup_sample, ParcelStatus.AT_PICKUP_POINT),
        (returning_sample, ParcelStatus.RETURNING),
        (delivered_sample, ParcelStatus.DELIVERED),
    ],
)
def test_parcel_status(sample, status):
    assert normalize_parcel(sample())["status"] is status


def test_delivered_parcel():
    result = normalize_parcel(delivered_sample("X"))
    assert result["delivered_at"] == "2026-12-23T15:42:10+01:00"
    assert result["url"] == "https://www.imile.com/track?waybillNo=X"
    assert result["pickup"] is False


def test_texts_lose_phone_numbers_and_markup():
    assert event_text(OUT) == "Our delivery associate is out for delivery"
    assert event_text(RECEIVED) == "Köln DC: Your order has been received"
    text = normalize_parcel(delivered_sample())["raw_status"]
    assert text == "Your order has been delivered successfully, Receiver Type:Self"
    assert event_text({}) is None


def test_placeholder_is_unknown():
    result = normalize_parcel({"waybillNo": "X"})
    assert result["status"] is ParcelStatus.UNKNOWN
    assert result["raw_status"] is None
    assert result["planned_from"] is None


def _booked(*later: dict) -> dict:
    booking = event(
        1003, "2026-12-22 20:00:00", "Shipment is scheduled to [2026-12-23] ."
    )
    return normalize_parcel(parcel("X", ORDER, RECEIVED, booking, *later))


def test_the_booked_day_is_the_delivery_window():
    result = _booked()
    assert result["status"] is ParcelStatus.IN_TRANSIT
    assert result["raw_status"] == "Köln DC: Your order has been received"
    assert result["planned_from"] == "2026-12-23T00:00:00+01:00"
    assert result["planned_to"] == "2026-12-23T23:59:59+01:00"
    assert _booked(OUT)["planned_from"] == "2026-12-23T00:00:00+01:00"


def test_a_failed_attempt_or_a_later_day_ends_the_booking():
    failed = event(1003, "2026-12-23 13:00:00", "User not at home")
    moved = event(
        1002, "2026-12-24 08:00:00", "Your order has been shipped from 【DC】."
    )
    postponed = event(1003, "2026-12-23 13:00:00", "Route not completed")
    assert _booked(failed)["planned_from"] is None
    assert _booked(postponed)["planned_from"] is None
    assert _booked(moved)["planned_from"] is None


def test_zones():
    assert str(carrier_zone({"country": "DEU"})) == "Europe/Berlin"
    assert carrier_zone({"country": "BRA"}) is not None
    assert carrier_zone({}) is not None


def test_history_is_sorted_capped_and_skips_bad_scans(caplog):
    scans = [
        event(1002, f"2026-12-01 10:{i:02}:00", f"Arrived {i}.") for i in range(30)
    ]
    raw = parcel("X", *scans, event(1002, "??", ""), event(1002, "", ""))
    raw["trackInfos"].append("junk")
    history = build_history(raw)
    assert build_history(raw) == history
    assert len(history) == HISTORY_MAX_EVENTS
    assert history[-1] == {
        "timestamp": "2026-12-01T10:29:00+01:00",
        "status": ParcelStatus.IN_TRANSIT,
        "raw_status": "Arrived 29",
    }
    assert caplog.text.count("unreadable time") == 1
    with_history = normalize_parcel(raw, include_history=True)
    assert with_history["history"] == history


def test_an_offset_in_the_time_wins():
    raw = parcel("X", event(1002, "2026-12-01T10:00:00+08:00", "x"))
    assert build_history(raw)[0]["timestamp"] == "2026-12-01T10:00:00+08:00"


def test_parse_iso():
    assert parse_iso("2026-05-01T10:00:00").tzinfo is UTC
    assert parse_iso("nonsense") is None
    assert parse_iso(None) is None


def test_tracking_url():
    assert tracking_url(None) is None


# ---------------------------------------------------------------------------
# sort_parcels_by_ts
# ---------------------------------------------------------------------------


def test_sort_parcels_ascending_puts_unparseable_last():
    parcels = [
        {"barcode": "a", "planned_from": "2026-05-02T10:00:00Z"},
        {"barcode": "b", "planned_from": None},
        {"barcode": "c", "planned_from": "2026-05-01T10:00:00Z"},
    ]
    ordered = [p["barcode"] for p in sort_parcels_by_ts(parcels, "planned_from")]
    assert ordered == ["c", "a", "b"]


def test_sort_parcels_descending_still_puts_unparseable_last():
    parcels = [
        {"barcode": "a", "delivered_at": "2026-05-02T10:00:00Z"},
        {"barcode": "b", "delivered_at": "nonsense"},
        {"barcode": "c", "delivered_at": "2026-05-01T10:00:00Z"},
    ]
    ordered = [
        p["barcode"]
        for p in sort_parcels_by_ts(parcels, "delivered_at", descending=True)
    ]
    assert ordered == ["a", "c", "b"]


# ---------------------------------------------------------------------------
# apply_delivered_filter
# ---------------------------------------------------------------------------


def _entry(filter_type: str, amount: int) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        options={
            CONF_DELIVERED_FILTER_TYPE: filter_type,
            CONF_DELIVERED_FILTER_AMOUNT: amount,
        },
        unique_id=DOMAIN,
    )


def _delivered_pair() -> list[dict]:
    now = datetime.now(UTC)
    return [
        {"barcode": "RECENT", "delivered_at": (now - timedelta(days=1)).isoformat()},
        {"barcode": "OLD", "delivered_at": (now - timedelta(days=30)).isoformat()},
    ]


def test_delivered_filter_by_days():
    kept = apply_delivered_filter(_delivered_pair(), _entry("days", 7))
    assert [p["barcode"] for p in kept] == ["RECENT"]


def test_delivered_filter_by_count():
    parcels = _delivered_pair()
    assert apply_delivered_filter(parcels, _entry("parcels", 1)) == parcels[:1]


def test_delivered_filter_keeps_unparseable_timestamp():
    """Better to show a parcel with a broken date than to silently drop it."""
    parcels = [{"barcode": "WEIRD", "delivered_at": "nonsense"}]
    assert apply_delivered_filter(parcels, _entry("days", 7)) == parcels


def test_capabilities_are_known_values():
    """A typo here would silently misreport this carrier on the docs site."""
    assert CAPABILITIES <= KNOWN_CAPABILITIES


def test_capabilities():
    assert {"url", "history", "delivery_window"} == CAPABILITIES
    assert "contents" in KNOWN_CAPABILITIES
    assert "contents" not in CAPABILITIES
