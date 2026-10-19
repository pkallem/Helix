// The models come from the TypeScript SDK, which generates them from the Python ones (sdk-ts/scripts/gen_types.py).
// Only the rows that the server sends as plain dictionaries are written out here.
import type * as S from "../../sdk-ts/src/types";

export type {
  AckResult, AdoptedOrder, AdoptedSchedule, Assumption, ConflictWitness, ChangeKind, Conflict, ConflictStatus, Contract, Evidence,
  Health, ImpactItem, InteractionCoverage, MemoryEntry, Notification, Param, Provenance,
  ReadEntry, RepoInfo, RunResult, SchedulePlan, ScheduledTask, SemanticDiff, Signal,
  Signature, Source, SymbolChange, TestOutcome, Transaction, TxState, VerificationReport,
  WriteEntry,
  CommitResult, GraphView as Graph, Node as GNode, Edge as GEdge, TransactionDetail as TxDetail,
} from "../../sdk-ts/src/types";

export interface RGEvent { seq: number; ts: number; type: string; ref: string; data: Record<string, unknown> }

/** `boundary`: the edge of a shallow clone. What came before is unknown, and asking again does not help. */
export interface LineageRow {
  sha: string; ts: number; author: string; subject: string; symbol_id: string; previous_id: string | null; changes: string[];
  before: string | null; after: string | null; breaking: boolean | null; detail: string; confidence: number; truncated: boolean; boundary?: boolean;
}
export type SymbolDetail = Omit<S.SymbolDetail, "history"> & { history: LineageRow[] };
export interface TimelineRow {
  sha: string; ts: number; author: string; subject: string; merge: boolean; analyzed: boolean; truncated: boolean; boundary?: boolean;
  changes?: Partial<Record<S.ChangeKind, number>>; breaking?: number; breaking_unknown?: number; files_changed?: number;
  nodes?: number; edges?: number; parse_errors?: number; source_files?: number; file_dependencies?: number;
  coupling?: number; cross_module_ratio?: number; complexity?: number; mean_complexity?: number;
}
