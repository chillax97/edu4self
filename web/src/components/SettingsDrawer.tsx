import { useEffect, useState } from "react";
import type { ReactElement } from "react";
import { useDrawer } from "./useDrawer";
import { getConfig, getProviders, postConfig } from "../api";
import { TutorView } from "../views/TutorView";
import type { ConfigData, ProviderName, ProviderStatus, ProvidersResponse, TutorResponse } from "../types";
export type SettingsSection = "general" | "tutor";
export interface SettingsDrawerProps {
  open: boolean;
  initialSection?: SettingsSection;
  onClose: () => void;
  onSaved: () => void;
  tutor: TutorResponse | null;
  tutorError: string | null;
  onTutorChanged: () => Promise<void> | void;
}
interface SettingsForm {
  name: string;
  provider: ProviderName;
  fast_model: string;
  deep_model: string;
  day_minutes: number;
  week_days: number;
  water_every: number;
}
const PROVIDER_IDS: readonly ProviderName[] = ["auto", "claude", "codex", "gemini", "api"];
const PROVIDER_LABELS: Record<ProviderName, string> = {
  auto: "Auto",
  claude: "Claude",
  codex: "Codex",
  gemini: "Gemini",
  api: "API",
};
function isProviderName(value: string): value is ProviderName {
  return PROVIDER_IDS.some((id) => id === value);
}

function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
function fromConfig(config: ConfigData): SettingsForm {
  return {
    name: config.name,
    provider: config.llm.provider,
    fast_model: config.llm.fast_model,
    deep_model: config.llm.deep_model,
    day_minutes: config.goals.day_minutes,
    week_days: config.goals.week_days,
    water_every: config.water.every,
  };
}
function clampInt(value: number, min: number, max: number, fallback: number): number {
  return Number.isFinite(value) ? Math.min(max, Math.max(min, Math.round(value))) : fallback;
}

function normalizeWater(value: number): number {
  return value === 15 || value === 30 ? value : 0;
}

function badgeFor(status: ProviderStatus | undefined): string {
  if (status === undefined) return "";
  if (status.ready) return "ready";
  if (status.logged_in === true) return "logged in";
  if (status.problem !== null) return status.problem;
  if (!status.installed) return "not installed";
  return status.logged_in === false ? "not signed in" : "not ready";
}

function providerBadge(providers: ProvidersResponse | null, id: ProviderName): string {
  if (providers === null) return "";
  if (id === "auto") {
    const active = providers.active;
    return active === null ? "no provider" : badgeFor(providers.providers.find((item) => item.id === active));
  }
  return badgeFor(providers.providers.find((item) => item.id === id));
}

