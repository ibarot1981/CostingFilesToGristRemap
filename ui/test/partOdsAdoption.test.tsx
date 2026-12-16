import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { PartOdsAdoption } from "../src/PartOdsAdoption";

const mocks = vi.hoisted(() => ({ comparePartDefinitionOds: vi.fn(), adoptPartDefinitionOds: vi.fn() }));
vi.mock("../src/api", () => ({ api: mocks }));
const capture = {
  comparisonKey: "compare-1", fingerprint: "fingerprint", revisionLabel: "A", expectedSaveVersion: 0,
  source: { path: "Original.ods", sourceHash: "sha-1.3", mappingVersion: 40 }, observedAt: "2026-12-16",
  content: { requirements: [{ requirementKey: "req-1", family: "cnc", quantity: 1, detail: { PlatePart: "Cover_[1.2]", PartWeightKg: .74, MaterialDisplayName: "Steel" } }] },
  rows: [{ id: "source-32", family: "cnc", label: "Cover_[1.3]", sourceRow: 32, suggestedRequirementKey: "", material: "Steel", quantity: "1", partWeightKg: ".74", raw: { rawFields: {} } }],
  deletionCandidates: ["req-1"], warnings: [], materialExceptions: [], adoptionBlocked: false,
};
beforeEach(() => {
  localStorage.clear(); Object.values(mocks).forEach(mock => mock.mockReset());
  let counter = 0; vi.stubGlobal("crypto", { randomUUID: () => String(++counter) });
  mocks.comparePartDefinitionOds.mockResolvedValue(capture);
  mocks.adoptPartDefinitionOds.mockResolvedValue({ status: "saved", saveVersion: 1 });
});
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

async function selectChange() {
  fireEvent.click(screen.getByRole("button", { name: "Read latest ODS changes" }));
  const checkbox = await screen.findByRole("checkbox", { name: /Adopt CNC row 32/ });
  fireEvent.click(checkbox);
  fireEvent.change(screen.getByRole("combobox", { name: "Apply Cover_[1.3] to requirement" }), { target: { value: "req-1" } });
  fireEvent.change(screen.getByLabelText("ODS engineering change reason"), { target: { value: "Geometry change" } });
}

it("shows before/after and creates a draft from a manually confirmed replacement without retyping ODS fields", async () => {
  const saved = vi.fn();
  render(<PartOdsAdoption partId="p-1" sourcePath="Original.ods" blocked={false} onSaved={saved} onClose={vi.fn()}/>);
  await selectChange();
  const table = screen.getByRole("table");
  expect(within(table).getByText("Cover_[1.2]")).toBeTruthy();
  expect(within(table).getByText("Cover_[1.3]")).toBeTruthy();
  expect(within(table).queryByText("Per Part Weight (kg)")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Create engineering draft from selected ODS changes" }));
  await vi.waitFor(() => expect(saved).toHaveBeenCalledOnce());
  expect(mocks.adoptPartDefinitionOds.mock.calls[0][1]).toEqual({ comparisonKey: "compare-1", fingerprint: "fingerprint", reason: "Geometry change", selections: [{ rowId: "source-32", requirementKey: "req-1" }], removeRequirementKeys: [] });
});

it("retains original uncertain adoption across reload and retries unchanged selections", async () => {
  mocks.adoptPartDefinitionOds.mockRejectedValueOnce(new Error("response lost"));
  const props = { partId: "p-1", sourcePath: "Original.ods", blocked: false, onSaved: vi.fn(), onClose: vi.fn() };
  const first = render(<PartOdsAdoption {...props}/>);
  await selectChange();
  fireEvent.click(screen.getByRole("button", { name: "Create engineering draft from selected ODS changes" }));
  await screen.findByText("Error: response lost");
  const original = mocks.adoptPartDefinitionOds.mock.calls[0];
  first.unmount(); render(<PartOdsAdoption {...props}/>);
  fireEvent.click(screen.getByRole("button", { name: "Retry original draft adoption" }));
  await vi.waitFor(() => expect(props.onSaved).toHaveBeenCalledOnce());
  expect(mocks.adoptPartDefinitionOds.mock.calls[1]).toEqual(original);
  expect(mocks.comparePartDefinitionOds).toHaveBeenCalledOnce();
});

it("prevents adoption while a Change Request is pending and prevents replacing and removing the same occurrence", async () => {
  render(<PartOdsAdoption partId="p-1" sourcePath="Original.ods" blocked={true} onSaved={vi.fn()} onClose={vi.fn()}/>);
  await selectChange();
  expect(screen.getByRole("button", { name: "Create engineering draft from selected ODS changes" }).hasAttribute("disabled")).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: "Remove Cover_[1.2]" }));
  expect(screen.getByRole("alert").textContent).toContain("only once");
  expect(mocks.adoptPartDefinitionOds).not.toHaveBeenCalled();
});

it("allows another source after a missing workbook comparison without trapping the editor", async () => {
  mocks.comparePartDefinitionOds.mockRejectedValue(new Error("Workbook missing"));
  render(<PartOdsAdoption partId="p-1" sourcePath="Original.ods" blocked={false} onSaved={vi.fn()} onClose={vi.fn()}/>);
  fireEvent.click(screen.getByRole("button", { name: "Read latest ODS changes" }));
  await screen.findByText("Error: Workbook missing");
  expect(screen.getByLabelText("ODS workbook path").hasAttribute("disabled")).toBe(false);
  expect(localStorage.getItem("safari.ods-adoption:p-1")).toBe(null);
});
