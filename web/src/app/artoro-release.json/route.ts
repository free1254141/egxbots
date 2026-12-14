// Build output, not a runtime polling endpoint. No cookies, database or jobs.
export const dynamic = "force-static";
export const revalidate = false;

export function GET() {
    return Response.json({ release: process.env.NEXT_PUBLIC_ARTORO_RELEASE || null });
}
