# ODS changes into a reviewed engineering draft

Open an established Part and choose **Compare with ODS**, confirm the workbook
path, then **Read latest ODS changes**. The comparison identifies the exact
workbook hash, mapping and association versions, accepted engineering revision,
observation time and existing draft version. Reading a comparison does not alter
accepted requirements or costs.

Select source rows to adopt. Confirm the existing same-family requirement that
each row replaces, or explicitly add a new requirement. A changed drawing name
such as `[1.2]` to `[1.3]` needs a correspondence choice, not manual re-entry of
the engineering fields. Requirements retain their permanent occurrence keys
when replaced; source row numbers never establish identity. Duplicate matches
must be resolved explicitly. Unselected requirements, Safari notes for source
columns that are absent, components, purchase specifications and existing open
draft edits are retained.

Review the displayed before/after engineering values, enter a reason, and choose
**Create engineering draft from selected ODS changes**. The existing editor opens
with the saved draft. Review it, **Request approval**, then approve from the
pending Change Request on the same Part page using **Approve and publish as
Irshad**. The permanent Part number remains unchanged. Approval creates the next
engineering revision and uses the existing dependency/publication controls.
The ODS drawing version and Safari engineering revision are separate identifiers.

The approval control requires the configured approver identity, supplied by the
hosting authentication proxy (`x-authentik-username`; default approver `Irshad`).
Opening the direct local app without that identity produces `local-development`
and cannot approve. The UI now explains this state. This change does not add a
login, impersonation button, new local approver, or alternate approval route.

An existing pending Change Request must be resolved before adopting another
draft; comparison remains available. Stale workbook hashes, association/mapping
versions, accepted revisions or draft generations reject adoption. Original-key
retries recover the exact saved adoption plan after a lost response/restart,
including when the source becomes unavailable. A newer draft supersedes an old
adoption rather than allowing it to overwrite current edits.
Re-adopting unchanged engineering inputs does not create another draft.

Possible removals are opt-in and limited to source-origin requirements from the
same workbook with complete sheet/mapping evidence. Missing sheets, unresolved
assignments, another workbook and Safari-authored requirements are not deletion
evidence. A replacement cannot also remove the same requirement. Reviewed source
removals stay in mapping history and now have an explanatory message.

Comparison captures and frozen adoption plans use the existing Grist
`PartRegistryRequest` journal; drafts, requests and published revisions use the
existing Part-definition tables. No schema migration is required. Adopted rows
retain comparison/source hash, workbook, row/cell and mapping evidence in their
provenance. Engineering normalization retains MCL/physical Tool Shop per-piece
mass, distinct service bases and entered CNC per-part kg. Prices are not adopted
from workbook caches. ODS and Costing-New are read-only, and snapshots remain
unchanged.

The shared `ToolShopRemarks` storage field is displayed as **CNC remarks** for
CNC changes, **Tool Shop remarks** for Tool Shop, and the applicable family name
for other requirements. This corrects the label without changing submitted data.

Implementation is isolated on `codex/ods-engineering-drafts`. Production approval,
application rollout and business-data changes are separate from implementation
verification. No production Change Request is approved by this work.

## Verification

- Full backend suite: 440 tests, one platform skip. Final adoption suite: ten
  passing tests, including generated real ODS parsing, normal mapping and
  baseline creation, current source-context validation, stable replacement,
  additions/removals, incomplete evidence, MCL/physical Tool Shop/service
  quantities, pending approval, stale input rejection, no-op rejection,
  fresh-service readback and original-key committed-response-loss recovery.
- Full UI suite: 174 tests across 18 files, plus two standalone Node tests.
  Focused editor/adoption suite: 35 passing tests. TypeScript and Vite build pass.
- Actual browser on disposable local ports 4360/4361: compare `[1.2]` to `[1.3]`,
  select replacement, create/read back draft, submit, review source evidence and
  dependency impact, approve and read accepted Rev B; a current configuration
  advances while old accepted content remains unchanged until approval.
- Persistence tests and that browser fixture use the existing in-memory Grist
  API test double with a temporary SQLite coordinator. They are not a claim of
  live-Grist acceptance. No production/source writes or operational service
  restarts were used for verification.

Subsequent owner-authorized real-Grist verification passed; see
[the exact-target persistence and recovery evidence](../verification-evidence/ods-adoption-grist-20261216.md).
