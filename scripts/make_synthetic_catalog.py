"""Generate the SYNTHETIC demo catalog (data/demo/synthetic_catalog.json).

The catalog mimics the shape of Digi-Key Product Information v4 records so the
exact same parsing, matching and pricing code runs offline. Part numbers start
with 'SYN-' and prices are invented: this file is for demonstrating behaviour,
not for real pricing decisions. Use a live run or a recorded snapshot for that.

Deliberate edge cases: pitch / gender / stacking-height conflicts (rejections),
price-break tie, 10,000-only break, missing price, unknown fields, a
not-for-new-designs status, a manufacturer with no comparable parts
(Hirschmann) and one not listed at all (Lear).
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "demo" / "synthetic_catalog.json"

MFRS = [
    {"Id": 17, "Name": "TE Connectivity AMP Connectors"},
    {"Id": 1953, "Name": "TE Connectivity Deutsch Connectors"},
    {"Id": 900, "Name": "Molex"},
    {"Id": 1380, "Name": "Hirschmann Test and Measurement"},
]
MFR = {m["Id"]: m for m in MFRS}

CAT_HOUSING = ["Connectors, Interconnects", "Rectangular Connectors", "Rectangular Connectors - Housings"]
CAT_HEADER = ["Connectors, Interconnects", "Rectangular Connectors", "Rectangular Connectors - Headers, Male Pins"]
CAT_FPC = ["Connectors, Interconnects", "FFC, FPC (Flat Flexible) Connectors"]
CAT_B2B = ["Connectors, Interconnects", "Rectangular Connectors",
           "Rectangular - Board to Board Connectors - Arrays, Edge Type, Mezzanine"]
CAT_BANANA = ["Connectors, Interconnects", "Banana and Tip Connectors", "Banana and Tip Connectors - Jacks, Plugs"]

TE_BREAKS = [1, 10, 100, 500, 1000, 2500, 5000]
MX_BREAKS = [1, 10, 100, 1000, 2000, 4000]
TIE_BREAKS = [1, 100, 1000, 2000, 3000]
REEL_ONLY = [10000]
DISCOUNT = {1: 1.0, 10: 0.9, 100: 0.75, 500: 0.66, 1000: 0.6, 2000: 0.56, 2500: 0.55, 3000: 0.54,
            4000: 0.52, 5000: 0.5, 10000: 0.47}


def cat(path):
    node = {"Name": path[-1], "ChildCategories": []}
    for name in reversed(path[:-1]):
        node = {"Name": name, "ChildCategories": [node]}
    return node


def product(mfr_id, mpn, path, params, price_at_1, breaks, desc, status="Active", package="Bulk",
            extra_variation=None):
    variations = []
    if breaks:
        variations.append({
            "DigiKeyProductNumber": f"{mpn}-ND",
            "PackageType": {"Name": package},
            "StandardPricing": [
                {"BreakQuantity": q, "UnitPrice": round(price_at_1 * DISCOUNT[q], 5),
                 "TotalPrice": round(price_at_1 * DISCOUNT[q] * q, 2)} for q in breaks
            ],
        })
    if extra_variation:
        variations.append(extra_variation)
    return {
        "retrieved_at": "2026-11-27T00:00:00+00:00",
        "product": {
            "ManufacturerProductNumber": mpn,
            "Manufacturer": MFR[mfr_id],
            "Description": {"ProductDescription": desc.upper()[:40], "DetailedDescription": desc},
            "ProductUrl": None,
            "DatasheetUrl": None,
            "ProductStatus": {"Status": status},
            "Category": cat(path),
            "QuantityAvailable": 25000,
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items() if v is not None],
            "ProductVariations": variations,
        },
    }


def unsealed_w2b_housing(n, pitch='0.100" (2.54mm)', temp="-40°C ~ 105°C", current="3A", **over):
    p = {
        "Connector Type": "Receptacle", "Contact Type": "Female Socket", "Style": "Board to Cable/Wire",
        "Number of Positions": str(n), "Number of Rows": "1", "Pitch": pitch,
        "Mounting Type": "Free Hanging (In-Line)", "Termination": "Crimp", "Fastening Type": "Locking Ramp",
        "Features": "Polarizing Key", "Ingress Protection": None, "Current Rating (Amps)": current,
        "Voltage Rating": "250V", "Operating Temperature": temp, "Wire Gauge": "22-26 AWG",
        "Housing Material": "Polyamide (PA66), Nylon 6/6", "Color": "Natural",
        "Material Flammability Rating": "UL94 V-0",
    }
    p.update(over)
    return p


def header_ra(n, pitch='0.100" (2.54mm)', **over):
    p = {
        "Connector Type": "Header", "Contact Type": "Male Pin", "Style": "Board to Cable/Wire",
        "Number of Positions": str(n), "Number of Rows": "1", "Pitch": pitch,
        "Mounting Type": "Through Hole, Right Angle", "Termination": "Solder", "Fastening Type": "Locking Ramp",
        "Features": "Polarizing Key", "Current Rating (Amps)": "3A", "Voltage Rating": "250V",
        "Operating Temperature": "-40°C ~ 105°C", "Contact Material": "Brass", "Contact Finish": "Tin",
        "Housing Material": "Polyamide (PA66), Nylon 6/6", "Color": "Natural",
        "Material Flammability Rating": "UL94 V-0",
    }
    p.update(over)
    return p


def sealed_plug(n, temp="-55°C ~ 125°C", current="13A", **over):
    p = {
        "Connector Type": "Plug", "Contact Type": "Female Socket", "Style": "Cable to Cable",
        "Number of Positions": str(n), "Number of Rows": "1", "Pitch": "-",
        "Mounting Type": "Free Hanging (In-Line)", "Termination": "Crimp", "Fastening Type": "Latch Lock",
        "Features": "Sealed, Keyed, Secondary Lock (TPA)", "Ingress Protection": "IP67 - Dust Tight, Waterproof",
        "Current Rating (Amps)": current, "Voltage Rating": "250V", "Operating Temperature": temp,
        "Wire Gauge": "14-20 AWG", "Housing Material": "Thermoplastic", "Color": "Gray",
    }
    p.update(over)
    return p


def w2w_plug(n, **over):
    p = {
        "Connector Type": "Plug", "Contact Type": "Male Pin", "Style": "Cable to Cable",
        "Number of Positions": str(n), "Number of Rows": "1", "Pitch": '0.165" (4.20mm)',
        "Mounting Type": "Free Hanging (In-Line)", "Termination": "Crimp", "Fastening Type": "Latch",
        "Features": "Polarizing Key", "Current Rating (Amps)": "9A", "Voltage Rating": "600V",
        "Operating Temperature": "-40°C ~ 105°C", "Wire Gauge": "16-22 AWG",
        "Housing Material": "Polyamide (PA66), Nylon 6/6", "Color": "Natural",
    }
    p.update(over)
    return p


def fpc(n, **over):
    p = {
        "Connector/Contact Type": "Contacts, Bottom", "Flat Flex Type": "FFC, FPC",
        "Number of Positions": str(n), "Pitch": '0.039" (1.00mm)', "Cable Thickness": "0.30mm",
        "Mounting Type": "Surface Mount, Right Angle", "Termination": "Solder", "Locking Feature": "Flip Lock",
        "Current Rating (Amps)": "1A", "Voltage Rating": "50V", "Operating Temperature": "-40°C ~ 85°C",
        "Height Above Board": '0.098" (2.50mm)', "Contact Finish": "Gold", "Housing Material": "LCP",
    }
    p.update(over)
    return p


def b2b(n, stack="5.00mm", **over):
    p = {
        "Connector Type": "Header", "Contact Type": "Male Pin", "Style": "Board to Board",
        "Number of Positions": str(n * 2), "Number of Rows": "2", "Pitch": '0.031" (0.80mm)',
        "Row Spacing": '0.157" (4.00mm)', "Mounting Type": "Surface Mount", "Termination": "Solder",
        "Mated Stacking Heights": stack, "Current Rating (Amps)": "0.5A", "Voltage Rating": "100V",
        "Operating Temperature": "-40°C ~ 85°C", "Contact Finish": "Gold", "Housing Material": "LCP",
    }
    p.update(over)
    return p


def build() -> list[dict]:
    out = []
    for n in (2, 3, 4, 5):
        te_unit = 0.10 + 0.035 * n
        # Unsealed wire-to-board housings ---------------------------------------------------
        out.append(product(17, f"SYN-TE-MTE{n}R", CAT_HOUSING, unsealed_w2b_housing(n), te_unit, TE_BREAKS,
                           f"{n} Position Receptacle Housing, Female Sockets, 2.54mm, Crimp"))
        out.append(product(17, f"SYN-TE-MTE{n}R-B", CAT_HOUSING,
                           unsealed_w2b_housing(n, Color="Black", **{"Features": None}),
                           te_unit * 1.04, TE_BREAKS, f"{n} Position Receptacle Housing, Black"))
        mx_breaks = TIE_BREAKS if n == 3 else (REEL_ONLY if n == 5 else MX_BREAKS)
        out.append(product(900, f"SYN-MX-KK{n}R", CAT_HOUSING,
                           unsealed_w2b_housing(n, temp="-40°C ~ 105°C" if n != 4 else None,
                                                **{"Housing Material": "Polyester (PBT)"}),
                           te_unit * (1.12 + 0.02 * n), mx_breaks,
                           f"{n} Position Receptacle Housing, 2.54mm", package="Tape & Reel (TR)" if n == 5 else "Bulk"))
        out.append(product(900, f"SYN-MX-KK{n}R-HT", CAT_HOUSING,
                           unsealed_w2b_housing(n, temp="-55°C ~ 125°C", current="2.5A"),
                           te_unit * 1.30, MX_BREAKS, f"{n} Position Receptacle Housing, high temp"))
        out.append(product(900, f"SYN-MX-MF{n}R", CAT_HOUSING, unsealed_w2b_housing(n, pitch="3.00mm"),
                           te_unit * 1.05, MX_BREAKS, f"{n} Position Receptacle Housing, 3.00mm pitch"))
        out.append(product(900, f"SYN-MX-PH{n}R", CAT_HOUSING, unsealed_w2b_housing(n, pitch='0.098" (2.50mm)'),
                           te_unit * 0.95, MX_BREAKS, f"{n} Position Receptacle Housing, 2.50mm pitch"))
        # Wire-to-board right-angle headers --------------------------------------------------
        out.append(product(17, f"SYN-TE-HDR{n}RA", CAT_HEADER, header_ra(n), 0.08 + 0.04 * n, TE_BREAKS,
                           f"{n} Position Header, Right Angle, Through Hole",
                           status="Not For New Designs" if n == 2 else "Active"))
        out.append(product(900, f"SYN-MX-HDR{n}RA", CAT_HEADER, header_ra(n), (0.08 + 0.04 * n) * 1.08,
                           MX_BREAKS if n != 4 else [], f"{n} Position Header, Right Angle"))
        out.append(product(900, f"SYN-MX-HDR{n}V", CAT_HEADER, header_ra(n, **{"Mounting Type": "Through Hole"}),
                           (0.08 + 0.04 * n) * 0.97, MX_BREAKS, f"{n} Position Header, Vertical"))
        # Sealed wire-to-wire -----------------------------------------------------------------
        out.append(product(1953, f"SYN-TE-DT{n}S", CAT_HOUSING, sealed_plug(n), 1.60 + 0.45 * n, TE_BREAKS,
                           f"{n} Position Sealed Plug Housing, IP67"))
        out.append(product(900, f"SYN-MX-MX150-{n}S", CAT_HOUSING,
                           sealed_plug(n, temp="-40°C ~ 125°C", current="12A"),
                           (1.60 + 0.45 * n) * (0.88 + 0.015 * n), MX_BREAKS,
                           f"{n} Position Sealed Plug Housing, IP67"))
        out.append(product(900, f"SYN-MX-MX150-{n}SM", CAT_HOUSING,
                           sealed_plug(n, **{"Contact Type": "Male Pin", "Connector Type": "Receptacle"}),
                           (1.60 + 0.45 * n) * 0.91, MX_BREAKS, f"{n} Position Sealed Receptacle, male"))
        # Unsealed wire-to-wire ---------------------------------------------------------------
        out.append(product(17, f"SYN-TE-WW{n}P", CAT_HOUSING, w2w_plug(n), 0.22 + 0.06 * n, TE_BREAKS,
                           f"{n} Position Plug Housing, 4.20mm"))
        out.append(product(900, f"SYN-MX-MFJ{n}P", CAT_HOUSING, w2w_plug(n, **{"Wire Gauge": "18-24 AWG"}),
                           (0.22 + 0.06 * n) * (1.23 - 0.015 * n), MX_BREAKS, f"{n} Position Plug Housing, 4.20mm"))
        # FPC/FFC -------------------------------------------------------------------------------
        out.append(product(17, f"SYN-TE-FPC{n}B", CAT_FPC, fpc(n), 0.30 + 0.02 * n, TE_BREAKS,
                           f"{n} Position FFC/FPC Connector, 1.00mm, bottom contact", package="Cut Tape (CT)"))
        out.append(product(900, f"SYN-MX-EB{n}B", CAT_FPC, fpc(n), (0.30 + 0.02 * n) * (0.89 + 0.012 * n), MX_BREAKS,
                           f"{n} Position FFC/FPC Connector, 1.00mm", package="Cut Tape (CT)"))
        out.append(product(900, f"SYN-MX-EB{n}T", CAT_FPC, fpc(n, **{"Connector/Contact Type": "Contacts, Top"}),
                           (0.30 + 0.02 * n) * 0.90, MX_BREAKS, f"{n} Position FFC/FPC Connector, top contact",
                           package="Cut Tape (CT)"))
    # Board-to-board (pin counts are total positions: 2 rows)
    for n in (2, 3, 4, 5):
        out.append(product(17, f"SYN-TE-BB{n}", CAT_B2B, b2b(n // 1, **{"Number of Positions": str(n)},
                                                              **{"Number of Rows": "1", "Row Spacing": None}),
                           0.45 + 0.05 * n, TE_BREAKS, f"{n} Position Board to Board Header, 0.80mm"))
        out.append(product(900, f"SYN-MX-SB{n}-5", CAT_B2B, b2b(n, **{"Number of Positions": str(n)},
                                                                **{"Number of Rows": "1", "Row Spacing": None}),
                           (0.45 + 0.05 * n) * (1.27 - 0.012 * n), MX_BREAKS, f"{n} Position Board to Board Header, 5mm stack"))
        out.append(product(900, f"SYN-MX-SB{n}-6", CAT_B2B, b2b(n, stack="6.00mm", **{"Number of Positions": str(n)},
                                                                **{"Number of Rows": "1", "Row Spacing": None}),
                           (0.45 + 0.05 * n) * 1.10, MX_BREAKS, f"{n} Position Board to Board Header, 6mm stack"))
    # Hirschmann (Digi-Key lists test & measurement products, not automotive housings)
    for n in (1, 2):
        out.append(product(1380, f"SYN-HM-BJ{n}", CAT_BANANA,
                           {"Connector Type": "Jack", "Number of Positions": str(n),
                            "Mounting Type": "Panel Mount", "Current Rating (Amps)": "32A"},
                           2.40, TE_BREAKS, f"{n} Position Banana Jack, 4mm"))
    return out


def main():
    payload = {
        "meta": {
            "origin": "synthetic",
            "created_at": "2026-11-27T00:00:00+00:00",
            "currency": "USD",
            "site": "US",
            "note": ("SYNTHETIC demo catalog: invented part numbers (SYN-*) and prices in Digi-Key v4 record "
                     "format. For demonstrating agent behaviour only — not real parts or prices."),
        },
        "manufacturers": MFRS,
        "products": build(),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(f"Wrote {len(payload['products'])} synthetic products to {OUT}")


if __name__ == "__main__":
    main()
