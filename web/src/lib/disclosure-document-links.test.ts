import { disclosureDocumentLinks } from "./disclosure-document-links";

const pdf = "https://beta.egx.com.eg/api/news-attachments/348636_1.pdf";

test("links to the original EGTS announcement, not its broken attachment URL", () => {
  expect(disclosureDocumentLinks({
    source_url: pdf,
    metadata: { grounded_disclosure: { status: "verified", source_url: pdf, announcement_id: "egx:299376" } },
  }, true)).toEqual({ pdf: true, sourcePage: "https://beta.egx.com.eg/ar/news/299376" });
});

test("a news article stays a news link without fake PDF controls", () => {
  expect(disclosureDocumentLinks({
    source_url: "https://news.google.com/rss/articles/example",
  }, true)).toEqual({ pdf: false, sourcePage: "https://news.google.com/rss/articles/example" });
});

test("unverified grounding or an unsafe link does not render a document link", () => {
  expect(disclosureDocumentLinks({
    source_url: pdf,
    metadata: { grounded_disclosure: { status: "needs_review" } },
  }, true)).toEqual({ pdf: false, sourcePage: null });
  expect(disclosureDocumentLinks({ source_url: "javascript:void(0)" }, true)).toEqual({ pdf: false, sourcePage: null });
});
