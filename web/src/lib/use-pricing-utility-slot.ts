"use client";

import { useEffect, useState } from "react";

/** Pricing utilities belong only to the plan view. The slot can arrive late
 * or be removed and recreated when checkout opens and closes. */
export function usePricingUtilitySlot(pathname: string | null | undefined) {
  const pricingRoute = /^\/(?:ar\/|en\/)?pricing\/?$/.test(pathname ?? "");
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!pricingRoute) {
      setSlot(null);
      return;
    }
    const locate = () => document.getElementById("pricing-utility-slot");
    let current = locate();
    setSlot(current);
    if (typeof MutationObserver === "undefined") return;
    const observer = new MutationObserver(() => {
      if (current?.isConnected) return;
      const next = locate();
      if (next === current) return;
      current = next;
      setSlot(next);
    });
    observer.observe(document.getElementById("main-content") ?? document.body, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [pricingRoute, pathname]);
  return { pricingRoute, pricingUtilitySlot: pricingRoute && slot?.isConnected ? slot : null };
}
