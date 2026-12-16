import { useState } from "react";
import { api } from "./api";
import { userStorage as localStorage } from "./authStorage";

const familyName: Record<string, string> = { mcl: "Material Cut List", toolshop: "Tool Shop", cnc: "CNC" };
const label = (row: any) => row.detail?.PlatePart || row.detail?.ItemName || row.sourcePartName || row.requirementKey;
const value = (item: any) => item == null || item === "" ? "—" : String(item);
type Attempt = { action: "compare" | "adopt"; key: string; payload: any };
function storedAttempt(partId: string): Attempt | null {
  try {
    const saved = JSON.parse(localStorage.getItem(`safari.ods-adoption:${partId}`) || "null");
    return saved?.key && ["compare", "adopt"].includes(saved.action) && saved.payload ? saved : null;
  } catch { return null; }
}

export function PartOdsAdoption({ partId, sourcePath, blocked, onSaved, onClose }: {
  partId: string; sourcePath: string; blocked: boolean; onSaved: () => void; onClose: () => void;
}) {
  const [path, setPath] = useState(sourcePath);
  const [capture, setCapture] = useState<any>(null);
  const [targets, setTargets] = useState<Record<string, string>>({});
  const [included, setIncluded] = useState<Record<string, boolean>>({});
  const [removed, setRemoved] = useState<string[]>([]);
  const [reason, setReason] = useState("");
  const [attempt, setAttempt] = useState<Attempt | null>(() => storedAttempt(partId));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const locked = busy || Boolean(attempt);
  const storageKey = `safari.ods-adoption:${partId}`;

  async function execute(saved: Attempt) {
    setBusy(true); setError(""); setAttempt(saved);
    localStorage.setItem(storageKey, JSON.stringify(saved));
    try {
      if (saved.action === "compare") {
        setCapture(null);
        const result = await api.comparePartDefinitionOds(partId, saved.payload, saved.key);
        setCapture(result); setTargets(Object.fromEntries(result.rows.map((row: any) => [row.id, row.suggestedRequirementKey])));
        setIncluded({}); setRemoved([]);
      } else {
        await api.adoptPartDefinitionOds(partId, saved.payload, saved.key);
        localStorage.removeItem(storageKey); setAttempt(null); onSaved(); return;
      }
      localStorage.removeItem(storageKey); setAttempt(null);
    } catch (cause: any) {
      setError(String(cause));
      // Preflight conflicts have no draft writes. Keep uncertain writes pinned
      // to their original request, including after reload or source outage.
      if (saved.action === "compare" || cause?.retryDisposition === "safe_to_edit" || ["PART_ODS_SOURCE_STALE", "PART_ODS_DEFINITION_STALE", "PART_ODS_ADOPTION_SUPERSEDED", "PART_ODS_APPROVAL_PENDING",
        "PART_ODS_SELECTION_REQUIRED", "PART_ODS_SELECTION_INVALID", "PART_ODS_MATCH_REQUIRED", "PART_ODS_REMOVAL_UNSAFE"].includes(cause?.code)) {
        localStorage.removeItem(storageKey); setAttempt(null);
        if (["PART_ODS_SOURCE_STALE", "PART_ODS_DEFINITION_STALE", "PART_ODS_ADOPTION_SUPERSEDED"].includes(cause?.code)) setCapture(null);
      }
    } finally { setBusy(false); }
  }

  const selected = capture?.rows.filter((row: any) => included[row.id]) || [];
  const duplicateTargets = selected.map((row: any) => targets[row.id]).filter((target: string) => target && target !== "__add__");
  const invalid = selected.some((row: any) => !targets[row.id]) || new Set(duplicateTargets).size !== duplicateTargets.length
    || removed.some(key => duplicateTargets.includes(key));
  return <section className="parts-definition-pending" aria-label="Compare and adopt ODS changes">
    <h4>Compare with ODS · create an engineering draft</h4>
    <p>Select the source changes to adopt. Unselected requirements and existing draft edits are retained. Approval publishes the next revision separately.</p>
    <label>ODS workbook path<input aria-label="ODS workbook path" value={path} disabled={locked} onChange={event => { setPath(event.target.value); setCapture(null); }}/></label>
    <button className="button" disabled={locked || !path.trim()} onClick={() => void execute({ action: "compare", key: `ods-compare:${crypto.randomUUID()}`, payload: { path: path.trim() } })}>Read latest ODS changes</button>
    <button className="button" disabled={busy} onClick={onClose}>Close comparison</button>
    {error && <p role="alert">{error}</p>}
    {attempt && <p role="status">The original {attempt.action === "compare" ? "comparison" : "draft adoption"} needs confirmation. Its selections are saved.
      <button className="button" disabled={busy} onClick={() => void execute(attempt)}>Retry original {attempt.action === "compare" ? "comparison" : "draft adoption"}</button></p>}
    {capture && <>
      <p>Comparing against accepted Rev {capture.revisionLabel}{capture.expectedSaveVersion ? ` and saved draft v${capture.expectedSaveVersion}` : ""}. Source: {capture.source.path} · observed {capture.observedAt}</p>
      <details><summary>Source version evidence</summary><p>SHA-256: {capture.source.sourceHash} · mapping version {capture.source.mappingVersion}</p></details>
      {capture.warnings.map((warning: string) => <p key={warning} role="status">{warning}</p>)}
      {capture.materialExceptions?.length > 0 && <details><summary>Material evidence needing review</summary>{capture.materialExceptions.map((exception: any, index: number) => <p key={index}>{familyName[exception.family]} row {exception.sourceRow}: {exception.sourceLabel} · {exception.message}</p>)}</details>}
      {capture.rows.length === 0 && <p>No currently reviewed source rows are assigned to this Part. Review Part Mapping before adopting additions or modifications.</p>}
      {capture.rows.map((row: any) => {
        const old = capture.content.requirements.find((item: any) => item.requirementKey === targets[row.id]);
        const detail = old?.detail || {};
        const changed = [
          ["Item / plate part", old ? label(old) : null, row.label],
          ["Material", detail.MaterialDisplayName, row.material],
          ["Quantity per Part", old?.quantity, row.quantity],
          ...(row.family === "cnc" ? [["Per Part Weight (kg)", detail.PartWeightKg, row.partWeightKg]] : [["Dimension to Cut", (row.cutUnit === "mm" ? detail.DimensionMM : detail.DimensionInches) ?? detail.DimensionText, row.cutLength], ["Cut-length unit", detail.DimensionUOM, row.cutUnit]]),
          ...Object.entries({ length: "Length", width: "Width", thickness: "Thickness", toolshop_remarks: "ToolShopRemarks" }).filter(([key]) => key in row.raw.rawFields).map(([key, dest]) => [dest === "ToolShopRemarks" ? "Remarks" : dest, detail[dest], row.raw.rawFields[key]]),
        ].filter(([field, before, after]) => {
          if (value(before) === value(after)) return false;
          if (!["Item / plate part", "Material", "Cut-length unit"].includes(String(field)) && value(before) !== "—" && value(after) !== "—"
            && Number.isFinite(Number(before)) && Number.isFinite(Number(after))) return Number(before) !== Number(after);
          return true;
        });
        return <article className="parts-definition-family" key={row.id}>
          <label><input type="checkbox" checked={Boolean(included[row.id])} disabled={locked} onChange={event => setIncluded(old => ({ ...old, [row.id]: event.target.checked }))}/>Adopt {familyName[row.family]} row {row.sourceRow} · {row.label}</label>
          <label>Apply source row to<select aria-label={`Apply ${row.label} to requirement`} value={targets[row.id] || ""} disabled={locked} onChange={event => setTargets(old => ({ ...old, [row.id]: event.target.value }))}>
            <option value="">Choose the corresponding requirement</option>
            {capture.content.requirements.filter((item: any) => item.family === row.family).map((item: any) => <option key={item.requirementKey} value={item.requirementKey}>{label(item)}</option>)}
            <option value="__add__">Add as a new requirement</option>
          </select></label>
          {!row.suggestedRequirementKey && <p>Confirm which saved requirement this row replaces. Source row numbers alone do not establish identity.</p>}
          {targets[row.id] && <table><thead><tr><th>Field</th><th>Saved</th><th>ODS</th></tr></thead><tbody>{changed.map(([field, before, after]) => <tr key={field}><td>{field}</td><td>{value(before)}</td><td>{value(after)}</td></tr>)}</tbody></table>}
          {targets[row.id] && !changed.length && <p>The displayed engineering values match. Source evidence is retained with adoption.</p>}
        </article>;
      })}
      {capture.deletionCandidates.length > 0 && <details><summary>Review possible source removals</summary><p>A changed-name row may replace one of these requirements. Remove only actual deletions; do not remove a requirement also selected as a replacement.</p>{capture.deletionCandidates.map((key: string) => <label key={key}><input type="checkbox" disabled={locked} checked={removed.includes(key)} onChange={event => setRemoved(old => event.target.checked ? [...old, key] : old.filter(value => value !== key))}/>Remove {label(capture.content.requirements.find((item: any) => item.requirementKey === key))}</label>)}</details>}
      <label>Engineering change reason<input aria-label="ODS engineering change reason" value={reason} disabled={locked} onChange={event => setReason(event.target.value)}/></label>
      {invalid && <p role="alert">Choose one matching requirement for each selected source row. A requirement can be replaced or removed only once.</p>}
      {(blocked || capture.adoptionBlocked) && <p role="status">Resolve the pending Change Request before creating another engineering draft. You can still compare the source.</p>}
      <button className="button primary" disabled={locked || blocked || capture.adoptionBlocked || invalid || !reason.trim() || (!selected.length && !removed.length)} onClick={() => void execute({ action: "adopt", key: `ods-adopt:${crypto.randomUUID()}`, payload: {
        comparisonKey: capture.comparisonKey, fingerprint: capture.fingerprint, reason: reason.trim(),
        selections: selected.map((row: any) => ({ rowId: row.id, requirementKey: targets[row.id] })), removeRequirementKeys: removed,
      } })}>Create engineering draft from selected ODS changes</button>
    </>}
  </section>;
}
