interface Observation {
  observed_provider: string | null;
  observed_model: string | null;
  observed_effort: string | null;
  phase: string;
}

interface Execution {
  id: number;
  actor_id: number;
  kind: string;
  stage: string;
  responsibility: string | null;
  attempt: number;
  run_id: string;
  assignment_id: string | null;
  state: string;
  requested_capability: string | null;
  requested_effort: string | null;
  selected_provider: string | null;
  selected_model: string | null;
  selected_effort: string | null;
  started_at: string | null;
  finished_at: string | null;
  contribution: string | null;
  reports: Observation[];
}

interface Review {
  execution_id: number;
  actor_id: number;
  verdict: 'approved' | 'rejected';
  findings: string;
  proof_access: 'verified' | 'inaccessible' | null;
  developer_rating: number | null;
  recorded_at: string;
}

interface Submission {
  execution_id: number;
  actor_id: number;
  attempt: number;
  base: string;
  revision: string | null;
  patch_ref: string | null;
  recorded_at: string;
  contribution: string;
  proof_required: boolean;
  test_results: string[];
  gaps: string[];
  review: Review | null;
}

export interface ScopedTaskDetail {
  task_id: number;
  title: string;
  status: string;
  blocker: string | null;
  ownership: {
    actor_id: number;
    run_id: string;
    assignment_id: string;
    state: 'reserved' | 'claimed' | 'expired' | 'unknown';
    expires_at: string | null;
    inventory: 'live' | 'stale' | 'unknown';
    cause: string | null;
  } | null;
  actor_names: Record<number, string>;
  executions: Execution[];
  submissions: Submission[];
  proofs: Record<number, { state: 'file' | 'link' | 'inaccessible' | 'optional' | 'missing'; url: string | null }>;
}
