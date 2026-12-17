# Safari sign-in and approval access

Authentik is the shared account registry used by Seey UI and Petty Cash. Safari
uses its own OIDC client at the same Authentik installation. Grist `Team` holds
Safari membership, using the existing Authentik numeric user ID and email;
passwords are never copied into Grist. A browser already signed into Authentik
can sign into the other apps through that same identity-provider session.

## Initial deployment

1. Create the Safari confidential OAuth2/OIDC provider and application in the
   existing Authentik installation, slug `safari-manufacturing`. Use the existing
   signing key, authorization-code flow, scopes `openid email profile`, numeric
   user-ID subject mode, and exact redirect URI
   `http://127.0.0.1:4320/api/auth/callback`. Add the separate disposable QA URI
   `http://127.0.0.1:4360/api/auth/callback` while verifying, then remove it.
2. Run `scripts/setup_safari_access.py` first without `--apply` to inspect the
   additive schema/initial-access plan. Applying requires the exact document,
   workspace, current writer coordinator and a native backup directory. Run on
   the disposable QA copy before production. Existing access data is never reset.
3. Configure the ignored local `.env` with:

   ```dotenv
   SAFARI_AUTH_ENABLED=true
   SAFARI_OIDC_ISSUER_URL=http://safcost.duckdns.org/application/o/safari-manufacturing/
   SAFARI_OIDC_CLIENT_ID=<Safari provider client ID>
   SAFARI_OIDC_CLIENT_SECRET=<Safari provider client secret>
   SAFARI_APP_URL=http://127.0.0.1:4320
   SAFARI_SESSION_SECRET=<at least 32 random characters; retain across restarts>
   SAFARI_AUTH_SESSION_DB=<absolute local path to state/safari_auth.sqlite3>
   SAFARI_OIDC_ALLOW_HTTP=true
   SAFARI_LEGACY_DRAFT_OWNER_SUB=6
   ```

   The explicit HTTP setting matches the existing shared Authentik deployment.
   Use HTTPS issuer/app URLs and remove that exception when HTTPS is configured.
   Keep the session database and secrets out of Git. The owner setting permits
   only existing user 6 to recover pre-sign-in browser draft/retry records.
4. Restart the API so the environment is reloaded. Disable access logging on the
   API during sign-in (`--no-access-log`) so authorization codes in callbacks are
   not recorded. Open the canonical app URL and sign in as the existing Irshad
   account. Confirm both Safari access and the shared-session login from another
   app; do not approve a real engineering change as a test.

The UI proxy must preserve the browser's original host header. The included Vite
configuration uses `changeOrigin: false`; rewriting it to the backend port causes
the canonical login-host check to redirect repeatedly.

## Maintaining access

Irshad is initially Admin and Approver. In **Users & permissions**, add existing
Authentik accounts to Team, set roles, configure role permissions and edit
**Engineering approval**. The workflow is a single approval. An approver needs
`engineering.approve` and either a configured role or a named-user selection.
Submitter approval is initially enabled so Irshad can review the existing change;
it can be disabled. New submissions record immutable Authentik user IDs so a
renamed account cannot bypass the self-approval restriction. Unidentified legacy
submissions cannot be approved when that restriction is enabled.

All settings changes need a reason and retain a Grist audit record. The editor
prevents removing the last active Admin or the last eligible approver of an
enabled policy. It uses optimistic concurrency and preserves the original
request for uncertain retries. Disable membership or roles instead of deleting
historical records. Access tables are protected from non-owner native Grist edits.

Permissions are read from Grist on each request. Authentication cookies contain
only opaque signed session IDs; identities and CSRF tokens are stored in the
local session database for eight hours. Grist failure denies protected access.
Sign out of Safari ends its session; it does not sign out of every shared app.

## Approving the CNC revision

Open **Parts**, find `SM-P-000024`, and open its Part definition/Edit Part view.
The pending Change Request shows the submitted before/after values. Once signed
in as an eligible approver, use **Approve and publish as Irshad**. Publication
creates the next engineering revision; saved mappings and an unapproved draft
alone do not replace accepted revision A. Review the CNC name `[1.2]` → `[1.3]`
and CNC remarks before approving.

For future ODS changes, save the reviewed mapping, compare the accepted Part with
the ODS, select genuine changes and create a draft from that comparison. Review
and submit that draft, then approve its Change Request. Accepted engineering
history remains unchanged until publication.
