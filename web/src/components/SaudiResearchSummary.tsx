import { SAUDI_RESEARCH_BASIS, type SaudiResearchSummary as Summary } from "@/lib/saudi-signal-provenance";

function number(value: unknown, suffix = "") {
  return typeof value === "number" && Number.isFinite(value) ? `${value.toLocaleString("en-US", { maximumFractionDigits: 2 })}${suffix}` : "—";
}

export default function SaudiResearchSummary({ data, isAr, fast = false }: { data?: Summary | null; isAr: boolean; fast?: boolean }) {
  if (data?.performance_basis !== SAUDI_RESEARCH_BASIS) return null;
  return (
    <aside className="my-4 space-y-2 rounded-xl border border-amber-500/40 p-4 text-sm" aria-label={isAr ? "المحاكاة التاريخية" : "Historical simulation"}>
      <h3 className="font-bold">{isAr ? "محاكاة تاريخية منفصلة" : "Separate historical simulation"}</h3>
      <p>{isAr ? "لم تُنشر هذه الإشارات للمستخدمين، ولا تمثل تنفيذ صفقات أو اختبارًا حيًا." : "These signals were not published to users and do not represent executions or a live test."}</p>
      {data.as_of && <p>{isAr ? "حتى جلسة" : "As of session"} <bdi>{data.as_of}</bdi></p>}
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <span>{isAr ? "نتائج محسوبة:" : "Counted outcomes:"} {number(data.counted_closed ?? data.total_closed)}</span>
        <span>{isAr ? "متوسط قبل التكلفة:" : "Gross average:"} {number(data.avg_return_pct, "%")}</span>
        {fast && <span>{isAr ? "متوسط بعد التكلفة التقديرية:" : "Average net of modeled cost:"} {number(data.net_avg_return_pct, "%")}</span>}
        <span>{fast ? (isAr ? "عامل الربح بعد التكلفة:" : "Net profit factor:") : (isAr ? "عامل الربح:" : "Profit factor:")} {number(fast ? data.net_profit_factor : data.profit_factor)}</span>
      </div>
    </aside>
  );
}
