'use client';

import { useEffect, useState } from 'react';
import { Download, ExternalLink } from 'lucide-react';
import { resolveHfAssetUrl } from '@/lib/hf-browser-client';

type Preview = { id: string; url: string | null };

export function useDisclosurePdf(id: string | null) {
  const [result, setResult] = useState<Preview | null>(null);
  useEffect(() => {
    if (!id) return;
    setResult(null);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30_000);
    let closed = false;
    let objectUrl: string | null = null;

    async function load(itemId: string) {
      try {
        const path = '/api/disclosures/pdf/' + encodeURIComponent(itemId);
        const response = await fetch(resolveHfAssetUrl(path), { signal: controller.signal, redirect: 'error', credentials: 'omit' });
        if (!response.ok || response.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/pdf') {
          throw new Error('PDF unavailable');
        }
        const pdf = await response.blob();
        if ((await pdf.slice(0, 5).text()) !== '%PDF-') throw new Error('Invalid PDF');
        if (!closed) {
          objectUrl = URL.createObjectURL(pdf);
          setResult({ id: itemId, url: objectUrl });
        }
      } catch {
        if (!closed) setResult({ id: itemId, url: null });
      } finally {
        clearTimeout(timeout);
      }
    }

    void load(id);
    return () => {
      closed = true;
      clearTimeout(timeout);
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [id]);

  const current = id && result?.id === id ? result : null;
  return { url: current?.url ?? null, loading: Boolean(id && !current) };
}

export function DisclosurePdfPreview({ pdf, title, isAr, className, compact = false }: {
  pdf: ReturnType<typeof useDisclosurePdf>;
  title: string;
  isAr: boolean;
  className: string;
  compact?: boolean;
}) {
  if (pdf.url) {
    const view = compact ? '#view=FitH&toolbar=0&navpanes=0' : '#view=FitH';
    return <iframe src={pdf.url + view} title={title} className={className} />;
  }
  return (
    <p role="status" className="p-6 text-center text-sm font-bold text-zinc-600 dark:text-zinc-300">
      {pdf.loading
        ? (isAr ? 'جاري تحميل مستند الإفصاح…' : 'Loading disclosure document…')
        : (isAr ? 'ملف الإفصاح غير متاح حاليًا. تقدر تقرأ تفاصيله من البطاقة.' : 'The disclosure PDF is unavailable right now. You can still read the details on the card.')}
    </p>
  );
}

export function DisclosurePdfActions({ url, symbol, isAr }: {
  url: string | null;
  symbol: string | null;
  isAr: boolean;
}) {
  if (!url) return null;
  const filename = (symbol || '').replace(/[^A-Za-z0-9_-]/g, '') || 'official';
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <a href={url} download={'egx_disclosure_' + filename + '.pdf'}
        className="inline-flex items-center gap-1 px-2 py-1 border border-black bg-[#FFE600] text-black text-xs font-black">
        <Download aria-hidden="true" className="w-3 h-3" />
        {isAr ? 'تحميل PDF' : 'Download PDF'}
      </a>
      <a href={url} target="_blank" rel="noopener noreferrer"
        className="inline-flex items-center gap-1 px-2 py-1 border border-zinc-500 bg-zinc-800 text-white text-xs font-black">
        <ExternalLink aria-hidden="true" className="w-3 h-3" />
        {isAr ? 'افتح PDF' : 'Open PDF'}
      </a>
    </div>
  );
}
