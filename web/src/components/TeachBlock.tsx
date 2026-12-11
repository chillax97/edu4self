export function TeachBlock({ teach }: { teach?: string | null }) {
  if (typeof teach !== "string" || teach.trim().length === 0) return null;
  return (
    <div className="stack" data-testid="grade-teach">
      <h3>Let's go over it</h3>
      {teach
        .split(/\r?\n\s*\r?\n/)
        .filter((paragraph) => paragraph.trim().length > 0)
        .map((paragraph, index) => (
          <p key={index}>{paragraph.trim()}</p>
        ))}
    </div>
  );
}