export function SettingsDrawer({
  open,
  initialSection = "general",
  onClose,
  onSaved,
  tutor,
  tutorError,
  onTutorChanged,
}: SettingsDrawerProps): ReactElement | null {
  const drawer = useDrawer(open, onClose);
  const [section, setSection] = useState<SettingsSection>(initialSection);
  const [wasOpen, setWasOpen] = useState(open);
  const [baseConfig, setBaseConfig] = useState<ConfigData | null>(null);
  const [form, setForm] = useState<SettingsForm | null>(null);
  const [providers, setProviders] = useState<ProvidersResponse | null>(null);
  const [providerError, setProviderError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) setSection(initialSection);
  }

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setProviderError(null);
    setConfirmReset(false);
    const load = async (): Promise<void> => {
      try {
        const response = await getConfig();
        if (cancelled) return;
        setBaseConfig(response.config);
        setForm(fromConfig(response.config));
        if (response.error !== null) setError(response.error);
      } catch (caught) {
        if (!cancelled) setError(messageFrom(caught));
      }
      try {
        const status = await getProviders();
        if (!cancelled) setProviders(status);
      } catch (caught) {
        if (!cancelled) {
          setProviders(null);
          setProviderError(messageFrom(caught));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [open]);

  if (!drawer.mounted) return null;

  function update<Key extends keyof SettingsForm>(key: Key, value: SettingsForm[Key]): void {
    setForm((previous) => (previous === null ? previous : { ...previous, [key]: value }));
  }

  const save = async (): Promise<void> => {
    if (baseConfig === null || form === null || saving) return;
    setSaving(true);
    setError(null);
    const next: ConfigData = {
      ...baseConfig,
      name: form.name.trim(),
      goals: {
        day_minutes: clampInt(form.day_minutes, 10, 960, baseConfig.goals.day_minutes),
        week_days: clampInt(form.week_days, 1, 7, baseConfig.goals.week_days),
      },
      water: { every: normalizeWater(form.water_every) },
      llm: {
        provider: form.provider,
        fast_model: form.fast_model.trim(),
        deep_model: form.deep_model.trim(),
      },
    };
    try {
      const response = await postConfig({ config: next });
      setBaseConfig(response.config);
      setForm(fromConfig(response.config));
      onSaved();
      onClose();
    } catch (caught) {
      setError(messageFrom(caught));
    } finally {
      setSaving(false);
    }
  };

  const reset = async (): Promise<void> => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      const response = await postConfig({ reset: true });
      setBaseConfig(response.config);
      setForm(fromConfig(response.config));
      onSaved();
    } catch (caught) {
      setError(messageFrom(caught));
    } finally {
      setSaving(false);
      setConfirmReset(false);
    }
  };

  return (
    <>
      <button type="button" className="drawer-backdrop" data-state={drawer.state} aria-label="Close" onClick={onClose} />
      <aside ref={drawer.ref} tabIndex={-1} className="drawer" data-state={drawer.state} data-testid="settings-drawer" aria-label="Settings">
        <header className="drawer-header">
          <h2 className="card-title">Settings</h2>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>Close</button>
        </header>
        <div className="drawer-body">
          <div className="subtabs" role="tablist" aria-label="Settings sections">
            <button
              type="button"
              role="tab"
              className="subtab"
              aria-selected={section === "general"}
              data-testid="settings-tab-general"
              onClick={() => setSection("general")}
            >
              General
            </button>
            <button
              type="button"
              role="tab"
              className="subtab"
              aria-selected={section === "tutor"}
              data-testid="settings-tab-tutor"
              onClick={() => setSection("tutor")}
            >
              How your tutor grades
            </button>
          </div>
          {section === "tutor" ? (
            <TutorView tutor={tutor} error={tutorError} onChanged={onTutorChanged} />
          ) : (
            <>
          {loading ? <p className="muted">Loading settings…</p> : null}
          {form === null ? (
            loading ? null : <p className="muted">Settings could not be loaded.</p>
          ) : (
            <>
              <label className="field">
                <span className="field-label">Learner name</span>
                <input className="text-input" type="text" maxLength={60} value={form.name} onChange={(event) => update("name", event.target.value)} />
              </label>
              <label className="field">
                <span className="field-label">LLM provider</span>
                <select
                  className="select"
                  data-testid="provider-select"
                  value={form.provider}
                  onChange={(event) => {
                    const value = event.target.value;
                    if (isProviderName(value)) update("provider", value);
                  }}
                >
                  {PROVIDER_IDS.map((id) => {
                    const badge = providerBadge(providers, id);
                    return <option key={id} value={id}>{PROVIDER_LABELS[id]}{badge.length > 0 ? ` · ${badge}` : ""}</option>;
                  })}
                </select>
              </label>
              {providers !== null ? (
                <div className="row">
                  {providers.providers.map((status) => (
                    <span key={status.id} className={`pill ${status.ready ? "pill-ready" : status.problem !== null ? "pill-warning" : "pill-locked"}`} title={status.detail ?? status.problem ?? undefined}>
                      {PROVIDER_LABELS[status.id]} · {badgeFor(status)}
                    </span>
                  ))}
                </div>
              ) : providerError !== null ? (
                <p className="pill pill-warning" style={{ display: "flex" }} role="alert">
                  {`Couldn't check the AI providers: ${providerError}`}
                </p>
              ) : null}
              <div className="row">
                <label className="field" style={{ flex: "1 1 180px" }}>
                  <span className="field-label">Fast model</span>
                  <input className="text-input" type="text" maxLength={80} value={form.fast_model} onChange={(event) => update("fast_model", event.target.value)} />
                </label>
                <label className="field" style={{ flex: "1 1 180px" }}>
                  <span className="field-label">Deep model</span>
                  <input className="text-input" type="text" maxLength={80} value={form.deep_model} onChange={(event) => update("deep_model", event.target.value)} />
                </label>
              </div>
              <div className="row">
                <label className="field" style={{ flex: "1 1 140px" }}>
                  <span className="field-label">Daily goal (minutes)</span>
                  <input className="text-input" type="number" min={10} max={960} value={form.day_minutes} onChange={(event) => update("day_minutes", Number(event.target.value))} />
                </label>
                <label className="field" style={{ flex: "1 1 140px" }}>
                  <span className="field-label">Weekly goal (days)</span>
                  <input className="text-input" type="number" min={1} max={7} value={form.week_days} onChange={(event) => update("week_days", Number(event.target.value))} />
                </label>
              </div>
              <label className="field">
                <span className="field-label">Water reminder</span>
                <select className="select" value={form.water_every} onChange={(event) => update("water_every", Number(event.target.value))}>
                  <option value={0}>Off</option>
                  <option value={15}>Every 15 minutes</option>
                  <option value={30}>Every 30 minutes</option>
                </select>
              </label>
            </>
          )}
          {error !== null ? (
            <p className="pill pill-error" style={{ display: "flex" }} role="alert">{error}</p>
          ) : null}
            </>
          )}
        </div>
        {section === "general" && (
        <footer className="drawer-footer">
          {confirmReset ? (
            <div className="drawer-confirm" data-testid="settings-reset-confirm">
              <p className="drawer-confirm-text">
                Reset every setting to its default? Your block kinds, goals and rest days will be lost.
              </p>
              <button type="button" className="btn" onClick={() => void reset()} disabled={saving}>
                Reset
              </button>
              <button type="button" className="btn" onClick={() => setConfirmReset(false)} disabled={saving}>
                Cancel
              </button>
            </div>
          ) : (
            <button type="button" className="btn" onClick={() => setConfirmReset(true)} disabled={saving || loading}>
              Reset
            </button>
          )}
          <button type="button" className="btn btn-primary" data-testid="settings-save" onClick={() => void save()} disabled={saving || loading || form === null}>
            {saving ? "Saving…" : "Save"}
          </button>
        </footer>
        )}
      </aside>
    </>
  );
}
