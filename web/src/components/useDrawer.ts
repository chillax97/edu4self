import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";

const EXIT_MS = 120;

export interface DrawerPresence {
  ref: RefObject<HTMLElement | null>;
  mounted: boolean;
  state: "open" | "closed";
}

export function useDrawer(open: boolean, onClose: () => void): DrawerPresence {
  const ref = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const [leaving, setLeaving] = useState(false);
  const [wasOpen, setWasOpen] = useState(open);

  if (open !== wasOpen) {
    setWasOpen(open);
    setLeaving(!open);
  }

  useEffect(() => {
    if (!leaving) return;
    const id = window.setTimeout(() => setLeaving(false), EXIT_MS);
    return () => window.clearTimeout(id);
  }, [leaving]);

  useEffect(() => {
    if (!open) return;
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    ref.current?.focus();
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") onCloseRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (trigger !== null && trigger.isConnected) trigger.focus();
    };
  }, [open]);

  return { ref, mounted: open || leaving, state: open ? "open" : "closed" };
}
