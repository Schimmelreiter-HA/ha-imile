"""iMile payloads for the tests.

``active_sample`` starts from a real answer (2026-12-17), with numbers changed.
The scan texts of the others are iMile's own wording; their values are made up.
"""

ACTIVE_CODE = "6121726000001"
DELIVERED_CODE = "6121726000002"
NOT_FOUND_CODE = "6121726000009"


def event(stage: int | None, time: str, content: str) -> dict:
    return {
        "content": content,
        "trackStage": stage,
        "trackStageTx": None,
        "time": time,
        "operateStationName": None,
        "proofs": None,
    }


def parcel(code: str, *events: dict, country: str | None = "DEU") -> dict:
    """Takes the scans oldest first; iMile lists them newest first."""
    return {
        "captchaCheck": False,
        "waybillNo": code,
        "sendSite": "",
        "dispatchStation": "Hamburg01",
        "country": country,
        "lmWaybillNo": None,
        "trackInfos": [*events][::-1],
    }


ORDER = event(1001, "2026-12-17 09:00:14", "Order submitted, pending to receive.")
RECEIVED = event(
    2004, "2026-12-22 06:10:00", "【Köln DC】Your order has been received."
)
OUT = event(
    1003,
    "2026-12-23 09:05:33",
    "Our delivery associate is out for delivery."
    "You can contact him by clicking +49 1500000000.",
)
DONE = event(
    2060,
    "2026-12-23 15:42:10",
    "Your order has been delivered successfully, Receiver Type:【Self】."
    "<div class='viewPic' data-pic='https://example.invalid/1.jpg'>View proof</div>",
)


def registered_sample(code: str = ACTIVE_CODE) -> dict:
    return parcel(code, ORDER)


def active_sample(code: str = ACTIVE_CODE) -> dict:
    return parcel(code, ORDER, RECEIVED)


def out_for_delivery_sample(code: str = ACTIVE_CODE) -> dict:
    return parcel(code, ORDER, RECEIVED, OUT)


def delivered_sample(code: str = DELIVERED_CODE) -> dict:
    return parcel(code, ORDER, RECEIVED, OUT, DONE)


def failed_sample(code: str = ACTIVE_CODE) -> dict:
    return parcel(
        code, ORDER, OUT, event(1003, "2026-12-23 13:20:05", " User not at home")
    )


def pickup_sample(code: str = ACTIVE_CODE) -> dict:
    text = "The parcel has been delivered to Kiosk. Please collect your parcel promptly at Kiosk using your pickup code."
    return parcel(code, ORDER, OUT, event(1003, "2026-12-23 14:00:00", text))


def returning_sample(code: str = ACTIVE_CODE) -> dict:
    text = "Three delivery attempts failed: need to return."
    return parcel(code, ORDER, OUT, event(2084, "2026-12-26 18:00:00", text))


def envelope(result: dict | None) -> dict:
    return {"status": "success", "resultCode": "success", "resultObject": result}


def captcha_sample() -> dict:
    """The real answer to a number iMile does not know."""
    keys = ("waybillNo", "sendSite", "dispatchStation", "country", "trackInfos")
    return {"captchaCheck": True, **dict.fromkeys(keys)}
