"""Synthetic parcel scans used by both the initial dashboard and CSV download."""

import csv
import io
from datetime import date, timedelta

FIELDS = ("event_id", "parcel_id", "kind", "occurred_at", "promised_at", "station")


def as_csv(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(rows)
    return stream.getvalue()


def samples():
    initial, backfill = [], []
    for offset in range(4):
        day = date(2026, 11, 16) + timedelta(days=offset)
        tomorrow = day + timedelta(days=1)
        for serial in range(1, 7):
            parcel = f"DEMO-{day:%m%d}-{serial:02}"
            promise = f"{tomorrow}T12:00:00+08:00"
            start = (
                parcel + "-S",
                parcel,
                "SHIPPED",
                f"{day}T09:{serial:02}:00+08:00",
                promise,
                "深圳集散中心",
            )
            initial.append(start)
            scheduled_late = serial == 2 and offset % 2 == 0
            arrival = "12:30" if scheduled_late else "08:15"
            initial.append(
                (
                    parcel + "-A",
                    parcel,
                    "ARRIVED",
                    f"{tomorrow}T{arrival}:00+08:00",
                    "",
                    "广州分拨中心",
                )
            )
            hour = "14:20" if serial in (2, 5) else "10:45"
            delivery = (
                parcel + "-D",
                parcel,
                "DELIVERED",
                f"{tomorrow}T{hour}:00+08:00",
                "",
                "广州配送站",
            )
            if serial == 6:
                if offset < 2:
                    backfill.append(delivery)
            else:
                initial.append(delivery)
    initial.extend(
        [
            initial[0],
            ("ERR-01", "DEMO-ERR", "SCANNED", "2026-11-17T12:00:00+08:00", "", "深圳集散中心"),
            ("ERR-02", "DEMO-ERR", "ARRIVED", "2026-11-17T12:00:00", "", "广州分拨中心"),
        ]
    )
    return {
        "initial_csv": as_csv(initial),
        "late_csv": as_csv(backfill),
        "stations_csv": station_sample(),
    }


def station_sample():
    """Three shipping cohorts with deliberately different volumes and transit times."""
    rows = []
    stations = (
        ("东莞南城站", ("15:00", "16:00", "17:00", "18:00", "19:00")),
        ("佛山禅城站", ("14:00", "15:00", None)),
        ("珠海香洲站", ("19:00", None)),
    )
    for day_number in range(23, 26):
        day = date(2026, 11, day_number)
        for station_number, (station, arrivals) in enumerate(stations):
            for sequence, arrival in enumerate(arrivals):
                parcel = f"BI-{day_number}-{station_number}-{sequence}"
                ship_at = f"{day}T08:00:00+08:00"
                promised_at = f"{day}T17:00:00+08:00"
                rows.append((parcel + "-S", parcel, "SHIPPED", ship_at, promised_at, station))
                if arrival:
                    signed_at = f"{day}T{arrival}:00+08:00"
                    rows.append((parcel + "-D", parcel, "DELIVERED", signed_at, "", "收件站"))
    return as_csv(rows)
