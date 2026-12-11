import { useEffect, useRef, useState } from "react";
import { postExplain } from "../api";

export interface LessonFrameProps {
  topic: string;
  task: string;
  src: string;
  title: string;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

export function LessonFrame({ topic, task, src, title }: LessonFrameProps) {
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [height, setHeight] = useState<number | null>(null);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const frame = iframeRef.current?.contentWindow;
      if (event.source !== frame) return;
      const data = event.data as
        | { type?: unknown; selection?: unknown; edu4selfHeight?: unknown }
        | null;
      const reported = data?.edu4selfHeight;
      if (typeof reported === "number" && reported > 0) setHeight(Math.ceil(reported));
      if (data?.type !== "edu-explain" || typeof data.selection !== "string") return;
      const selection = data.selection.trim();
      const reply = (payload: { text: string } | { error: string }) => {
        frame?.postMessage({ type: "edu-explain-result", ...payload }, "*");
      };
      if (selection.length < 2 || selection.length > 1000) {
        reply({ error: "select between 2 and 1000 characters" });
        return;
      }
      postExplain({ topic, task, selection })
        .then((result) => reply({ text: result.text }))
        .catch((err: unknown) => reply({ error: errorText(err) }));
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [topic, task]);

  return (
    <iframe
      ref={iframeRef}
      className="step-body"
      data-testid="legacy-iframe"
      src={src}
      sandbox="allow-scripts"
      title={title}
      style={{
        width: "100%",
        height: height !== null ? `${height}px` : "80vh",
        border: "1px solid var(--border)",
        borderRadius: "var(--radius)",
      }}
    />
  );
}
