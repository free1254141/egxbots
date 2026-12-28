import { Suspense } from "react";
import type { Metadata } from "next";
import AuthScreen from "@/components/AuthScreen";

export const metadata: Metadata = {
  robots: { index: false, follow: false },
};

export default function Page() {
  return (
    <Suspense
      fallback={
        <div className="min-h-[60dvh] grid place-items-center" role="status">
          …
        </div>
      }
    >
      <AuthScreen mode="forgot" />
    </Suspense>
  );
}
