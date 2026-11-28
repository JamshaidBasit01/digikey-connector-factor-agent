"""Turn a Digi-Key Product Information v4 product record into a normalized Part.

Each normalized characteristic keeps the listing text it came from, the
parameter name, and whether it was stated or inferred.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from . import units
from .categories import APP_B2B, APP_FPC, APP_SEP, APP_W2B, APP_W2W, application_set  # noqa: F401
from .models import Part, PriceBreak, SpecValue

# Canonical field -> Digi-Key parameter names (case-insensitive) that carry it.
ALIASES: dict[str, list[str]] = {
    "positions": ["number of positions"],
    "positions_loaded": ["number of positions loaded"],
    "rows": ["number of rows"],
    "connector_type": ["connector type"],
    "contact_type": ["contact type"],
    "style": ["style", "connector style"],
    "mounting_raw": ["mounting type"],
    "termination": ["termination", "contact termination"],
    "pitch": ["pitch", "pitch - mating"],
    "row_spacing": ["row spacing", "row spacing - mating"],
    "fastening": ["fastening type", "locking feature", "lock type"],
    "features": ["features"],
    "ingress": ["ingress protection"],
    "current": ["current rating (amps)", "current rating", "current rating (max)"],
    "voltage": ["voltage rating", "voltage rating - dc", "voltage - rated"],
    "temperature": ["operating temperature"],
    "wire_gauge": ["wire gauge", "wire gauge or range - awg", "wire gauge or range"],
    "contact_size": ["contact size", "terminal size", "contact width", "tab width", "contact series"],
    "housing_material": ["housing material", "insulation material", "material"],
    "contact_material": ["contact material"],
    "contact_finish": ["contact finish", "contact finish - mating"],
    "color": ["color", "insulation color"],
    "flammability": ["material flammability rating"],
    "ffc_type": ["flat flex type"],
    "cable_thickness": ["cable thickness", "ffc, fcb thickness", "ffc, fpc thickness"],
    "contact_side": ["connector/contact type", "contact location", "contact side"],
    "stacking_height": ["mated stacking heights", "mated height", "stacking height"],
    "height_above_board": ["height above board"],
    "shrouding": ["shrouding"],
    "usage": ["connector usage", "applications"],
}

# Parameters that are mapped above or carry no fit/function meaning.
NON_COMPARABLE = {"packaging", "part status", "series", "base product number", "mfr", "manufacturer",
                  "for use with/related products", "accessory type", "other names"}


def _https(url: Optional[str]) -> Optional[str]:
    """Return a safe absolute http(s) URL, or None. Rejects javascript:, data:, file: and the like."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    if not re.match(r"^https?://[^\s<>\"'`]+$", url, re.I):
        return None
    return url


def _flatten_category(cat: Optional[dict]) -> list[str]:
    out: list[str] = []
    node = cat
    while isinstance(node, dict) and node.get("Name"):
        out.append(node["Name"])
        children = node.get("ChildCategories") or []
        node = children[0] if children else None
    return out


def _title(text: str) -> str:
    return " ".join(w if w.isupper() else w.capitalize() for w in text.split())


class _Builder:
    def __init__(self, params: dict[str, tuple[str, str]], url: Optional[str]):
        self.params = params  # lower name -> (original name, value)
        self.url = url
        self.specs: dict[str, SpecValue] = {}

    def lookup(self, key: str) -> Optional[tuple[str, str]]:
        for alias in ALIASES.get(key, []):
            hit = self.params.get(alias)
            if hit and not units.is_missing(hit[1]):
                return hit
        return None

    def src(self, pname: str) -> str:
        return f'Digi-Key listing: "{pname}"'

    def put(self, key, raw, value, pname, inferred=False, note=""):
        if value is None:
            return
        self.specs[key] = SpecValue(
            raw=units.clean(raw),
            value=value,
            source=self.src(pname) if pname else "Derived",
            source_url=self.url,
            inferred=inferred,
            note=note,
        )

    def simple(self, key, parser, out_key=None):
        hit = self.lookup(key)
        if hit:
            self.put(out_key or key, hit[1], parser(hit[1]), hit[0])
        return hit


def _norm_text(t: str) -> str:
    return _title(re.sub(r"\s+", " ", units.clean(t)))


