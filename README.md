# iMile Parcel Tracker

Home Assistant integration for parcels delivered by [iMile](https://www.imile.com), a courier that delivers parcels from China in Europe, the Middle East and Latin America. No account needed: the tracking number is enough.

It uses the same entities, statuses and events as the [ha-parcel-integrations](https://ha-parcel-integrations.github.io/) family and is derived from [ha-sunyou](https://github.com/ha-parcel-integrations/ha-sunyou) (MIT). It is not an official part of that family.

## Installation

Copy `custom_components/imile` into `config/custom_components/`, restart Home Assistant, then add **iMile** under *Settings → Devices & services*. Add tracking numbers under *Configure → Parcels*, or with the `imile.track_parcel` action.

## Hand-off

Other integrations can hand parcels over: they call `imile.track_parcel` with `tracking_code` and optionally `contents`, and `imile.untrack_parcel` to take one back. ha-topyou does this on its own once a parcel has arrived in the destination country.

## Entities

| Entity | Meaning |
|---|---|
| Incoming parcels | Parcels under way, full list in `parcels` |
| Parcel `<number>` | One per parcel, the state is its status |
| Next delivery, Deliveries (calendar) | The day iMile has booked for the delivery, when it names one |
| Awaiting pickup, En route to pickup point | Parcels that wait at a pickup point, or did |
| Delivered parcels | Recently delivered parcels |
| Last successful update | Diagnostic |
| Refresh (button) | Poll now |

Polling: every 15 minutes while a parcel is out for delivery, every 45 minutes otherwise, not between midnight and 6 a.m., and not at all when nothing is under way. Several parcels are asked one after the other, because iMile refuses lookups in quick succession.

## Status

| iMile stage | `status` |
|---|---|
| none, or a number iMile does not know | `unknown` |
| 1001 order created | `registered` |
| 2005, 2004, 1002, 1003 | `in_transit` |
| 1003 with "out for delivery" | `out_for_delivery` |
| 1003 with "pickup code" | `at_pickup_point` |
| 1003 with a failed attempt | `problem` |
| 1003 with a round that is postponed | `in_transit` |
| 2060, 2067 | `delivered`, unless the text says it went back to the sender or was only loaded |
| 2084, 1008, 2065 | `returning` |

`raw_status` is iMile's English text, without the driver's phone number.

## Events

`imile_parcel_registered`, `imile_parcel_status_changed`, `imile_parcel_delivered`, `imile_parcel_delivery_time_changed`, also as device triggers. The first update after a start fires none.

## What is confirmed

Seen on real parcels: the answer format and stages 1001, 2004, 1002, 1003, 2060, 1008 and 2065. Not seen yet: stages 2005, 2067 and 2084 and the texts about a pickup point. The first time one of these decides a status, the log asks you to report whether it was right.

iMile answers unknown numbers with a captcha request. The integration never answers it and treats such a number as not known yet. Scan times have no zone: they are read in the recipient country's, or in Home Assistant's own for countries with several.

## Disclaimer

Independent project, not affiliated with iMile. It uses the public, undocumented endpoint of iMile's website, which can change at any time.

## License

[MIT](LICENSE)
