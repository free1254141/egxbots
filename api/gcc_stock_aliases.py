"""
api/gcc_stock_aliases.py — Static Active Catalog & Unambiguous Arabic Aliases for QSE, DFM, and ADX.

Built directly from the active `stocks` rows in SAUDI_SUPABASE (50 QSE + 33 DFM + 40 ADX)
so cache routing, scheduled automations, and identity enrichment never lose Arabic/English
names or fall back to bare tickers during transient DB hiccups or offline test runs.
"""

from __future__ import annotations

import re
from typing import Dict

GCC_STOCK_CATALOG: Dict[str, Dict[str, Dict[str, str]]] = {
    "QSE": {
        "ABQK": {"name": "Ahli Bank Qatar", "name_ar": "البنك الأهلي القطري"},
        "AHCS": {"name": "Aamal Company", "name_ar": "أعمال"},
        "AKHI": {"name": "Al Khaleej Takaful", "name_ar": "الخليج التكافلي"},
        "BEEMA": {"name": "Damaan Islamic Insurance (Beema)", "name_ar": "بيمة للتأمين"},
        "BLDN": {"name": "Baladna", "name_ar": "بلدنا"},
        "BRES": {"name": "Barwa Real Estate", "name_ar": "بروة العقارية"},
        "CBQK": {"name": "Commercial Bank of Qatar", "name_ar": "البنك التجاري القطري"},
        "DBIS": {"name": "Dlala Brokerage", "name_ar": "دلالة للوساطة"},
        "DHBK": {"name": "Doha Bank", "name_ar": "بنك الدوحة"},
        "DOHI": {"name": "Doha Insurance Group", "name_ar": "مجموعة الدوحة للتأمين"},
        "DUBK": {"name": "Dukhan Bank", "name_ar": "بنك دخان"},
        "ERES": {"name": "Ezdan Holding Group", "name_ar": "إزدان القابضة"},
        "FALH": {"name": "Al Faleh Educational Holding", "name_ar": "الفالح التعليمية"},
        "GISS": {"name": "Gulf International Services", "name_ar": "الخليج الدولية"},
        "GWCS": {"name": "Gulf Warehousing Company", "name_ar": "مخازن الخليج"},
        "IHGS": {"name": "Inma Holding", "name_ar": "إنماء القابضة"},
        "IQCD": {"name": "Industries Qatar", "name_ar": "صناعات قطر"},
        "MARK": {"name": "Masraf Al Rayan", "name_ar": "مصرف الريان"},
        "MCCS": {"name": "Mannai Corporation", "name_ar": "مجمع شركات المناعي"},
        "MCGS": {"name": "Medicare Group", "name_ar": "الرعاية الطبية"},
        "MERS": {"name": "Al Meera Consumer Goods", "name_ar": "الميرة للمواد الاستهلاكية"},
        "MEZA": {"name": "Meeza QSTP", "name_ar": "ميزة"},
        "MKDM": {"name": "Mekdam Holding Group", "name_ar": "مقدام القابضة"},
        "MPHC": {"name": "Mesaieed Petrochemical", "name_ar": "مسيعيد للبتروكيماويات"},
        "MRDS": {"name": "Mazaya Real Estate", "name_ar": "مزايا للتطوير العقاري"},
        "NLCS": {"name": "National Leasing (Alijarah)", "name_ar": "الإجارة القابضة"},
        "ORDS": {"name": "Ooredoo", "name_ar": "أوريدو"},
        "QAMC": {"name": "Qatar Aluminium (Qamco)", "name_ar": "قامكو"},
        "QATI": {"name": "Qatar Insurance Company", "name_ar": "قطر للتأمين"},
        "QCFS": {"name": "Qatar Cinema & Film", "name_ar": "قطر للسينما"},
        "QEWS": {"name": "Qatar Electricity & Water", "name_ar": "كهرباء وماء قطر"},
        "QFBQ": {"name": "Lesha Bank", "name_ar": "بنك لشا"},
        "QFLS": {"name": "Qatar Fuel (Woqod)", "name_ar": "وقود"},
        "QGMD": {"name": "Qatari German Medical Devices", "name_ar": "القطرية الألمانية للمستلزمات الطبية"},
        "QGRI": {"name": "Qatar General Insurance", "name_ar": "القطرية العامة للتأمين"},
        "QGTS": {"name": "Qatar Gas Transport (Nakilat)", "name_ar": "ناقلات"},
        "QIBK": {"name": "Qatar Islamic Bank", "name_ar": "مصرف قطر الإسلامي"},
        "QIGD": {"name": "Qatari Investors Group", "name_ar": "مجموعة المستثمرين القطريين"},
        "QIIK": {"name": "Qatar International Islamic Bank", "name_ar": "الدولي الإسلامي"},
        "QIMD": {"name": "Qatar Industrial Manufacturing", "name_ar": "التحويلية"},
        "QLMI": {"name": "QLM Life & Medical Insurance", "name_ar": "كيو إل إم للتأمين"},
        "QNBK": {"name": "Qatar National Bank (QNB)", "name_ar": "بنك قطر الوطني"},
        "QNCD": {"name": "Qatar National Cement", "name_ar": "قطر الوطنية لصناعة الأسمنت"},
        "QNNS": {"name": "Qatar Navigation (Milaha)", "name_ar": "ملاحة"},
        "QOIS": {"name": "Qatar Oman Investment", "name_ar": "قطر وعمان للاستثمار"},
        "SIIS": {"name": "Salam International", "name_ar": "السلام العالمية"},
        "UDCD": {"name": "United Development Company", "name_ar": "المتحدة للتنمية"},
        "VFQS": {"name": "Vodafone Qatar", "name_ar": "فودافون قطر"},
        "WDAM": {"name": "Widam Food", "name_ar": "ودام الغذائية"},
        "ZHCD": {"name": "Zad Holding", "name_ar": "زاد القابضة"},
    },
    "DFM": {
        "AIRARABIA": {"name": "Air Arabia", "name_ar": "العربية للطيران"},
        "AJMANBANK": {"name": "Ajman Bank", "name_ar": "مصرف عجمان"},
        "ALANSARI": {"name": "Al Ansari Financial Services", "name_ar": "الأنصاري للخدمات المالية"},
        "AMANAT": {"name": "Amanat Holdings", "name_ar": "أمانات القابضة"},
        "AMCREIT": {"name": "Al Mal Capital REIT", "name_ar": "المال كابيتال ريت"},
        "AMLAK": {"name": "Amlak Finance", "name_ar": "أملاك للتمويل"},
        "ARMX": {"name": "Aramex", "name_ar": "أرامكس"},
        "CBD": {"name": "Commercial Bank of Dubai", "name_ar": "بنك دبي التجاري"},
        "DEWA": {"name": "Dubai Electricity & Water Authority", "name_ar": "هيئة كهرباء ومياه دبي (ديوا)"},
        "DEYAAR": {"name": "Deyaar Development", "name_ar": "ديار للتطوير"},
        "DFM": {"name": "Dubai Financial Market", "name_ar": "سوق دبي المالي"},
        "DIB": {"name": "Dubai Islamic Bank", "name_ar": "بنك دبي الإسلامي"},
        "DIC": {"name": "Dubai Investments", "name_ar": "دبي للاستثمار"},
        "DSI": {"name": "Drake & Scull International", "name_ar": "دريك آند سكل"},
        "DTC": {"name": "Dubai Taxi Company", "name_ar": "تاكسي دبي"},
        "DU": {"name": "Emirates Integrated Telecommunications (du)", "name_ar": "دو للاتصالات"},
        "EMAAR": {"name": "Emaar Properties", "name_ar": "إعمار العقارية"},
        "EMAARDEV": {"name": "Emaar Development", "name_ar": "إعمار للتطوير"},
        "EMIRATESNBD": {"name": "Emirates NBD", "name_ar": "بنك الإمارات دبي الوطني"},
        "EMPOWER": {"name": "Emirates Central Cooling (Empower)", "name_ar": "إمباور للتبريد"},
        "ERC": {"name": "Emirates Refreshments", "name_ar": "الإمارات للمرطبات"},
        "GFH": {"name": "GFH Financial Group", "name_ar": "مجموعة جي إف إتش المالية"},
        "PARKIN": {"name": "Parkin Company", "name_ar": "باركن"},
        "SALAMA": {"name": "Islamic Arab Insurance (Salama)", "name_ar": "سلامة للتأمين"},
        "SALIK": {"name": "Salik Company", "name_ar": "سالك"},
        "SHUAA": {"name": "SHUAA Capital", "name_ar": "شعاع كابيتال"},
        "SPINNEYS": {"name": "Spinneys 1961 Holding", "name_ar": "سبينيس"},
        "SUKOON": {"name": "Sukoon Insurance", "name_ar": "سكون للتأمين"},
        "TAALEEM": {"name": "Taaleem Holdings", "name_ar": "تعليم القابضة"},
        "TABREED": {"name": "National Central Cooling (Tabreed)", "name_ar": "تبريد"},
        "TALABAT": {"name": "Talabat Holding", "name_ar": "طلبات"},
        "TECOM": {"name": "TECOM Group", "name_ar": "مجموعة تيكوم"},
        "UPP": {"name": "Union Properties", "name_ar": "الاتحاد العقارية"},
    },
    "ADX": {
        "ADCB": {"name": "Abu Dhabi Commercial Bank", "name_ar": "بنك أبوظبي التجاري"},
        "ADIB": {"name": "Abu Dhabi Islamic Bank", "name_ar": "مصرف أبوظبي الإسلامي"},
        "ADNH": {"name": "Abu Dhabi National Hotels", "name_ar": "أبوظبي الوطنية للفنادق"},
        "ADNOCDIST": {"name": "ADNOC Distribution", "name_ar": "أدنوك للتوزيع"},
        "ADNOCDRILL": {"name": "ADNOC Drilling", "name_ar": "أدنوك للحفر"},
        "ADNOCGAS": {"name": "ADNOC Gas", "name_ar": "أدنوك للغاز"},
        "ADNOCLS": {"name": "ADNOC Logistics & Services", "name_ar": "أدنوك للإمداد والخدمات"},
        "ADPORTS": {"name": "AD Ports Group", "name_ar": "مجموعة موانئ أبوظبي"},
        "AGTHIA": {"name": "Agthia Group", "name_ar": "مجموعة أغذية"},
        "ALDAR": {"name": "Aldar Properties", "name_ar": "الدار العقارية"},
        "ALPHADHABI": {"name": "Alpha Dhabi Holding", "name_ar": "ألفا ظبي القابضة"},
        "ASM": {"name": "Al Seer Marine", "name_ar": "السير للمعدات البحرية"},
        "BOROUGE": {"name": "Borouge", "name_ar": "بروج"},
        "BOS": {"name": "Bank of Sharjah", "name_ar": "بنك الشارقة"},
        "BURJEEL": {"name": "Burjeel Holdings", "name_ar": "برجيل القابضة"},
        "DANA": {"name": "Dana Gas", "name_ar": "دانة غاز"},
        "DRIVE": {"name": "Emirates Mobility (formerly Driving)", "name_ar": "الإمارات للتنقل (لتعليم القيادة سابقاً)"},
        "EAND": {"name": "e& (Etisalat)", "name_ar": "اتصالات (e&)"},
        "ESG": {"name": "Emirates Stallions Group", "name_ar": "إي إس جي ستاليونز"},
        "ESHRAQ": {"name": "Eshraq Investments", "name_ar": "إشراق للاستثمار"},
        "FAB": {"name": "First Abu Dhabi Bank", "name_ar": "بنك أبوظبي الأول"},
        "FERTIGLBE": {"name": "Fertiglobe", "name_ar": "فيرتيغلوب"},
        "IHC": {"name": "International Holding Company", "name_ar": "العالمية القابضة"},
        "LULU": {"name": "Lulu Retail Holdings", "name_ar": "لولو للتجزئة"},
        "MODON": {"name": "Modon Holding", "name_ar": "مدن القابضة"},
        "MULTIPLY": {"name": "Multiply Group", "name_ar": "مجموعة ملتيبلاي"},
        "NMDC": {"name": "NMDC Group", "name_ar": "الجرافات البحرية الوطنية"},
        "NMDCENR": {"name": "NMDC Energy", "name_ar": "إن إم دي سي إنيرجي"},
        "PALMS": {"name": "Palms Sports", "name_ar": "بالمز الرياضية"},
        "PHOENIX": {"name": "Phoenix Group", "name_ar": "مجموعة فينيكس"},
        "PRESIGHT": {"name": "Presight AI Holding", "name_ar": "بريسايت للذكاء الاصطناعي"},
        "PUREHEALTH": {"name": "PureHealth Holding", "name_ar": "بيور هيلث"},
        "RAKBANK": {"name": "RAKBank", "name_ar": "بنك رأس الخيمة الوطني"},
        "RAKCER": {"name": "RAK Ceramics", "name_ar": "سيراميك رأس الخيمة"},
        "RAKPROP": {"name": "RAK Properties", "name_ar": "رأس الخيمة العقارية"},
        "SIB": {"name": "Sharjah Islamic Bank", "name_ar": "مصرف الشارقة الإسلامي"},
        "SPACE42": {"name": "Space42", "name_ar": "سبيس 42"},
        "WAHA": {"name": "Waha Capital", "name_ar": "الواحة كابيتال"},
        "YAHSAT": {"name": "Alpha Data", "name_ar": "ألفا داتا"},
    },
}