def _mounting(raw: str) -> tuple[Optional[str], Optional[str]]:
    """Split 'Through Hole, Right Angle' into (mount class, orientation)."""
    t = raw.lower()
    if "free hanging" in t or "in-line" in t or "cable mount" in t:
        mount = "Free Hanging (In-Line)"
    elif "panel" in t:
        mount = "Panel Mount"
    elif "surface mount" in t or "smd" in t or "smt" in t:
        mount = "Through Hole + Surface Mount" if "through hole" in t else "Surface Mount"
    elif "press-fit" in t or "press fit" in t:
        mount = "Press-Fit"
    elif "through hole" in t:
        mount = "Through Hole"
    else:
        mount = _norm_text(raw)
    orient = None
    if "right angle" in t:
        orient = "Right Angle"
    elif "vertical" in t:
        orient = "Vertical"
    elif "horizontal" in t:
        orient = "Horizontal"
    return mount, orient


def _gender(raw: str) -> Optional[str]:
    t = raw.lower()
    if "hermaphrodit" in t or "genderless" in t:
        return "Hermaphroditic"
    if "non-gendered" in t or "non gendered" in t:
        return "Non-Gendered (housing)"
    if re.search(r"(?<!fe)male", t) and "female" in t:
        return "Male or Female"
    if "female" in t or "socket" in t or "fork" in t:
        return "Female"
    if "male" in t or "pin" in t or "blade" in t or "tab" in t:
        return "Male"
    return None


_CTYPE_WORDS = [
    ("header", "Header"),
    ("receptacle", "Receptacle"),
    ("plug", "Plug"),
    ("cap", "Cap"),
    ("housing", "Housing"),
    ("socket", "Socket"),
]


def _connector_type(raw: str) -> str:
    t = raw.lower()
    found = [name for word, name in _CTYPE_WORDS if re.search(rf"\b{word}", t)]
    if found:
        return found[0]
    return _norm_text(raw)


def _contact_side(raw: str) -> Optional[str]:
    t = raw.lower()
    if "dual" in t or "both" in t or ("top" in t and "bottom" in t):
        return "Dual (top and bottom)"
    if "1 sided" in t or "1-sided" in t or "single" in t:
        return "Single-sided (vertical)"
    if "bottom" in t:
        return "Bottom"
    if "top" in t:
        return "Top"
    return None


def _style_apps(style: str) -> set[str]:
    """Digi-Key 'Style' -> set of applications.

    'Board to Cable/Wire' -> {W2B}; 'Cable/Wire to Cable/Wire' -> {W2W};
    'Board to Board or Cable' -> {B2B, W2B}; 'Cable/Wire to Cable/Wire or Board' -> {W2W, W2B}.
    """
    s = style.lower().replace("cable/wire", "cable").replace("wire/cable", "cable").replace("wire", "cable")
    s = s.replace("-", " ")
    apps: set[str] = set()
    m = re.match(r"\s*(board|cable)\s+to\s+(.+)", s)
    if not m:
        return apps
    left = m.group(1)
    for right in re.split(r"\s+or\s+|,", m.group(2)):
        right = right.strip()
        if not right:
            continue
        right = "board" if "board" in right else "cable" if "cable" in right else right
        pair = {left, right}
        if pair == {"board"}:
            apps.add(APP_B2B)
        elif pair == {"cable"}:
            apps.add(APP_W2W)
        elif pair == {"board", "cable"}:
            apps.add(APP_W2B)
    return apps


def _application(style: Optional[str], category_text: str) -> tuple[Optional[str], bool]:
    """Return ('Board-to-Board / Wire-to-Board', inferred?) or (None, False)."""
    if style:
        apps = _style_apps(style)
        if apps:
            return APP_SEP.join(sorted(apps)), False
    c = category_text.lower()
    if "ffc" in c or "fpc" in c or "flat flex" in c:
        return APP_FPC, False
    if "board to board" in c or "mezzanine" in c:
        return APP_B2B, True
    if "wire to board" in c or "board in" in c:
        return APP_W2B, True
    return None, False


def _thickness(raw: str):
    """'0.30mm' -> 0.3 ; '0.13mm ~ 0.38mm' -> (0.13, 0.38)."""
    t = units.clean(raw)
    nums = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*mm", t)]
    if len(nums) >= 2 and ("~" in t or " to " in t):
        return (min(nums[:2]), max(nums[:2]))
    return units.parse_length_mm(t)


