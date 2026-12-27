import { useEffect, useState } from "react";

function elapsedSeconds(startedAtMs: number | null): number {
  if (startedAtMs === null) return 0;
  const seconds = (Date.now() - startedAtMs) / 1000;
  return seconds > 0 ? Math.floor(seconds) : 0;
}

export function useElapsed(startedAtMs: number | null): number {
  const [elapsed, setElapsed] = useState<number>(() => elapsedSeconds(startedAtMs));

  useEffect(() => {
    setElapsed(elapsedSeconds(startedAtMs));
    if (startedAtMs === null) return;
    const timer = window.setInterval(() => {
      setElapsed(elapsedSeconds(startedAtMs));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [startedAtMs]);

  return elapsed;
}