GCC_VALID_TICKERS_BY_EXCHANGE: Dict[str, frozenset[str]] = {
    exch: frozenset(catalog.keys())
    for exch, catalog in GCC_STOCK_CATALOG.items()
}

# Unambiguous Arabic aliases by exchange (do NOT add bare "إعمار" on DFM or bare "أدنوك" on ADX
# or "سوق دبي المالي" so ambiguous/market-level queries never hijack a specific ticker).
_EXTRA_GCC_ALIASES: Dict[str, Dict[str, str]] = {
    "QSE": {
        "قطر الوطني": "QNBK",
        "بنك قطر الوطني": "QNBK",
        "صناعات قطر": "IQCD",
        "مصرف قطر الإسلامي": "QIBK",
        "المصرف": "QIBK",
        "الدولي الإسلامي": "QIIK",
        "مصرف الريان": "MARK",
        "الريان": "MARK",
        "أوريدو": "ORDS",
        "اوريدو": "ORDS",
        "ناقلات": "QGTS",
        "وقود": "QFLS",
        "مسيعيد": "MPHC",
        "مسيعيد للبتروكيماويات": "MPHC",
        "قامكو": "QAMC",
        "قطر للألومنيوم": "QAMC",
        "بلدنا": "BLDN",
        "ملاحة": "QNNS",
        "بروة": "BRES",
        "بروة العقارية": "BRES",
        "إزدان": "ERES",
        "إزدان القابضة": "ERES",
        "بنك الدوحة": "DHBK",
        "البنك التجاري القطري": "CBQK",
        "التجاري القطري": "CBQK",
        "بنك دخان": "DUBK",
        "بنك لشا": "QFBQ",
        "فودافون قطر": "VFQS",
        "كهرباء وماء قطر": "QEWS",
        "كهرماء": "QEWS",
        "الخليج التكافلي": "AKHI",
        "بيمة": "BEEMA",
        "ودام": "WDAM",
        "مزايا قطر": "MRDS",
        "الميرة": "MERS",
        "مقدام": "MKDM",
        "زاد القابضة": "ZHCD",
        "أعمال": "AHCS",
        "إنماء القابضة": "IHGS",
        "الإجارة": "NLCS",
        "قطر للتأمين": "QATI",
        "الخليج الدولية": "GISS",
        "مخازن الخليج": "GWCS",
        "المناعي": "MCCS",
        "ميزة": "MEZA",
    },
    "DFM": {
        "إعمار العقارية": "EMAAR",
        "اعمار العقارية": "EMAAR",
        "إعمار للتطوير": "EMAARDEV",
        "اعمار للتطوير": "EMAARDEV",
        "بنك دبي الإسلامي": "DIB",
        "دبي الإسلامي": "DIB",
        "بنك الإمارات دبي الوطني": "EMIRATESNBD",
        "الإمارات دبي الوطني": "EMIRATESNBD",
        "سالك": "SALIK",
        "باركن": "PARKIN",
        "ديوا": "DEWA",
        "هيئة كهرباء ومياه دبي": "DEWA",
        "كهرباء دبي": "DEWA",
        "أرامكس": "ARMX",
        "ارامكس": "ARMX",
        "العربية للطيران": "AIRARABIA",
        "تاكسي دبي": "DTC",
        "مجموعة تيكوم": "TECOM",
        "تيكوم": "TECOM",
        "إمباور للتبريد": "EMPOWER",
        "إمباور": "EMPOWER",
        "تبريد": "TABREED",
        "ديار للتطوير": "DEYAAR",
        "ديار": "DEYAAR",
        "الاتحاد العقارية": "UPP",
        "سلامة للتأمين": "SALAMA",
        "طلبات": "TALABAT",
        "سبينيس": "SPINNEYS",
        "تعليم القابضة": "TAALEEM",
        "أمانات القابضة": "AMANAT",
        "الأنصاري للخدمات المالية": "ALANSARI",
        "بنك دبي التجاري": "CBD",
        "مصرف عجمان": "AJMANBANK",
        "أملاك للتمويل": "AMLAK",
        "دو للاتصالات": "DU",
        "دريك آند سكل": "DSI",
        "شعاع كابيتال": "SHUAA",
        "سكون للتأمين": "SUKOON",
        "دبي للاستثمار": "DIC",
        "مجموعة جي إف إتش": "GFH",
        "جف إتش": "GFH",
    },
    "ADX": {
        "بنك أبوظبي الأول": "FAB",
        "أبوظبي الأول": "FAB",
        "بنك أبوظبي التجاري": "ADCB",
        "أبوظبي التجاري": "ADCB",
        "مصرف أبوظبي الإسلامي": "ADIB",
        "أبوظبي الإسلامي": "ADIB",
        "الدار العقارية": "ALDAR",
        "الدار": "ALDAR",
        "العالمية القابضة": "IHC",
        "ألفا ظبي القابضة": "ALPHADHABI",
        "ألفا ظبي": "ALPHADHABI",
        "مجموعة ملتيبلاي": "MULTIPLY",
        "ملتيبلاي": "MULTIPLY",
        "أدنوك للغاز": "ADNOCGAS",
        "أدنوك للتوزيع": "ADNOCDIST",
        "أدنوك للحفر": "ADNOCDRILL",
        "أدنوك للإمداد والخدمات": "ADNOCLS",
        "أدنوك للإمداد": "ADNOCLS",
        "مجموعة موانئ أبوظبي": "ADPORTS",
        "موانئ أبوظبي": "ADPORTS",
        "بروج": "BOROUGE",
        "فيرتيغلوب": "FERTIGLBE",
        "دانة غاز": "DANA",
        "سيراميك رأس الخيمة": "RAKCER",
        "رأس الخيمة العقارية": "RAKPROP",
        "بنك رأس الخيمة الوطني": "RAKBANK",
        "مصرف الشارقة الإسلامي": "SIB",
        "بنك الشارقة": "BOS",
        "إشراق للاستثمار": "ESHRAQ",
        "لولو للتجزئة": "LULU",
        "مدن القابضة": "MODON",
        "برجيل القابضة": "BURJEEL",
        "بيور هيلث": "PUREHEALTH",
        "سبيس 42": "SPACE42",
        "بريسايت للذكاء الاصطناعي": "PRESIGHT",
        "بريسايت": "PRESIGHT",
        "مجموعة أغذية": "AGTHIA",
        "الجرافات البحرية الوطنية": "NMDC",
        "أبوظبي الوطنية للفنادق": "ADNH",
        "الواحة كابيتال": "WAHA",
        "بالمز الرياضية": "PALMS",
        "مجموعة فينيكس": "PHOENIX",
        "اتصالات الإمارات": "EAND",
        "اي اند": "EAND",
    },
}


