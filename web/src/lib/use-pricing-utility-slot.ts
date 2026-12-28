"use client";

import { useEffect, useState } from "react";

/** Pricing has a normal-flow home for utilities. During a concurrent client
 * navigation the new segment may commit after the persistent shell; wait for
 * that slot rather than falling back to a floating control over checkout. */
export function usePricingUtilitySlot(pathname: string | null | undefined) {
  const pricingRoute = /^\/(?:ar\/|en\/)?pricing\/?$/.test(pathname ?? "");
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  useEffect(() => {
    setSlot(null);
    if (!pricingRoute) return;
    const locate = () => document.getElementById("pricing-utility-slot");
    const current = locate();
    if (current) {
      setSlot(current);
      return;
    }
    if (typeof MutationObserver === "undefined") return;
    const observer = new MutationObserver(() => {
      const target = locate();
      if (target) {
        setSlot(target);
        observer.disconnect();
      }
    });
    observer.observe(document.getElementById("main-content") ?? document.body, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [pricingRoute, pathname]);
  return { pricingRoute, pricingUtilitySlot: pricingRoute && slot?.isConnected ? slot : null };
}
