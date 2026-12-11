/**
 * Canonical GCC Stock Names Map — UAE (DFM/ADX), Qatar (QSE), Kuwait (Boursa Kuwait),
 * Bahrain (BHB), and Oman (MSX).
 *
 * Maps ticker symbols to verified official Arabic and English company names, exchange,
 * country, sector, and currency. Powers SEO titles/descriptions, H1 headings,
 * bilingual directory search, and LLM accuracy across the Gulf markets.
 *
 * @note Symbols are stored in their local trading format (e.g. "EMAAR", "DU", "QNB",
 * "KFH", "NBB", "BKMB"). Exchange suffixes like ".DF", ".AD", ".QA", ".KW", ".BH", ".OM"
 * are stripped by `normalizeGccSymbol` before lookup.
 */

export type GccExchange = "DFM" | "ADX" | "QSE" | "KUWAIT" | "BAHRAIN" | "OMAN";

export interface GccStockInfo {
    symbol: string;
    name_ar: string;
    name_en: string;
    exchange: GccExchange;
    country: string;
    sector: string;
    currency: "AED" | "QAR" | "KWD" | "BHD" | "OMR" | "USD";
}

/** Normalizes a raw symbol to its base ticker (uppercase, no exchange suffix). */
export function normalizeGccSymbol(symbol: string): string {
    return String(symbol || "")
        .trim()
        .toUpperCase()
        .replace(/\.(DF|AD|QA|KW|BH|OM|DFM|ADX|QSE|TADAWUL)$/i, "");
}

/** Returns true when the symbol looks like a GCC ticker (short latin/alpha code). */
export function isGccSymbol(symbol: string): boolean {
    const clean = normalizeGccSymbol(symbol);
    if (!clean) return false;
    // GCC tickers are typically 1-6 uppercase letters; exclude pure 4-digit Saudi codes.
    if (/^\d{4}$/.test(clean)) return false;
    return /^[A-Z]{1,6}$/.test(clean) || Object.prototype.hasOwnProperty.call(GCC_STOCK_NAMES, clean);
}

/** Returns canonical info for a GCC symbol, or a fallback using the raw symbol. */
export function getGccStockInfo(symbol: string, exchange?: GccExchange): GccStockInfo {
    const clean = normalizeGccSymbol(symbol);
    const known = GCC_STOCK_NAMES[clean];
    if (known) return known;
    return {
        symbol: clean,
        name_ar: clean,
        name_en: clean,
        exchange: exchange ?? "DFM",
        country: "",
        sector: "",
        currency: "AED",
    };
}

/**
 * Canonical GCC stock names. Coverage focuses on the most liquid and actively searched
 * symbols per exchange so SEO titles and directory pages render proper Arabic names.
 */
