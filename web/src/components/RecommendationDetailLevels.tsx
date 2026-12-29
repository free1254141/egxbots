import React from "react";
import styles from "./RecommendationDetail.module.css";

type DetailLevel = {
    kind: "entry" | "target" | "stop";
    label: string;
    value: string | null;
};

export function positiveStoredDetailPrice(value: unknown): number | null {
    if (typeof value !== "number" && (typeof value !== "string" || !value.trim())) return null;
    const price = Number(value);
    return Number.isFinite(price) && price > 0 ? price : null;
}

export default function RecommendationDetailLevels({
    levels,
    currencyLabel,
    ariaLabel,
    isAr,
    dark,
}: {
    levels: readonly DetailLevel[];
    currencyLabel: string;
    ariaLabel?: string;
    isAr: boolean;
    dark: boolean;
}) {
    const missing = isAr ? "غير مسجل" : "Not recorded";
    return (
        <dl
            className={styles.levels}
            data-theme={dark ? "dark" : "light"}
            aria-label={ariaLabel ?? (isAr ? "مستويات التوصية" : "Recommendation levels")}
        >
            {levels.map(({ kind, label, value }) => (
                <div className={styles.level} data-kind={kind} key={kind}>
                    <dt>{label}</dt>
                    <dd>
                        {value === null ? (
                            <><span aria-hidden="true">—</span><span className="sr-only">{missing}</span></>
                        ) : (
                            <><bdi dir="ltr">{value}</bdi><span className={styles.currency}>{currencyLabel}</span></>
                        )}
                    </dd>
                </div>
            ))}
        </dl>
    );
}
