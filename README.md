# Logistic Pro Payroll AI — Development Edition

A responsive web/PWA payroll operations starter for Logistic Pro Engineering. It includes employee records, draft payroll runs, illustrative earnings calculations, review/approval states, printable **development-preview** pay statements, an AI provider switchboard (OpenAI, Anthropic/Claude, DeepSeek), browser speech input, private reference-image upload, and an audit log.

> **Important:** This is a development starter, not a certified payroll product. Its simplified withholding percentage is illustrative and is not a tax calculation. Do not use the net amounts to pay employees, file taxes, or represent them as verified wages. No ACH, wire, direct deposit, or negotiable check is sent or created. The payment endpoint fails closed until a separately reviewed provider adapter is implemented. A payrun approval in this app records workflow status only.

## Requirements

- Python 3.10+
- pip
- A long random administrator token (at least 24 characters)
- Optional API keys and model IDs for AI providers

## Run locally

```bash
cd logistic-pro-payroll-ai
python -m venv .venv
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Paste the generated value into `APP_ADMIN_TOKEN` in `.env`, then load environment variables and start the server:

```bash
# macOS/Linux
set -a && source .env && set +a
uvicorn app.main:app --reload
```

Windows PowerShell:

```powershell
Get-Content .env | Where-Object { $_ -match '^[A-Za-z_][A-Za-z0-9_]*=' } | ForEach-Object { $n,$v=$_.Split('=',2); Set-Item -Path "Env:$n" -Value $v }
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. Enter the admin token at the unlock screen. API documentation is at `/api/docs`.

## Configure AI providers

Set a server-side API key and model ID in `.env` for each provider you intend to use:

- `OPENAI_API_KEY` and `OPENAI_MODEL`
- `ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL`
- `DEEPSEEK_API_KEY` and `DEEPSEEK_MODEL`

The UI sends prompts to this server; provider keys are never sent to the browser. The model names are intentionally supplied by the operator instead of being hard-coded. Confirm current model IDs and account permissions with each provider. AI is advisory and is not permitted to approve or transmit payroll funds.

## Current workflow

1. Add employees with an employee code and hourly or annual salary basis.
2. Prepare a payroll run with period, pay date, hours, an illustrative withholding percentage, and optional flat deductions.
3. Inspect employee-level calculations and mark the run reviewed, then approved.
4. Open a print preview for a pay statement. Each preview carries a prominent development-only disclaimer.
5. Review audit activity.

Salary calculation currently assumes 26 pay periods per year. Hourly overtime uses 1.5× the base rate. The same regular/overtime hours and flat deduction are applied to each active hourly employee in a run. These are deliberate prototype assumptions, not a replacement for employee-specific timekeeping, compensation rules, or payroll tax calculation.

## Architecture

- **UI:** responsive HTML/CSS/vanilla JS PWA shell; browser speech recognition where supported.
- **API:** FastAPI REST service.
- **Data:** SQLite for local development.
- **AI:** server-side adapters for OpenAI-compatible Chat Completions (OpenAI and DeepSeek) and Anthropic Messages API.
- **Documents:** browser print-to-PDF preview with an explicit development watermark.
- **Reference images:** local private upload directory, 8 MB limit, image MIME allowlist.
- **Audit:** append-only application event records for key workflow actions.

## Production work required before real payroll

This code is a foundation, not a production payroll deployment. Before using employee PII or paying anyone:

1. Replace the single shared admin token with enterprise identity, MFA, per-user roles, session management, CSRF protection, and tenant isolation.
2. Move SQLite to managed PostgreSQL; add migrations, backups, retention controls, encryption at rest/in transit, key management, and disaster recovery.
3. Add a certified payroll/tax engine or payroll-provider integration for federal, state, local, benefit, garnishment, wage-hour, and employer-tax calculations. Confirm jurisdiction coverage and current tax tables.
4. Implement a provider adapter using official APIs and sandbox certification for employee onboarding, payment creation, idempotency, approval, reconciliation, returns, voids, and provider webhooks. Keep disbursement disabled until independently tested.
5. Require maker-checker approvals, dual authorization for bank-detail changes, immutable audit export, anomaly detection, and explicit confirmation before disbursement.
6. Protect employee data with field-level encryption, least privilege, access logs, secrets management, secure file storage, malware scanning, and deletion policies.
7. Obtain legal, tax, accounting, security, and payroll-provider review for every jurisdiction and business process.
8. Add automated tests, dependency scanning, rate limiting, monitoring, alerting, and a formal incident response process.

### Banking and check design boundary

Store company banking details only in an encrypted, access-controlled provider configuration after verification. This starter does not accept or display full account/routing numbers in generated documents and does not render negotiable checks. Real checks and direct deposits must be issued through the verified bank/payroll provider, with provider-generated transaction identifiers and reconciliation records. Uploaded images are for visual layout review only; they must not be used to reconstruct bank security features or payment instruments.

## Environment variables

See `.env.example`. `PAYMENTS_ENABLED` defaults to `false`. Even if set to true, `/api/payments/submit` remains deliberately unimplemented and returns HTTP 501 until a certified provider adapter exists.
