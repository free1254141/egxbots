import AndroidPushAdminClient from "./AndroidPushAdminClient";

export const metadata = {
  title: "Android Push Admin",
  robots: { index: false, follow: false },
};

export default function Page() {
  return <AndroidPushAdminClient />;
}
