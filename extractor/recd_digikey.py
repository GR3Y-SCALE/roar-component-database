"""DigiKey enrichment for the RECD extractor (Product Information API v4, 2-legged OAuth).

For each part it looks up the DigiKey PN from the schematic, or failing that the MPN, and fills in:
the cut-tape variant's DigiKey PN, stock and price breaks; the manufacturer; the MPN where the schematic
only had a Value; the datasheet and description where the schematic had none worth showing; and a note
when DigiKey lists the part as anything other than Active.

Credentials come from DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET, or from the env file named in the
config (default ~/.config/recd/digikey.env). Responses are cached on disk (default 12 h) so re-running
the extractor doesn't eat into the 1,000 requests a day DigiKey allows.
"""

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

PACKAGING = [("cut tape", "Cut tape"), ("tape & reel", "Tape & reel"), ("digi-reel", "Digi-Reel"),
             ("tube", "Tube"), ("tray", "Tray"), ("bulk", "Bulk"), ("bag", "Bag"), ("box", "Box")]


class DigiKeyError(Exception):
    pass


def norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def load_credentials(env_file: str | None) -> tuple[str, str] | None:
    cid, secret = os.environ.get("DIGIKEY_CLIENT_ID"), os.environ.get("DIGIKEY_CLIENT_SECRET")
    if cid and secret:
        return cid, secret
    path = Path(env_file or "~/.config/recd/digikey.env").expanduser()
    if not path.exists():
        return None
    env = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    if env.get("DIGIKEY_CLIENT_ID") and env.get("DIGIKEY_CLIENT_SECRET"):
        return env["DIGIKEY_CLIENT_ID"], env["DIGIKEY_CLIENT_SECRET"]
    return None


class Client:
    def __init__(self, client_id: str, secret: str, *, site="AU", currency="AUD", language="en",
                 host="api.digikey.com", cache_dir: Path | None = None, cache_hours: float = 12,
                 min_interval: float = 0.6):
        self.client_id, self.secret = client_id, secret
        self.site, self.currency, self.language, self.host = site, currency, language, host
        self.cache_dir = (cache_dir or Path("~/.cache/recd/digikey").expanduser()) / f"{host}-{site}-{currency}"
        self.cache_seconds = cache_hours * 3600
        self.min_interval = min_interval       # 0.6 s keeps us under the 120 requests a minute limit
        self._token, self._token_expires, self._last = None, 0.0, 0.0
        self.calls = 0                          # requests that actually went to DigiKey

    # -------------------------------------------------- HTTP
    def _token_header(self) -> str:
        if not self._token or time.time() > self._token_expires - 30:
            body = urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self.secret,
                                           "grant_type": "client_credentials"}).encode()
            req = urllib.request.Request(f"https://{self.host}/v1/oauth2/token", data=body,
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    tok = json.load(r)
            except urllib.error.HTTPError as e:
                detail = e.read().decode(errors="replace")[:300]
                hint = (" These look like sandbox credentials; production needs a Production App."
                        if "Invalid clientId" in detail and self.host == "api.digikey.com" else "")
                raise DigiKeyError(f"DigiKey token request failed ({e.code}): {detail}{hint}") from None
            self._token = tok["access_token"]
            self._token_expires = time.time() + float(tok.get("expires_in", 600))
        return f"Bearer {self._token}"

    def _request(self, method: str, path: str, payload: dict | None = None):
        wait = self.min_interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        headers = {"Authorization": self._token_header(), "X-DIGIKEY-Client-Id": self.client_id,
                   "X-DIGIKEY-Locale-Site": self.site, "X-DIGIKEY-Locale-Language": self.language,
                   "X-DIGIKEY-Locale-Currency": self.currency, "Accept": "application/json"}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        req = urllib.request.Request(f"https://{self.host}{path}", data=data, headers=headers, method=method)
        self._last = time.time()
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            detail = e.read().decode(errors="replace")[:300]
            if e.code == 403:
                raise DigiKeyError("DigiKey refused the request (403). Is the app subscribed to "
                                   f"Product Information V4? {detail}") from None
            if e.code == 429:
                raise DigiKeyError("DigiKey rate limit reached (429); try again later. Cached results are kept.") from None
            raise DigiKeyError(f"DigiKey {method} {path} failed ({e.code}): {detail}") from None

    def _cached(self, key: str, fetch):
        path = self.cache_dir / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")
        if path.exists() and time.time() - path.stat().st_mtime < self.cache_seconds:
            return json.loads(path.read_text())["body"]
        body = fetch()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"key": key, "fetched_at": now_utc(), "body": body}))
        return body

    # -------------------------------------------------- API
    def product(self, number: str) -> dict | None:
        """Product details for a DigiKey PN or an MPN that matches one product; None if not found."""
        path = f"/products/v4/search/{urllib.parse.quote(number, safe='')}/productdetails"
        body = self._cached(f"details:{number}", lambda: self._request("GET", path))
        return (body or {}).get("Product")

    def keyword(self, keywords: str, limit: int = 10) -> dict:
        payload = {"Keywords": keywords, "Limit": limit, "Offset": 0}
        return self._cached(f"keyword:{keywords}:{limit}",
                            lambda: self._request("POST", "/products/v4/search/keyword", payload)) or {}


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


