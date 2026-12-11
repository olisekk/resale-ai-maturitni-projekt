"""Validace cenového odhadu proti nezávislým referenčním cenám.

Použití:
    python manage.py validate_estimates docs/validace/validacni_data.csv

Vstupní CSV (oddělovač `,` nebo `;`, kódování UTF-8) má sloupce:
    name, category, condition, original_price, reference_price
a volitelně ebay_avg, ebay_median, ebay_lowest, ebay_highest (ceny aktivních nabídek eBay
zaznamenané v době měření; příkaz se tak spouští offline a opakovatelně).

`reference_price` je nezávislá cena, např. skutečná prodejní cena stejného
nebo velmi podobného kusu. Řádky bez referenční ceny se přeskočí.
"""
import csv
import random
import statistics
from collections import defaultdict

from django.core.management.base import BaseCommand, CommandError

from products.ai_engine import ALGORITHM_VERSION, calculate_estimated_price
from products.models import Category, Condition

SEED = 42  # bez dat z eBay obsahuje odhad náhodnou složku, seed ji zafixuje


def _int(value):
    value = (value or "").strip()
    return int(float(value.replace(",", "."))) if value else None


def evaluate(rows):
    """Vrátí seznam výsledků a souhrnné metriky. `rows` jsou slovníky z CSV."""
    random.seed(SEED)
    results, skipped = [], 0
    for row in rows:
        reference = _int(row.get("reference_price"))
        original = _int(row.get("original_price"))
        if not reference or reference <= 0 or original is None:
            skipped += 1
            continue
        category = (row.get("category") or "").strip()
        condition = (row.get("condition") or Condition.GOOD).strip()
        if category not in Category.values or condition not in Condition.values:
            raise CommandError(f"Neplatná kategorie nebo stav u položky: {row.get('name')!r}")
        ebay_avg = _int(row.get("ebay_avg"))
        estimate = calculate_estimated_price(
            original, condition,
            ebay_avg=ebay_avg,
            ebay_lowest=_int(row.get("ebay_lowest")),
            ebay_highest=_int(row.get("ebay_highest")),
            ebay_median=_int(row.get("ebay_median")),
        )
        error = estimate - reference
        results.append({
            "name": row.get("name", ""), "category": category,
            "method": "ebay" if ebay_avg else "pravidla",
            "reference": reference, "estimate": estimate,
            "error": error, "ape": abs(error) / reference * 100,
        })
    return results, skipped


def summarize(results):
    if not results:
        return None
    return {
        "n": len(results),
        "mae": statistics.mean(abs(r["error"]) for r in results),
        "mape": statistics.mean(r["ape"] for r in results),
        "median_ape": statistics.median(r["ape"] for r in results),
        "bias": statistics.mean(r["error"] for r in results),
    }


class Command(BaseCommand):
    help = "Porovná cenové odhady s referenčními cenami a vypíše chyby (MAE, MAPE)."

    def add_arguments(self, parser):
        parser.add_argument("csv_path")

    def handle(self, *args, **opts):
        try:
            with open(opts["csv_path"], newline="", encoding="utf-8-sig") as fh:
                sample = fh.read(2048); fh.seek(0)
                delimiter = ";" if sample.count(";") > sample.count(",") else ","
                rows = list(csv.DictReader(fh, delimiter=delimiter))
        except OSError as exc:
            raise CommandError(f"Soubor nelze otevřít: {exc}")

        results, skipped = evaluate(rows)
        total = summarize(results)
        if not total:
            raise CommandError("Žádný řádek nemá vyplněnou referenční cenu (reference_price).")

        out = self.stdout.write
        out(f"Algoritmus: {ALGORITHM_VERSION} · vyhodnoceno {total['n']} položek, přeskočeno {skipped}")
        out("")
        out(f"{'Skupina':<28}{'n':>4}{'MAE [€]':>10}{'MAPE [%]':>10}{'medián [%]':>12}{'zkreslení [€]':>15}")

        def line(label, items):
            s = summarize(items)
            out(f"{label:<28}{s['n']:>4}{s['mae']:>10.1f}{s['mape']:>10.1f}{s['median_ape']:>12.1f}{s['bias']:>15.1f}")

        line("CELKEM", results)
        for key, label in (("method", "metoda"), ("category", "kategorie")):
            groups = defaultdict(list)
            for r in results:
                groups[r[key]].append(r)
            for name in sorted(groups):
                line(f"{label}: {name}", groups[name])
        if total["n"] < 30:
            self.stdout.write(self.style.WARNING(
                f"\nPozor: vzorek má jen {total['n']} položek. Pro věrohodné závěry doporučuji 30–50."))
