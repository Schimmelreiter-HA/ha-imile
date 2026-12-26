"""Canonical parcel shape, status mapping and list helpers.

Pure functions only: no I/O and no Home Assistant objects beyond the config
entry's options. The window, sort and filter helpers at the bottom are
suite-wide and kept identical across carriers.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import logging
import re
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DELIVERED_FILTER_AMOUNT,
    CONF_DELIVERED_FILTER_TYPE,
    COUNTRY_ZONES,
    DEFAULT_DELIVERED_FILTER_AMOUNT,
    DEFAULT_DELIVERED_FILTER_TYPE,
    HISTORY_MAX_EVENTS,
    TRACKING_URL,
    ParcelStatus,
)

_LOGGER = logging.getLogger(__name__)

# iMile's ``trackStage`` -> canonical ParcelStatus.
_STAGE_MAP: dict[int, ParcelStatus] = {
    1001: ParcelStatus.REGISTERED,  # order created, iMile has no parcel yet
    2005: ParcelStatus.IN_TRANSIT,  # picked up from the sender
    2004: ParcelStatus.IN_TRANSIT,  # received at a centre
    1002: ParcelStatus.IN_TRANSIT,  # flights, customs, centres
    1003: ParcelStatus.IN_TRANSIT,  # "Delivery": the text decides, see below
    2060: ParcelStatus.DELIVERED,  # also used for returns: the text decides
    2067: ParcelStatus.DELIVERED,
    2084: ParcelStatus.RETURNING,  # third failed attempt
    1008: ParcelStatus.RETURNING,
    2065: ParcelStatus.RETURNING,  # back at the sender
}
_FINAL_STAGES = frozenset({2084, 1008, 2065})
# Not seen on a real parcel yet: reported once when they decide a status.
_UNSEEN_STAGES = frozenset({2005, 2067, 2084})

# A round that is driven again later; not a failed attempt.
_POSTPONED = r"route not completed|lack of capacity"

# What a scan's text says beyond its stage; the first match wins.
_TEXT_RULES: tuple[tuple[re.Pattern[str], ParcelStatus], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), status)
    for pattern, status in (
        (r"returned to (the )?sender", ParcelStatus.RETURNING),
        (rf"^loading completed|{_POSTPONED}", ParcelStatus.IN_TRANSIT),
        (
            r"^delivered\b|delivered successfully|package was received",
            ParcelStatus.DELIVERED,
        ),
        (r"pickup code|collect your parcel", ParcelStatus.AT_PICKUP_POINT),
        (r"\bout for delivery\b", ParcelStatus.OUT_FOR_DELIVERY),
        (
            r"attempt finished|fail|not at home|cannot be contacted|switch off"
            r"|wrong |^wa-|bad address|refuse|wants to change location"
            r"|bad weather|need to return|invalid number|uncontactable"
            r"|store is closed",
            ParcelStatus.PROBLEM,
        ),
    )
)

# Rows that announce or count something and leave the parcel where it was.
_NOT_A_MOVE = re.compile(
    r"^flight schedule|scheduled to|^scheduled delivery|change of delivery time"
    r"|inventory count|delivery method has been confirmed|^out of sto"
    r"|pick-up task has been cancelled|lost order",
    re.IGNORECASE,
)
_SCHEDULED_DAY = re.compile(r"scheduled to\W*(\d{4}-\d{2}-\d{2})", re.IGNORECASE)

# Logged once per session, so a chatty parcel does not flood the log.
_unmapped_stages_logged: set[str] = set()
_unparseable_times_logged: set[str] = set()
_unseen_logged: set[str] = set()


def _warn_unseen(what: str) -> None:
    """Ask once per session to report a mapping no real parcel has confirmed."""
    if what not in _unseen_logged:
        _unseen_logged.add(what)
        _LOGGER.warning(
            "iMile %s decided a parcel's status, which has not been confirmed on a"
            " real parcel yet; please report whether it was right",
            what,
        )


def event_text(event: dict) -> str | None:
    """Return the scan's text without markup, photo links and phone numbers."""
    text = re.sub(
        r"<div.*?</div>", "", str(event.get("content") or ""), flags=re.DOTALL
    )
    # "You can contact him by clicking +49 ..." and the service hotline.
    text = re.sub(r"You can contact .*|\(iMile Customer Service.*", "", text)
    # A leading centre name, "\u3010Hamburg01\u3011Arrived.", reads as "Hamburg01: Arrived."
    text = re.sub(r"^\s*\u3010<?([^\u3011>]*)>?\u3011\s*", r"\1: ", text)
    text = re.sub(r"\u3010<?([^\u3011>]*)>?\u3011", r"\1", text)
    return re.sub(r"\s+", " ", text).strip(" .:") or None