# ------------------------------------------------------------------ picking from a product

def packaging_name(name: str) -> str:
    low = (name or "").lower()
    return next((nice for key, nice in PACKAGING if key in low), name or None)


def pick_variation(product: dict, current_pn: str | None) -> dict | None:
    """Cut tape if DigiKey sells it that way, else the variant the schematic named, else the first.
    Marketplace (third-party) listings only when there's nothing else."""
    variations = product.get("ProductVariations") or []
    own = [v for v in variations if not v.get("MarketPlace")] or variations
    for v in own:
        if "cut tape" in ((v.get("PackageType") or {}).get("Name") or "").lower():
            return v
    if current_pn:
        for v in own:
            if (v.get("DigiKeyProductNumber") or "").upper() == current_pn.upper():
                return v
    return own[0] if own else None


def price_breaks(variation: dict) -> list[list]:
    """[[qty, unit price], ...] with quantities going up and no repeats, as the import format wants."""
    out = {}
    for b in variation.get("StandardPricing") or []:
        q, price = b.get("BreakQuantity"), b.get("UnitPrice")
        if isinstance(q, int) and q >= 1 and isinstance(price, (int, float)) and price >= 0:
            out.setdefault(q, round(float(price), 5))
    return [[q, out[q]] for q in sorted(out)]


def describe_matches(products: list[dict], limit: int = 4) -> str:
    """'INA238AIDGSR, INA238AIDGST (Texas Instruments)' from a list of search hits."""
    by_maker = {}
    for p in products:
        maker = (p.get("Manufacturer") or {}).get("Name") or "?"
        mpn = p.get("ManufacturerProductNumber") or "?"
        if mpn not in by_maker.setdefault(maker, []):
            by_maker[maker].append(mpn)
    parts, shown = [], 0
    for maker, mpns in by_maker.items():
        if shown >= limit:
            break
        take = mpns[:max(1, limit - shown)]
        shown += len(take)
        parts.append(f"{', '.join(take)} ({maker})")
    more = sum(len(m) for m in by_maker.values()) - shown
    return "; ".join(parts) + (f"; +{more} more" if more > 0 else "")


def near_matches(search: dict, mpn: str) -> list[dict]:
    """Search hits whose MPN starts with ours: the orderable versions of a base part number."""
    seen, out = set(), []
    for p in (search.get("ExactMatches") or []) + (search.get("Products") or []):
        m = p.get("ManufacturerProductNumber") or ""
        if norm(m).startswith(norm(mpn)) and m not in seen and not p.get("MarketPlace"):
            seen.add(m)
            out.append(p)
    return out


def exact_match(search: dict, mpn: str) -> tuple[dict | None, int]:
    """The one product whose MPN matches exactly. Returns (product or None, how many distinct matches)."""
    candidates = (search.get("ExactMatches") or []) + (search.get("Products") or [])
    seen = {}
    for p in candidates:
        if norm(p.get("ManufacturerProductNumber")) == norm(mpn):
            key = (norm(p.get("ManufacturerProductNumber")), (p.get("Manufacturer") or {}).get("Name"))
            seen.setdefault(key, p)
    return (next(iter(seen.values())) if len(seen) == 1 else None), len(seen)


def _poor_description(part: dict) -> bool:
    d = (part.get("description") or "").strip()
    return not d or " " not in d or norm(d) in (norm(part.get("mpn")), norm(part["_main"].value))


# ------------------------------------------------------------------ enrichment

def drop_notes(part: dict, *tags: str) -> None:
    part["_notes"][:] = [(t, x) for t, x in part["_notes"] if t not in tags]


