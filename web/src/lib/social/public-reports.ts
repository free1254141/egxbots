import 'server-only';
import { unstable_cache } from 'next/cache';
import { getSupabaseServiceClient } from '@/lib/supabase/route-data';
import { socialJobReadiness } from './job-readiness';
import { fetchHfPublicJson } from '@/lib/hf-public-read';

export const REPORT_CACHE_TAG = 'daily-public-reports';
export const reportNames: Record<string, string> = { market: 'تقرير وضع السوق', accumulation: 'تقرير إشارات التجميع', stock: 'تحليل سهم', follow_up: 'متابعة التحليل السابق', outlook: 'نظرة السوق اليومية', weekly: 'التقرير الأسبوعي للأداء', no_buy: 'امتناع فني عن توصيات شراء جديدة' };
export const REPORT_KINDS = Object.keys(reportNames);
export type PublicReport = {
  session_date: string; kind: string; content: string; created_at: string;
  updated_at: string; evidence: any[];
};

// A single shared daily cache, not one private-table query per visitor or URL.
export const getPublicReports = unstable_cache(async (): Promise<PublicReport[]> => {
  const hf = await fetchHfPublicJson<{ reports?: PublicReport[] }>(
    '/api/public/reports-archive',
    3600,
    5000,
    [REPORT_CACHE_TAG]
  );
  if (hf && Array.isArray(hf.reports)) return hf.reports;
  const client = getSupabaseServiceClient();
  const { data, error, count } = await client.from('daily_social_reports')
    .select('session_date,kind,content,created_at,updated_at,evidence,job_run_id', { count: 'exact' })
    .in('kind', REPORT_KINDS).eq('status', 'ready')
    .eq('validation->>ok', 'true').gte('session_date', '2026-10-04')
    .order('session_date', { ascending: false }).limit(2001);
  if (error) throw new Error('Unable to load public reports');
  if (data?.length > 2000 || typeof count === 'number' && count > (data?.length || 0)) throw new Error('Public report archive requires pagination before expanding further');
  if (!data?.length) return [];
  const { data: jobs, error: jobError } = await client.from('daily_job_runs')
    .select('id,status,job_type,started_at,steps').in('id', [...new Set(data.map((r: any) => r.job_run_id))]).limit(2000);
  if (jobError) throw new Error('Unable to validate report jobs');
  return data.filter((r: any) => {
    if (!r.content?.trim()) return false;
    if (r.kind !== 'market' && r.kind !== 'accumulation') return true;
    const job = jobs?.find((j: any) => j.id === r.job_run_id);
    if (!job || job.status !== 'completed' || job.job_type !== 'daily_bot' || !r.content?.trim()) return false;
    try {
      const { statuses, pricesUsable } = socialJobReadiness(job.steps);
      const date = new Intl.DateTimeFormat('en-CA', { timeZone: 'Africa/Cairo' }).format(new Date(job.started_at));
      return date === r.session_date && pricesUsable && statuses.calculate_indicators === 'success'
        && statuses[r.kind === 'market' ? 'refresh_market_status' : 'accumulation_scan'] === 'success';
    } catch { return false; }
  }).map((r: any) => ({ session_date: r.session_date, kind: r.kind, content: r.content,
    created_at: r.created_at, updated_at: r.updated_at, evidence: Array.isArray(r.evidence) ? r.evidence : [] }));
}, ['public-reports-v2'], { revalidate: 3600, tags: [REPORT_CACHE_TAG] });

export function reportUrl(r: Pick<PublicReport, 'session_date' | 'kind'>) {
  return `/reports/${r.session_date}/${r.kind}`;
}

// A notification can arrive before the shared cache refreshes; a missing
// report is re-checked against the live archive so an existing report
// never renders as 404 from a stale cache.
export async function getPublicReport(date: string, kind: string): Promise<PublicReport | null> {
  const cached = (await getPublicReports()).find(r => r.session_date === date && r.kind === kind);
  if (cached) return cached;
  const query = new URLSearchParams({ session_date: date, kind });
  const hf = await fetchHfPublicJson<{ reports?: PublicReport[] }>(`/api/public/reports-archive?${query}`, 1, 5000);
  return hf?.reports?.find(r => r.session_date === date && r.kind === kind) ?? null;
}
