// Local, untrusted AH Corpus interchange. Never grants authority or approval.
export type Source = { id: string; editionId: string; sha256: string; pages: number; url: string; file: string; bytes: number };
export type Finding = { key: string; source: Source; page: number; section: string; cue: string; outcome: string; rationale: string; baseline: string; revision: string; authority: string; currency: string; refs: string[]; missing: string[]; amendment: string };
type Obj = Record<string, unknown>;
function object(v: unknown): Obj {
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("Expected object");
  return v as Obj;
}
function str(v: unknown): string {
  if (typeof v !== "string" || !v.trim()) throw new Error("Missing required text");
  return v;
}
function list(v: unknown): unknown[] {
  if (!Array.isArray(v)) throw new Error("Expected array");
  return v;
}
function digest(v: unknown): string {
  const s = str(v);
  if (!/^[a-f0-9]{64}$/.test(s)) throw new Error("Invalid SHA-256");
  return s;
}
function positive(v: unknown): number {
  if (typeof v !== "number" || !Number.isSafeInteger(v) || v < 1) throw new Error("Invalid positive integer");
  return v;
}
export function parseCorpus(lockText: string, lines: string): Finding[] {
  const sources = new Map<string, Source>();
  for (const entry of list(object(JSON.parse(lockText)).sources)) {
    const s = object(entry);
    if (s.editionId == null) continue; // unversioned sources cannot anchor a finding
    if (s.lockStatus !== "locked") continue;
    const source = { id: str(s.id), editionId: str(s.editionId), sha256: digest(s.sha256), pages: positive(s.pages), url: str(s.url), file: str(s.file), bytes: positive(s.bytes) };
    if (sources.has(source.editionId)) throw new Error("Duplicate edition ID");
    sources.set(source.editionId, source);
  }
  const keys = new Set<string>();
  const result: Finding[] = [];
  for (const [i, line] of lines.split(/\r?\n/).entries()) {
    if (!line.trim()) continue;
    try {
      const r = object(JSON.parse(line)), key = str(r.provisionKey);
      if (r.schemaVersion !== "1.0") throw new Error("Unsupported provision schema");
      if (keys.has(key)) throw new Error("Duplicate provision key");
      const anchors = list(r.anchors);
      if (anchors.length !== 1) throw new Error("This viewer supports exactly one anchor per record");
      const a = object(anchors[0]), source = sources.get(str(a.editionId)), page = positive(a.pdfPage);
      if (!source || source.sha256 !== a.sourceSha256 || page > source.pages || source.id !== r.family) throw new Error("Anchor does not match source lock");
      const c = object(r.classification), assessment = object(r.assessment), b = object(assessment.evaluatedAgainst);
      const outcome = str(assessment.outcome);
      if (!["missing", "partially_covered", "fully_covered", "unknown"].includes(outcome)) throw new Error("Unsupported coverage outcome");
      const amendment = r.proposedAmendment == null ? "" : str(object(r.proposedAmendment).text);
      result.push({key, source, page, section: str(a.section), cue: str(a.cue), outcome, rationale: str(assessment.rationale), baseline: str(b.baselineId), revision: str(b.capsfCommit), authority: str(c.authorityClassification), currency: str(object(c.currency).status), refs: list(assessment.baselineRefs).map(x => str(object(x).id)), missing: list(assessment.missingDetail).map(str), amendment});
      keys.add(key);
    } catch (e) { throw new Error("Provision line " + (i + 1) + ": " + (e instanceof Error ? e.message : String(e))); }
  }
  if (!result.length) throw new Error("No provisions found");
  return result;
}
export async function fileDigest(file: File): Promise<string> {
  if (!globalThis.crypto?.subtle) throw new Error("File hashing requires HTTPS or localhost");
  const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
}
