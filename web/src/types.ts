import type { SettingsConfig } from "./settings.generated";

export type NavTab = "session" | "topics" | "history" | "you" | "tutor";

export type Confidence = "guessed" | "shaky" | "solid";

export type TaskKind = "lesson" | "probe" | "checkpoint" | "reading" | "project" | "mock";

export type TaskStatus = "todo" | "locked" | "done";

export type SubmissionKind =
  | "answers"
  | "done"
  | "note"
  | "recall"
  | "follow-up"
  | "dispute"
  | "profile-note"
  | "profile-dispute"
  | "skip";

export type ContentType = "html" | "markdown" | "none";

export type LlmProvider = "claude" | "codex" | "gemini" | "api";

export type ProviderName = "auto" | LlmProvider;

export interface FormulaParam {
  name: string;
  label: string;
  min: number;
  max: number;
  step: number;
  value: number;
}

export interface CodeTraceStep {
  line: number;
  note: string;
  state?: Record<string, unknown>;
}

export type ExplainVisual =
  | {
      kind: "formula-explorer";
      formula: string;
      params: FormulaParam[];
      unit?: string;
      caption?: string;
    }
  | { kind: "diagram-svg"; svg: string; caption?: string }
  | {
      kind: "code-trace";
      code: string;
      steps: CodeTraceStep[];
      language?: string;
      caption?: string;
    };

export type FadedCheck =
  | { type: "mcq"; options: string[]; answer: number }
  | { type: "number"; value: number; tolerance?: number }
  | { type: "short-text"; accept: string[] };

export interface ProduceQuestion {
  n: number;
  prompt: string;
  hint?: string;
}

export type UnitStep =
  | { kind: "predict"; prompt: string; reveal: string; title?: string }
  | { kind: "explain"; heading: string; body: string; visual?: ExplainVisual }
  | { kind: "worked"; prompt: string; steps: string[]; title?: string }
  | {
      kind: "faded";
      prompt: string;
      ask: string;
      check: FadedCheck;
      explain: string;
      given?: string[];
      title?: string;
    }
  | {
      kind: "produce";
      closed_book: boolean;
      calculator?: boolean;
      intro?: string;
      questions?: ProduceQuestion[];
      exercise?: string;
    };

export interface UnitPayload {
  schema: 1;
  id: string;
  topic: string;
  title: string;
  skills?: string[];
  skill?: string;
  minutes?: number;
  sources?: string[];
  steps: UnitStep[];
}

export interface SubmitSpec {
  type: "answers" | "done";
  intro?: string;
  fields?: string[];
  hints?: Array<string | null>;
}

export type UnitResponse =
  | {
      mode: "unit";
      topic: string;
      task: string;
      unit: UnitPayload;
      submit: SubmitSpec | null;
      exercise: string | null;
      calculator: boolean;
      kind: TaskKind;
    }
  | {
      mode: "legacy";
      topic: string;
      task: string;
      kind: TaskKind;
      title: string;
      label: string;
      why: string;
      effort: string;
      rules: string;
      href: string | null;
      embed_href: string | null;
      content_type: ContentType;
      submit: SubmitSpec | null;
      exercise: string | null;
      calculator: boolean;
    };

export interface Gate {
  level: "RED" | "AMBER" | "GREEN";
  label?: string;
  why?: string;
}

export interface MilestoneStep {
  title: string;
  task?: string;
  done?: boolean;
  current?: boolean;
}

export interface Milestone {
  id: string;
  title: string;
  goal: string;
  estimate?: string;
  status: "active" | "locked" | "done";
  steps: MilestoneStep[];
}

export interface QueueTask {
  id: string;
  kind: TaskKind;
  status: TaskStatus;
  label?: string;
  title: string;
  why?: string;
  href?: string;
  unit?: string;
  effort?: string;
  rules?: string;
  unlock?: string;
  submit?: SubmitSpec;
  exercise?: string;
  calculator?: boolean;
  held?: { problems: string[] };
  unchecked?: { notes: string[] };
  unlocked?: string[];
}

export interface TopicStats {
  lessons: number;
  probes_done: number;
  probes_total: number;
  records: number;
  glossary: number;
}

export interface LibraryItem {
  file: string;
  title: string;
  href: string;
}

export interface TopicLibrary {
  lessons: LibraryItem[];
  reference: LibraryItem[];
}

