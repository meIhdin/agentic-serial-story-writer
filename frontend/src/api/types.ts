export type EpisodeStatus = 'DRAFT' | 'APPROVED' | 'DIRTY'
export type CharacterStatus = 'ALIVE' | 'DEAD' | 'MISSING'
export type ThreadStatus = 'OPEN' | 'RESOLVED'
export type DirectiveStatus = 'ACTIVE' | 'FULFILLED' | 'EXPIRED'
export type ApprovalDecision = 'APPROVED' | 'REJECTED' | 'EDITED'
export type EvaluatorKind = 'GUARD' | 'CRITIC'
export type IssueSeverity = 'ERROR' | 'WARNING'
export type WorkflowKind = 'ARC_PLAN' | 'EPISODE'
export type WorkflowState =
  | 'CREATED'
  | 'PLANNING'
  | 'GENERATING'
  | 'CRITIQUING'
  | 'REGENERATING'
  | 'AWAITING_APPROVAL'
  | 'APPROVED'
  | 'REJECTED'
  | 'RECONCILING'
  | 'COMPLETED'
  | 'FAILED'

export interface Story {
  id: string
  premise: string
  title: string | null
  arc_approved: boolean
  current_ep_index: number
  rolling_summary: string
  version: number
  created_at: string
  updated_at: string
}

export interface ArcBeat {
  id: number
  story_id: string
  episode_num: number
  title: string
  core_conflict: string
  cliffhanger_hook: string
  act: number
  version: number
}

export interface OutlineResponse {
  story_id: string
  beats: ArcBeat[]
}

export interface Character {
  id: number
  story_id: string
  name: string
  role: string
  status: CharacterStatus
  last_known_location: string
  known_secrets: string[]
  relationships: Record<string, string>
  version: number
}

export interface PlotThread {
  id: number
  story_id: string
  key: string
  description: string
  status: ThreadStatus
  introduced_ep: number
  resolved_ep: number | null
  version: number
}

export interface Directive {
  id: string
  story_id: string
  text: string
  issued_at_ep: number
  status: DirectiveStatus
  fulfilled_at_ep: number | null
  expires_after_ep: number | null
  idempotency_key: string | null
  version: number
  created_at: string
  updated_at: string
}

export interface StoryDetailResponse {
  story: Story
  characters: Character[]
  open_threads: PlotThread[]
  active_directives: Directive[]
}

export interface Episode {
  id: number
  story_id: string
  episode_num: number
  title: string
  content: string
  word_count: number
  cliffhanger: string
  summary: string
  human_notes: string
  status: EpisodeStatus
  idempotency_key: string | null
  version: number
  created_at: string
  updated_at: string
}

export interface EvaluationIssue {
  code: string
  message: string
  severity: IssueSeverity
}

export interface EvaluationResult {
  id: number
  story_id: string
  episode_num: number
  episode_id: number | null
  draft_id: number | null
  workflow_id: string | null
  evaluator: EvaluatorKind
  passed: boolean
  word_count: number | null
  score: number | null
  attempt: number
  issues: EvaluationIssue[]
  created_at: string
}

export interface ApprovalHistory {
  id: number
  story_id: string
  episode_id: number | null
  episode_num: number | null
  workflow_id: string | null
  decision: ApprovalDecision
  feedback: string
  actor: string
  episode_version: number | null
  idempotency_key: string | null
  created_at: string
}

export interface EpisodeDetailResponse {
  episode: Episode
  evaluations: EvaluationResult[]
  approvals: ApprovalHistory[]
}

export interface WorkflowExecution {
  id: string
  story_id: string
  kind: WorkflowKind
  episode_num: number | null
  state: WorkflowState
  retry_count: number
  max_retries: number
  last_error: string | null
  idempotency_key: string | null
  version: number
  created_at: string
  updated_at: string
}

export interface WorkflowResponse {
  workflow: WorkflowExecution
}

export interface ArcDecisionResponse {
  workflow: WorkflowExecution | null
  beat: ArcBeat | null
}

export interface EpisodeEditResponse {
  episode: Episode
  dirty_episodes: number[]
  workflow: WorkflowExecution | null
}

export interface MemoryResponse {
  story_id: string
  rolling_summary: string
  characters: Character[]
  open_threads: PlotThread[]
  all_threads: PlotThread[]
  directives: Directive[]
}

export interface ModelsConfigResponse {
  ollama_base_url: string
  planner_model: string
  writer_model: string
  critic_model: string
  reconciler_model: string
  summarizer_model: string
  episode_min_words: number
  episode_max_words: number
  total_episodes: number
}

export interface ModelsHealthResponse {
  ready: boolean
  reachable: boolean
  base_url: string
  installed_models: string[]
  missing: Record<string, string>
  message: string
}
