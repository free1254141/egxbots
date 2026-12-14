"use client";

import { useEffect, useRef } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { watchArtoroRelease } from "@/lib/artoro-auto-update";

export default function ArtoroAutoUpdate() {
    const watcher = useRef<ReturnType<typeof watchArtoroRelease>>(undefined);
    const path = usePathname();
    const query = useSearchParams()?.toString();

    useEffect(() => {
        const release = process.env.NEXT_PUBLIC_ARTORO_RELEASE;
        if (!release) return;
        const active = watchArtoroRelease(release, () => window.location.reload());
        watcher.current = active;
        return () => {
            active?.dispose();
            watcher.current = undefined;
        };
    }, []);

    // Runs on the initial open and when navigation or a URL-backed tab settles.
    useEffect(() => {
        void watcher.current?.check();
    }, [path, query]);

    return null;
}