export interface TopicRegion {
  code: string;
  name: string;
  level: number;
  skills: number;
  started: number;
  legacy_level?: number;
}

export type DisputeState = "running" | "won" | "stands" | "failed" | "answered";

export interface HistoryEntry {
  date: string;
  kind: TaskKind;
  title: string | null;
  detail: string | null;
  evidence: boolean;
  inbox: string | null;
  task: string | null;
  record?: string;
  teach?: string | null;
  follow_up?: { q: string; point: string };
  grade: string | null;
  regrade_of?: string;
  dispute?: DisputeState;
  legacy?: boolean;
}

export interface Topic {
  id: string;
  title: string;
  tagline?: string;
  path: string;
  color: string;
  phase?: string;
  block?: string;
  gate?: Gate;
  milestones: Milestone[];
  queue: QueueTask[];
  stats?: TopicStats;
  library?: TopicLibrary;
  history?: HistoryEntry[];
  regions?: TopicRegion[];
}

export interface CoachNote {
  date: string;
  headline: string;
  body: string;
  voices?: Array<{ voice?: string; text: string }>;
}

export interface Pace {
  hours_per_step?: number;
}

export interface RecallSource {
  id: string;
  q: string;
  from: string;
  key?: string;
  added?: string;
  calculator?: boolean;
}

export interface LinkedTopic {
  id: string;
  root: string;
  url: string;
  title?: string;
  color?: string;
  read_state?: string;
}

export interface LinkedTopicInfo {
  id: string;
  title: string;
  blurb: string;
  url: string;
  color: string | null;
  exists: boolean;
  lessons: number;
  read: number;
  records: number;
}

export interface VaultState {
  schema: 2;
  updated?: string;
  learner?: string;
  pace?: Pace;
  coach?: CoachNote;
  topics: Topic[];
  linked_topics?: LinkedTopic[];
  recall?: RecallSource[];
}

export interface GraphRegion {
  code: string;
  name: string;
}

export interface GraphSkill {
  id: string;
  name: string;
  can: string;
  region: string;
  requires: string[];
  retired: boolean;
}

export interface GraphData {
  regions: GraphRegion[];
  skills: Record<string, GraphSkill>;
  skill_tasks?: Record<string, string[]>;
  linked_task_count?: number;
}

export interface SkillProgress {
  name: string;
  region: string;
  level: number;
  estimate: number;
  p_learned: number;
  stability_days: number;
  met: number;
  missed: number;
  first_met: string | null;
  last_met: string | null;
  last_tried: string | null;
  due: string | null;
  skipped: boolean;
}

export interface RegionProgress {
  name: string;
  level: number;
  skills: number;
  started: number;
}

export interface TaskReadiness {
  passed: boolean;
  grade: string | null;
  needs: string[];
  ready: boolean;
  unchecked?: string[];
}

export interface TopicProjection {
  skills: Record<string, SkillProgress>;
  regions: Record<string, RegionProgress>;
  tasks: Record<string, TaskReadiness>;
  unproven: string[];
  blocked?: { skills: string[] };
}

export interface RecallDue {
  topic: string;
  skill: string;
  due: string;
}

export interface ProgressProjection {
  topics: Record<string, TopicProjection>;
  recall_due: RecallDue[];
  unlinked: string[];
}

export interface ProgressModel {
  name: string;
  bar: number;
  learned_bar: number;
}

export interface ProgressDerived extends ProgressProjection {
  schema: number;
  computed: string;
  model: ProgressModel;
}

export interface CalibrationBucket {
  n: number;
  passed: number;
}

export interface Calibration {
  guessed: CalibrationBucket;
  shaky: CalibrationBucket;
  solid: CalibrationBucket;
  rated: number;
}

export interface RecallQuestion {
  id: string;
  q: string;
  from: string;
  calculator?: boolean;
  skill?: string;
  due?: string;
  topic?: string;
  auto?: boolean;
}

export interface RecallMissing {
  topic: string;
  skill: string;
  name: string;
  due: string;
}

export interface RecallState {
  questions: RecallQuestion[];
  comeback: boolean;
  days_away: number | null;
  sent_today: boolean;
  missing?: RecallMissing[];
}

export interface StuckInfo {
  fails: number;
  next_hint: { n: number; title: string } | null;
}

export interface TopicDerived {
  stats: TopicStats;
  library: TopicLibrary;
}

