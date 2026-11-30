import { useEffect, useState } from "react";

const KEY = "edu4self.seenLevels";

function readSeen(): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw === null) return {};
    const parsed: unknown = JSON.parse(raw);
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const seen: Record<string, number> = {};
    for (const [key, value] of Object.entries(parsed)) {
      if (typeof value === "number") seen[key] = value;
    }
    return seen;
  } catch {
    return {};
  }
}

function writeSeen(seen: Record<string, number>): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(seen));
  } catch {
    return;
  }
}

export function useLevelRises(topicId: string, levels: Record<string, number>): ReadonlySet<string> {
  const [rose] = useState(() => {
    const seen = readSeen();
    const risen = new Set<string>();
    for (const [skill, level] of Object.entries(levels)) {
      const before = seen[`${topicId}/${skill}`];
      if (before !== undefined && level > before) risen.add(skill);
    }
    return risen;
  });
  const signature = JSON.stringify(levels);

  useEffect(() => {
    const seen = readSeen();
    for (const [skill, level] of Object.entries(JSON.parse(signature) as Record<string, number>)) {
      seen[`${topicId}/${skill}`] = level;
    }
    writeSeen(seen);
  }, [topicId, signature]);

  return rose;
}
