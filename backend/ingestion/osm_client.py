"""
OpenStreetMap Overpass API Client
----------------------------------
Fetches industrial facility locations (refineries, power plants, steel plants,
mines, LNG terminals, etc.) from OSM for a given bounding box.

Uses Overpass QL to query nodes, ways, and relations with relevant tags.
"""
import json
import logging
import time
from typing import Optional

import requests
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, shape

logger = logging.getLogger(__name__)

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_TIMEOUT = 60  # seconds


# OSM tag queries for industrial facility types
FACILITY_QUERIES = [
    # Industrial landuse areas
    ('landuse', 'industrial', 'Industrial Zone'),
    ('landuse', 'mining', 'Mining'),
    # Power generation
    ('power', 'plant', 'Power Plant'),
    ('power', 'generator', 'Power Generator'),
    # Man-made structures
    ('man_made', 'works', 'Works/Factory'),
    ('man_made', 'petroleum_well', 'Petroleum Well'),
    ('man_made', 'petroleum_refinery', 'Petroleum Refinery'),
    # Industry-specific
    ('industrial', 'refinery', 'Oil Refinery'),
    ('industrial', 'steel', 'Steel Plant'),
    ('industrial', 'port', 'Industrial Port'),
    ('industrial', 'gas', 'Gas Facility'),
    ('industrial', 'chemical', 'Chemical Plant'),
]


def build_overpass_query(bbox: dict, timeout: int = OVERPASS_TIMEOUT) -> str:
    """
    Compact Overpass QL for industrial facilities in a bbox.

    Uses `nwr` (node+way+relation) shorthand and a small tag set. The old query
    unioned ~100 clauses (incl. case-insensitive name regexes) and Overpass
    rejected it with HTTP 406; this version is accepted.
    """
    bb = f"{bbox['south']},{bbox['west']},{bbox['north']},{bbox['east']}"
    # High-relevance hazardous infrastructure only. Bare landuse=industrial /
    # industrial=* are deliberately excluded — in OSM they blanket every small
    # estate and warehouse cluster in India, which drowns the proximity signal.
    clauses = [
        'nwr["power"="plant"]["plant:source"!~"solar|wind|hydro"]',
        'nwr["man_made"="petroleum_well"]',
        'nwr["man_made"="petroleum_refinery"]',
        'nwr["industrial"="refinery"]',
        'nwr["industrial"="oil"]',
        'nwr["industrial"="gas"]',
        'nwr["industrial"="chemical"]',
        'nwr["industrial"="steel"]',
        'nwr["industrial"="port"]',
    ]
    body = "".join(f"{c}({bb});" for c in clauses)
    return f"[out:json][timeout:{timeout}];({body});out center tags;"


