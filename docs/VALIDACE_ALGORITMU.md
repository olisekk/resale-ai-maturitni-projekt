# Cenový odhad: popis algoritmu a jeho validace

## Co algoritmus je a není

Odhad ceny v `products/ai_engine.py` je **deterministické pravidlové řešení** (verze `pravidla-v2`). Není to model naučený na prodejních datech ani jazykový model. Slovo „AI“ v názvu aplikace označuje automatickou pomoc s přípravou nabídky, nikoli strojové učení.

## Jak se cena určuje

**1. Jsou k dispozici ceny z eBay** (`estimate_method = ebay_market`)

1. `services.fetch_ebay_prices` vyhledá až 50 nabídek s pevnou cenou (`FIXED_PRICE`) na trhu `EBAY_MARKETPLACE_ID` (výchozí `EBAY_DE`).
2. Použijí se jen položky v **EUR**. Z nich se spočítá průměr, **medián**, minimum, maximum a počet.
3. Odhad = **medián** (není-li k dispozici, průměr) × koeficient stavu × (1,03, pokud popis obsahuje např. „limited“, „mint“, „sealed“).
4. Koeficienty stavu: Nové 1,02 · Jako nové 1,00 · Velmi dobrý 0,97 · Dobrý 0,93 · Opotřebený 0,87.
5. Výsledek se **omezí na rozsah** nejnižší až nejvyšší nalezené ceny.

**2. Ceny z eBay nejsou k dispozici** (`estimate_method = local_rules`)

Odhad = pořizovací cena × koeficient stavu (Nové 1,0 · Jako nové 0,92 · Velmi dobrý 0,80 · Dobrý 0,65 · Opotřebený 0,45) + náhodná přirážka 8–35 €. Obsahuje-li popis slova jako „rare“, „limited“, „mint“, „vintage“ nebo „sealed“, vynásobí se výsledek 1,03. Odhad není nikdy nižší než pořizovací cena + 5 €. Výsledek proto obsahuje **náhodnou složku**. Aplikace to uživateli sděluje ve verdiktu. Při validaci se používá pevný seed, takže je měření opakovatelné.

## Odpovědi na otázky k metodice

| Otázka | Odpověď |
|---|---|
| Jsou koeficienty empiricky odvozené? | **Ne.** Jsou odhadnuté autorem. Jejich ověření je účelem validace níže. |
| Jaký statistický postup se používá? | Medián cen aktivních nabídek (odolný vůči přemrštěným nebo podezřele levným nabídkám), omezený na rozsah min–max. Průměr se ukládá a používá pro textový verdikt. |
| Jsou eBay ceny prodejní ceny? | **Ne.** Browse API vrací **aktivní nabídky**, tedy ceny, za které se zboží teprve nabízí. Skutečné prodejní ceny bývají nižší. V aplikaci je to uvedeno ve verdiktu. |
| Co měny? | Započítávají se pouze nabídky v EUR, ostatní se ignorují. |
| Co doprava? | Cena dopravy v nabídkách eBay se do porovnání **nezapočítává**. Doprava se zadává zvlášť a vstupuje do výpočtu zisku. |
| Co když eBay selže? | Časový limit 10 s, chyba HTTP, prázdný výsledek i chybějící přihlašovací údaje vrací `available: False`. Odhad se pak spočítá z lokálních pravidel. Pokrývají to testy `EbayFailureHandlingTests`. |
| Dá se odhad zpětně vysvětlit? | Ano. U každé nabídky se ukládá metoda, verze algoritmu, data z eBay, počet porovnaných nabídek a čas (`estimate_method`, `algorithm_version`, `ebay_*`, `created_at`). |

## Validace

Cílem je zjistit, jak velká je chyba odhadu proti nezávislým cenám. Doporučený postup:

1. Vyber **30–50 položek** z různých kategorií a stavů.
2. Pro každou zapiš do `docs/validace/validacni_data.csv`:
   `name, category, condition, original_price, reference_price` a volitelně `ebay_avg, ebay_median, ebay_lowest, ebay_highest`.
   - `reference_price` je **nezávislá cena**, ideálně skutečná prodejní cena stejného nebo velmi podobného kusu (např. z vlastních prodejů nebo z dokončených prodejů na Vinted/eBay). Nepoužívej cenu, ze které odhad vychází.
   - `category` musí být hodnota z výčtu (např. `Sneakers`, `Fashion`, `Electronics`), `condition` jedna z `New`, `Like New`, `Very Good`, `Good`, `Fair`.
   - Ceny z eBay si zaznamenej v den měření, aby byl výsledek opakovatelný offline.
3. Spusť `python manage.py validate_estimates docs/validace/validacni_data.csv`.
4. Příkaz vypíše **MAE** (průměrná absolutní chyba v €), **MAPE** (průměrná procentní chyba), **medián procentní chyby** a **zkreslení** (kladné = odhad bývá nad skutečností), a to celkem, podle metody a podle kategorie.
5. Výsledky vlož do tabulky níže a podle nich případně uprav koeficienty, pak validaci zopakuj.

### Výsledky měření

> Zatím nezměřeno. Do `validacni_data.csv` je potřeba doplnit skutečná data. Žádná čísla zde nejsou záměrně vymyšlená.

| Skupina | n | MAE [€] | MAPE [%] | Medián [%] | Zkreslení [€] |
|---|---|---|---|---|---|
| celkem | | | | | |
| metoda: ebay | | | | | |
| metoda: pravidla | | | | | |
