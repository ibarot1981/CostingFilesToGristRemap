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

## Remaining live verification

The shared Authentik admin page is now signed in. The new provider form is
prepared with default authentication, explicit consent, numeric user IDs,
the existing signing key, and anchored local callback URLs. Saving it requires
action-time confirmation under the browser security-access policy. Creating the
provider/application, enabling the local environment, and verifying real browser
SSO are pending that confirmation. Token tests do not constitute a live SSO test.
Keep this change in draft until live sign-in is verified. The earlier ODS adoption
feature is already merged as PR 13 and loaded by the operational local app.

Backups, scripts and detailed logs are retained outside Git under
`C:/Users/ibaro/.codex/backups/safari-auth-20261216/`. The disposable QA document is
retained for the remaining live login check and will be moved to recoverable
Trash after verification.