# Digi-Key leaf categories that hold connector bodies; everything else (contacts, accessories,
# jumpers/cables, D-Sub, circular, terminal blocks, ...) is out of scope for this analysis.
_BODY_LEAF = re.compile(
    r"connector housings|connectors - housings|headers|arrays, edge type, mezzanine|free hanging, panel mount|"
    r"board in, direct wire to board|ffc, fpc \(flat flexible\) connector", re.I)
_NOT_BODY = re.compile(
    r"accessor|contacts|jumper|cable|tool|backshell|adapter|d-sub|circular|terminal block|usb|memory|"
    r"lighting|switch|kit", re.I)


def is_connector_body(category_path: list[str], params: dict[str, tuple[str, str]]) -> tuple[bool, str]:
    leaf = category_path[-1] if category_path else ""
    if "accessory type" in params:
        return False, f"accessory ({params['accessory type'][1]})"
    if not leaf:
        return False, "category not listed"
    if _NOT_BODY.search(leaf) and "ffc, fpc (flat flexible) connector" not in leaf.lower():
        return False, f"out-of-scope category ({leaf})"
    if not _BODY_LEAF.search(" / ".join(category_path)):
        return False, f"out-of-scope category ({leaf})"
    return True, ""


_LOCK_WORDS = [
    ("flip", "Flip Lock"),
    ("slide", "Slider"),
    ("zif", "ZIF"),
    ("lif", "LIF"),
    ("locking ramp", "Locking Ramp"),
    ("ramp", "Locking Ramp"),
    ("latch", "Latch"),
    ("push-pull", "Push-Pull"),
    ("friction", "Friction"),
    ("screw", "Screw"),
    ("bayonet", "Bayonet"),
    ("snap", "Snap"),
]


def _lock(raw: str) -> str:
    t = raw.lower()
    for word, name in _LOCK_WORDS:
        if word in t:
            return name
    return _norm_text(raw)