def fetch_osm_facilities(bbox: Optional[dict] = None) -> pd.DataFrame:
    """
    Fetch industrial facilities from OpenStreetMap via Overpass API.

    Args:
        bbox: dict with west, south, east, north. Defaults to all of mainland India.

    Returns:
        pandas DataFrame with facility records.
    """
    if bbox is None:
        bbox = {
            "west": 67.0,
            "south": 6.5,
            "east": 97.5,
            "north": 37.5,
        }

    query = build_overpass_query(bbox)

    print("[OSM] Querying Overpass API for industrial facilities...")
    # Use the shared session — it carries a real User-Agent, without which
    # overpass-api.de's Apache/mod_security front end returns HTTP 406.
    try:
        from common.http import get_session

        session = get_session()
    except Exception:  # noqa: BLE001
        session = requests

    data = None
    for endpoint in (OVERPASS_URL, "https://overpass.kumi.systems/api/interpreter"):
        try:
            response = session.post(
                endpoint, data={"data": query}, timeout=OVERPASS_TIMEOUT + 10
            )
            response.raise_for_status()
            data = response.json()
            break
        except Exception as e:  # noqa: BLE001
            logger.warning("[OSM] %s failed: %s", endpoint, e)
    if data is None:
        logger.warning("[OSM] all Overpass endpoints failed — using seed facilities")
        return _seed_facilities()

    elements = data.get("elements", [])
    print(f"[OSM] Received {len(elements)} elements from Overpass.")

    if not elements:
        return _seed_facilities()

    records = []
    for el in elements:
        tags = el.get("tags", {})
        osm_id = str(el.get("id", ""))

        # Get coordinates: nodes have lat/lon; ways/relations have center
        if el["type"] == "node":
            lat = el.get("lat")
            lon = el.get("lon")
        else:
            center = el.get("center", {})
            lat = center.get("lat")
            lon = center.get("lon")

        if lat is None or lon is None:
            continue

        # Determine facility type from tags
        facility_type = _classify_facility(tags)
        name = tags.get("name") or tags.get("operator") or facility_type

        records.append({
            "name": name,
            "facility_type": facility_type,
            "latitude": float(lat),
            "longitude": float(lon),
            "osm_id": f"{el['type']}/{osm_id}",
            "tags": json.dumps(tags),
            "geom_wkt": f"POINT({lon} {lat})",
        })

    if not records:
        return _seed_facilities()

    df = pd.DataFrame(records)
    # Remove duplicates within ~500m (round to 2 decimal places ≈ 1.1km)
    df["_lat_r"] = df["latitude"].round(2)
    df["_lon_r"] = df["longitude"].round(2)
    df = df.drop_duplicates(subset=["_lat_r", "_lon_r", "facility_type"])
    df = df.drop(columns=["_lat_r", "_lon_r"]).reset_index(drop=True)

    # The AOI box also covers Sri Lanka — drop facilities that fall there.
    try:
        from common.geo import clip_to_india

        before = len(df)
        df = clip_to_india(df)
        if len(df) != before:
            print(f"[OSM] Dropped {before - len(df)} non-India facilities.")
    except Exception as e:  # noqa: BLE001
        logger.warning("[OSM] India clip skipped: %s", e)

    # Always include our known seed facilities (so demo always has anchors)
    seed = _seed_facilities()
    combined = pd.concat([seed, df], ignore_index=True)
    combined = combined.drop_duplicates(subset=["osm_id"])

    print(f"[OSM] Total facilities after merge: {len(combined)}")
    return combined


def _classify_facility(tags: dict) -> str:
    """Determine the facility type from OSM tags."""
    industrial = tags.get("industrial", "")
    landuse = tags.get("landuse", "")
    power = tags.get("power", "")
    man_made = tags.get("man_made", "")
    name = (tags.get("name", "") + tags.get("operator", "")).lower()

    if any(k in name for k in ["refinery", "petrochemical", "petroleum", "lng", "ongc"]):
        return "Oil & Gas"
    if any(k in name for k in ["steel", "iron", "bhilai", "rourkela", "bokaro", "tata steel"]):
        return "Steel Plant"
    if any(k in name for k in ["alumin", "smelter", "nalco", "hindalco"]):
        return "Aluminium Smelter"
    if power in ("plant", "generator"):
        return "Power Plant"
    if landuse == "mining" or man_made == "petroleum_well":
        return "Mining"
    if industrial in ("refinery", "gas"):
        return "Oil & Gas"
    if industrial == "steel":
        return "Steel Plant"
    if any(k in name for k in ["cement", "chemical", "fertilizer"]):
        return "Chemical/Cement"
    if man_made == "works":
        return "Industrial Works"
    return "Industrial Zone"


