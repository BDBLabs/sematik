# Deployment record

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

| Date | Target | Commit / artifact | Verification | Result |
|---|---|---|---|---|
| 2026-12-15 | Vercel preview `sematik-43olxbrih-bagel-tech.vercel.app` | Existing deployment | Unauthenticated curl 302; authorized `vercel curl` health 200 JSON | Protected, API functional; not current branch evidence |
| 2026-12-15 | Isolated Vercel preview `sematik-c5402metw-bagel-tech.vercel.app` | Local build of working tree including deployment topology fix | UI root HTML served, asset 200, `/api/v1/health` 200 JSON | Ready and behavior verified; Deployment Protection remained enabled |
| — | Production `sematik.bageltech.net` | Not promoted | Domain serves older UI/API; `/api/v1/projects` 404 | No production deployment performed for reviewed release |

Production sequence remains: reviewed exact SHA → CI evidence → acceptance matrix → approved credentials → migrations → staged deploy → synthetic acceptance → owner authorization → promotion → verification. No step is recorded as complete until observed.
