# LinkedIn API integration

Official integration implemented: OAuth authorization code with `openid profile`, followed by `GET https://api.linkedin.com/v2/userinfo`. This attaches a basic name snapshot to an existing Firebase-authenticated workspace; it does not replace Firebase login, verify identity/employment, or import certifications and employment history. No provider access/refresh/ID token is saved. Saved profile name/member ID are deleted on disconnect or account deletion and included in account export.

## Operator setup (no secrets in chat or frontend)

1. In https://www.linkedin.com/developers/apps create or select your app. The owner must complete required Page association, verification, legal terms and product requests.
2. Enable **Sign In with LinkedIn using OpenID Connect** under Products. Confirm `openid` and `profile` scopes are granted. Email is not requested.
3. Under Auth register exactly `https://resume-automator-api.onrender.com/api/v1/connections/linkedin/callback` as an authorized redirect URL.
4. In Render API Environment set `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`, `LINKEDIN_REDIRECT_URI` (the exact URL above) and `LINKEDIN_FRONTEND_ORIGIN=https://resume-automator-frontend.vercel.app`. Use the Render secret entry directly; never put the secret in VITE_ variables or Git. Redeploy after setting values.
5. Disable uvicorn access logs (`--no-access-log`) on the hosted API because the OAuth callback query contains a short-lived authorization code. Structured request middleware records path/status/request ID without query strings. Do not enable provider payload logging.
6. Sign in through Google, open My evidence and Connect LinkedIn. LinkedIn returns through the fixed backend callback into the frontend fragment. The frontend strips callback values from the address and checks the initiating tab's state before authenticated completion. The backend consumes owner-bound state atomically before the exchange. On denial/error/replay restart the connection.
7. Verify name snapshot, another workspace's isolation, disconnect and account export. Product/credential setup and real LinkedIn consent remain human/provider gates; mocked protocol tests are not a live provider acceptance test.

## API boundaries

Standard OIDC returns lite profile claims. Profile API is separately restricted to approved developers. Verified on LinkedIn Plus has current employment/recent education fields with its own access and use restrictions, not a full certification/work-history sync. No expanded scopes, scraping, password/cookie collection, messaging or hiring verification are implemented. PDF/CSV remain the supported career-history path.

Sources checked 1 November 2026:
- https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2
- https://learn.microsoft.com/en-us/linkedin/shared/integrations/people/profile-api
- https://learn.microsoft.com/en-us/linkedin/consumer/integrations/verified-on-linkedin/api-reference/identity-me
- https://learn.microsoft.com/en-us/linkedin/consumer/integrations/verified-on-linkedin/faq
