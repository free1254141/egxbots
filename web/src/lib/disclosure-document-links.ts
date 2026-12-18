import { disclosureSourceUrl, type DisclosureItem } from './disclosures-analytics';

type Filing = Pick<DisclosureItem, 'metadata' | 'source_url'>;

export function disclosureDocumentLinks(item: Filing, isAr: boolean) {
  const grounding = item.metadata?.grounded_disclosure;
  const source = disclosureSourceUrl(item);
  const empty = { pdf: false, sourcePage: null };
  if (!source || (grounding && grounding.status !== 'verified')) return empty;
  try {
    const url = new URL(source);
    if (url.protocol !== 'https:' || url.username || url.password || url.port) return empty;
    const isPdf = grounding || url.pathname.toLowerCase().endsWith('.pdf');
    if (isPdf) {
      const id = /^egx:(\d{1,12})$/.exec(grounding?.announcement_id ?? '')?.[1];
      const sourcePage = id && url.hostname === 'beta.egx.com.eg'
        ? 'https://beta.egx.com.eg/' + (isAr ? 'ar' : 'en') + '/news/' + id
        : null;
      return { pdf: true, sourcePage };
    }
    return { pdf: false, sourcePage: url.href };
  } catch {
    return empty;
  }
}
