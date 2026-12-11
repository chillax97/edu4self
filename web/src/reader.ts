export function parseReadHash(hash: string): string | null {
  if (!hash.startsWith("#read=")) return null;
  const raw = hash.slice("#read=".length);
  if (raw.length === 0) return null;
  let id: string;
  try {
    id = decodeURIComponent(raw);
  } catch {
    return null;
  }
  return id.length > 0 ? id : null;
}
