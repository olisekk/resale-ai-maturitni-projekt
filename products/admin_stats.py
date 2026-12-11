"""Souhrnné statistiky pro administrátorský dashboard.

Zisk se počítá přes vlastnosti modelu GeneratedListing, aby čísla seděla
s přehledem prodejce (stejná logika poplatků a dopravy).
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.utils import timezone

from .models import (
    Category,
    GeneratedListing,
    ListingReport,
    ListingReportStatus,
    ListingStatus,
    ProductRequest,
    RequestStatus,
    SellingPlatform,
)

ZERO = Decimal("0.00")


def _month_start(dt, back=0):
    """První den měsíce posunutého o `back` měsíců zpět."""
    year, month = dt.year, dt.month - back
    while month <= 0:
        month += 12
        year -= 1
    return dt.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)


def build_admin_stats(months=12):
    now = timezone.now()
    since_30 = now - timedelta(days=30)

    users = User.objects.aggregate(
        total=Count("pk"),
        new_30=Count("pk", filter=Q(date_joined__gte=since_30)),
        sellers=Count("pk", filter=Q(generated_listings__isnull=False), distinct=True),
    )

    listing_counts = GeneratedListing.objects.aggregate(
        total=Count("pk"),
        ready=Count("pk", filter=Q(status=ListingStatus.READY)),
        listed=Count("pk", filter=Q(status=ListingStatus.LISTED)),
        sold=Count("pk", filter=Q(status=ListingStatus.SOLD)),
        public=Count("pk", filter=Q(is_public=True)),
    )

    sold = list(
        GeneratedListing.objects.filter(
            status=ListingStatus.SOLD, actual_sale_price__isnull=False
        ).select_related("owner")
    )

    revenue = ZERO
    profit = ZERO
    invested = ZERO
    per_user = defaultdict(lambda: {"revenue": ZERO, "profit": ZERO, "sold": 0})
    per_category = defaultdict(lambda: {"revenue": ZERO, "profit": ZERO, "sold": 0})
    per_platform = defaultdict(lambda: {"revenue": ZERO, "profit": ZERO, "sold": 0})
    per_month = defaultdict(lambda: {"revenue": ZERO, "profit": ZERO})

    for item in sold:
        sale = Decimal(item.actual_sale_price)
        net = item.realized_net_profit
        revenue += sale
        profit += net
        invested += Decimal(item.original_price)

        for bucket, key in (
            (per_user, item.owner.username),
            (per_category, item.product_category),
            (per_platform, item.selling_platform),
        ):
            bucket[key]["revenue"] += sale
            bucket[key]["profit"] += net
            bucket[key]["sold"] += 1

        when = item.sold_at or item.created_at
        key = (when.year, when.month)
        per_month[key]["revenue"] += sale
        per_month[key]["profit"] += net

    # Časová osa: posledních `months` měsíců, i prázdné měsíce (nuly)
    labels, revenue_series, profit_series = [], [], []
    for back in range(months - 1, -1, -1):
        start = _month_start(now, back)
        data = per_month.get((start.year, start.month), {"revenue": ZERO, "profit": ZERO})
        labels.append(f"{start.month}/{start.year}")
        revenue_series.append(float(data["revenue"]))
        profit_series.append(float(data["profit"]))

    category_names = dict(Category.choices)
    platform_names = dict(SellingPlatform.choices)

    def ranked(bucket, names=None, limit=None):
        rows = [
            {"name": (names or {}).get(k, k), **v}
            for k, v in bucket.items()
        ]
        rows.sort(key=lambda r: r["profit"], reverse=True)
        return rows[:limit] if limit else rows

    avg_margin = (profit / revenue * 100).quantize(Decimal("0.1")) if revenue else ZERO
    sell_through = (
        round(listing_counts["sold"] / listing_counts["total"] * 100)
        if listing_counts["total"] else 0
    )

    return {
        "users": users,
        "listing_counts": listing_counts,
        "sell_through": sell_through,
        "revenue": revenue,
        "profit": profit,
        "invested": invested,
        "avg_margin": avg_margin,
        "avg_profit_per_sale": (profit / len(sold)).quantize(Decimal("0.01")) if sold else ZERO,
        "top_users": ranked(per_user, limit=10),
        "categories": ranked(per_category, category_names),
        "platforms": ranked(per_platform, platform_names),
        "chart": {
            "labels": labels,
            "revenue": revenue_series,
            "profit": profit_series,
            "cat_labels": [c["name"] for c in ranked(per_category, category_names)],
            "cat_profit": [float(c["profit"]) for c in ranked(per_category, category_names)],
        },
        "open_reports": ListingReport.objects.filter(
            status__in=[ListingReportStatus.OPEN, ListingReportStatus.REVIEWING]
        ).count(),
        "open_requests": ProductRequest.objects.exclude(status=RequestStatus.CLOSED).count(),
        "latest_sales": sorted(
            sold, key=lambda i: i.sold_at or i.created_at, reverse=True
        )[:8],
    }
