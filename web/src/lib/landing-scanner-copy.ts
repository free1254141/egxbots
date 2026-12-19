export function landingScannerCopy(isAr: boolean, configuredDelay: unknown) {
  const delay = typeof configuredDelay === "number" && Number.isSafeInteger(configuredDelay) && configuredDelay > 0
    ? configuredDelay
    : null;

  return {
    label: isAr ? "شوف الإشارات والنتائج" : "Browse signals and results",
    accessNote: delay === null
      ? (isAr ? "الإشارات المفتوحة في الباقة المجانية مش لحظية." : "Open signals on the Free plan aren’t live.")
      : (isAr ? `الإشارات المفتوحة في الباقة المجانية متأخرة ${delay} يوم.` : `Open signals on the Free plan are delayed by ${delay} days.`),
    similarityLoading: isAr ? "جاري تحميل نتائج التشابه المنشورة…" : "Loading published similarity results…",
    similarityUnavailable: isAr ? "مفيش نتائج تشابه منشورة متاحة دلوقتي." : "Published similarity results aren’t available right now.",
  };
}
