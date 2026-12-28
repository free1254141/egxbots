"use client";

import { Suspense, useEffect, useState } from "react";
import { usePathname, useSearchParams } from "next/navigation";

type TabSnapshot = { pathname: string | null; tab: string | null };

/**
 * Search parameters can suspend on static App Router pages. Only this
 * null-output observer belongs to that boundary, not either visible nav.
 * Publish after hydration and scope the observation to its originating route.
 */
function NavigationTabRead({ onTab }: { onTab: (snapshot: TabSnapshot) => void }) {
    const pathname = usePathname();
    const tab = useSearchParams()?.get("tab") ?? null;

    useEffect(() => {
        onTab({ pathname, tab });
    }, [onTab, pathname, tab]);

    return null;
}

export function NavigationTabSync(props: { onTab: (snapshot: TabSnapshot) => void }) {
    return (
        <Suspense fallback={null}>
            <NavigationTabRead {...props} />
        </Suspense>
    );
}

export function useNavigationTab(pathname: string | null) {
    const [snapshot, setSnapshot] = useState<TabSnapshot | null>(null);
    // Server and first client render agree; don't use a previously visited
    // route's tab while its new query observer is still resolving.
    const matching = snapshot && snapshot.pathname === pathname ? snapshot : null;
    const tab = matching?.tab ?? null;
    const ready = matching !== null;
    useEffect(() => {
        // A shell can temporarily hide its observer (chat/admin/auth routes).
        // Don't show an old tab if it later returns to the previously visited path.
        setSnapshot((old) => old?.pathname === pathname ? old : null);
    }, [pathname]);
    return [tab, setSnapshot, ready] as const;
}