# Coordinates audited against GEM / OGIM / OSM records of the same named plant (Sep 2026): ten seeds
# that were 3-18 km off were corrected (Mathura, Bina, Barauni, Durgapur, Bokaro, Bhilai,
# Kalinganagar, Sipat, Chandrapur, Angul; Nayara/Vadinar earlier). The rest agreed within 3 km.
_SEED_FACILITIES: list[tuple[str, str, float, float]] = [
    # ── Refineries & oil/gas ────────────────────────────────────────────────
    ("Reliance Jamnagar Refinery", "Oil & Gas", 22.3400, 69.8500),
    ("Nayara (Vadinar) Refinery", "Oil & Gas", 22.3822, 69.7189),  # was 22.47,69.71 (~10 km off); OSM way centre
    ("IOCL Koyali Refinery (Gujarat)", "Oil & Gas", 22.3600, 73.1500),
    ("IOCL Mathura Refinery", "Oil & Gas", 27.3792, 77.6866),
    ("IOCL Panipat Refinery & Petrochem", "Oil & Gas", 29.3600, 76.9800),
    ("IOCL Barauni Refinery", "Oil & Gas", 25.4305, 86.0618),
    ("IOCL Haldia Refinery", "Oil & Gas", 22.0500, 88.1000),
    ("IOCL Paradip Refinery", "Oil & Gas", 20.2700, 86.6200),
    ("IOCL Digboi Refinery", "Oil & Gas", 27.3900, 95.6200),
    ("IOCL Bongaigaon Refinery", "Oil & Gas", 26.4700, 90.5500),
    ("IOCL Gujarat Refinery depot Vadodara", "Oil & Gas", 22.3500, 73.1500),
    ("BPCL Mumbai (Mahul) Refinery", "Oil & Gas", 19.0119, 72.8700),
    ("BPCL Kochi Refinery", "Oil & Gas", 9.9800, 76.2900),
    ("BORL Bina Refinery (BPCL)", "Oil & Gas", 24.2517, 78.1618),
    ("HPCL Mumbai Refinery", "Oil & Gas", 19.0000, 72.9000),
    ("HPCL Visakhapatnam Refinery", "Oil & Gas", 17.6868, 83.2185),
    ("HMEL Bathinda Refinery", "Oil & Gas", 30.0200, 74.8300),
    ("MRPL Mangalore Refinery", "Oil & Gas", 12.9800, 74.8700),
    ("CPCL Chennai (Manali) Refinery", "Oil & Gas", 13.1600, 80.2600),
    ("Numaligarh Refinery (NRL)", "Oil & Gas", 26.6200, 93.7400),
    ("ONGC Hazira Gas Plant", "Oil & Gas", 21.1100, 72.6300),
    ("ONGC Uran Plant", "Oil & Gas", 18.8756, 72.9457),
    ("ONGC Vadodara / Ankleshwar assets", "Oil & Gas", 22.3000, 73.1950),
    ("Shell Hazira LNG Terminal", "Oil & Gas", 21.1077, 72.6308),
    ("Petronet Dahej LNG Terminal", "Oil & Gas", 21.6300, 72.5300),
    ("GAIL Pata Petrochemical (UP)", "Oil & Gas", 26.8700, 79.7200),
    ("GAIL Vijaipur (MP)", "Oil & Gas", 24.4700, 77.3000),
    ("GAIL Nagaram terminal (AP)", "Oil & Gas", 16.5011, 81.9107),
    ("Oil India Baghjan Oilfield", "Oil & Gas", 27.6040, 95.4050),
    ("IOC Jaipur Sitapura Oil Depot", "Oil & Gas", 26.9260, 75.8235),
    # ── Steel ──────────────────────────────────────────────────────────────
    ("SAIL Bhilai Steel Plant", "Steel Plant", 21.1852, 81.3942),
    ("SAIL Bokaro Steel Plant", "Steel Plant", 23.6717, 86.1069),
    ("SAIL Rourkela Steel Plant", "Steel Plant", 22.2200, 84.8700),
    ("SAIL Durgapur Steel Plant", "Steel Plant", 23.5484, 87.2452),
    ("SAIL IISCO Burnpur Steel Plant", "Steel Plant", 23.6600, 86.9500),
    ("Tata Steel Jamshedpur", "Steel Plant", 22.8000, 86.2000),
    ("Tata Steel Kalinganagar", "Steel Plant", 20.9736, 85.9999),
    ("JSW Steel Vijayanagar (Toranagallu)", "Steel Plant", 15.1700, 76.6800),
    ("JSW Steel Dolvi", "Steel Plant", 18.6800, 73.0500),
    ("RINL Visakhapatnam Steel Plant", "Steel Plant", 17.6128, 83.1919),
    ("JSPL Angul Steel Plant", "Steel Plant", 20.8747, 84.9441),
    ("JSPL Raigarh Steel Plant", "Steel Plant", 21.9000, 83.4000),
    ("ArcelorMittal Nippon Steel Hazira", "Steel Plant", 21.1000, 72.6600),
    # ── Thermal power ──────────────────────────────────────────────────────
    ("NTPC Vindhyachal STPS", "Power Plant", 24.1000, 82.6700),
    ("NTPC Korba STPS", "Power Plant", 22.3700, 82.6800),
    ("NTPC Ramagundam STPS", "Power Plant", 18.7600, 79.4700),
    ("NTPC Farakka STPS", "Power Plant", 24.7800, 87.9000),
    ("NTPC Feroze Gandhi Unchahar TPS", "Power Plant", 25.9144, 81.3267),
    ("NTPC Dadri", "Power Plant", 28.5900, 77.6000),
    ("NTPC Talcher Kaniha", "Power Plant", 20.9300, 85.2200),
    ("NTPC Sipat STPS", "Power Plant", 22.1317, 82.2904),
    ("Adani Mundra TPS", "Power Plant", 22.8200, 69.5300),
    ("Tata CGPL Mundra UMPP", "Power Plant", 22.8200, 69.5500),
    ("Reliance Sasan UMPP", "Power Plant", 23.9800, 82.6300),
    ("NLC Neyveli Thermal Power Station", "Power Plant", 11.5928, 79.4714),
    ("Mahagenco Chandrapur TPS", "Power Plant", 20.0063, 79.2900),
    ("Korba Thermal Power Station (CSPGCL)", "Power Plant", 22.3450, 82.7000),
    ("Nagpur / Koradi Thermal Power Station", "Power Plant", 21.2500, 79.1000),
    # ── Petrochem / chemical / fertilizer ─────────────────────────────────
    ("Reliance Dahej Petrochemical Complex", "Chemical/Cement", 21.6800, 72.9800),
    ("Reliance Hazira Petrochemical", "Chemical/Cement", 21.1100, 72.6500),
    ("Deepak Nitrite / GACL Dahej", "Chemical/Cement", 21.7024, 72.5562),
    ("GNFC Bharuch", "Chemical/Cement", 21.7200, 73.0000),
    ("GSFC Vadodara", "Chemical/Cement", 22.3500, 73.1600),
    ("RCF Trombay (Mumbai)", "Chemical/Cement", 19.0200, 72.8800),
    ("IFFCO Kalol", "Chemical/Cement", 23.2500, 72.3500),
    ("IFFCO Phulpur", "Chemical/Cement", 25.5500, 82.0300),
    ("KRIBHCO Hazira", "Chemical/Cement", 21.1200, 72.6600),
    ("Coromandel International Visakhapatnam", "Chemical/Cement", 17.6800, 83.2200),
    ("Tata Chemicals Mithapur", "Chemical/Cement", 22.4000, 69.0000),
    ("LG Polymers Visakhapatnam", "Chemical/Cement", 17.7553, 83.2089),
    ("Escientia Atchutapuram (Anakapalli)", "Chemical/Cement", 17.6100, 82.9600),
    # ── Smelters ─────────────────────────────────────────────────────────
    ("Vedanta BALCO Korba Smelter", "Aluminium Smelter", 22.3500, 82.7200),
    ("NALCO Angul Smelter", "Aluminium Smelter", 20.8400, 85.0970),
    ("Vedanta Aluminium Jharsuguda", "Aluminium Smelter", 21.8544, 84.0066),
    ("Vedanta Lanjigarh Alumina Refinery", "Aluminium Smelter", 19.7200, 83.4200),
    ("Hindalco Renukoot Smelter", "Aluminium Smelter", 24.2200, 83.0300),
    ("Hindalco Hirakud Smelter", "Aluminium Smelter", 21.5300, 83.8700),
    # ── Mining / coalfields (persistent thermal) ─────────────────────────
    ("Jharia Coalfield (BCCL)", "Mining", 23.7500, 86.4200),
    ("Korba Coalfield (SECL)", "Mining", 22.3500, 82.7000),
    ("Singareni Collieries (Telangana)", "Mining", 17.7500, 80.3000),
    ("Talcher Coalfield (MCL)", "Mining", 20.9500, 85.2200),
]


