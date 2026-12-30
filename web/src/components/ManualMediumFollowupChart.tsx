"use client";

import { useMemo, useState } from "react";
import type { Candle } from "@/lib/indicators";
import { cairoFollowupSession } from "@/lib/manual-medium-followup";
import type { DisplayMediumFollowup } from "@/lib/manual-medium-active";
import { RecommendationDetailChart } from "./RecommendationDetailFrame";
import type { CustomMarker } from "./TradingViewChart";
import TradingViewChart from "./TradingViewChartDynamic";

type Overlay = { id: string; label: string; kind: "line" | "zone"; color: string; points: { time: number; value: number }[] };

function candleTimeOnDay(candles: Candle[], session: string): number | undefined {
    // The chart's shared EGX series is daily. Match the verified Cairo
    // session exactly; never let the generic chart snap to another date.
    return candles.find(candle => Number.isFinite(candle.time) &&
        cairoFollowupSession(candle.time * 1000) === session)?.time;
}

function chartLevels(plan: DisplayMediumFollowup, candles: Candle[], isAr: boolean) {
    const markers: CustomMarker[] = [];
    const overlays: Overlay[] = [];
    const pending = plan.kind === "manual_conditional_plan";
    const anchor = candleTimeOnDay(candles, pending ? plan.reference_session : plan.session);
    const last = candles[candles.length - 1]?.time;
    // Do not let the chart's nearest-bar fallback move an observation to a
    // different session, especially before today's daily candle is available.
    if (anchor === undefined || last === undefined || last < anchor) {
        return { markers, overlays, focusTimestamp: undefined };
    }
    // The reference levels belong to the followup, never to older candles.
    const end = plan.status === "expired"
        ? candleTimeOnDay(candles, plan.watch_ended_at ? cairoFollowupSession(Date.parse(plan.watch_ended_at)) :
            plan.session)
        : Math.max(anchor + 86_400, last);
    // Historical levels must never extend into a new session or masquerade as a live signal.
    if (end === undefined || end < anchor) return {markers,overlays,focusTimestamp:anchor};
    const addLine = (id: string, label: string, value: number, color: string) => {
        overlays.push({ id, label, kind: "line", color, points: [{ time: anchor, value }, { time: end, value }] });
    };

    if (pending) {
        const label = isAr ? "نطاق دخول مشروط" : "Conditional entry range";
        if (plan.entry_trigger === plan.entry_ceiling) addLine("followup-zone", label, plan.entry_trigger, "#60a5fa");
        else overlays.push({ id: "followup-zone", label, kind: "zone", color: "#60a5fa",
            points: [{ time: anchor, value: plan.entry_trigger }, { time: end, value: plan.entry_ceiling }] });
    } else if (!plan.basis_adjusted) {
        markers.push({
            time: anchor, position: "belowBar", shape: "arrowUp", color: "#10b981",
            text: isAr ? "دخول مرصود" : "Observed entry",
        });
        addLine("followup-observed", isAr ? "سعر مرصود" : "Observed price", plan.observed_price, "#60a5fa");
        const closure = plan.closure;
        const confirmed = closure?.basis === "provider_delayed_point" || closure?.basis === "certified_session_close";
        if (confirmed && closure.closed_on && closure.exit_price !== null && closure.return_pct !== null) {
            const closeTime = candleTimeOnDay(candles, closure.closed_on);
            if (closeTime !== undefined) {
                markers.push({
                    time: closeTime, position: "aboveBar", shape: "arrowDown",
                    color: closure.return_pct >= 0 ? "#10b981" : "#f43f5e",
                    text: isAr ? "خروج مرجعي" : "Reference exit",
                });
            }
        }
    }

    // A historical candle series may use a different basis from a rebased
    // followup. Keep rebased levels in the detail panel, not on that chart.
    if (pending || !plan.basis_adjusted) {
        addLine("followup-target", pending ? (isAr ? "هدف مشروط" : "Conditional target") : (isAr ? "الهدف" : "Target"), plan.target_price, "#10b981");
        addLine("followup-stop", pending ? (isAr ? "وقف مشروط" : "Conditional stop") : (isAr ? "وقف الخسارة" : "Stop loss"), plan.stop_loss, "#f43f5e");
    }
    return { markers, overlays, focusTimestamp: anchor };
}

export default function ManualMediumFollowupChart({
    plan, isAr, isDark,
}: {
    plan: DisplayMediumFollowup;
    isAr: boolean;
    isDark: boolean;
}) {
    const [candles, setCandles] = useState<Candle[]>([]);
    const { markers, overlays, focusTimestamp } = useMemo(() => chartLevels(plan, candles, isAr), [plan, candles, isAr]);
    return (
        <RecommendationDetailChart isAr={isAr} isDark={isDark} symbol={plan.symbol}>
            <TradingViewChart
                symbol={plan.symbol}
                exchange={plan.exchange}
                theme={isDark ? "dark" : "light"}
                showApiMarkers={false}
                showRecommendationMarkers={false}
                customMarkers={markers}
                strategyOverlays={overlays}
                focusTimestamp={focusTimestamp}
                onCandlesLoaded={setCandles}
                drawingScope="medium-followup"
            />
        </RecommendationDetailChart>
    );
}
