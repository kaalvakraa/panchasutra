"""NSE's indices and the stocks in each, for choosing what the Intraday and End of day scans look at.

The members come from NSE's own list files (refreshed weekly, kept on disk so they work without internet). The names of
the files are irregular, so each is written out here; three indices have no file and are asked of NSE's market page, and
the equal-weight ones hold the same stocks as their parents."""
import csv
import io
import json
import re
import time
import urllib.parse

from sm import market as M

from . import data as D
from . import files

LIST = [
    ('Broad market', 'Nifty 50', 'csv', 'nifty50'),
    ('Broad market', 'Nifty Next 50', 'csv', 'niftynext50'),
    ('Broad market', 'Nifty 100', 'csv', 'nifty100'),
    ('Broad market', 'Nifty 200', 'csv', 'nifty200'),
    ('Broad market', 'Nifty 500', 'csv', 'nifty500'),
    ('Broad market', 'Nifty Total Market', 'csv', 'niftytotalmarket_'),
    ('Broad market', 'Nifty Midcap 50', 'csv', 'niftymidcap50'),
    ('Broad market', 'Nifty Midcap 100', 'csv', 'niftymidcap100'),
    ('Broad market', 'Nifty Midcap 150', 'csv', 'niftymidcap150'),
    ('Broad market', 'Nifty Midcap Select', 'csv', 'niftymidcapselect_'),
    ('Broad market', 'Nifty Smallcap 50', 'csv', 'niftysmallcap50'),
    ('Broad market', 'Nifty Smallcap 100', 'csv', 'niftysmallcap100'),
    ('Broad market', 'Nifty Smallcap 250', 'csv', 'niftysmallcap250'),
    ('Broad market', 'Nifty Microcap 250', 'csv', 'niftymicrocap250_'),
    ('Broad market', 'Nifty LargeMidcap 250', 'csv', 'niftylargemidcap250'),
    ('Broad market', 'Nifty MidSmallcap 400', 'csv', 'niftymidsmallcap400'),
    ('Broad market', 'Nifty500 Multicap 50:25:25', 'csv', 'nifty500Multicap502525_'),
    ('Sectors', 'Nifty Auto', 'csv', 'niftyauto'),
    ('Sectors', 'Nifty Bank', 'csv', 'niftybank'),
    ('Sectors', 'Nifty Private Bank', 'csv', 'nifty_privatebank'),
    ('Sectors', 'Nifty PSU Bank', 'csv', 'niftypsubank'),
    ('Sectors', 'Nifty Financial Services', 'csv', 'niftyfinance'),
    ('Sectors', 'Nifty Financial Services 25/50', 'csv', 'niftyfinancialservices25-50'),
    ('Sectors', 'Nifty Financial Services Ex-Bank', 'csv', 'niftyfinancialservicesexbank_'),
    ('Sectors', 'Nifty MidSmall Financial Services', 'csv', 'niftymidsmallfinancailservice_'),
    ('Sectors', 'Nifty IT', 'csv', 'niftyit'),
    ('Sectors', 'Nifty MidSmall IT & Telecom', 'csv', 'niftymidsmallitAndtelecom_'),
    ('Sectors', 'Nifty Pharma', 'csv', 'niftypharma'),
    ('Sectors', 'Nifty Healthcare', 'csv', 'niftyhealthcare'),
    ('Sectors', 'Nifty MidSmall Healthcare', 'csv', 'niftymidsmallhealthcare_'),
    ('Sectors', 'Nifty FMCG', 'csv', 'niftyfmcg'),
    ('Sectors', 'Nifty Consumer Durables', 'csv', 'niftyconsumerdurables'),
    ('Sectors', 'Nifty Metal', 'csv', 'niftymetal'),
    ('Sectors', 'Nifty Chemicals', 'csv', 'niftyChemicals_'),
    ('Sectors', 'Nifty Oil & Gas', 'csv', 'niftyoilgas'),
    ('Sectors', 'Nifty Realty', 'csv', 'niftyrealty'),
    ('Sectors', 'Nifty Media', 'csv', 'niftymedia'),
    ('Themes', 'Nifty Commodities', 'csv', 'niftycommodities'),
    ('Themes', 'Nifty India Consumption', 'csv', 'niftyconsumption'),
    ('Themes', 'Nifty CPSE', 'csv', 'niftycpse'),
    ('Themes', 'Nifty Energy', 'csv', 'niftyenergy'),
    ('Themes', 'Nifty Infrastructure', 'csv', 'niftyinfra'),
    ('Themes', 'Nifty MNC', 'csv', 'niftymnc'),
    ('Themes', 'Nifty PSE', 'csv', 'niftypse'),
    ('Themes', 'Nifty Services Sector', 'csv', 'niftyservice'),
    ('Themes', 'Nifty India Defence', 'csv', 'niftyindiadefence_'),
    ('Themes', 'Nifty India Digital', 'csv', 'niftyindiadigital_'),
    ('Themes', 'Nifty India Manufacturing', 'csv', 'niftyindiamanufacturing_'),
    ('Themes', 'Nifty India Tourism', 'csv', 'niftyindiatourism_'),
    ('Themes', 'Nifty Capital Markets', 'csv', 'niftyCapitalMarkets_'),
    ('Themes', 'Nifty EV & New Age Automotive', 'csv', 'niftyEv_NewAgeAutomotive_'),
    ('Themes', 'Nifty Core Housing', 'csv', 'niftycorehousing_'),
    ('Themes', 'Nifty Mobility', 'csv', 'niftymobility_'),
    ('Themes', 'Nifty Rural', 'csv', 'niftyRural_'),
    ('Themes', 'Nifty Non-Cyclical Consumer', 'csv', 'niftynon-cyclicalconsumer_'),
    ('Themes', 'Nifty Transportation & Logistics', 'csv', 'niftytransportationandlogistics_'),
    ('Themes', 'Nifty India Railways PSU', 'csv', 'niftyIndiaRailwaysPSU_'),
    ('Themes', 'Nifty India New Age Consumption', 'csv', 'niftyIndiaNewAgeConsumption_'),
    ('Themes', 'Nifty India Select 5 Corporate Groups (MAATR)', 'csv', 'niftyIndiaSelect5CorporateGroupsMAATR_'),
    ('Themes', 'Nifty IPO', 'csv', 'niftyIPO_'),
    ('Themes', 'Nifty India Internet', 'csv', 'niftyIndiaInternet_'),
    ('Themes', 'Nifty Housing', 'site', 'niftyHousing_'),
    ('Strategy', 'Nifty Alpha 50', 'api', 'NIFTY ALPHA 50'),
    ('Strategy', 'Nifty100 Low Volatility 30', 'csv', 'Nifty100LowVolatility30'),
    ('Strategy', 'Nifty100 Quality 30', 'csv', 'nifty100Quality30'),
    ('Strategy', 'Nifty200 Quality 30', 'csv', 'nifty200Quality30_'),
    ('Strategy', 'Nifty200 Momentum 30', 'csv', 'nifty200Momentum30_'),
    ('Strategy', 'Nifty500 Momentum 50', 'csv', 'nifty500Momentum50_'),
    ('Strategy', 'Nifty Midcap150 Momentum 50', 'csv', 'niftymidcap150momentum50_'),
    ('Strategy', 'Nifty50 Value 20', 'api', 'NIFTY50 VALUE 20'),
    ('Strategy', 'Nifty500 Value 50', 'csv', 'nifty500Value50_'),
    ('Strategy', 'Nifty Dividend Opportunities 50', 'csv', 'niftydivopp50'),
    ('Strategy', 'Nifty Growth Sectors 15', 'api', 'NIFTY GROWSECT 15'),
    ('Strategy', 'Nifty50 Equal Weight', 'same', 'Nifty 50'),
    ('Strategy', 'Nifty100 Equal Weight', 'same', 'Nifty 100'),
]
KEEP = 7 * 86400


