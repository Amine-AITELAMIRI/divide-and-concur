export type SourceRange = { passage_id: string; start: number; end: number };

export type Character = { id: string; text: string; bbox: number[]; quad: number[][] };

export type Passage = {
  id: string;
  page: number;
  block: number;
  order: number;
  text: string;
  bbox: number[];
  display_bbox: number[];
  chars: Character[];
  unreliable: boolean;
};

export type Source = {
  sha256: string;
  pages: { number: number; width: number; height: number; rotation: number; cropbox: number[]; warnings: string[] }[];
  passages: Passage[];
  warnings: string[];
};

export type Deliverable = { text: string; refs: SourceRange[] };

export type Requirement = {
  id: string;
  title: string;
  description: string;
  deliverables: Deliverable[];
  refs: SourceRange[];
  context_refs: SourceRange[];
  category: 'assignable' | 'shared' | 'context';
  owner: string | null;
  effort: number;
  inseparable: boolean;
  needs_review: boolean;
};

export type Member = { id: string; name: string; target: number; color: string };

export type Dependency = {
  source: string;
  target: string;
  kind: 'stated' | 'inferred';
  explanation: string;
  refs: SourceRange[];
};

export type Revision = {
  members: Member[];
  requirements: Requirement[];
  dependencies: Dependency[];
  project_deadline: string | null;
  notes: string[];
  extraction_acknowledged: boolean;
};

export type Workload = { member_id: string; target: number; estimated: number; count: number };

export type Metrics = {
  workloads: Workload[];
  handoffs: Dependency[];
  unassigned: string[];
  unresolved: string[];
  compromises: string[];
};

export type Project = {
  id: string;
  name: string;
  created: string;
  current_revision: number;
  approved_revision: number | null;
  source: Source;
  revision: Revision;
  metrics: Metrics;
  validation: string[];
};
