# ResaleAI

Webová aplikace v Django pro orientační ocenění zboží z druhé ruky, přípravu prodejních nabídek a evidenci jejich výsledků.

## Úvod a cíl projektu

Cílem projektu je usnadnit prodejci přípravu nabídky a přehled o nákladech i dosaženém zisku. Aplikace z údajů o předmětu vytvoří cenový odhad a návrh textu, který může prodejce dále upravit. Volitelně porovnává cenu s aktuálně vystavenými nabídkami na eBay; nejde o potvrzené prodejní ceny. Projekt je vytvořen jako maturitní práce.

## Použité technologie

- **Python 3.10+ a Django 5.2** – serverová logika, URL, formuláře, uživatelské účty, administrace a ORM.
- **SQLite** – výchozí lokální databáze; nastavení podporuje také PostgreSQL.
- **Django Templates, HTML a vlastní CSS** – vykreslování stránek a vzhled aplikace.
- **Bootstrap 5.3 a Bootstrap Icons** – responzivní rozvržení a ikony načítané z CDN.
- **Pillow** – zpracování nahraných fotografií.
- **Requests** – komunikace s eBay Browse API.
- **python-decouple** – konfigurace z proměnných prostředí a souboru `.env`.
- **django-storages** – volitelné S3 úložiště obrázků.
- **Django TestCase a GitHub Actions** – automatické testy a kontrola projektu při změnách.

Rozsahy verzí a další balíčky jsou uvedeny v [requirements.txt](requirements.txt). Některé závislosti (PostgreSQL a S3) jsou potřeba pouze při použití příslušné volitelné konfigurace.

## Jak to funguje

Veřejná část zobrazuje katalog produktů a trendy. Přihlášený prodejce zadá název, kategorii, stav, pořizovací cenu a náklady. Lokální pravidla připraví cenový odhad a návrh titulku a popisu. Pokud jsou nastaveny přihlašovací údaje eBay, aplikace může odhad porovnat s aktivními nabídkami eBay.de. Výsledek se uloží jako soukromá položka účtu, u které lze sledovat stav a po prodeji zapsat skutečné náklady.

```mermaid
flowchart LR
    Uživatel --> Stránky[Django views a formuláře]
    Stránky --> Odhad[Lokální cenová pravidla]
    Stránky -. volitelně .-> Ebay[eBay Browse API]
    Odhad --> ORM[Django ORM]
    Ebay --> ORM
    ORM --> DB[(SQLite nebo PostgreSQL)]
    Stránky --> Šablony[Django templates]
    Šablony --> Prohlížeč
```

Podrobnější popis včetně vztahů databázových modelů je v [docs/ARCHITEKTURA.md](docs/ARCHITEKTURA.md).

## Struktura repozitáře

```text
resale_ai/
├── manage.py                         # příkazová řádka Django
├── requirements.txt                  # Python závislosti
├── .env.example                      # vzor konfigurace bez tajných údajů
├── .gitignore                        # lokální prostředí, databáze a cache
├── README.md                         # úvod a návod ke spuštění
├── LICENSE                           # licence MIT
├── docs/                             # technická dokumentace
├── resale_ai/                        # nastavení, hlavní URL a WSGI
├── products/                         # modely, formuláře, views a aplikační logika
│   ├── migrations/                   # databázová schémata
│   ├── management/commands/           # příkaz seed_data pro ukázková data
│   ├── admin_stats.py                # statistiky administrátorského dashboardu
│   └── tests.py                      # automatické testy aplikace
├── templates/                        # společné a stránkové Django šablony
├── static/css/                       # vlastní styly
└── .github/workflows/ci.yml           # kontroly v GitHub Actions
```

## Instalace a spuštění

Příkazy jsou pro Windows PowerShell a spouštějí se v kořenové složce projektu. Je potřeba Python 3.10 nebo novější.

1. Vytvoř a aktivuj virtuální prostředí:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. Nainstaluj závislosti:

   ```powershell
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   ```

3. Vytvoř databázové tabulky a naplň veřejný katalog ukázkovými daty:

   ```powershell
   python manage.py migrate
   python manage.py seed_data
   ```

   Příkaz `seed_data` přidává ukázkové produkty, trendy a recenze. Volba `python manage.py seed_data --flush` nejprve smaže stávající produkty, recenze a trendy, proto ji používej jen nad daty, která můžeš odstranit.

4. Pro správu katalogu vytvoř administrátorský účet (běžní prodejci se registrují v aplikaci):

   ```powershell
   python manage.py createsuperuser
   ```

5. Spusť vývojový server:

   ```powershell
   python manage.py runserver
   ```

   Otevři <http://127.0.0.1:8000/>. Administrace Django je na <http://127.0.0.1:8000/admin/>.

Pro lokální spuštění není soubor `.env` povinný. Výchozí konfigurace používá SQLite a lokální úložiště `media/`. Pro eBay data vytvoř lokální konfiguraci příkazem `Copy-Item .env.example .env` a doplň `EBAY_CLIENT_ID` a `EBAY_CLIENT_SECRET`; bez těchto údajů funguje cenový odhad z lokálních pravidel. `.env` neukládej do verzování. Výchozí tajný klíč je určen pouze pro místní vývoj, ne pro nasazení.

