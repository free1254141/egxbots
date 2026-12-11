import {
    GCC_STOCK_NAMES,
    GCC_EXCHANGE_LABELS,
    GCC_CURRENCY_SYMBOL,
    getGccStockInfo,
    isGccSymbol,
    normalizeGccSymbol,
} from '../gcc-stocks';

describe('GCC stock names dictionary', () => {
    describe('normalizeGccSymbol', () => {
        it('strips exchange suffixes', () => {
            expect(normalizeGccSymbol('EMAAR.DF')).toBe('EMAAR');
            expect(normalizeGccSymbol('QNB.QA')).toBe('QNB');
            expect(normalizeGccSymbol('KFH.KW')).toBe('KFH');
            expect(normalizeGccSymbol('NBB.BH')).toBe('NBB');
            expect(normalizeGccSymbol('BKMB.OM')).toBe('BKMB');
            expect(normalizeGccSymbol('ALDAR.AD')).toBe('ALDAR');
        });

        it('uppercases and trims', () => {
            expect(normalizeGccSymbol('  emaar  ')).toBe('EMAAR');
        });

        it('returns empty string for empty input', () => {
            expect(normalizeGccSymbol('')).toBe('');
            expect(normalizeGccSymbol('   ')).toBe('');
        });
    });

    describe('isGccSymbol', () => {
        it('returns true for known GCC symbols', () => {
            expect(isGccSymbol('EMAAR')).toBe(true);
            expect(isGccSymbol('QNB')).toBe(true);
            expect(isGccSymbol('KFH')).toBe(true);
            expect(isGccSymbol('NBB')).toBe(true);
            expect(isGccSymbol('BKMB')).toBe(true);
        });

        it('returns true for symbols with exchange suffix', () => {
            expect(isGccSymbol('EMAAR.DF')).toBe(true);
        });

        it('returns false for 4-digit Saudi Tadawul codes', () => {
            expect(isGccSymbol('2222')).toBe(false);
            expect(isGccSymbol('1120')).toBe(false);
        });

        it('returns false for garbage input', () => {
            expect(isGccSymbol('')).toBe(false);
            expect(isGccSymbol('!!!')).toBe(false);
        });
    });

    describe('getGccStockInfo', () => {
        it('returns canonical info for known symbols', () => {
            const info = getGccStockInfo('EMAAR', 'DFM');
            expect(info.symbol).toBe('EMAAR');
            expect(info.name_ar).toBe('إعمار العقارية');
            expect(info.name_en).toBe('Emaar Properties');
            expect(info.exchange).toBe('DFM');
            expect(info.currency).toBe('AED');
        });

        it('returns canonical info for QSE symbol', () => {
            const info = getGccStockInfo('QNB', 'QSE');
            expect(info.name_ar).toBe('بنك قطر الوطني');
            expect(info.currency).toBe('QAR');
        });

        it('returns canonical info for Kuwait symbol', () => {
            const info = getGccStockInfo('KFH', 'KUWAIT');
            expect(info.name_ar).toBe('بيتك');
            expect(info.currency).toBe('KWD');
        });

        it('returns canonical info for Bahrain symbol', () => {
            const info = getGccStockInfo('NBB', 'BAHRAIN');
            expect(info.name_ar).toBe('البحرين الوطني');
            expect(info.currency).toBe('BHD');
        });

        it('returns canonical info for Oman symbol', () => {
            const info = getGccStockInfo('BKMB', 'OMAN');
            expect(info.name_ar).toBe('بنك مسقط');
            expect(info.currency).toBe('OMR');
        });

        it('falls back to raw symbol for unknown tickers', () => {
            const info = getGccStockInfo('UNKNOWN', 'DFM');
            expect(info.symbol).toBe('UNKNOWN');
            expect(info.name_ar).toBe('UNKNOWN');
            expect(info.name_en).toBe('UNKNOWN');
        });
    });

    describe('GCC_EXCHANGE_LABELS', () => {
        it('has labels for all 6 exchanges', () => {
            expect(GCC_EXCHANGE_LABELS['DFM'].ar).toBe('سوق دبي المالي');
            expect(GCC_EXCHANGE_LABELS['ADX'].ar).toBe('سوق أبوظبي للأوراق المالية');
            expect(GCC_EXCHANGE_LABELS['QSE'].ar).toBe('بورصة قطر');
            expect(GCC_EXCHANGE_LABELS['KUWAIT'].ar).toBe('بورصة الكويت');
            expect(GCC_EXCHANGE_LABELS['BAHRAIN'].ar).toBe('بورصة البحرين');
            expect(GCC_EXCHANGE_LABELS['OMAN'].ar).toBe('سوق مسقط للأوراق المالية');
        });
    });

    describe('GCC_CURRENCY_SYMBOL', () => {
        it('maps exchanges to currency symbols', () => {
            expect(GCC_CURRENCY_SYMBOL['DFM']).toBe('د.إ');
            expect(GCC_CURRENCY_SYMBOL['QSE']).toBe('ر.ق');
            expect(GCC_CURRENCY_SYMBOL['KUWAIT']).toBe('د.ك');
            expect(GCC_CURRENCY_SYMBOL['BAHRAIN']).toBe('د.ب');
            expect(GCC_CURRENCY_SYMBOL['OMAN']).toBe('ر.ع');
        });
    });

    describe('dictionary coverage', () => {
        it('covers at least 5 DFM symbols', () => {
            const dfm = Object.values(GCC_STOCK_NAMES).filter((s) => s.exchange === 'DFM');
            expect(dfm.length).toBeGreaterThanOrEqual(5);
        });

        it('covers at least 3 ADX symbols', () => {
            const adx = Object.values(GCC_STOCK_NAMES).filter((s) => s.exchange === 'ADX');
            expect(adx.length).toBeGreaterThanOrEqual(3);
        });

        it('covers at least 5 QSE symbols', () => {
            const qse = Object.values(GCC_STOCK_NAMES).filter((s) => s.exchange === 'QSE');
            expect(qse.length).toBeGreaterThanOrEqual(5);
        });

        it('covers at least 5 Kuwait symbols', () => {
            const kw = Object.values(GCC_STOCK_NAMES).filter((s) => s.exchange === 'KUWAIT');
            expect(kw.length).toBeGreaterThanOrEqual(5);
        });

        it('covers at least 3 Bahrain symbols', () => {
            const bh = Object.values(GCC_STOCK_NAMES).filter((s) => s.exchange === 'BAHRAIN');
            expect(bh.length).toBeGreaterThanOrEqual(3);
        });

        it('covers at least 5 Oman symbols', () => {
            const om = Object.values(GCC_STOCK_NAMES).filter((s) => s.exchange === 'OMAN');
            expect(om.length).toBeGreaterThanOrEqual(5);
        });

        it('every entry has non-empty name_ar and name_en', () => {
            for (const [sym, info] of Object.entries(GCC_STOCK_NAMES)) {
                expect(info.name_ar.trim().length).toBeGreaterThan(0, `${sym} name_ar empty`);
                expect(info.name_en.trim().length).toBeGreaterThan(0, `${sym} name_en empty`);
            }
        });
    });
});
