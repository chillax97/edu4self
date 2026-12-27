import type {
  AttemptsResponse,
  AuthorResetResponse,
  AuthorStart,
  AuthorStartResponse,
  AuthorState,
  AuthorStopResponse,
  BlockResponse,
  BlockSubmission,
  ConfigResponse,
  ConfigSaveResponse,
  ConfigUpdate,
  ExplainRequest,
  ExplainResponse,
  GradeResponse,
  HintResponse,
  HintsResponse,
  InboxReceipt,
  InboxSubmission,
  ProfileResponse,
  ProvidersResponse,
  QuestionHintRequest,
  QuestionHintResponse,
  SocraticRequest,
  SocraticResponse,
  StampResponse,
  StatePayload,
  TutorDecision,
  TutorDecisionResponse,
  TutorResponse,
  UnitResponse,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly reasons: string[];

  constructor(status: number, message: string, reasons: string[] = []) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.reasons = reasons;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isString(value: unknown): value is string {
  return typeof value === "string";
}

function errorFrom(status: number, payload: unknown): ApiError {
  if (isRecord(payload)) {
    const message = isString(payload.error) ? payload.error : `Request failed (${status}).`;
    const raw = payload.reasons;
    const reasons = Array.isArray(raw) ? raw.filter(isString) : [];
    return new ApiError(status, message, reasons);
  }
  return new ApiError(status, `Request failed (${status}).`);
}

async function send<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0, "The server could not be reached.");
  }
  const text = await response.text();
  let payload: unknown = null;
  if (text.length > 0) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }
  if (!response.ok) throw errorFrom(response.status, payload);
  return payload as T;
}

function getJson<T>(path: string): Promise<T> {
  return send<T>(path, { headers: { Accept: "application/json" } });
}

function writeJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return send<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
    signal,
  });
}

function query(params: Record<string, string | number | boolean | undefined>): string {
  const parts: string[] = [];
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined) continue;
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  }
  return parts.length > 0 ? `?${parts.join("&")}` : "";
}

export function getState(): Promise<StatePayload> {
  return getJson<StatePayload>("/api/state");
}

export async function getStamp(): Promise<string> {
  const payload = await getJson<StampResponse>("/api/stamp");
  return payload.stamp;
}

export function getUnit(taskId: string): Promise<UnitResponse> {
  return getJson<UnitResponse>(`/api/unit${query({ task: taskId })}`);
}

export function getProviders(): Promise<ProvidersResponse> {
  return getJson<ProvidersResponse>("/api/providers");
}

export function getConfig(): Promise<ConfigResponse> {
  return getJson<ConfigResponse>("/api/config");
}

export function postConfig(update: ConfigUpdate): Promise<ConfigSaveResponse> {
  return writeJson<ConfigSaveResponse>("/api/config", update);
}

export function postInbox(submission: InboxSubmission): Promise<InboxReceipt> {
  return writeJson<InboxReceipt>("/api/inbox", submission);
}

export function getProfile(): Promise<ProfileResponse> {
  return getJson<ProfileResponse>("/api/profile");
}

export function getTutor(): Promise<TutorResponse> {
  return getJson<TutorResponse>("/api/tutor");
}

export function postTutorDecide(id: string, decision: TutorDecision): Promise<TutorDecisionResponse> {
  return writeJson<TutorDecisionResponse>("/api/tutor/decide", { id, decision });
}

export function postTutorRemove(id: string): Promise<TutorDecisionResponse> {
  return writeJson<TutorDecisionResponse>("/api/tutor/remove", { id });
}

export function postTutorRetire(
  id: string,
  decision: "remove" | "keep",
): Promise<TutorDecisionResponse> {
  return writeJson<TutorDecisionResponse>("/api/tutor/retire", { id, decision });
}

export function postProfileNote(note: string): Promise<InboxReceipt> {
  return writeJson<InboxReceipt>("/api/inbox", { kind: "profile-note", note });
}

export function postProfileDispute(ref: string, note: string): Promise<InboxReceipt> {
  return writeJson<InboxReceipt>("/api/inbox", { kind: "profile-dispute", ref, note });
}

export function postGrade(attempt: string): Promise<GradeResponse> {
  return writeJson<GradeResponse>("/api/grade", { attempt });
}

export function postWithdraw(id: string): Promise<{ ok: boolean }> {
  return writeJson<{ ok: boolean }>("/api/withdraw", { id });
}

export function postSocratic(request: SocraticRequest): Promise<SocraticResponse> {
  return writeJson<SocraticResponse>("/api/socratic", request);
}

export function postBlock(block: BlockSubmission): Promise<BlockResponse> {
  return writeJson<BlockResponse>("/api/blocks", block);
}

export function getHints(taskId: string): Promise<HintsResponse> {
  return getJson<HintsResponse>(`/api/hints${query({ task: taskId })}`);
}

export function postHint(taskId: string, n: number): Promise<HintResponse> {
  return writeJson<HintResponse>("/api/hints", { task: taskId, n });
}

export function postQuestionHint(request: QuestionHintRequest): Promise<QuestionHintResponse> {
  return writeJson<QuestionHintResponse>("/api/question-hint", request);
}

export function postExplain(request: ExplainRequest, signal?: AbortSignal): Promise<ExplainResponse> {
  return writeJson<ExplainResponse>("/api/explain", request, signal);
}

export function getAttempts(taskId: string): Promise<AttemptsResponse> {
  return getJson<AttemptsResponse>(`/api/attempts${query({ task: taskId })}`);
}

export function getAuthor(since = 0, recheck = false): Promise<AuthorState> {
  return getJson<AuthorState>(`/api/author${query({ since, recheck: recheck ? 1 : 0 })}`);
}

export function postAuthor(request: AuthorStart): Promise<AuthorStartResponse> {
  return writeJson<AuthorStartResponse>("/api/author", request);
}

export function stopAuthor(): Promise<AuthorStopResponse> {
  return writeJson<AuthorStopResponse>("/api/author/stop", {});
}

export function resetAuthor(): Promise<AuthorResetResponse> {
  return writeJson<AuthorResetResponse>("/api/author/reset", {});
}
