import AutomationNotificationResult from "@/components/chat/AutomationNotificationResult";

export const metadata = {
    title: "نتيجة الاستشارة المجدولة | ARTORO",
    robots: { index: false, follow: false },
};

export default async function AutomationResultPage({ params }: { params: Promise<{ sessionId: string; messageId: string }> }) {
    const { sessionId, messageId } = await params;
    return <AutomationNotificationResult sessionId={sessionId} messageId={messageId} />;
}