def names():
    return [{"name": n, "group": g} for g, n, _, _ in LIST]


def known(name):
    return any(n == name for _, n, _, _ in LIST)


def _path(name):
    return D.DIR / "indices" / (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") + ".json")


def _fetch(kind, src):
    if kind in ("csv", "site"):
        host = "nsearchives.nseindia.com/content/indices" if kind == "csv" else "www.niftyindices.com/IndexConstituent"
        t = M.get(f"https://{host}/ind_{src}list.csv", 30).decode("utf-8-sig", "replace")
        rows = [r.get("Symbol", "").strip() for r in csv.DictReader(io.StringIO(t))]
    else:
        d = M.get_json(f"https://www.nseindia.com/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol={urllib.parse.quote(src)}", 30)
        rows = [r["symbol"] for r in d["data"]["data"] if r.get("series") == "EQ"]
    return sorted({s for s in rows if s and not s.upper().startswith("DUMMY") and re.fullmatch(r"[A-Z0-9&\-]+", s)})


def members(name, refresh=False):
    """The index's symbols. From disk while a week old or newer; older ones are used when NSE cannot be reached."""
    row = next((r for r in LIST if r[1] == name), None)
    if row is None:
        raise ValueError(f"There is no index called {name}.")
    if row[2] == "same":
        return members(row[3], refresh)
    p = _path(name)
    try:
        had = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        had = None
    if had and had.get("symbols") and not refresh and time.time() - had.get("fetched", 0) < KEEP:
        return had["symbols"]
    try:
        got = _fetch(row[2], row[3])
        if not got:
            raise ValueError("empty")
    except Exception:
        if had and had.get("symbols"):
            return had["symbols"]
        raise ValueError(f"NSE's list of {name} could not be fetched. Check the internet and try again.") from None
    p.parent.mkdir(parents=True, exist_ok=True)
    files.write(p, json.dumps({"fetched": time.time(), "symbols": got}))
    return got