def _sentence(event: dict) -> str:
    """Return the text the rules read: no markup and no leading centre name."""
    text = re.sub(
        r"<div.*?</div>", "", str(event.get("content") or ""), flags=re.DOTALL
    )
    return re.sub(r"^\s*(\u3010[^\u3011]*\u3011\s*)+|[<>]", "", text).strip()


def map_event_status(event: dict) -> ParcelStatus | None:
    """Return the status a scan puts the parcel in, or ``None`` if it moves nothing."""
    stage = event.get("trackStage")
    number: int | None = None
    sentence = _sentence(event)
    mapped: ParcelStatus | None = None
    if stage is not None:
        try:
            number = int(str(stage))
            mapped = _STAGE_MAP[number]
        except (KeyError, ValueError):
            if str(stage) not in _unmapped_stages_logged:
                _unmapped_stages_logged.add(str(stage))
                _LOGGER.warning(
                    "Unrecognised iMile stage %s (%s); only its text is used",
                    stage,
                    event.get("trackStageTx"),
                )
        else:
            if number in _FINAL_STAGES:
                if number in _UNSEEN_STAGES:
                    _warn_unseen(f"stage {number}")
                return mapped
    if _NOT_A_MOVE.search(sentence):
        return None
    for pattern, status in _TEXT_RULES:
        if pattern.search(sentence):
            if status is ParcelStatus.AT_PICKUP_POINT:
                _warn_unseen("pickup text")
            return status
    if number in _UNSEEN_STAGES:
        _warn_unseen(f"stage {number}")
    elif mapped is ParcelStatus.DELIVERED:
        _warn_unseen(f"stage {number} with an unfamiliar text")
    if mapped is None and re.search(
        r"clearance|received|arrived|shipped", sentence, re.IGNORECASE
    ):
        return ParcelStatus.IN_TRANSIT
    return mapped


def parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO 8601 string to an aware datetime, or ``None`` on failure.

    Naive values are treated as UTC so a list always sorts without crashing on
    a mixed set.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def carrier_zone(raw: dict) -> tzinfo:
    """Return the zone the parcel's scan times are in."""
    name = COUNTRY_ZONES.get(str(raw.get("country") or "").upper())
    return ZoneInfo(name) if name else dt_util.get_default_time_zone()


def _event_timestamp(event: dict, zone: tzinfo) -> str | None:
    """Return the scan's ``time`` as ISO 8601, or ``None``."""
    value = str(event.get("time") or "").strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        if value not in _unparseable_times_logged:
            _unparseable_times_logged.add(value)
            _LOGGER.warning("iMile scan has an unreadable time %r", value)
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed.isoformat()


def _timeline(raw: dict) -> list[tuple[datetime, str, dict]]:
    """Return ``(moment, iso, scan)`` oldest first; undated scans are left out."""
    zone = carrier_zone(raw)
    timeline = []
    # iMile lists the newest first; reversed, scans of the same second stay in order.
    for event in reversed(raw.get("trackInfos") or []):
        if not isinstance(event, dict):
            continue
        timestamp = _event_timestamp(event, zone)
        parsed = parse_iso(timestamp)
        if timestamp is not None and parsed is not None:
            timeline.append((parsed, timestamp, event))
    timeline.sort(key=lambda item: item[0])
    return timeline