Za reverzní proxy nastav `TRUST_PROXY_SSL_HEADER=True` pouze tehdy, pokud proxy přepisuje příchozí `X-Forwarded-Proto` na důvěryhodnou hodnotu. Jinak ponech výchozí `False`.

V GitHubu nastav citlivé hodnoty jako **repository secrets** v `Settings → Secrets and variables → Actions` (názvy `EBAY_CLIENT_ID` a `EBAY_CLIENT_SECRET`). Nevkládej jejich hodnoty do README, zdrojových souborů ani `.env.example`. Repozitář neobsahuje nasazovací workflow; samotné uložení secrets proto aplikaci automaticky nenakonfiguruje.

## Ukázka použití

- **Domů, katalog a trendy** (`/`, `/products/`, `/trending/`): prohlížení veřejných produktů, hledání a filtrování katalogu.
- **Registrace a přihlášení** (`/register/`, `/login/`): vytvoření účtu prodejce.
- **Generátor** (`/generate-listing/`): zadání údajů o zboží a zobrazení odhadu, návrhu nabídky a orientačního porovnání cen.
- **Přehled a inventář** (`/dashboard/`, `/my-ai-listings/`): sledování připravených, vystavených a prodaných položek a výsledků.
- **Detail nabídky** (`/my-ai-listings/<id>/`): změna stavu, zadání skutečné prodejní ceny, dopravy a poplatku.
- **Veřejné tržiště** (`/marketplace/`, `/my-favorites/`): nabídky, které prodejce označil jako veřejné, oblíbené položky, profil prodejce a nahlášení nabídky. Veřejně se nikdy nezobrazuje pořizovací cena, poznámky ani zisk.
- **Export CSV** (`/my-ai-listings/export.csv`, `/my-ai-listings/summary.csv`): stažení vlastního inventáře a ekonomického přehledu po měsících a kategoriích.
- **Statistiky platformy** (`/admin-dashboard/`, jen správce): tržby a zisk uživatelů, měsíční vývoj, žebříček prodejců, výsledky podle platformy a kategorie, export všech nabídek.
- **Správa katalogu** (`/admin/`): administrace dostupná účtu se správcovskými oprávněními.

## Cenový odhad a jeho ověření

Odhad je **pravidlový algoritmus, nikoli natrénovaný model**. Koeficienty podle stavu zboží jsou odhadnuty autorem a nejsou empiricky odvozené z prodejních dat. U každé nabídky se ukládá metoda odhadu (`ebay_market` nebo `local_rules`), verze algoritmu, počet porovnaných nabídek a čas. Podrobný popis, omezení a postup validace jsou v [docs/VALIDACE_ALGORITMU.md](docs/VALIDACE_ALGORITMU.md). Chybu odhadu proti referenčním cenám spočítá:

```bash
python manage.py validate_estimates docs/validace/validacni_data.csv
```

## Testy

```bash
python manage.py test products
```

Testy pokrývají výpočty zisku a odhadu, komunikaci s eBay včetně výpadků (časový limit, chyba HTTP, prázdný výsledek, chybějící přihlašovací údaje), vlastnictví záznamů, veřejné tržiště, oblíbené a nahlášení, administrátorský dashboard a export. `EndToEndScenarioTests` prochází celý scénář od registrace přes vystavení a prodej po statistiky správce.

## Možná budoucí vylepšení

- Naplnit a vyhodnotit validační sadu 30–50 položek a podle výsledků upravit koeficienty.
- Doplnit další zdroje tržních dat (např. ceny dokončených prodejů).
- Více fotografií u nabídky, historie ceny a upozornění na zastaralé nabídky.
- Omezení počtu pokusů o přihlášení a procesy pro správu osobních údajů.
- Připravit nasazovací návod pro konkrétní hosting.

## Screenshoty

| | |
|---|---|
| ![Domovská stránka](docs/screenshots/domovska.jpg) | ![Katalog](docs/screenshots/katalog.jpg) |
| ![Generátor nabídky](docs/screenshots/generator.jpg) | ![Detail nabídky](docs/screenshots/detail-nabidky.jpg) |
| ![Inventář](docs/screenshots/inventar.jpg) | ![Veřejné tržiště](docs/screenshots/trziste.jpg) |
| ![Detail na tržišti](docs/screenshots/detail-trziste.jpg) | ![Statistiky správce](docs/screenshots/admin-dashboard.jpg) |

Screenshoty jsou pořízeny s ukázkovými daty (`seed_data` a vygenerované demonstrační nabídky), ne ze skutečného provozu.

## Autor a škola

- Autor: Oliver Plaček
- Škola: SŠPU Opava
- Školní rok: 2026/2027

## Licence

Projekt je dostupný pod licencí MIT. Podrobnosti jsou v souboru [LICENSE](LICENSE).
