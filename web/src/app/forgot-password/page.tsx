import { Suspense } from "react";
import AuthScreen from "@/components/AuthScreen";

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
