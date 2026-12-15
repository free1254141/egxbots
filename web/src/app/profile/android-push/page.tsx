import NativePushAccount from "./NativePushAccount";

export const metadata = {
    title: "Android notifications | ARTORO",
    robots: { index: false, follow: false },
};

export default function AndroidPushPage() {
    const mode = process.env.ARTORO_NATIVE_PUSH_ENROLLMENT;
    const enabled = mode === "true" || mode === "owner" ||
        (mode === "enabled" && process.env.ARTORO_ANDROID_PUSH_PACKAGE === "com.egxbots.artoro");
    return enabled ? <NativePushAccount /> : <p className="mx-auto max-w-lg p-6 text-center">إشعارات أندرويد غير متاحة حاليًا.</p>;
}
