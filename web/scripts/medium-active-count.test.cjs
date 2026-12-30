const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { combinedMediumActiveCount, confirmedMediumActiveCount } = require('../src/lib/medium-active-count.ts');

const file = p => readFileSync(join(__dirname, '..', p), 'utf8');

test('middle strategy sums only verified counts, not a fabricated zero during outage', () => {
    assert.equal(combinedMediumActiveCount(2, 3), 5);
    assert.equal(combinedMediumActiveCount(0, 2), 2);
    assert.equal(combinedMediumActiveCount(null, 2), 2);
    assert.equal(combinedMediumActiveCount(3, null), 3);
    assert.equal(combinedMediumActiveCount(0, 0), 0);
    assert.equal(combinedMediumActiveCount(null, 0), null);
    assert.equal(combinedMediumActiveCount(null, null), null);
});

test('private followups do not appear for a different login, market or a signed-out view', () => {
    const report = { scope: 'qa-pro:egx', count: 2 };
    assert.equal(confirmedMediumActiveCount('qa-pro:egx', report), 2);
    assert.equal(confirmedMediumActiveCount('qa-free:egx', report), null);
    assert.equal(confirmedMediumActiveCount('qa-pro:tasi', report), null);
    assert.equal(confirmedMediumActiveCount(null, report), null);
    assert.equal(confirmedMediumActiveCount('qa-pro:egx', null), null);
});

test('medium strategy badges use combined display counts but model KPI rows exclude manual positions', () => {
    const recommendations = file('src/components/RecommendationsTable.tsx');
    assert.match(recommendations, /counts=\{\{ medium_swings: mediumActiveCount/);
    assert.match(recommendations, /tab\.id === "medium_swings" && mediumActiveCount !== null/);
    assert.match(recommendations, /onConfirmedCount=\{reportConfirmedCount\}/);
    assert.match(recommendations, /contextRecommendations\.filter\(\(row: any\) => !isManualMediumRow\(row\)/);
    assert.match(recommendations, /Performance metrics are for automated signals only/);
    assert.match(recommendations, /checkedProViewerId !== followsViewer \|\| \(hasProAccess && confirmedCount === null\)/);
    const mobile = file('src/app/MobileHome.tsx');
    assert.match(mobile, /\{group\.activeCount\}<\/span>/);
    assert.match(mobile, /onConfirmedCount=\{reportConfirmedCount\}/);
    assert.match(mobile, /group\.id === "medium_swings" && group\.total === 0 && confirmedCount/);
    assert.match(mobile, /View open follow-up trades/);
    const endpoint = file('../api/routers/offload_user.py').split('def get_market_ai_signals')[1].split('@router.')[0];
    assert.match(endpoint, /model_name\.neq\.manual_reviewed/);
});
