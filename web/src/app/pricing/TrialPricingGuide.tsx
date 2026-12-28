import { ArrowLeft, ArrowRight } from "lucide-react";
import { formatDurationLabel } from "@/lib/duration-pricing";
import { formatTrialDeadline, type TrialRetailPlan } from "@/lib/trial-journey";

type Plan = { id: TrialRetailPlan; price: string };

const planCopy = {
  chat_only: { en: "ARTORO Chat", ar: "شات ARTORO", enDetail: "AI chat, image analysis, and portfolio tools", arDetail: "الشات وتحليل الصور وأدوات المحفظة" },
  vip_only: { en: "VIP Telegram", ar: "تليجرام VIP", enDetail: "VIP channels for technical alerts", arDetail: "قنوات VIP للتنبيهات الفنية" },
  pro: { en: "Full Bundle", ar: "الباقة الشاملة", enDetail: "ARTORO Chat and VIP Telegram together", arDetail: "شات ARTORO وتليجرام VIP مع بعض" },
};

export function trialRetailPlanName(id: TrialRetailPlan, isAr: boolean): string {
  return isAr ? planCopy[id].ar : planCopy[id].en;
}

export default function TrialPricingGuide({
  isAr, expired, expiresAt, usageNote, preferredPlan, plans, months, promoChecking, onReview,
}: {
  isAr: boolean;
  expired: boolean;
  expiresAt: number;
  usageNote: string | null;
  preferredPlan: TrialRetailPlan;
  plans: Plan[];
  months: number;
  promoChecking: boolean;
  onReview: (plan: TrialRetailPlan) => void;
}) {
  const Arrow = isAr ? ArrowLeft : ArrowRight;
  const duration = formatDurationLabel(months, isAr);
  const deadline = formatTrialDeadline(expiresAt, isAr);

  return (
    <section aria-labelledby="trial-pricing-title" className="space-y-3 rounded-xl border-2 border-emerald-600/50 bg-emerald-50 p-4 text-zinc-950 dark:bg-emerald-950/40 dark:text-white sm:p-5">
      <h2 id="trial-pricing-title" className="text-lg font-black">
        {expired ? (isAr ? "تجربة Pro انتهت" : "Your Pro trial ended") : (isAr ? "تجربة Pro قربت تخلص" : "Your Pro trial is ending soon")}
      </h2>
      <p className="text-sm leading-6 text-zinc-800 dark:text-zinc-200">
        {expired
          ? (isAr ? "بياناتك محفوظة، وتقدر تكمّل بالحدود المجانية أو تختار الأدوات اللي محتاجها." : "Your data is saved. Stay on the free plan or choose the tools you want to keep.")
          : (isAr ? `التجربة متاحة لحد ${deadline} بتوقيت القاهرة. تقدر تختار الأدوات اللي محتاجها.` : `Your trial is available until ${deadline}, Cairo time. Choose the tools you want to keep.`)}
        {usageNote && ` ${usageNote}`}
      </p>
      <ul className="grid gap-2 sm:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]">
        {plans.map(({ id, price }) => {
          const copy = planCopy[id];
          const name = trialRetailPlanName(id, isAr);
          const reviewLabel = isAr ? `راجع اشتراك ${name} لمدة ${duration}` : `Review ${name} for ${duration}`;
          return (
            <li key={id}>
              <button
                type="button"
                aria-label={`${reviewLabel}, ${price}`}
                disabled={promoChecking}
                onClick={() => onReview(id)}
                className={`flex h-full w-full items-center gap-3 rounded-lg border p-3 text-start disabled:opacity-50 ${id === preferredPlan ? "border-emerald-600 bg-emerald-100 hover:bg-emerald-200 dark:bg-emerald-900/80 dark:hover:bg-emerald-900" : "border-zinc-200 bg-white hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800"}`}
              >
                <span className="flex-1">
                  <span className="block text-sm font-black">{name}</span>
                  <span className="block text-xs text-zinc-700 dark:text-zinc-300">{isAr ? copy.arDetail : copy.enDetail}</span>
                  <span className="mt-1 block text-xs font-bold">{price} / {duration}</span>
                </span>
                <Arrow className="h-4 w-4 shrink-0" aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ul>
      <p className="text-xs text-zinc-700 dark:text-zinc-300">
        {isAr ? "راجع الباقة والإجمالي قبل الانتقال إلى EasyKash." : "Review your plan and total before continuing to EasyKash."}
      </p>
    </section>
  );
}
