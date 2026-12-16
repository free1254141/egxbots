import NativePushAccount from "./NativePushAccount";
import AndroidPushClient from "./AndroidPushClient";

export const metadata = {
    title: "Android notifications | ARTORO",
    robots: { index: false, follow: false },
};

export default function AndroidPushPage() {
    const mode = process.env.ARTORO_NATIVE_PUSH_ENROLLMENT;
    const enabled = mode === "enabled" || mode === "true" || mode === "owner";
    return <>
        {enabled ? <NativePushAccount /> : <AndroidPushClient />}
    </>;
}
