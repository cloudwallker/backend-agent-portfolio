"""Shipping-cohort metrics from canonical parcel facts, shared by JSON and CSV."""

import csv
import io
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from flask import Response, jsonify, request

from warehouse import InputError, connect, on_time_percent


MEASURES = (
    "shipped", "delivered", "on_time", "late", "in_transit", "on_time_rate",
    "median_hours", "p95_hours", "mean_late_hours", "max_late_hours",
)
MICROSECONDS_PER_HOUR = 3_600_000_000


def parse_filters(args):
    allowed = {"start", "end", "station", "delivery"}
    if set(args) - allowed or any(len(args.getlist(key)) != 1 for key in args):
        raise InputError("分析筛选仅接受 start、end、station、delivery，每个参数只可出现一次。")
    result = {key: args.get(key) for key in ("start", "end", "station")}
    if "delivery" in args:
        if args["delivery"] not in ("on_time", "late", "in_transit"):
            raise InputError("delivery 仅接受 on_time、late 或 in_transit。")
        result["delivery"] = args["delivery"]
    for key in ("start", "end"):
        value = result[key]
        if value is None:
            continue
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            raise InputError(f"{key} 需要 YYYY-MM-DD 格式的有效日期。") from None
    if result["start"] and result["end"] and result["start"] > result["end"]:
        raise InputError("开始日期不能晚于结束日期。")
    station = result["station"]
    if station is not None and (not 1 <= len(station) <= 100 or any(ord(c) < 32 for c in station)):
        raise InputError("station 需要 1–100 字的单行发运站名称。")
    return result


def rounded_ratio(numerator, denominator, precision):
    return float((Decimal(numerator) / Decimal(denominator)).quantize(precision, rounding=ROUND_HALF_UP))


class Measures:
    def __init__(self):
        self.shipped = 0
        self.on_time = 0
        self.durations = []
        self.total_late = self.max_late = 0

    def add(self, duration, lateness):
        self.shipped += 1
        if duration is not None:
            self.durations.append(duration)
            if lateness > 0:
                self.total_late += lateness
                self.max_late = max(self.max_late, lateness)
            else:
                self.on_time += 1

    def summary(self):
        self.durations.sort()
        count = len(self.durations)
        late = count - self.on_time
        median = p95 = None
        precision = Decimal("0.000000001")
        if count:
            # Doubling the numerator for an odd sample keeps both cases exact until display.
            middle_sum = self.durations[(count - 1) // 2] + self.durations[count // 2]
            median = rounded_ratio(middle_sum, 2 * MICROSECONDS_PER_HOUR, precision)
            nearest_rank = (95 * count + 99) // 100
            p95 = rounded_ratio(self.durations[nearest_rank - 1], MICROSECONDS_PER_HOUR, precision)
        return {
            "shipped": self.shipped, "delivered": count, "on_time": self.on_time,
            "mean_late_hours": rounded_ratio(self.total_late, late * MICROSECONDS_PER_HOUR, precision) if late else None,
            "max_late_hours": rounded_ratio(self.max_late, MICROSECONDS_PER_HOUR, precision) if late else None,
            "late": late, "in_transit": self.shipped - count,
            "on_time_rate": on_time_percent(self.on_time, count), "median_hours": median, "p95_hours": p95,
        }


def report(db, filters):
    predicates = []
    params = []
    for key, predicate in (("start", "f.day >= ?"), ("end", "f.day <= ?"), ("station", "s.station = ?")):
        if filters[key] is not None:
            predicates.append(predicate)
            params.append(filters[key])
    if "delivery" in filters:
        predicates.append({
            "on_time": "f.delivered_at <= f.promised_at",
            "late": "f.delivered_at > f.promised_at",
            "in_transit": "f.delivered_at IS NULL",
        }[filters["delivery"]])
    where = " WHERE " + " AND ".join(predicates) if predicates else ""
    rows = db.execute("""
        SELECT f.day,s.station,f.shipped_at,f.delivered_at,f.promised_at
        FROM parcel_fact f JOIN scan_event s ON s.event_id=f.ship_id
    """ + where, params)
    total = Measures()
    by_day = defaultdict(Measures)
    by_station = defaultdict(Measures)
    for day, station, shipped, delivered, promised in rows:
        duration = lateness = None
        if delivered is not None:
            # The warehouse normalizes both instants to UTC with a trailing Z and 6 fractional digits.
            arrival = datetime.fromisoformat(delivered[:-1])
            delay = arrival - datetime.fromisoformat(promised[:-1])
            lateness = (delay.days * 86400 + delay.seconds) * 1_000_000 + delay.microseconds
            delta = arrival - datetime.fromisoformat(shipped[:-1])
            duration = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
        for group in (total, by_day[day], by_station[station]):
            group.add(duration, lateness)
    return {
        "filters": filters,
        "total": total.summary(),
        "by_station": [{"station": key, **by_station[key].summary()} for key in sorted(by_station)],
        "by_day": [{"day": key, **by_day[key].summary()} for key in sorted(by_day)],
    }


def spreadsheet_text(value):
    # Prefix dangerous names and literal leading apostrophes, so escaping is reversible.
    normalized = unicodedata.normalize("NFKC", value).lstrip().lstrip("\ufeff").lstrip()
    if value.startswith(("'", "\r", "\n", "\t")) or normalized.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def csv_report(data):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("dimension", "key", *MEASURES))
    writer.writerow(("total", "", *(data["total"][key] for key in MEASURES)))
    for dimension in ("station", "day"):
        for group in data["by_" + dimension]:
            writer.writerow((dimension, spreadsheet_text(group[dimension]), *(group[key] for key in MEASURES)))
    return Response(
        "\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="parcel-analytics.csv"'},
    )


def register_analytics(app, path):
    def snapshot():
        filters = parse_filters(request.args)
        with connect(path) as db:
            return report(db, filters)

    @app.get("/api/analytics")
    def analytics_json():
        return jsonify(snapshot())

    @app.get("/api/analytics.csv")
    def analytics_csv():
        return csv_report(snapshot())