def product_to_part(product: dict, *, currency: str, retrieved_at: str, data_origin: str) -> Part:
    params: dict[str, tuple[str, str]] = {}
    for p in product.get("Parameters") or []:
        name = units.clean(p.get("ParameterText") or p.get("Parameter") or "")
        val = units.clean(p.get("ValueText") or p.get("Value") or "")
        if name:
            params[name.lower()] = (name, val)

    url = _https(product.get("ProductUrl"))
    cat_path = _flatten_category(product.get("Category"))
    cat_text = " / ".join(cat_path)
    desc = product.get("Description") or {}
    description = units.clean(desc.get("DetailedDescription") or desc.get("ProductDescription") or "")
    b = _Builder(params, url)

    # Counts and geometry
    b.simple("positions", units.parse_int)
    hit = b.lookup("positions_loaded")
    if hit:
        if hit[1].strip().lower() == "all" and b.specs.get("positions"):
            b.put("positions_loaded", hit[1], b.specs["positions"].value, hit[0], note="'All' = every position")
        else:
            b.put("positions_loaded", hit[1], units.parse_int(hit[1]), hit[0])
    b.simple("rows", units.parse_int)
    b.simple("pitch", units.parse_length_mm)
    b.simple("row_spacing", units.parse_length_mm)
    b.simple("cable_thickness", _thickness)
    b.simple("stacking_height", units.parse_length_mm)
    b.simple("height_above_board", units.parse_length_mm)

    # Type, gender, mounting, orientation
    ct = b.lookup("connector_type")
    if ct:
        b.put("connector_type", ct[1], _connector_type(ct[1]), ct[0])
    gender = None
    hit = b.lookup("contact_type")
    if hit and _gender(hit[1]):
        gender = _gender(hit[1])
        b.put("contact_gender", hit[1], gender, hit[0])
    elif ct and _gender(ct[1]):
        b.put("contact_gender", ct[1], _gender(ct[1]), ct[0], inferred=True,
              note="Gender read from connector type text")

    side_hit = b.lookup("contact_side") or (ct if ct and _contact_side(ct[1]) else None)
    if side_hit and _contact_side(side_hit[1]):
        b.put("contact_side", side_hit[1], _contact_side(side_hit[1]), side_hit[0])

    mhit = b.lookup("mounting_raw")
    if mhit:
        mount, orient = _mounting(mhit[1])
        b.put("mounting", mhit[1], mount, mhit[0])
        if orient:
            b.put("orientation", mhit[1], orient, mhit[0])
        elif mount == "Free Hanging (In-Line)":
            b.put("orientation", mhit[1], "N/A (free hanging)", mhit[0], inferred=True,
                  note="Free-hanging connectors have no PCB orientation")
        elif mount in ("Through Hole", "Surface Mount", "Press-Fit", "Through Hole + Surface Mount"):
            b.put("orientation", mhit[1], "Vertical", mhit[0], inferred=True,
                  note="No right-angle designation listed; vertical assumed")

    hit = b.lookup("termination")
    if hit:
        t = hit[1].lower()
        val = ("Crimp" if "crimp" in t else "IDC" if ("idc" in t or "displacement" in t)
               else "Press-Fit" if "press" in t else "Solder" if "solder" in t else _norm_text(hit[1]))
        b.put("termination", hit[1], val, hit[0])

    style_hit = b.lookup("style")
    app_from_style = _application(style_hit[1], "")[0] if style_hit else None
    if app_from_style:
        b.put("application", style_hit[1], app_from_style, style_hit[0])
    else:
        app, app_inferred = _application(None, cat_text)
        leaf = (cat_path[-1] if cat_path else "").lower()
        if app:
            b.put("application", cat_text, app, None, inferred=app_inferred,
                  note="Derived from Digi-Key category")
            b.specs["application"].source = f"Digi-Key category: {cat_text}"
        elif "housing" in leaf and b.specs.get("mounting") and b.specs["mounting"].value == "Free Hanging (In-Line)":
            # Digi-Key lists no style for cable-side housings: they serve wire-to-wire systems or the
            # cable side of wire-to-board systems. Recorded as both, flagged as inferred.
            b.put("application", "Free-hanging housing, no style listed",
                  APP_SEP.join(sorted({APP_W2W, APP_W2B})), None, inferred=True,
                  note="Cable-side housing: no style listed; used in wire-to-wire or wire-to-board systems")
            b.specs["application"].source = "Inferred from free-hanging housing category and mounting"

    # Locking, keying, sealing, UV
    hit = b.lookup("fastening")
    if hit:
        b.put("locking", hit[1], _lock(hit[1]), hit[0])
    feat = b.lookup("features")
    feat_text = feat[1].lower() if feat else ""
    if feat and re.search(r"polariz|polaris|keyed|keying|coding|coded", feat_text):
        b.put("keying", feat[1], "Keyed/Polarized", feat[0])
    if feat and re.search(r"\btpa\b|\bcpa\b|secondary lock|position assurance", feat_text):
        b.put("secondary_lock", feat[1], "TPA/CPA", feat[0])

    ing = b.lookup("ingress")
    ip_src = ing if (ing and units.parse_ip_codes(ing[1])) else (feat if feat and units.parse_ip_codes(feat[1]) else None)
    if ip_src:  # Digi-Key lists IP codes under "Ingress Protection" or inside "Features"
        best = max(units.parse_ip_codes(ip_src[1]), key=units.ip_rank)
        b.put("ip_rating", ip_src[1], best, ip_src[0])
        water = units.ip_water_level(best)
        if water is not None:
            b.put("sealed", ip_src[1], water >= 4, ip_src[0])
    if "sealed" not in b.specs:
        if feat and re.search(r"\bseal|waterproof|weatherproof|watertight", feat_text) and "unseal" not in feat_text:
            b.put("sealed", feat[1], True, feat[0])
        elif feat and "unseal" in feat_text:
            b.put("sealed", feat[1], False, feat[0])
        elif ing:
            b.put("sealed", ing[1], False, ing[0], note="Ingress protection listed without water rating")
        else:
            b.put("sealed", "No ingress rating or seal listed", False, None, inferred=True,
                  note="No ingress rating or sealing feature listed; unsealed assumed")
            b.specs["sealed"].source = "Inferred from absence of sealing data"

    for pname, pval in params.values():
        if re.search(r"\buv\b|ultraviolet", pval.lower()):
            b.put("uv", pval, "UV Resistant", pname)
            break

    # Mating style: how the connector mates, derived from the stated type, mounting and lock.
    ctype = b.specs.get("connector_type")
    if ctype:
        app_v = b.specs.get("application")
        if app_v is not None and APP_FPC in application_set(app_v.value):
            side = b.specs.get("contact_side")
            lock = b.specs.get("locking")
            style_txt = (f"FPC/FFC insertion, {side.value.lower() if side else 'contact side not listed'}, "
                         f"{lock.value.lower() if lock else 'actuator not listed'}")
        else:
            mount = b.specs.get("mounting")
            lock = b.specs.get("locking")
            style_txt = (f"{ctype.value}, {mount.value if mount else 'mounting not listed'}, "
                         f"{lock.value.lower() if lock else 'lock not listed'}")
        b.put("mating_style", style_txt, style_txt.lower(), None, inferred=True,
              note="Derived from connector type, mounting and locking")
        b.specs["mating_style"].source = "Derived from listed connector type, mounting and locking"

    # Electrical and environmental
    b.simple("current", units.parse_current_a)
    b.simple("voltage", units.parse_voltage_v)
    b.simple("temperature", units.parse_temp_range)
    b.simple("wire_gauge", units.parse_awg_range)
    hit = b.lookup("contact_size")
    if hit:  # numeric size when given in mm/inch (e.g. 0.64mm tab), otherwise the normalized text (e.g. "Size 16")
        mm = units.parse_length_mm(hit[1])
        b.put("contact_size", hit[1], mm if mm is not None else _norm_text(hit[1]).lower(), hit[0])

    # Materials and secondary
    for key in ("housing_material", "contact_material", "contact_finish", "color", "flammability",
                "ffc_type", "shrouding", "usage"):
        hit = b.lookup(key)
        if hit:
            b.put(key, hit[1], _norm_text(hit[1]).lower(), hit[0])

    # Price breaks across packaging variations
    breaks: list[PriceBreak] = []
    variations = product.get("ProductVariations") or []
    for v in variations:
        if v.get("MarketPlace") is True:  # third-party marketplace seller: not an authorized Digi-Key price
            continue
        pkg = ((v.get("PackageType") or {}).get("Name")) or "Unknown packaging"
        dk = v.get("DigiKeyProductNumber") or ""
        for pb in v.get("StandardPricing") or []:
            try:
                breaks.append(PriceBreak(int(pb["BreakQuantity"]), float(pb["UnitPrice"]), pkg, dk))
            except (KeyError, TypeError, ValueError):
                continue
    primary_dk = next((v.get("DigiKeyProductNumber") for v in variations if v.get("DigiKeyProductNumber")), "")
    primary_dk = primary_dk or product.get("DigiKeyProductNumber") or ""

    mfr = product.get("Manufacturer") or {}
    status = ((product.get("ProductStatus") or {}).get("Status")) or "Unknown"
    if product.get("Discontinued") is True and "discontinued" not in status.lower():
        status = f"{status} (Discontinued at Digi-Key)"
    if product.get("EndOfLife") is True and "obsolete" not in status.lower():
        status = f"{status} (End of life)"
    in_scope, scope_reason = is_connector_body(cat_path, params)
    qty = product.get("QuantityAvailable")
    try:
        lead = float(str(product.get("ManufacturerLeadWeeks")).split()[0])
    except (TypeError, ValueError, IndexError):
        lead = None
    return Part(
        manufacturer=units.clean(mfr.get("Name") or "Unknown"),
        manufacturer_id=str(mfr.get("Id") or ""),
        mpn=units.clean(product.get("ManufacturerProductNumber") or ""),
        digikey_pn=primary_dk,
        description=description,
        product_url=url,
        datasheet_url=_https(product.get("DatasheetUrl")),
        status=status,
        category_path=cat_path,
        specs=b.specs,
        raw_parameters={name: val for name, val in params.values()},
        price_breaks=breaks,
        currency=currency,
        retrieved_at=retrieved_at,
        data_origin=data_origin,
        quantity_available=int(qty) if isinstance(qty, (int, float)) else None,
        lead_weeks=lead,
        in_scope=in_scope,
        scope_reason=scope_reason,
    )


def mapped_parameter_names() -> set[str]:
    names = {a for aliases in ALIASES.values() for a in aliases}
    return names | NON_COMPARABLE