def _seed_facilities() -> pd.DataFrame:
    """
    Curated register of ~80 major Indian industrial facilities used to anchor
    classification when live OSM is unavailable or sparse. Real, permanent
    infrastructure — refineries, steel plants, thermal power stations,
    petrochem/fertilizer complexes, smelters and active coalfields.
    """
    facilities = [
        {"name": n, "facility_type": t, "latitude": la, "longitude": lo,
         "osm_id": f"seed/{i}"}
        for i, (n, t, la, lo) in enumerate(_SEED_FACILITIES, 1)
    ]
    for f in facilities:
        f["tags"] = json.dumps({"name": f["name"], "facility_type": f["facility_type"]})
        f["geom_wkt"] = f"POINT({f['longitude']} {f['latitude']})"
    return pd.DataFrame(facilities)


# ── Unified-schema wrapper ───────────────────────────────────────────────────
# Existing query logic above is untouched; this only reshapes its output to the
# columns shared with the GEM / OGIM sources (see ingestion/facility_schema.py).

def _parse_mw(value) -> Optional[float]:
    """'1320 MW' / '2.4 GW' / '600' -> MW as float (None if unparseable)."""
    import re

    m = re.match(r"\s*([\d.,]+)\s*(kw|mw|gw)?", str(value or ""), re.I)
    if not m:
        return None
    try:
        num = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return num * {"kw": 0.001, "gw": 1000.0}.get((m.group(2) or "mw").lower(), 1.0)