def scheduled_day(timeline: list[tuple[datetime, str, dict]]) -> str | None:
    """Return the booked delivery day, as long as nothing has overtaken it."""
    for index in range(len(timeline) - 1, -1, -1):
        match = _SCHEDULED_DAY.search(_sentence(timeline[index][2]))
        if match is None:
            continue
        later = timeline[index + 1 :]
        if any(
            moment.date().isoformat() > match.group(1)
            or map_event_status(event) is ParcelStatus.PROBLEM
            or re.search(_POSTPONED, _sentence(event), re.IGNORECASE)
            for moment, _, event in later
        ):
            return None
        return match.group(1)
    return None


def build_history(raw: dict, *, max_events: int = HISTORY_MAX_EVENTS) -> list[dict]:
    """Build the canonical ``history`` list, oldest first, newest kept."""
    return [
        {
            "timestamp": iso,
            "status": map_event_status(event),
            "raw_status": event_text(event),
        }
        for _, iso, event in _timeline(raw)
    ][-max_events:]


def tracking_url(tracking_code: str | None) -> str | None:
    """Construct the consumer tracking deep-link for a parcel."""
    if not tracking_code:
        return None
    return TRACKING_URL.format(tracking_code=tracking_code)


def _moment(value: Any, zone: tzinfo) -> tuple[datetime, bool, str] | None:
    """Return ``(aware datetime, date_only, text)`` for a carrier time, or ``None``.

    A naive time or a bare date gets ``zone``; an aware time keeps its offset
    and, when it came in as a string, its own spelling.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        moment = datetime.combine(value, time.min, tzinfo=zone)
        return moment, True, moment.isoformat()
    elif isinstance(value, str) and value:
        try:
            if len(value) == 10:
                moment = datetime.combine(
                    date.fromisoformat(value), time.min, tzinfo=zone
                )
                return moment, True, moment.isoformat()
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        if parsed.tzinfo:
            return parsed, False, value
    else:
        return None
    moment = parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)
    return moment, False, moment.isoformat()


def _end_of_day(moment: datetime, zone: tzinfo) -> datetime:
    local = moment.astimezone(zone)
    return datetime.combine(local.date(), time(23, 59, 59), tzinfo=zone)


def planned_window(
    start: Any, end: Any, *, zone: tzinfo
) -> tuple[str | None, str | None]:
    """Return ``(planned_from, planned_to)`` in the canonical window shape.

    ``start`` and ``end`` are ISO strings, dates or datetimes, or ``None``; an
    epoch number must be converted first (see ``to_iso_timestamp``). A window
    keeps both ends. One moment with a time ends at ``23:59:59`` the same local
    day; a date covers ``00:00:00`` to ``23:59:59``; two dates run from the
    first day's start to the last day's end. Equal values are one moment,
    reversed values are swapped, and ``planned_to`` is never set without
    ``planned_from``. ``zone`` is the carrier's own zone: it dates naive times
    and bare dates and decides which day a moment ends on, so a ``Z`` moment
    still ends on the carrier's local day. When nothing is left of that day
    after the moment, there is no ``planned_to``.
    """
    first = _moment(start, zone)
    last = _moment(end, zone)
    if first is None:
        first, last = last, None
    if first is None:
        return None, None

    def closing(moment: tuple[datetime, bool, str]) -> datetime:
        return _end_of_day(moment[0], zone) if moment[1] else moment[0]

    if last is not None and closing(last) < first[0]:
        first, last = last, first
    if last is not None and closing(last) == first[0]:
        last = None

    if last is None:
        end_of_day = _end_of_day(first[0], zone)
        return first[2], end_of_day.isoformat() if end_of_day > first[0] else None
    return first[2], closing(last).isoformat() if last[1] else last[2]


_NO_WINDOW_STATUSES = frozenset(
    {ParcelStatus.AT_PICKUP_POINT, ParcelStatus.RETURNING, ParcelStatus.DELIVERED}
)


def planned_for_status(
    status: ParcelStatus, planned_from: str | None, planned_to: str | None
) -> tuple[str | None, str | None]:
    """Empty the delivery window once the parcel is at its destination or done."""
    if status in _NO_WINDOW_STATUSES:
        return None, None
    return planned_from, planned_to


def is_pickup(
    route_flag: bool | None,
    status: ParcelStatus,
    event_statuses: Iterable[ParcelStatus | None] = (),
) -> bool:
    """Whether the delivery route ends at a pickup point.

    The carrier's own route flag wins; otherwise the parcel having reached
    ``AT_PICKUP_POINT`` at any point counts, so the value survives collection.
    """
    if route_flag:
        return True
    return status is ParcelStatus.AT_PICKUP_POINT or any(
        event is ParcelStatus.AT_PICKUP_POINT for event in event_statuses
    )


def normalize_parcel(
    raw: dict, *, tracking_code: str | None = None, include_history: bool = False
) -> dict:
    """Return a carrier-agnostic parcel dict with the payload under ``raw``.

    The keys are the suite's contract: always all of them, in this order, with
    ``None`` for what iMile does not expose. ``tracking_code`` is the number the
    user asked for; iMile can answer it with a waybill number of its own.
    """
    barcode = tracking_code or raw.get("waybillNo")
    timeline = _timeline(raw)
    moves = [
        (iso, event, status)
        for _, iso, event in timeline
        if (status := map_event_status(event)) is not None
    ]
    status = moves[-1][2] if moves else ParcelStatus.UNKNOWN
    delivered = status is ParcelStatus.DELIVERED
    planned_from, planned_to = planned_for_status(
        status, *planned_window(scheduled_day(timeline), None, zone=carrier_zone(raw))
    )

    return {
        "carrier": "iMile",
        "barcode": barcode,
        "sender": None,
        "receiver": None,
        "contents": None,
        "status": status,
        "raw_status": event_text(moves[-1][1]) if moves else None,
        "delivered": delivered,
        "delivered_at": moves[-1][0] if delivered else None,
        "planned_from": planned_from,
        "planned_to": planned_to,
        "pickup": is_pickup(None, status, (move[2] for move in moves)),
        "pickup_point": None,
        "url": tracking_url(barcode),
        "weight": None,
        "dimensions": None,
        "history": build_history(raw) if include_history else None,
        "raw": dict(raw),
    }


def sort_parcels_by_ts(
    parcels: list[dict], key_field: str, *, descending: bool = False
) -> list[dict]:
    """Return normalised parcels sorted by the ISO timestamp at ``key_field``.

    The suite's sort contract: incoming/outgoing ascending on ``planned_from``,
    delivered descending on ``delivered_at``. Parcels whose value is missing or
    unparseable always sort to the end, regardless of ``descending``.
    """
    with_ts: list[tuple[datetime, dict]] = []
    without_ts: list[dict] = []
    for parcel in parcels:
        parsed = parse_iso(parcel.get(key_field))
        if parsed is None:
            without_ts.append(parcel)
        else:
            with_ts.append((parsed, parcel))
    with_ts.sort(key=lambda item: item[0], reverse=descending)
    return [parcel for _, parcel in with_ts] + without_ts


def apply_delivered_filter(parcels: list[dict], entry: ConfigEntry) -> list[dict]:
    """Trim the delivered list per the entry's retention option.

    ``parcels`` must already be sorted newest-first. ``days`` keeps deliveries
    from the last N days (an unparseable ``delivered_at`` is kept rather than
    silently dropped); the ``parcels`` type keeps the N most recent. Parcels
    stay *tracked* either way — this only controls what the delivered sensor
    shows.
    """
    options = entry.options
    filter_type = options.get(CONF_DELIVERED_FILTER_TYPE, DEFAULT_DELIVERED_FILTER_TYPE)
    amount = int(
        options.get(CONF_DELIVERED_FILTER_AMOUNT, DEFAULT_DELIVERED_FILTER_AMOUNT)
    )
    if filter_type == "days":
        cutoff = datetime.now(UTC) - timedelta(days=amount)
        return [
            parcel
            for parcel in parcels
            if (parsed := parse_iso(parcel.get("delivered_at"))) is None
            or parsed >= cutoff
        ]
    return parcels[:amount]
