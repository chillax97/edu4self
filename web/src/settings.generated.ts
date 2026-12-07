import type { BlockKind, ProviderName } from "./types";

export interface SettingsConfig {
  name: string;
  goals: {
    day_minutes: number;
    week_days: number;
  };
  water: {
    every: number;
  };
  streak: {
    rest_days: string[];
  };
  blocks: {
    presets: number[];
    kinds: BlockKind[];
  };
  obsidian: {
    enabled: boolean;
    vault: string;
  };
  llm: {
    provider: ProviderName;
    fast_model: string;
    deep_model: string;
  };
}
