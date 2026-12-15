// Keep the mobile navigation available on auth screens as well. The Android/TWA
// shell must provide a stable way back to the main sections even before sign-in.
const WITHOUT_MOBILE_NAV = ["/admin", "/chart/popout", "/antigrafity"];

export function usesMobileBottomNav(pathname: string | null | undefined): boolean {
    return !!pathname && !WITHOUT_MOBILE_NAV.some(
        (route) => pathname === route || pathname.startsWith(route + "/"),
    );
}