export interface DerivedState {
  topics: Record<string, TopicDerived>;
  linked: LinkedTopicInfo[];
  graphs: Record<string, GraphData>;
  progress: ProgressDerived;
  calibration: Calibration;
  stuck: Record<string, StuckInfo>;
  recall: RecallState;
}

export interface ProviderStatus {
  id: LlmProvider;
  installed: boolean;
  logged_in: boolean | null;
  ready: boolean;
  problem: string | null;
  detail: string | null;
}

export interface ProvidersResponse {
  providers: ProviderStatus[];
  active: LlmProvider | null;
  configured: ProviderName;
}

export interface QuestionHintRequest {
  topic: string;
  task: string;
  n: number;
}

export interface QuestionHintResponse {
  text: string;
  source: "personal" | "static" | "none";
}

export interface ExplainRequest {
  topic: string;
  task: string;
  selection: string;
}

export interface ExplainResponse {
  text: string;
}

export interface BlockKind {
  id: string;
  label: string;
  color: string;
  minutes?: number;
}

export type ConfigData = SettingsConfig;

export interface ConfigResponse {
  config: ConfigData;
  defaults: ConfigData;
  error: string | null;
}

export type ConfigUpdate = { config: ConfigData } | { reset: true };

export interface CalcEntry {
  expr: string;
  result: string;
}

export interface FocusBlock {
  ts?: string;
  started?: string;
  block?: string;
  minutes?: number;
  task?: string;
  water_served?: number;
  water_drunk?: number;
}

export interface BlockSubmission {
  block: string;
  minutes: number;
  started: string;
  task?: string;
  water_served?: number;
  water_drunk?: number;
}

export interface InboxEntry {
  id: string;
  ts: string;
  topic: string;
  task: string;
  kind: Exclude<SubmissionKind, "dispute" | "skip" | "withdraw">;
  title: string;
  fields: Record<string, string>;
  note: string;
  honor: boolean;
  confidence?: Confidence;
  calc?: CalcEntry[];
  recall?: string[];
  hints_opened?: number[];
  ref?: string;
  comeback?: boolean;
}

export interface SubmissionSummary {
  id: string | null;
  ts: string | null;
  task: string | null;
  kind: SubmissionKind;
  ref?: string;
  skill?: string;
}

export interface InboxState {
  pending: InboxEntry[];
  all_submissions: SubmissionSummary[];
}

export interface InboxSubmission {
  topic: string;
  task: string;
  kind: SubmissionKind;
  title?: string;
  fields?: Record<string, string>;
  note?: string;
  honor?: boolean;
  confidence?: Confidence;
  recall?: string[];
  ref?: string;
  skill?: string;
  calc?: CalcEntry[];
  hints_opened?: number[];
}

export interface InboxReceipt {
  ok: true;
  id: string;
  ts: string;
}

export interface ProfileLine {
  id: string;
  skill_id: string | null;
  text: string;
  evidence_ids: string[];
}

export interface ProfileResolution {
  misconception_id: string;
  reason: "passed" | "disputed";
  evidence_id: string;
}

export interface Profile {
  updated: string;
  knows: ProfileLine[];
  misconceptions: ProfileLine[];
  habits: ProfileLine[];
  said: ProfileLine[];
  resolved: ProfileResolution[];
}

export interface ProfileEvidence {
  question: string;
  quote: string;
}

export interface ProfileRetry {
  attempt: string;
  tries: number;
}

export interface ProfileStatus {
  ts: string;
  running: boolean;
  ok: boolean | null;
  error: string | null;
  retry: ProfileRetry[];
}

export interface ProfileResponse {
  profile: Profile | null;
  evidence: Record<string, ProfileEvidence>;
  status: ProfileStatus | null;
}

export interface GradingState {
  rejected: Record<string, string[]>;
  waiting: string[];
}

export interface Grader {
  agent: string;
  model: string;
  session: string;
}

export interface GradeQuestion {
  q?: number;
  recall?: string;
  skill?: string | null;
  points: Record<string, boolean>;
  errors: string[];
  missing?: Record<string, string>;
  outcome: "met" | "missed" | "unsure";
}

export interface GradeFollowUp {
  q: string;
  point: string;
  text: string;
}

