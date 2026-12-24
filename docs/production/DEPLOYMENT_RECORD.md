# Deployment record

AI-Model: Big Pickle (big-pickle) (original) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (2026-12-23 update) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

| Date | Target | Commit / artifact | Verification | Result |
|---|---|---|---|---|
| 2026-12-15 | Vercel preview `sematik-43olxbrih-bagel-tech.vercel.app` | Existing deployment | Unauthenticated curl 302; authorized `vercel curl` health 200 JSON | Protected, API functional; not current branch evidence |
| 2026-12-15 | Isolated Vercel preview `sematik-c5402metw-bagel-tech.vercel.app` | Local build of working tree including deployment topology fix | UI root HTML served, asset 200, `/api/v1/health` 200 JSON | Ready and behavior verified; Deployment Protection remained enabled; historical, not current head evidence |
| 2026-12-23 | Vercel preview `sematik-fwrqawy68-bagel-tech.vercel.app` (deployment `dpl_EGFMtAW3cF2s2ExZ5VggkJZx9xxm`; branch alias `sematik-git-chatgpt-corpus-integration-bagel-tech.vercel.app`) | Git preview build of commit `9f55cfd047382995d0e5d4044551c47c69cbaebc` (push of remediation commit) | Status Ready (build 25s). Unauthenticated `curl /` → HTTP 302 to Vercel SSO (Deployment Protection enabled). Authorized `vercel curl --scope bagel-tech`: `/` served HTML referencing `assets/index-DrwHb2vp.js`; asset HTTP 200; `/api/v1/health` HTTP 200 `{"status":"ok","service":"sematik","version":"0.0.1"}`; unauthenticated `/api/v1/projects` and `/api/v1/ready` → HTTP 503 `{"detail":"authentication unavailable"}` (fail-closed; preview identity provider not configured) | Preview deployment behavior verified for static shell, asset, health and fail-closed API. Authenticated workflow was NOT exercised on preview; no synthetic records uploaded; not production evidence; not promoted |
| — | Production `sematik.bageltech.net` | Not promoted | Domain serves older UI/API; `/api/v1/projects` 404 | No production deployment performed for reviewed release |

Notes:
- The push of `9f55cfd` triggered a Vercel Git preview build automatically; no new Git integration, paid infrastructure, or production promotion was authorized by this work.
- Production sequence remains: reviewed exact SHA → test/acceptance evidence → approved credentials → operator-run migrations → staged deploy → synthetic acceptance → owner release authorization → promotion → verification. No production step is recorded as complete until observed.
- No preview or production deployment has been made from the follow-up docs-only commit; it changes documentation only.
