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
        "followup": followup_sample(),
        "manifest": manifest_sample(),
    }


def manifest_sample():
    day, station = "2026-11-07", "南城集货站"
    def shipped(parcel, stamp, site):
        return ("DISPATCH-" + parcel, parcel, "SHIPPED", stamp, day + "T23:00:00+08:00", site)
    rows = [shipped(p, day + "T08:00:00+08:00", station) for p in "ABCDX"]
    rows.append(shipped("E", day + "T14:00:00+08:00", "松山湖集货站"))
    rows.append(("DISPATCH-X-ARR","X","ARRIVED","2026-11-08T07:00:00+08:00","","松山湖集货站"))
    late = shipped("F", day + "T08:05:00+08:00", station)
    return {"day": day, "station": station, "filename": "南城发运计划.csv",
            "csv": "parcel_id\nA\nB\nC\nD\nE\nF\n",
            "scans_csv": as_csv(rows), "late_csv": as_csv([late])}


def followup_sample():
    rows = []
    for i in range(1,11):
        parcel = f"QUEUE-{i:03d}"
        promised = "09:00" if i <= 8 else "10:20"
        station = "南城中转站" if i % 2 else "东城配送站"
        rows.append((parcel+"-S",parcel,"SHIPPED","2026-11-05T06:00:00+08:00",
                     f"2026-11-05T{promised}:00+08:00","中心发运仓"))
        rows.append((parcel+"-A",parcel,"ARRIVED","2026-11-05T08:30:00+08:00","",station))
    receipt = ("QUEUE-008-D","QUEUE-008","DELIVERED","2026-11-05T08:55:00+08:00","","东城配送站")
    return {"reference_at":"2026-11-05T10:00:00+08:00","scans_csv":as_csv(rows),"receipt_csv":as_csv([receipt])}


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
