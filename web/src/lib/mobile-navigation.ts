const WITHOUT_MOBILE_NAV = ["/admin", "/chart/popout", "/antigrafity"];

export function usesMobileBottomNav(pathname: string | null | undefined): boolean {
    return !!pathname && !WITHOUT_MOBILE_NAV.some(
        (route) => pathname === route || pathname.startsWith(route + "/"),
    );
}
