import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
const dataUrl = s => 'data:text/javascript;base64,' + Buffer.from(stripTypeScriptTypes(s,{mode:"transform"})).toString('base64');
const names = readFileSync("web/src/lib/ai/stock-names.ts","utf8");
const source = readFileSync("web/src/lib/market/fair-value.ts","utf8")
 .replace("@/lib/ai/stock-names",dataUrl(names))
 .replace("@/lib/saudi-stocks",dataUrl("export const SAUDI_STOCK_NAMES_AR = {}; export const isSaudiSymbol = x => /^\\d{4}$/.test(x);"))
 .replace("@/lib/shariaStocks",dataUrl("export const isShariaCompliant = () => false;"));
const m=await import(dataUrl(source));
const raw={symbol:"GTEX",isin:"EGS59U92C011",currency:"EGP",eps:-.01,peRatio:-2.02,marketCap:1040000000,sharesOutstanding:470250000,sector:"Finance"};
const out=m.computeSingleStockFairValue({symbol:"GTEX",close:.039,fundData:raw,latestTech:{ema_200:.045,vwap_20:.038},market:"egx"});
assert.equal(out.nameAr,"جيتكس للاستثمارات التجارية والصناعية");
assert.equal(out.currencySymbol,"$");
assert.equal(out.currentPrice,.039);
assert.equal(out.valuation_quality,"unavailable");
assert.equal(out.status,"unrated");
assert.equal(out.eps,null);
assert.equal(out.marketCap,null);
assert.equal(raw.eps,-.01);
const e=m.computeSingleStockFairValue({symbol:"ELNA",close:39.22,market:"egx",fundRow:{name_ar:"النصر للملابس كابو"}});
assert.equal(e.nameAr,"النصر لتصنيع الحاصلات الزراعية");
assert.equal(e.currencySymbol,"ج.م");
const cross=m.computeSingleStockFairValue({symbol:"GTEX",close:15,market:"qatar",fundData:{currency:"QAR",eps:1.5,peRatio:10}});
assert.notEqual(cross.currencySymbol,"$");
assert.equal(cross.eps,1.5);
console.log("PASS: web real valuation function: official GTEX, ELNA and non-EGX isolation (3 cases); raw input unchanged.");
const ui=readFileSync("web/src/app/fair-value/FairValueClient.tsx","utf8");
const a=ui.indexOf("function formatTradingPrice("), b=ui.indexOf("function hasSupportedValuation(",a);
assert(a>=0 && b>a);
const formatter=await import(dataUrl(ui.slice(a,b)+"\nexport { formatTradingPrice };"));
assert.equal(formatter.formatTradingPrice(.039),"0.0390");
assert.equal(formatter.formatTradingPrice(undefined),"—");
assert(ui.includes("selectedChartStock && hasSupportedValuation(selectedChartStock) ?"));
console.log("PASS: price-rendering helper keeps .039 exact to display precision; static guard at modal estimate and upside.");
const root = "web/src";
const nameModule = await import(dataUrl(names));
const stale = { symbol: "GTEX", exchange: "EGX", name_ar: "جيتكس للأثاث", currency: "EGP", isin: "EGS59U92C011", close: .039 };
assert.equal(nameModule.verifiedEgyptianSymbolItem(stale,"egx").currency,"USD");
assert.equal(nameModule.verifiedEgyptianSymbolItem(stale,"egx").close,.039);
assert.equal(nameModule.verifiedEgyptianSymbolItem({...stale,isin:"WRONG"},"egx"),null);
assert.equal(nameModule.verifiedEgyptianSymbolItem({...stale,exchange:"QSE",currency:"QAR"},"qatar").currency,"QAR");
const nextStub=dataUrl("export const NextRequest = class {}; export const NextResponse = { json: (data,opts) => ({data,opts}) };");
const marketStub=dataUrl(`
export const resolveRequestMarket = () => "egx";
export const getMarketExchange = () => "EGX";
export const getMarketSupabaseClient = () => ({
  from: (name) => ({
    select(cols) {
      if (name === "stocks" && cols.includes("currency")) throw Error("EGX currency column probed");
      return this;
    },
    eq() { return this; }, ilike() { return this; }, limit() { return this; },
    maybeSingle() { return Promise.resolve({data:null,error:null}); },
    then(ok) { return Promise.resolve({data:globalThis.__rows,error:null}).then(ok); }
  })
});
`);
const sourceRoute=readFileSync(root+"/app/api/symbols/search/route.ts","utf8")
  .replace("next/server",nextStub)
  .replace("@/lib/supabase/route-data",marketStub)
  .replace("@/lib/ai/stock-names",dataUrl(names))
  .replace("@/lib/saudi-stocks",dataUrl("export const SAUDI_STOCK_NAMES_AR = {};"));
const route=await import(dataUrl(sourceRoute));
const req={url:"http://fixture.local/api/symbols/search?market=egx&q=GTEX",headers:new Headers(),cookies:{get:()=>undefined}};
globalThis.fetch=async()=>({ok:true,headers:new Headers({"content-type":"application/json"}),json:async()=>({results:[stale]})});
let result=await route.GET(req);
assert.equal(result.data.results[0].currency,"USD");
assert.equal(result.data.results[0].close,.039);
globalThis.fetch=async()=>({ok:false});
globalThis.__rows=[{...stale,country:"Egypt",name:"G-TEX for Commercial and Industrial Investments S.A.E"}];
result=await route.GET(req);
assert.equal(result.data.results[0].currency,"USD");
assert.equal(result.data.results[0].name_ar,"جيتكس للاستثمارات التجارية والصناعية");
const aliases=await import(dataUrl(readFileSync(root+"/lib/ai/symbol-aliases.ts","utf8")));
assert.equal(aliases.ARABIC_STOCK_MAPPINGS["جيتكس للاستثمارات التجارية والصناعية"],"GTEX");
assert.equal(aliases.ARABIC_STOCK_MAPPINGS["النصر للملابس كابو"],"KABO");
const voice=await import(dataUrl(readFileSync(root+"/lib/voice-utils.ts","utf8")));
const spoken = voice.cleanVoiceText("سهم ELNA");
assert(spoken.includes("الحاصلات الزراعية"), spoken);
assert(!spoken.includes("كابو"),spoken);
console.log("PASS: actual Next GET route with mocked remote/fallback DB, known identity helper/ISIN rejection, voice and alias rendering.");