# Extra hazardous-industry coverage (steel/cement/chemical/fertilizer/metal works, flare stacks, oil &
# gas storage tanks). Kept separate so the original query above is untouched; a failure here never
# loses the primary OSM results.
_EXTRA_PRODUCTS = (
    "cement|clinker|steel|iron|sponge|coke|ferro|chemical|fertili|urea|petrochem|plastic|pesticide|"
    "paper|pulp|distill|alcohol|aluminium|alumina|copper|zinc"
)


def build_extra_query(bbox: dict, timeout: int = 90) -> str:
    bb = f"{bbox['south']},{bbox['west']},{bbox['north']},{bbox['east']}"
    clauses = [
        f'nwr["man_made"="works"]["product"~"{_EXTRA_PRODUCTS}"]',
        'nwr["man_made"="flare"]',
        'nwr["man_made"="storage_tank"]["content"~"oil|gas|petroleum|fuel|lpg|crude"]',
    ]
    return f"[out:json][timeout:{timeout}];(" + "".join(f"{c}({bb});" for c in clauses) + ");out center tags;"


def _classify_extra(tags: dict) -> str:
    product = (tags.get("product") or "").lower()
    if tags.get("man_made") == "flare":
        return "Gas Flare Site"
    if tags.get("man_made") == "storage_tank":
        return "Oil & Gas"
    if any(k in product for k in ("steel", "iron", "sponge", "coke", "ferro")):
        return "Steel Plant"
    if any(k in product for k in ("aluminium", "alumina", "copper", "zinc")):
        return "Aluminium Smelter"
    if any(k in product for k in ("cement", "clinker")):
        return "Cement Plant"
    if any(k in product for k in ("chemical", "fertili", "urea", "petrochem", "plastic", "pesticide")):
        return "Chemical/Cement"
    return "Industrial Works"


