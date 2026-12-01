import { test } from "node:test";
import assert from "node:assert/strict";
import { createVaultModel } from "../src/lib/model.ts";
import type { DecisionRow } from "../src/types.ts";
import { doc, index } from "./fixtures.ts";

test("resolves ids, stems and aliases case-insensitively", () => {
  const m = createVaultModel(index([
    doc("00-context/company", { aliases: ["Org"] }),
    doc("06-decisions/D-001"),
  ]));
  assert.equal(m.resolveDoc("00-context/company.md")?.id, "00-context/company");
  assert.equal(m.resolveDoc("/00-context/Company")?.id, "00-context/company");
  assert.equal(m.resolveDoc("company")?.id, "00-context/company");
  assert.equal(m.resolveDoc("org")?.id, "00-context/company");
  assert.equal(m.resolveDoc("missing"), undefined);
});

test("ambiguous stems stay unresolved", () => {
  const m = createVaultModel(index([doc("a/README"), doc("b/README")]));
  assert.equal(m.resolveDoc("README"), undefined);
  assert.equal(m.resolveDoc("a/README")?.id, "a/README");
});

test("a note whose id and alias collide is not ambiguous with itself", () => {
  const m = createVaultModel(index([doc("x/plan", { aliases: ["plan"] })]));
  assert.equal(m.resolveDoc("plan")?.id, "x/plan");
});

test("folded paths resolve while shared Unicode aliases stay ambiguous", () => {
  const m = createVaultModel(index([
    doc("notes/Straße", { aliases: ["café"] }),
    doc("other/plan", { aliases: ["CAFE\u0301"] }),
  ]));
  assert.equal(m.resolveDoc("NOTES\\STRASSE.MD")?.id, "notes/Straße");
  assert.equal(m.resolveDoc("café"), undefined);
  assert.equal(m.resolveDoc("../straße"), undefined);
  assert.equal(m.resolveDoc("https://example.com/straße"), undefined);
});

test("Markdown resolves relative to the source note and only to exact visible paths", () => {
  const m = createVaultModel(index([
    doc("notes/overview"), doc("notes/fee guide"), doc("design/fee guide"), doc("fee guide"),
    doc("notes/diagram.png"),
  ]));
  const resolve = (href: string) => m.resolveMarkdownLink("notes/overview", href)?.id;
  assert.equal(resolve("../design/fee%20guide.md"), "design/fee guide");
  assert.equal(resolve("<fee guide.md>"), "notes/fee guide");
  assert.equal(resolve("/fee%20guide.md"), "fee guide");
  assert.equal(resolve("diagram.png.MD#details"), "notes/diagram.png");
  assert.equal(resolve("diagram.png"), undefined);
  assert.equal(resolve("fee%20guide"), undefined);
  assert.equal(resolve("../missing/fee%20guide.md"), undefined);
  assert.equal(resolve("../../fee%20guide.md"), undefined);
  assert.equal(m.resolveDoc("../design/fee guide"), undefined);
});

test("links and backlinks are deduplicated and ignore self-links", () => {
  const m = createVaultModel(index([
    doc("a", { body: "[[b]] [[b|again]] [[a]] [[missing]]" }),
    doc("b", { body: "[[a]]" }),
  ]));
  const a = m.resolveDoc("a")!, b = m.resolveDoc("b")!;
  assert.deepEqual(m.linksFor(a).map(d => d.id), ["b"]);
  assert.deepEqual(m.backlinksFor(a).map(d => d.id), ["b"]);
  assert.deepEqual(m.backlinksFor(b).map(d => d.id), ["a"]);
});

test("evidence usage counts each citing document once", () => {
  const m = createVaultModel(index(
    [doc("a", { sourceIds: ["E-001", "E-001"] }), doc("b", { sourceIds: ["E-001"] })],
    { evidence: [{ id: "E-001", state: "active", source: "s", type: "t", date: "", accessed: "", location: "", claims: "" }] },
  ));
  assert.deepEqual(m.docsForEvidence("E-001").map(d => d.id), ["a", "b"]);
  assert.equal(m.evidenceFor("E-001")?.source, "s");
  assert.deepEqual(m.docsForEvidence("E-404"), []);
});

test("search requires every term and ranks title hits first", () => {
  const m = createVaultModel(index([
    doc("x/body-only", { title: "Other", body: "pricing review notes" }),
    doc("x/titled", { title: "Pricing review", body: "" }),
    doc("x/partial", { title: "Pricing", body: "" }),
  ]));
  assert.deepEqual(m.searchDocs("pricing review").map(d => d.id), ["x/titled", "x/body-only"]);
  assert.deepEqual(m.searchDocs("   "), []);
  assert.equal(m.searchDocs("pricing", 1).length, 1);
});

test("search matches canonically equivalent Unicode and casefold expansions", () => {
  const m = createVaultModel(index([
    doc("a", { title: "Łódź", body: "Straße ΟΣ" }),
    doc("b", { title: "Other", body: "unrelated" }),
  ]));
  for (const query of ["ŁO\u0301DZ\u0301", "STRASSE", "ος"]) {
    assert.deepEqual(m.searchDocs(query).map(d => d.id), ["a"], query);
  }
  assert.deepEqual(m.searchDocs("Gdańsk"), []);
});

