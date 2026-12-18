export interface ScopedHealthSource {
  status: 'available' | 'unavailable';
  observed_at: string;
  reason: string | null;
  responsible_role: 'operator' | null;
  next_step: string | null;
}

export interface ScopedHealthSession {
  orchestrator_id: number;
  session_id: string;
  refreshed_at: string;
  expires_at: string;
}

export interface ScopedHealthIssue {
  code: string;
  task_ids: number[];
  sessions: ScopedHealthSession[];
  assignment_id: string | null;
  observed_at: string;
  evidence_at: string | null;
  reason: string;
  responsible_role: 'pm' | 'orchestrator';
  next_step: string;
  model_requirement: { minimum_capability: string; reasoning_effort: string } | null;
}

export interface ScopedHealthAssignment {
  task_id: number;
  assignment_id: string;
  session_id: string | null;
  orchestrator_id: number;
  execution_id: number | null;
  responsibility: 'developer' | 'qa';
  state: 'reserved' | 'claimed' | 'lost_launch' | 'lost_child' | 'unknown';
  expires_at: string | null;
}

export interface ScopedDashboardHealth {
  observed_at: string;
  api: ScopedHealthSource;
  service_registry: ScopedHealthSource;
  workflow_data: ScopedHealthSource;
  services: Array<{
    name: string;
    status: 'up' | 'down' | 'starting';
    observed_at: string;
    source: 'heartbeat' | 'ping' | 'registry';
  }> | null;
  workflow: {
    state: 'idle' | 'ready' | 'active' | 'blocked' | 'waiting';
    released: number;
    ready: number;
    active: number;
    blocked: number;
    planned_blocked?: number;
    waiting: number;
    sessions: ScopedHealthSession[];
    assignments: ScopedHealthAssignment[];
    issues: ScopedHealthIssue[];
  } | null;
}
