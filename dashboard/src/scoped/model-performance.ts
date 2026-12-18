import type { ScopedRole } from './client';

interface ModelSettings {
  provider: string | null;
  model: string | null;
  effort: string | null;
}

type Complexity = 'major' | 'minor';
type MeasurementName = 'input_tokens' | 'output_tokens' | 'cost';

interface Measurement {
  total: string | null;
  measured_count: number;
  finalized_count: number;
}

interface CurrencySpend {
  currency: string;
  amount_microunits: string;
  execution_ids: number[];
  finalized_count: number;
}

interface ReviewerRating {
  reviewer_id: number;
  mean: number;
  rated_count: number;
  review_ids: number[];
}

export interface ModelPerformanceGroup extends ModelSettings {
  role: ScopedRole | null;
  complexity: Complexity | null;
  run_id: string;
  date_utc: string | null;
  execution_ids: number[];
  first_approvals: number;
  first_rejections: number;
  first_verdict_count: number;
  rework_count: number;
  pending_review_count: number;
  duration_microseconds: Measurement;
  input_tokens: Measurement;
  output_tokens: Measurement;
  model_spend: CurrencySpend[];
  cost_measured_count: number;
  cost_finalized_count: number;
  qa_ratings: ReviewerRating[];
}

export interface ModelPerformanceAttempt {
  execution_id: number;
  task_id: number | null;
  assignment_id: string | null;
  actor_id: number;
  role: ScopedRole | null;
  stage: string;
  attempt: number;
  run_id: string;
  session_id: string | null;
  state: string;
  reported_outcome: 'completed' | 'failed' | 'interrupted' | null;
  task_status: string | null;
  complexity: Complexity | null;
  started_at: string | null;
  finished_at: string | null;
  duration_microseconds: number | null;
  observed: ModelSettings;
  observation_phase: 'started' | 'finished' | null;
  selected: ModelSettings;
  input_tokens: number | null;
  output_tokens: number | null;
  cost: { currency: string; amount_microunits: number } | null;
  finalized_measurements: MeasurementName[];
}

export interface ModelPerformanceContribution {
  submission_id: number;
  task_id: number;
  recorded_at: string;
  first_submission: boolean;
  base: string;
  revision: string | null;
  patch_ref: string | null;
  proof_ref: string | null;
  review: {
    execution_id: number;
    reviewer_id: number;
    verdict: 'approved' | 'rejected';
    developer_rating: number | null;
    recorded_at: string;
  } | null;
}

export interface ScopedModelPerformance {
  observed_groups: ModelPerformanceGroup[];
  selected_groups: ModelPerformanceGroup[];
  attempts: ModelPerformanceAttempt[];
  contributions: ModelPerformanceContribution[];
  qa_ratings: ReviewerRating[];
  human_feedback: { state: 'unavailable'; rated_count: 0 };
  verified_task_costs: Array<{
    task_id: number;
    approved_submission_id: number;
    approval_execution_id: number;
    execution_ids: number[];
    final_cost_count: number;
    final_spend: CurrencySpend[];
    state: 'complete' | 'partial' | 'mixed_currency';
  }>;
  cost_per_verified_task: Array<{
    currency: string;
    amount_microunits: string;
    verified_task_count: number;
    average_microunits: string;
    task_ids: number[];
  }>;
}