test("canonical docs must be approved sources of truth", () => {
  const m = createVaultModel(index([
    doc("a", { sourceOfTruth: true }),
    doc("b", { sourceOfTruth: true, status: "draft" }),
    doc("c"),
  ]));
  assert.deepEqual(m.canonicalDocs().map(d => d.id), ["a"]);
});

test("indexing a large vault stays fast", () => {
  const docs = Array.from({ length: 5000 }, (_, i) => doc(`w${i % 20}/n${i}`, {
    body: `[[n${(i + 1) % 5000}]] [[n${(i + 7) % 5000}]] some body text ${i}`,
  }));
  const start = performance.now();
  const m = createVaultModel(index(docs));
  m.searchDocs("body 4999");
  const elapsed = performance.now() - start;
  assert.equal(m.linksFor(docs[0]!).length, 2);
  assert.equal(m.backlinksFor(docs[1]!).length, 2);
  assert.ok(elapsed < 2000, `indexing took ${elapsed.toFixed(0)} ms`);
});

function decision(id: string, over: Partial<DecisionRow> = {}): DecisionRow {
  return { id, title: id, date: "2026-01-01", owner: "Owner", status: "accepted", recordId: `06-decisions/${id}`, supersedes: null, ...over };
}

test("decision chains walk back to the root and forward to the latest successor", () => {
  const m = createVaultModel(index([], { decisions: [
    decision("D-001"),
    decision("D-009", { status: "superseded", supersededBy: "D-010" }),
    decision("D-010", { status: "superseded", supersedes: "D-009" }),
    decision("D-011", { supersedes: "D-010" }),
  ] }));
  for (const id of ["D-009", "D-010", "D-011"]) {
    assert.deepEqual(m.decisionChain(id).map(d => d.id), ["D-009", "D-010", "D-011"], id);
  }
  assert.deepEqual(m.decisionChain("D-001").map(d => d.id), ["D-001"]);
  assert.deepEqual(m.decisionChain("D-404"), []);
});

test("old indexes with a proposed successor keep the accepted decision current", () => {
  const rows = [
    decision("D-001", { supersededBy: "D-002" }),
    decision("D-002", { status: "proposed", supersedes: "D-001" }),
    decision("D-003", { status: "proposed", supersedes: "D-001" }),
  ];
  const pending = createVaultModel(index([], { decisions: rows }));
  assert.deepEqual(pending.decisionChain("D-001").map(d => d.id), ["D-001"]);
  assert.deepEqual(pending.decisionChain("D-002").map(d => d.id), ["D-002"]);
  const accepted = createVaultModel(index([], { decisions: [...rows.slice(0, 2), { ...rows[2]!, status: "accepted" }] }));
  assert.deepEqual(accepted.decisionChain("D-001").map(d => d.id), ["D-001", "D-003"]);
  assert.deepEqual(accepted.decisionChain("D-003").map(d => d.id), ["D-001", "D-003"]);
});

test("legacy decisions use the exact note with the matching decision ID", () => {
  const first = doc("notes/guide", { decisionId: "D-001" });
  const second = doc("notes/guide.MD", { decisionId: "D-002" });
  const rows = [
    decision("D-001", { recordId: "notes/guide.MD" }),
    decision("D-002", { recordId: "GUIDE.MD.MD", supersedes: "D-001" }),
  ];
  const m = createVaultModel(index([first, second], { decisions: rows }));
  assert.deepEqual(m.vault.decisions.map(row => m.documentForId(row.recordId)), [first, second]);
  assert.deepEqual(m.decisionChain("D-001").map(row => row.recordId), [first.id, second.id]);
  assert.equal(rows[0]!.recordId, "notes/guide.MD");
});

test("duplicate decision IDs do not replace the record chosen by the log", () => {
  const record = doc("decisions/current", { decisionId: "D-001" });
  const guide = doc("notes/context", { decisionId: "D-001" });
  for (const recordId of [record.id, record.id.toUpperCase() + ".md"]) {
    const m = createVaultModel(index([record, guide], { decisions: [decision("D-001", { recordId })] }));
    assert.equal(m.vault.decisions[0]?.recordId, record.id);
  }
  const unrelated = doc("notes/another", { decisionId: "D-002" });
  const noId = doc("notes/brief");
  for (const target of [unrelated, noId]) {
    const ambiguous = createVaultModel(index([record, guide, target], {
      decisions: [decision("D-001", { recordId: target.id })],
    }));
    assert.equal(ambiguous.vault.decisions[0]?.recordId, "");
  }
});

test("decision chains stop at cycles and dangling references", () => {
  const m = createVaultModel(index([], { decisions: [
    decision("D-001", { supersedes: "D-002" }),
    decision("D-002", { supersedes: "D-001" }),
    decision("D-003", { supersedes: "D-999", supersededBy: "D-998" }),
  ] }));
  assert.deepEqual(m.decisionChain("D-001").map(d => d.id), ["D-002", "D-001"]);
  assert.deepEqual(m.decisionChain("D-003").map(d => d.id), ["D-003"]);
});
