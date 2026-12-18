import type { AgentRole, Epic, TaskStatus } from '@/lib/types';
import type { ScopedDashboardHealth } from './health';
import type { ScopedModelPerformance } from './model-performance';
import type { ScopedTaskDetail } from './task-detail';

export type ScopedRole = 'pm' | 'developer' | 'qa' | 'orchestrator';
export type PlanningTransition = 'release' | 'block' | 'unblock';

export interface ScopedIdentity {
  identity_id: number;
  name: string;
  legacy_agent_id: string | null;
  responsibilities: ScopedRole[];
  draft_scope: string;
  draft_key?: string;
}

interface ModelRequirement {
  minimum_capability: string;
  reasoning_effort: string;
}

export interface ScopedProject {
  name: string;
  model_capability_enabled: boolean;
  proofs_enabled: boolean;
}

export interface ScopedBoardSummary {
  observed_at: string;
  tasks: Array<{ id: number; title: string; status: TaskStatus }>;
  registrations: Array<{ agent_id: string; role: AgentRole }>;
  epics: Epic[];
}

export interface ScopedTaskPlan {
  task_id: number;
  title: string;
  status: TaskStatus;
  priority: number | null;
  revision: number | null;
  prerequisites: number[] | null;
  blocker: string | null;
  model_requirements: Partial<Record<'developer' | 'qa', ModelRequirement>> | null;
  proof_request: string | null;
  allowed_actions: PlanningTransition[];
  instructions: Array<{ responsibility: Exclude<ScopedRole, 'orchestrator'>; version: number; text: string }>;
}

export interface ScopedAgentActivity {
  observed_at: string;
  limit: number;
  capacity_state: 'live' | 'unknown';
  counts: {
    live_sessions: number;
    expired_sessions: number;
    reservations: number;
    active_claims: number;
    expired_holds: number;
    unknown_holds: number;
    finished_attempts: number;
    unknown_attempts: number;
  };
  sessions: ScopedSessionActivity[];
  holds: ScopedAttemptActivity[];
  recent_attempts: ScopedAttemptActivity[];
}

export interface ScopedSessionActivity {
  orchestrator_id: number;
  session_id: string;
  provider: string;
  refreshed_at: string;
  expires_at: string;
  advertised_slots: number;
  available_slots: number;
  models: Array<{
    model_id: string;
    capability: string;
    reasoning_efforts: string[];
    efforts_truncated: boolean;
  }>;
  models_truncated: boolean;
}

export interface ScopedAttemptActivity {
  orchestrator_id: number;
  session_id: string | null;
  session_state: 'live' | 'expired' | 'unknown';
  run_id: string;
  assignment_id: string;
  task_id: number;
  responsibility: 'developer' | 'qa' | null;
  actor_id: number | null;
  execution_id: number | null;
  attempt: number | null;
  stage: string | null;
  state: 'reserved' | 'claimed' | 'expired' | 'finished' | 'unknown';
  execution_state: string | null;
  reserved_at: string | null;
  claimed_at: string | null;
  expires_at: string | null;
  finished_at: string | null;
  submission_id: number | null;
  review_id: number | null;
  requested_capability: string | null;
  requested_effort: string | null;
  selected_provider: string | null;
  selected_model: string | null;
  selected_effort: string | null;
  observations: Array<{
    phase: string;
    observed_provider: string | null;
    observed_model: string | null;
    observed_effort: string | null;
  }>;
  last_progress_at: string | null;
  last_progress_kind: string | null;
  independent_review_id: number | null;
  verdict: 'approved' | 'rejected' | null;
}

export class ScopedRequestError extends Error {
  constructor(public readonly status: number, public readonly sessionChanged = false) {
    super(
      sessionChanged ? 'The dashboard sign-in changed. Reload this page to continue.'
        : status === 401 ? 'Sign in with a valid v2 credential.'
        : status === 403 ? 'Your identity lacks permission for this action.'
        : status === 404 ? 'Requested dashboard information is unavailable.'
        : status === 409 ? 'The plan or operator changed. Refresh the plan before sending your notes.'
        : 'The scoped service could not complete this request.',
    );
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch('/api/scoped' + path, { ...init, cache: 'no-store' });
  if (!response.ok) throw new ScopedRequestError(response.status, response.headers.get('X-Dashboard-Session-Changed') === '1');
  return response.status === 204 ? undefined as T : response.json();
}

export const scopedDashboard = {
  getIdentity: (signal: AbortSignal) => request<ScopedIdentity>('/session', { signal }),
  signIn: (credential: string, signal: AbortSignal) =>
    request<ScopedIdentity>('/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ credential }),
      signal,
    }),
  signOut: () => request<void>('/session', { method: 'DELETE' }),
  getProject: (signal: AbortSignal) => request<ScopedProject>('/project', { signal }),
  getBoardSummary: (signal: AbortSignal) => request<ScopedBoardSummary>('/board-summary', { signal }),
  getHealth: (signal: AbortSignal) => request<ScopedDashboardHealth>('/health', { signal }),
  getPlan: (taskId: number, signal: AbortSignal, scope?: string) =>
    request<ScopedTaskPlan>(`/tasks/${taskId}/plan`, {
      signal,
      headers: scope ? { 'X-Dashboard-Draft-Scope': scope } : undefined,
    }),
  applyPlanningAction: (taskId: number, action: PlanningTransition,
    change: { scope: string; revision: number; notes: string }, signal: AbortSignal) =>
    request<void>(`/tasks/${taskId}/actions/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(change),
      signal,
    }),
  getTaskDetail: (taskId: number, signal: AbortSignal) =>
    request<ScopedTaskDetail>(`/tasks/${taskId}/detail`, { signal }),
  getAgentActivity: (signal: AbortSignal, limit = 25) =>
    request<ScopedAgentActivity>(`/agent-activity?limit=${encodeURIComponent(limit)}`, { signal }),
  getModelPerformance: (signal: AbortSignal) =>
    request<ScopedModelPerformance>('/model-performance', { signal }),
};