export interface GradeRecord {
  type: "grade";
  id: string;
  ts: string;
  request?: string;
  request_sha?: string;
  attempt: string;
  answered: string;
  topic: string;
  task: string;
  kind: SubmissionKind;
  honor: boolean;
  grader: Grader;
  title: string;
  detail: string;
  teach?: string | null;
  record?: string;
  follow_up?: GradeFollowUp;
  follows?: string;
  regrade_of?: string;
  questions: GradeQuestion[];
  passed: boolean;
}

export interface AckRecord {
  type: "ack";
  id: string;
  ts: string;
  request?: string;
  request_sha?: string;
  attempt: string;
  grader: Grader;
}

export type GradeEvent = GradeRecord | AckRecord;

export type GradeResponse =
  | { ok: true; grade: GradeEvent; progress: ProgressProjection }
  | { ok: false; reason: "no_key"; message: string };

export interface SocraticTurn {
  role: "learner" | "tutor";
  text: string;
}

export interface SocraticRequest {
  attempt: string;
  message: string;
  history?: SocraticTurn[];
}

export interface SocraticResponse {
  ok: true;
  probe: string;
  turn: number;
  done: boolean;
}

export interface Hint {
  n: number;
  title: string;
  body?: string;
  opened: string | null;
}

export interface HintsResponse {
  task: string;
  hints: Hint[];
}

export interface HintResponse {
  ok: true;
  hint: Hint;
}

export type AttemptEvent =
  | { kind: "run"; ts: string | null; passed: boolean; since: number | null }
  | { kind: "hint"; ts: string | null; n: number | null; title: string };

export interface AttemptsResponse {
  task: string;
  events: AttemptEvent[];
  fails_in_a_row: number;
  stuck: boolean;
  next_hint: { n: number; title: string } | null;
  has_hints: boolean;
}

export interface AuthorEvent {
  n: number;
  kind: "you" | "text" | "tool" | "check" | "done" | "error";
  text: string;
  ts: string;
}

export interface AuthorState {
  available: boolean;
  logged_in: boolean | null;
  problem: string | null;
  detail: string | null;
  busy: boolean;
  kind: string | null;
  conversation: boolean;
  events: AuthorEvent[];
  next: number;
}

export interface AuthorStart {
  kind: "grade" | "first" | "chat" | "topic";
  text?: string;
}

export interface AuthorStartResponse {
  ok: true;
}

export interface AuthorStopResponse {
  ok: boolean;
  stopping: boolean;
}

export interface AuthorResetResponse {
  ok: boolean;
  error?: string;
}

export interface KeepsakeItem {
  id: string;
  kind: "day" | "week" | "die";
  ts: string;
  date: string;
  minutes?: number;
  days?: number;
  n?: number;
  won?: string;
  backfill?: boolean;
}

export interface KeepsakeShelf {
  items: KeepsakeItem[];
}

export interface ServerInfo {
  now: string;
  version: string;
  port: number;
  state_mtime?: string | null;
  vault?: string;
  config_error?: string | null;
}

export interface StatePayload {
  state: VaultState;
  derived: DerivedState;
  inbox: InboxState;
  blocks: FocusBlock[];
  config: ConfigData;
  keepsakes: KeepsakeShelf;
  grading: GradingState;
  server: ServerInfo;
  error?: string;
}

export type TutorAppliesTo = "grading" | "hints" | "lessons" | "exams";

export type TutorDecision = "use" | "dismiss";

export interface TutorCase {
  key: string;
  grade: string | null;
  hint: string | null;
  q: string;
  quote: string | null;
}

export interface TutorReplay {
  fixed: number;
  of: number;
  held_kept: number;
  held: number;
}

export interface TutorRetire {
  proposed_at: string;
  seen: number;
}

export interface TutorRule {
  id: string;
  pattern: string;
  applies_to: TutorAppliesTo;
  text: string;
  status: "proposed" | "active" | "dismissed" | "removed";
  cases: TutorCase[];
  replay: TutorReplay | null;
  proposed_at: string;
  decided_at: string | null;
  seen_since?: number;
  retire?: TutorRetire | null;
}

export interface TutorResponse {
  status_line: string;
  suggested: TutorRule | null;
  retire: TutorRule | null;
  active: TutorRule[];
  notes: string[];
}

export interface TutorDecisionResponse {
  ok: true;
}

export interface StampResponse {
  stamp: string;
}

export interface BlockResponse {
  ok: boolean;
  duplicate: boolean;
  keepsakes: string[];
}

export interface ConfigSaveResponse {
  ok: true;
  config: ConfigData;
}
