export type ScopedMediumActiveCount = { scope: string; count: number };

/** Ignore the last viewer/market's private follow-up count after switching scopes. */
export function confirmedMediumActiveCount(scope: string | null, report: ScopedMediumActiveCount | null): number | null {
    return scope && report && report.scope === scope ? report.count : null;
}

/** This is an active-position badge, never an input to model statistics. */
export function combinedMediumActiveCount(automated: number | null, confirmed: number | null): number | null {
    if (automated === null) return confirmed && confirmed > 0 ? confirmed : null;
    return automated + (confirmed ?? 0);
}
