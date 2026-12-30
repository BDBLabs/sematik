// Structural mapping checks are NOT Control-plane approval. The governed
// approval lifecycle lives in the Control API; this helper only interprets
// the structural-completeness fields returned by /api/v1/mapping/digest.

export interface StructuralCheck {
  kind: "complete" | "incomplete";
  digest: string;
  problems: string[];
}

export const STRUCTURAL_CHECK_DISCLAIMER =
  "Structural completeness is not governance approval. Governed compile and execute require a server-recorded Control approval event.";

export function readStructuralCheck(result: unknown): StructuralCheck | null {
  if (!result || typeof result !== "object") return null;
  const record = result as Record<string, unknown>;
  if (typeof record.structural_complete !== "boolean") return null;
  const digest = typeof record.digest === "string" ? record.digest : "";
  if (record.structural_complete) {
    return { kind: "complete", digest, problems: [] };
  }
  const problems = Array.isArray(record.structural_problems)
    ? record.structural_problems.filter(
        (item): item is string => typeof item === "string" && item.trim().length > 0,
      )
    : [];
  return { kind: "incomplete", digest, problems };
}