def _build_gcc_arabic_aliases() -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for exch, catalog in GCC_STOCK_CATALOG.items():
        aliases: Dict[str, str] = {}
        for sym, info in catalog.items():
            if exch == "DFM" and sym == "DFM":
                # Keep "سوق دبي المالي" out of automatic Arabic ticker extraction so market summary prompts never hijack DFM stock
                continue
            name_ar = str(info.get("name_ar") or "").strip()
            if name_ar and len(name_ar) >= 3:
                aliases.setdefault(name_ar, sym)
                base = re.sub(r"\s*\([^)]*\)\s*", " ", name_ar).strip()
                if base and len(base) >= 3 and base not in ("إعمار", "أدنوك"):
                    aliases.setdefault(base, sym)
        for k, v in _EXTRA_GCC_ALIASES.get(exch, {}).items():
            aliases[k] = v
        out[exch] = aliases
    return out


GCC_UNAMBIGUOUS_ARABIC_ALIASES: Dict[str, Dict[str, str]] = _build_gcc_arabic_aliases()


def get_gcc_stock_name_ar(symbol: str, exchange: str = "") -> str:
    """Return canonical Arabic company name for QSE/DFM/ADX symbol, or empty string if unknown."""
    sym = str(symbol or "").strip().upper().split(".", 1)[0]
    if not sym:
        return ""
    exch = str(exchange or "").strip().upper()
    if exch in GCC_STOCK_CATALOG:
        info = GCC_STOCK_CATALOG[exch].get(sym)
        if info and info.get("name_ar"):
            return str(info["name_ar"]).strip()
    for cat in GCC_STOCK_CATALOG.values():
        info = cat.get(sym)
        if info and info.get("name_ar"):
            return str(info["name_ar"]).strip()
    return ""


def get_gcc_stock_name_en(symbol: str, exchange: str = "") -> str:
    """Return canonical English company name for QSE/DFM/ADX symbol, or empty string if unknown."""
    sym = str(symbol or "").strip().upper().split(".", 1)[0]
    if not sym:
        return ""
    exch = str(exchange or "").strip().upper()
    if exch in GCC_STOCK_CATALOG:
        info = GCC_STOCK_CATALOG[exch].get(sym)
        if info and info.get("name"):
            return str(info["name"]).strip()
    for cat in GCC_STOCK_CATALOG.values():
        info = cat.get(sym)
        if info and info.get("name"):
            return str(info["name"]).strip()
    return ""
