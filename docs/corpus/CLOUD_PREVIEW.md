# Cloud project preview

The Document Library offers explicit cloud save, open, update and delete
with an expiring preview access key once configured. Use synthetic data.
Local project files remain available. A cloud snapshot is limited to 3 MiB
and contains extracted text, not source binaries. Cloud deletion is not
backup erasure. The credential remains in memory until disconnect/reload.
A cloud deployment is still subject to Vercel Authentication.

Tests: 252 Python tests passed, including preview key expiry, scope, invalid
credentials and production denial; 15 Node tests passed. TypeScript and Vite
build passed (existing PDF chunk warning). Credential provisioning and hosted
authenticated smoke are not complete. No real records uploaded.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