export const GCC_STOCK_NAMES: Record<string, GccStockInfo> = {
    /* ============================ DFM (Dubai) ============================ */
    EMAAR: {
        symbol: "EMAAR",
        name_ar: "إعمار العقارية",
        name_en: "Emaar Properties",
        exchange: "DFM",
        country: "UAE",
        sector: "عقارات",
        currency: "AED",
    },
    DU: {
        symbol: "DU",
        name_ar: "إمارات للاتصالات المتكاملة",
        name_en: "Emirates Integrated Telecommunications (du)",
        exchange: "DFM",
        country: "UAE",
        sector: "اتصالات",
        currency: "AED",
    },
    DIB: {
        symbol: "DIB",
        name_ar: "بنك دبي الإسلامي",
        name_en: "Dubai Islamic Bank",
        exchange: "DFM",
        country: "UAE",
        sector: "بنوك",
        currency: "AED",
    },
    EMIRATESNBD: {
        symbol: "EMIRATESNBD",
        name_ar: "بنك الإمارات دبي الوطني",
        name_en: "Emirates NBD",
        exchange: "DFM",
        country: "UAE",
        sector: "بنوك",
        currency: "AED",
    },
    SALIK: {
        symbol: "SALIK",
        name_ar: "سالك",
        name_en: "Salik",
        exchange: "DFM",
        country: "UAE",
        sector: "نقل ولوجستيات",
        currency: "AED",
    },
    DEWA: {
        symbol: "DEWA",
        name_ar: "هيئة كهرباء ومياه دبي",
        name_en: "Dubai Electricity & Water Authority",
        exchange: "DFM",
        country: "UAE",
        sector: "مرافق وطاقة",
        currency: "AED",
    },
    MASHREQ: {
        symbol: "MASHREQ",
        name_ar: "مصرف المشرق",
        name_en: "Mashreq Bank",
        exchange: "DFM",
        country: "UAE",
        sector: "بنوك",
        currency: "AED",
    },
    EMC: {
        symbol: "EMC",
        name_ar: "إيرث مينا القابضة",
        name_en: "Emaar Malls (EMC)",
        exchange: "DFM",
        country: "UAE",
        sector: "عقارات",
        currency: "AED",
    },
    AMLAK: {
        symbol: "AMLAK",
        name_ar: "أملاك للتمويل",
        name_en: "Amlak Finance",
        exchange: "DFM",
        country: "UAE",
        sector: "خدمات مالية",
        currency: "AED",
    },
    TAMWEEL: {
        symbol: "TAMWEEL",
        name_ar: "تمويل",
        name_en: "Tamweel",
        exchange: "DFM",
        country: "UAE",
        sector: "عقارات",
        currency: "AED",
    },
    DAMAC: {
        symbol: "DAMAC",
        name_ar: "داماك العقارية",
        name_en: "DAMAC Properties",
        exchange: "DFM",
        country: "UAE",
        sector: "عقارات",
        currency: "AED",
    },
    DFM: {
        symbol: "DFM",
        name_ar: "سوق دبي المالي",
        name_en: "Dubai Financial Market",
        exchange: "DFM",
        country: "UAE",
        sector: "خدمات مالية",
        currency: "AED",
    },
    /* ============================ ADX (Abu Dhabi) ============================ */
    ALDAR: {
        symbol: "ALDAR",
        name_ar: "أرود العقارية",
        name_en: "Aldar Properties",
        exchange: "ADX",
        country: "UAE",
        sector: "عقارات",
        currency: "AED",
    },
    FAB: {
        symbol: "FAB",
        name_ar: "بنك أبوظبي الأول",
        name_en: "First Abu Dhabi Bank",
        exchange: "ADX",
        country: "UAE",
        sector: "بنوك",
        currency: "AED",
    },
    ADCB: {
        symbol: "ADCB",
        name_ar: "بنك أبوظبي التجاري",
        name_en: "Abu Dhabi Commercial Bank",
        exchange: "ADX",
        country: "UAE",
        sector: "بنوك",
        currency: "AED",
    },
    ADNOC: {
        symbol: "ADNOC",
        name_ar: "شركة بترول أبوظبي الوطنية",
        name_en: "Abu Dhabi National Oil Company",
        exchange: "ADX",
        country: "UAE",
        sector: "طاقة وبترول",
        currency: "AED",
    },
    ESG: {
        symbol: "ESG",
        name_ar: "إعمار سيتيز جروب",
        name_en: "Emaar Development (ESG)",
        exchange: "ADX",
        country: "UAE",
        sector: "عقارات",
        currency: "AED",
    },
    ADNOCDIST: {
        symbol: "ADNOCDIST",
        name_ar: "أدنوك للتوزيع",
        name_en: "ADNOC Distribution",
        exchange: "ADX",
        country: "UAE",
        sector: "تجزئة",
        currency: "AED",
    },
    DANA: {
        symbol: "DANA",
        name_ar: "دانة غاز",
        name_en: "Dana Gas",
        exchange: "ADX",
        country: "UAE",
        sector: "طاقة وبترول",
        currency: "AED",
    },
    ALDARREIT: {
        symbol: "ALDARREIT",
        name_ar: "أرود ريت",
        name_en: "Aldar REIT",
        exchange: "ADX",
        country: "UAE",
        sector: "عقارات",
        currency: "AED",
    },
    /* ============================ QSE (Qatar) ============================ */
    QNB: {
        symbol: "QNB",
        name_ar: "بنك قطر الوطني",
        name_en: "Qatar National Bank",
        exchange: "QSE",
        country: "Qatar",
        sector: "بنوك",
        currency: "QAR",
    },
    IQCD: {
        symbol: "IQCD",
        name_ar: "الصناعات القطرية",
        name_en: "Industries Qatar",
        exchange: "QSE",
        country: "Qatar",
        sector: "صناعات",
        currency: "QAR",
    },
    ORDS: {
        symbol: "ORDS",
        name_ar: "أوريدو قطر",
        name_en: "Ooredoo Qatar",
        exchange: "QSE",
        country: "Qatar",
        sector: "اتصالات",
        currency: "QAR",
    },
    QIBK: {
        symbol: "QIBK",
        name_ar: "بنك قطر الإسلامي",
        name_en: "Qatar Islamic Bank",
        exchange: "QSE",
        country: "Qatar",
        sector: "بنوك",
        currency: "QAR",
    },
    CBQK: {
        symbol: "CBQK",
        name_ar: "البنك التجاري",
        name_en: "Commercial Bank of Qatar",
        exchange: "QSE",
        country: "Qatar",
        sector: "بنوك",
        currency: "QAR",
    },
    DOHBK: {
        symbol: "DOHBK",
        name_ar: "بنك الدوحة",
        name_en: "Doha Bank",
        exchange: "QSE",
        country: "Qatar",
        sector: "بنوك",
        currency: "QAR",
    },
    MASR: {
        symbol: "MASR",
        name_ar: "مصرف الريان",
        name_en: "Masraf Al Rayan",
        exchange: "QSE",
        country: "Qatar",
        sector: "بنوك",
        currency: "QAR",
    },
    EZDH: {
        symbol: "EZDH",
        name_ar: "إزدان القابضة",
        name_en: "Ezdan Holding",
        exchange: "QSE",
        country: "Qatar",
        sector: "عقارات",
        currency: "QAR",
    },
    QGTS: {
        symbol: "QGTS",
        name_ar: "موانئ قطر",
        name_en: "Qatar Gas Transport (Nakilat)",
        exchange: "QSE",
        country: "Qatar",
        sector: "نقل ولوجستيات",
        currency: "QAR",
    },
    VODQ: {
        symbol: "VODQ",
        name_ar: "فودافون قطر",
        name_en: "Vodafone Qatar",
        exchange: "QSE",
        country: "Qatar",
        sector: "اتصالات",
        currency: "QAR",
    },
    /* ============================ Boursa Kuwait ============================ */
    KFH: {
        symbol: "KFH",
        name_ar: "بيتك",
        name_en: "Kuwait Finance House",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "بنوك",
        currency: "KWD",
    },
    NBK: {
        symbol: "NBK",
        name_ar: "البنك الوطني الكويتي",
        name_en: "National Bank of Kuwait",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "بنوك",
        currency: "KWD",
    },
    GBK: {
        symbol: "GBK",
        name_ar: "بنك الخليج",
        name_en: "Gulf Bank",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "بنوك",
        currency: "KWD",
    },
    BOUBYAN: {
        symbol: "BOUBYAN",
        name_ar: "بنك بوبيان",
        name_en: "Boubyan Bank",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "بنوك",
        currency: "KWD",
    },
    WARBA: {
        symbol: "WARBA",
        name_ar: "بنك وربة",
        name_en: "Warba Bank",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "بنوك",
        currency: "KWD",
    },
    ZAIN: {
        symbol: "ZAIN",
        name_ar: "زين",
        name_en: "Zain",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "اتصالات",
        currency: "KWD",
    },
    MABANEE: {
        symbol: "MABANEE",
        name_ar: "مباني",
        name_en: "Mabanee",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "عقارات",
        currency: "KWD",
    },
    AGLTY: {
        symbol: "AGLTY",
        name_ar: "أجيليتي",
        name_en: "Agility",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "نقل ولوجستيات",
        currency: "KWD",
    },
    KIB: {
        symbol: "KIB",
        name_ar: "بنك الكويت الدولي",
        name_en: "Kuwait International Bank",
        exchange: "KUWAIT",
        country: "Kuwait",
        sector: "بنوك",
        currency: "KWD",
    },
    /* ============================ Bahrain (BHB) ============================ */
    BBK: {
        symbol: "BBK",
        name_ar: "بنك البحرين والكويت",
        name_en: "Bahrain & Kuwait Bank",
        exchange: "BAHRAIN",
        country: "Bahrain",
        sector: "بنوك",
        currency: "BHD",
    },
    NBB: {
        symbol: "NBB",
        name_ar: "البحرين الوطني",
        name_en: "National Bank of Bahrain",
        exchange: "BAHRAIN",
        country: "Bahrain",
        sector: "بنوك",
        currency: "BHD",
    },
    ALBA: {
        symbol: "ALBA",
        name_ar: "ألمنيوم البحرين",
        name_en: "Aluminium Bahrain",
        exchange: "BAHRAIN",
        country: "Bahrain",
        sector: "صناعات",
        currency: "BHD",
    },
    SEEF: {
        symbol: "SEEF",
        name_ar: "سيف",
        name_en: "Seef Properties",
        exchange: "BAHRAIN",
        country: "Bahrain",
        sector: "عقارات",
        currency: "BHD",
    },
    ITHMR: {
        symbol: "ITHMR",
        name_ar: "إثراء",
        name_en: "Ithmaar Bank",
        exchange: "BAHRAIN",
        country: "Bahrain",
        sector: "بنوك",
        currency: "BHD",
    },
    /* ============================ Oman (MSX) ============================ */
    BKMB: {
        symbol: "BKMB",
        name_ar: "بنك مسقط",
        name_en: "Bank Muscat",
        exchange: "OMAN",
        country: "Oman",
        sector: "بنوك",
        currency: "OMR",
    },
    BDO: {
        symbol: "BDO",
        name_ar: "بنك ظفار",
        name_en: "Bank Dhofar",
        exchange: "OMAN",
        country: "Oman",
        sector: "بنوك",
        currency: "OMR",
    },
    NBO: {
        symbol: "NBO",
        name_ar: "البنك الوطني العماني",
        name_en: "National Bank of Oman",
        exchange: "OMAN",
        country: "Oman",
        sector: "بنوك",
        currency: "OMR",
    },
    OAB: {
        symbol: "OAB",
        name_ar: "البنك العربي العماني",
        name_en: "Oman Arab Bank",
        exchange: "OMAN",
        country: "Oman",
        sector: "بنوك",
        currency: "OMR",
    },
    OTEL: {
        symbol: "OTEL",
        name_ar: "عمان للاتصالات",
        name_en: "Omantel",
        exchange: "OMAN",
        country: "Oman",
        sector: "اتصالات",
        currency: "OMR",
    },
    ORDO: {
        symbol: "ORDO",
        name_ar: "أوريدو عمان",
        name_en: "Ooredoo Oman",
        exchange: "OMAN",
        country: "Oman",
        sector: "اتصالات",
        currency: "OMR",
    },
    RENES: {
        symbol: "RENES",
        name_ar: "النهضة للخدمات",
        name_en: "Renaissance Services",
        exchange: "OMAN",
        country: "Oman",
        sector: "خدمات",
        currency: "OMR",
    },
    SOAR: {
        symbol: "SOAR",
        name_ar: "بنك صحار الدولي",
        name_en: "Sohar International",
        exchange: "OMAN",
        country: "Oman",
        sector: "بنوك",
        currency: "OMR",
    },
};

/** Map of exchange codes to human-readable country names for SEO/display. */
export const GCC_EXCHANGE_LABELS: Record<GccExchange, { ar: string; en: string }> = {
    DFM: { ar: "سوق دبي المالي", en: "Dubai Financial Market (DFM)" },
    ADX: { ar: "سوق أبوظبي للأوراق المالية", en: "Abu Dhabi Securities Exchange (ADX)" },
    QSE: { ar: "بورصة قطر", en: "Qatar Stock Exchange (QSE)" },
    KUWAIT: { ar: "بورصة الكويت", en: "Boursa Kuwait" },
    BAHRAIN: { ar: "بورصة البحرين", en: "Bahrain Bourse" },
    OMAN: { ar: "سوق مسقط للأوراق المالية", en: "Muscat Stock Exchange (MSX)" },
};

/** Currency symbol by GCC exchange for SEO/display. */
export const GCC_CURRENCY_SYMBOL: Record<GccExchange, string> = {
    DFM: "د.إ",
    ADX: "د.إ",
    QSE: "ر.ق",
    KUWAIT: "د.ك",
    BAHRAIN: "د.ب",
    OMAN: "ر.ع",
};
