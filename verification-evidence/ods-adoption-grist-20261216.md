# Real Grist verification of PR13

Owner authorized Grist verification, merge and deployment on 16 December 2026.
Application under test: `f51e7073c5cc0109ae01a3a1993937c049c4ed2b`.

The disposable fork `jcttpTumEcXN6K739VdtYc`, Home/workspace 2, is named
`QA - Safari ODS adoption and authorization - 20261216`. Exact document ID,
workspace and title are checked before writes; production and Costing-New
are excluded. A consistent copy of the existing coordinator is used only
against this fork. The operational coordinator is not rebound or modified.

Native QA backup before: SHA-256
`304b768af914dd570fb1f51976e1f83e53aa01b83b0ff8a7fb83690ffff7616d`.
Native QA backup after ODS verification: SHA-256
`eddae8275778bf070155b24b9881852d46704415243964d2babb3cad49340f13`.
Both backups passed SQLite integrity_check. Backups, operation checkpoints,
source fixture, original request keys and logs are retained under
`C:/Users/ibaro/.codex/backups/safari-auth-20261216/`.

Actual Grist operations passed:

- Create a fresh canonical Part, parse a generated real ODS, save its mapping,
  and establish the initial CNC manufacturing baseline through normal services.
- Change the disposable ODS drawing label from `[1.2]` to `[1.3]`, review the
  mapping and capture the explicit ODS comparison in Grist.
- Confirm the replacement correspondence and create the engineering draft.
  Simulate response loss after Grist has actually committed PartDefinitionDraft.
  Recreate registry/services and recover with the original key and ODS unavailable.
- Confirm accepted Rev A remains `[1.2]`, while the saved draft is `[1.3]` and
  retains the original requirement identity.
- Submit the actual Change Request, approve/publish as the test approver,
  and read accepted Rev B `[1.3]` through a fresh service/adapter.
- Native before/after snapshots show every one of the 89 production business
  tables unchanged. The owner's real pending engineering request was not approved.

This is live-Grist persistence/recovery verification, in addition to the existing
unit, generated-ODS, HTTP/browser-fixture and build checks. The QA fork remains
available for the separately authorized authentication/authorization verification;
it must be backed up and moved to recoverable Trash after that verification.