def apply_product(part: dict, product: dict, looked_up: str) -> None:
    """Merge one DigiKey product into a part (a dict from build_part, before finish())."""
    overridden = part["_overridden"]
    dk_mpn = (product.get("ManufacturerProductNumber") or "").strip()
    maker = ((product.get("Manufacturer") or {}).get("Name") or "").strip()
    source = part["_mpn_source"]

    if dk_mpn and "mpn" not in overridden:
        if source in ("", "value", "value in DigiKey PN"):
            if dk_mpn != part["mpn"]:
                part["_notes"].append(("dk-mpn", f"MPN from DigiKey (the schematic Value says {part['_main'].value})."
                                       if source else "MPN from DigiKey."))
            part["mpn"] = dk_mpn
            drop_notes(part, "mpn-missing", "mpn-from-value")
        elif norm(dk_mpn) != norm(part["mpn"]):
            part["_notes"].append(("dk-mismatch", f"DigiKey says {looked_up} is {dk_mpn}, not {part['mpn']}: "
                                                  "check the schematic's DigiKey PN."))
    if maker and "manufacturer" not in overridden:
        part["manufacturer"] = maker
    sheet = (product.get("DatasheetUrl") or "").strip()
    if sheet.startswith("//"):
        sheet = "https:" + sheet
    if sheet.lower().startswith(("http://", "https://")) and not part.get("datasheet") and "datasheet" not in overridden:
        part["datasheet"] = sheet
    desc = product.get("Description") or {}
    better = (desc.get("DetailedDescription") or desc.get("ProductDescription") or "").strip()
    if better and "description" not in overridden and _poor_description(part):
        part["description"] = better

    current = (part.get("digikey") or {}).get("pn")
    var = pick_variation(product, current)
    if var:
        pn = var.get("DigiKeyProductNumber") or current
        stock = var.get("QuantityAvailableforPackageType")
        if not isinstance(stock, int):
            stock = product.get("QuantityAvailable") if isinstance(product.get("QuantityAvailable"), int) else None
        part["digikey"] = {
            "pn": pn,
            "packaging": packaging_name((var.get("PackageType") or {}).get("Name")),
            "stock": max(stock, 0) if stock is not None else None,
            "price_breaks": price_breaks(var),
            "fetched_at": now_utc(),
        }
        if current and pn and pn.upper() != current.upper():
            part["_notes"].append(("dk-switched", f"The schematic lists {current}; this is the "
                                                  f"{part['digikey']['packaging'] or 'other'} version."))
            drop_notes(part, "tr-only")
        drop_notes(part, "dk-pns")   # the packaging question those notes raised is settled now
        lead = product.get("ManufacturerLeadWeeks")
        if part["digikey"]["stock"] == 0:
            part["_notes"].append(("lead", "Out of stock at DigiKey" + (f"; manufacturer lead time {lead} weeks."
                                                                       if str(lead or "").strip() else ".")))
        moq = var.get("MinimumOrderQuantity")
        if isinstance(moq, int) and moq > 1:
            part["_notes"].append(("moq", f"DigiKey minimum order: {moq}."))
    status = ((product.get("ProductStatus") or {}).get("Status") or "").strip()
    if status and status.lower() != "active":
        part["_notes"].append(("status", f"DigiKey status: {status}."))
    elif product.get("EndOfLife") or product.get("Discontinued"):
        part["_notes"].append(("status", "DigiKey lists this part as end of life / discontinued."))


def enrich(parts: list[dict], client: Client, report: dict) -> None:
    """Look every part up at DigiKey. Problems are collected in report["digikey"] rather than raised,
    except for credential and rate-limit errors, which stop the run (the bundle is written without them)."""
    out = report.setdefault("digikey", {"found": [], "not_found": [], "ambiguous": [], "mismatch": [],
                                        "status": [], "error": None})
    for part in parts:
        if part.get("_no_digikey"):
            continue
        dk_pn = (part.get("digikey") or {}).get("pn")
        mpn = part["mpn"] if part["_mpn_source"] or "mpn" in part["_overridden"] else None
        try:
            product, looked_up = None, None
            if dk_pn:
                product, looked_up = client.product(dk_pn), dk_pn
            if product is None and mpn:
                product, looked_up = client.product(mpn), mpn
                if product is None:
                    search = client.keyword(mpn)
                    product, n = exact_match(search, mpn)
                    if product is None and n > 1:
                        exact = [p for p in (search.get("ExactMatches") or []) + (search.get("Products") or [])
                                 if norm(p.get("ManufacturerProductNumber")) == norm(mpn)]
                        out["ambiguous"].append(part["id"])
                        drop_notes(part, "mpn-from-value")
                        part["_notes"].append(("dk-ambiguous", f"DigiKey has {n} makers of {mpn}, e.g. "
                                               f"{describe_matches(exact, 3)}. Add a DigiKey PN to pick one."))
                        continue
                    if product is None:
                        near = near_matches(search, mpn)
                        if near:
                            out["not_found"].append(part["id"])
                            drop_notes(part, "mpn-from-value")
                            part["_notes"].append(("dk-near", f"No exact {mpn} at DigiKey. Close matches: "
                                                   f"{describe_matches(near)}. Set the one you use with a [[fix]]."))
                            continue
                    if product is not None:
                        # a keyword hit is a summary; fetch the full record by its DigiKey PN
                        var = pick_variation(product, None)
                        if var and var.get("DigiKeyProductNumber"):
                            product = client.product(var["DigiKeyProductNumber"]) or product
        except DigiKeyError as e:
            out["error"] = str(e)
            return
        if product is None:
            out["not_found"].append(part["id"])
            part["_notes"].append(("dk-missing", "Not found at DigiKey" + (f" ({dk_pn or mpn})." if dk_pn or mpn else ".")))
            continue
        apply_product(part, product, looked_up)
        out["found"].append(part["id"])
        if any(t == "dk-mismatch" for t, _ in part["_notes"]):
            out["mismatch"].append(part["id"])
        if any(t == "status" for t, _ in part["_notes"]):
            out["status"].append(part["id"])
