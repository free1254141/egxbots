"use client";

import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

/**
 * Full-screen phone forms must escape their section's stacking context.
 *
 * The profile sections render as `relative z-10`, so a `fixed z-[95]` form
 * inside one is still painted below the sticky account summary (z-30), the
 * bottom nav (z-90), the chat launcher (z-91) and the header bell (z-10010)
 * — the form looks clipped behind the summary cards no matter how high its
 * own z-index is. Portaling the open form to <body> on phones puts it in the
 * root stacking context where its z-index actually wins. On larger screens
 * the form stays inline exactly as before.
 */
export default function PhoneFormPortal({ children }: { children: ReactNode }) {
  const [isPhone, setIsPhone] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const query = window.matchMedia("(max-width: 639.98px)");
    const update = () => setIsPhone(query.matches);
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);

  // Lock background scroll while the full-screen form is open on a phone.
  useEffect(() => {
    if (!isPhone) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previous;
    };
  }, [isPhone]);

  if (!isPhone || typeof document === "undefined") return <>{children}</>;
  return createPortal(children, document.body);
}
