# Team authorization verification — 16 December 2026

Scope: single engineering approval, configurable Grist membership/roles/approvers,
and verified Authentik OIDC sessions. The shared existing Irshad identity is numeric
user ID `6`; no duplicate identity was created.

## Real Grist verification

Disposable document `jcttpTumEcXN6K739VdtYc`, workspace 2, exact title
`QA - Safari ODS adoption and authorization - 20261216`:

- Applied the additive schema and initial Admin membership after a native backup.
- Updated access with an injected lost response **after real atomic Grist commit**;
  retrying the original payload/key returned the saved result with one audit row.
- Prevented removal of the last Admin.
- Published a disposable Part revision through a configured non-Irshad reviewer.
  Readback verified submitted/approved Authentik subjects and policy evidence.
- Deactivated that test reviewer; a fresh authorization check denied access.
- Native final QA backup passed SQLite integrity checking; SHA-256:
  `abedac10297795db9b70c526da970fc2644e950d3bc00d05eceb626ae9b96601`.

The real check caught and fixed the existing `/apply` client envelope: Grist needs
the action array as the JSON body. Settings mutation, generation increment and
audit row now commit as one batch.

## Production preparation

Applied the same reviewed additive schema and seeded only the existing Irshad
account in Safari Manufacturing `bAPdkEDn7brbqTrfVsRmXZ`, workspace 3.

- Native before backup: `db99103d52b675b6d6956feff4bcae41a91ee191aae331ceae48c528b8ebe107`.
- Native after backup: `866bc4a311395e193215151342dca7964801355e395265767d9f235c24c1446e`.
- Compared all original columns/rows in **82 application business tables**;
  every value was preserved. Grist internal action history was excluded.
- The user's existing engineering Change Request remains pending; no production
  engineering approval was performed.
- Authentication has not been enabled in the operational environment yet.

## Automated validation

- Backend final full run: **453 tests passed, one pre-existing skip**. The first
  run's only failure was the expected old schema-version assertion; it was updated.
  Focused 32-test schema and 12-test access suites also passed.
- 12 focused access/authentication tests cover real RSA JWT verification,
  nonce/state/PKCE, persistent sessions, CSRF, identity-header spoof rejection,
  live revocation, last Admin/approver protection and configured reviewer publication.
- Frontend: all 179 Vitest tests and 2 standalone view-model tests passed.
- TypeScript checking and Vite production build passed.

## Live sign-in verification

The owner saved the Authentik provider and application. Readback confirmed
`Safari Manufacturing OIDC` provider 5 is assigned to application
`safari-manufacturing`, with the expected per-application issuer, existing signing
key, confidential client and numeric user-ID subject mode.

The disposable app on port 4360 completed real authorization-code/PKCE login
through the existing Authentik browser session. Its UI displayed **Irshad — Admin,
Approver**, loaded Grist Team and the single-approval policy, and required no new
password. Seey Payroll on port 4325 also returned through its existing OIDC client
to an authenticated page as the same Authentik account, without a password prompt.
Petty Cash's local port 5177 refused connection, so that app was not directly tested.

Live testing caught a Vite proxy host-header rewrite causing repeated canonical
login redirects. Preserving the original browser host with `changeOrigin: false`
fixed it; the repeat browser flow succeeded. Direct readback confirmed a single
303 redirect to Authentik and a bound login cookie. API access logging is disabled
so callback authorization codes are not logged.

The earlier ODS adoption feature is already merged as PR 13. No real engineering
Change Request was approved during SSO verification.

Backups, scripts and detailed logs are retained outside Git under
`C:/Users/ibaro/.codex/backups/safari-auth-20261216/`. The disposable QA document will
be moved to recoverable Trash after production sign-in verification.