def fetch_osm_extra(bbox: Optional[dict] = None) -> pd.DataFrame:
    """Steel/cement/chemical/metal works, flare stacks and oil-gas storage tanks (raw OSM shape)."""
    bbox = bbox or {"west": 67.0, "south": 6.5, "east": 97.5, "north": 37.5}
    query = build_extra_query(bbox)
    try:
        from common.http import get_session

        session = get_session()
    except Exception:  # noqa: BLE001
        session = requests
    data = None
    for attempt in range(2):
        for endpoint in (OVERPASS_URL, "https://overpass.kumi.systems/api/interpreter"):
            try:
                r = session.post(endpoint, data={"data": query}, timeout=OVERPASS_TIMEOUT + 60)
                r.raise_for_status()
                data = r.json()
                break
            except Exception as e:  # noqa: BLE001
                logger.warning("[OSM-extra] %s failed: %s", endpoint, e)
        if data is not None:
            break
        time.sleep(8)  # Overpass rate-limits bursts
    if data is None:
        logger.error("[OSM-extra] all endpoints failed - extra industries SKIPPED")
        return pd.DataFrame()
    records = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        c = el if el["type"] == "node" else el.get("center", {})
        lat, lon = c.get("lat"), c.get("lon")
        if lat is None or lon is None:
            continue
        ftype = _classify_extra(tags)
        records.append({
            "name": tags.get("name") or tags.get("operator") or ftype,
            "facility_type": ftype, "latitude": float(lat), "longitude": float(lon),
            "osm_id": f"{el['type']}/{el['id']}", "tags": json.dumps(tags),
            "geom_wkt": f"POINT({lon} {lat})",
        })
    print(f"[OSM-extra] {len(records)} extra industrial features")
    return pd.DataFrame(records)


_NON_THERMAL_SOURCES = {"nuclear", "battery", "solar", "wind", "hydro", "water", "geothermal", "tidal", "wave"}
_BIOMASS_SOURCES = {"biomass", "biogas", "biofuel", "waste", "bagasse", "straw", "husk"}
_HYDRO_NAME = ("hydro", "hydel", "hydroelectric")


def _power_type(tags: dict, name: str, facility_type: str):
    """Refine an OSM power plant's type from its fuel tag: None = cannot burn anything (drop),
    'Biomass Power Plant' = crop-residue/waste fuel (kept, but not used for fire matching)."""
    if facility_type not in ("Power Plant", "Power Generator"):
        return facility_type
    sources = {x.strip().lower() for x in str(tags.get("plant:source") or "").split(";") if x.strip()}
    if sources and sources <= _NON_THERMAL_SOURCES:
        return None
    if sources and sources <= _BIOMASS_SOURCES:
        return "Biomass Power Plant"
    if any(k in (name or "").lower() for k in _HYDRO_NAME):
        return None
    return facility_type


def standardize_osm(df: pd.DataFrame) -> pd.DataFrame:
    """Reshape fetch_osm_facilities()/bundle output to the unified facility schema."""
    from ingestion.facility_schema import empty_frame, finalize

    if df is None or df.empty:
        return empty_frame()
    rows = []
    for r in df.to_dict("records"):
        try:
            tags = json.loads(r.get("tags") or "{}")
        except (TypeError, ValueError):
            tags = {}
        ftype = _power_type(tags, r.get("name"), r.get("facility_type"))
        if ftype is None:
            continue  # nuclear / battery / hydro: no thermal signature
        rows.append({
            "name": r.get("name"),
            "facility_type": ftype,
            "capacity_mw": _parse_mw(tags.get("plant:output:electricity")),
            "fuel_type": tags.get("plant:source") or tags.get("product") or None,
            "status": None,
            "state": tags.get("addr:state") or tags.get("is_in:state"),
            "district": tags.get("addr:district") or tags.get("is_in:district"),
            "latitude": r.get("latitude"),
            "longitude": r.get("longitude"),
            "source": "OSM",
            "source_id": r.get("osm_id"),
            "is_flaring_site": ftype == "Gas Flare Site",
        })
    return finalize(pd.DataFrame(rows))


def load_osm_facilities(bbox: Optional[dict] = None) -> pd.DataFrame:
    """Live OSM (falls back to the curated seed list on Overpass failure) in the unified schema."""
    base = fetch_osm_facilities(bbox)
    extra = fetch_osm_extra(bbox)
    if not extra.empty:
        base = pd.concat([base, extra], ignore_index=True).drop_duplicates(subset=["osm_id"])
    return standardize_osm(base)
