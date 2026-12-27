# Main consolidation — 27 December 2026

The requested source consolidation retains the latest main implementations and reconciles the pending local backend updates. The unique Gulf SEO work was merged with current sitemap, stock-page and redirect implementations retained where older changes conflict. The Saudi landing page is included in the sitemap.

Historical topic branches are retired after preserving their reachable commits in main ancestry. Their older Android, inbox, subscription and profile implementations have evolved in main; replaying those complete older files would roll back current behavior. The branch tips are preserved below and in a complete external bundle, not discarded.

Backup: `E:/stokscan_backups/main-consolidation-20261227-021033/` (all-refs.bundle, full working-tree patch and copies of untracked source files).

## Historical refs before consolidation

- `codex/gulf-seo-20261217 850c00fd75e994ff9616f8b98e3940e1eee996ee`
- `codex/portfolio-rotation-goals-20261218 bbf07f300385a531715d16ac26949791901f0b95`
- `feature/seo-gcc-markets bed251605661733788745f2df360f28f9e3f195e`
- `main 0ce16da2a9ab1b43330d639711c43245f31803f5`
- `origin 0ce16da2a9ab1b43330d639711c43245f31803f5`
- `origin/cleanup/retire-browser-push-pilot cf4db15d56c1beea77aadef52fd72cbb634f62e6`
- `origin/codex/android-chat-loading-20261217 986d82f1c7929224a891d50590dc89cfb97af1ad`
- `origin/codex/mobile-inbox-portfolio-20261217 99abcff96b765c8d7f1a0e4f60d6ba84b85a7787`
- `origin/codex/portfolio-rotation-goals-20261218 bbf07f300385a531715d16ac26949791901f0b95`
- `origin/codex/strategy-mobile-tabs-20261217 e9abe2f54c3ed2a683a25c67d8556b4253727661`
- `origin/dot/mobile-navigation-trade-strategies 5c24f26a6806aa5dbecc9faa28fb0966bf825984`
- `origin/feat/admin-report-push-preview 4be5e4d8521b53e6e69abb0c8db61de8f2e595d1`
- `origin/feat/pro-only-ai-chat 6a7afa200894f9a159175652c02382abccbde1c0`
- `origin/fix/b2b-trial-start-on-activation bf47dbae2f6e44e9883b99a0bfe91330eb47f89a`
- `origin/fix/native-push-optout-and-status-error ab20fa16e0e13111c8488095244a43c3ccfb7852`
- `origin/fix/profile-mobile-workspace-20261217 118d5a1ded82e04bcdf36f659fee699652522984`
- `origin/fix/report-preview-date-check 15c503e8ed9782b511ad2d53bbe077e76d4fea68`
- `origin/main 0ce16da2a9ab1b43330d639711c43245f31803f5`

## Validation

- Chat invariant gate: 488 passed; scheduled owner checks and independently calculated stops are represented in updated offline fixtures.
- Scanner regression selection: 57 passed.
- Official membership, sorting and result-limit tests cover intersection before top-N truncation.
- Gulf SEO tests: 4 passed.
- Pending-source Python compilation: 60 changed files passed.
- Continuation runner regression passed with synthetic verified quote/result shapes and no real recommendation generation.
- Random production follow-up questions and exact responses are in chat-followup-random-live-2026-12-27.md.
- Runtime SQLite and pytest work directories are ignored; source files remain tracked.

## Completed publication

- Consolidated source commit d3bcb0c3 and historical topic ancestry merge 43d8f9fa are published. Git identity hook deletion handling is recorded in 27ec82b0.
- Deleted twelve GitHub topic branches and three local topic branches after preserving all tip commits in main ancestry. The only local and GitHub branch is main.
- The primary project working tree was clean and HEAD equaled origin/main before this documentation update; this documentation update is published and the equality check is repeated afterwards.
- Production web build completed successfully, including all 872 prerendered pages.
- Full chat gate passed 488 tests. Scanner selection passed 57 tests. Updated source/inventory fixtures and the continuation runner were verified. Gulf SEO passed four tests; changed-source Python compilation passed sixty files.
- HF consolidated backend revision 1aec3ef23abb367bdfa2f860454f2cb2cffd98fd is RUNNING, health 200. Forty-three backend Python files from the manifest were synchronized. The final production top-three/table retest passed twice.
- Exact questions, initial responses and post-fix production responses are in chat-followup-random-live-2026-12-27.md.
