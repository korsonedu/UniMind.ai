export function NoteSaveStatus({ label, failed, className }: {
  label: string; failed?: boolean; className?: string;
}) {
  return <span className={`um-note-save-status ${className ?? ''}`} role="status" data-error={failed || undefined} title={label}>
    <span key={label} className="um-note-save-label" data-motion-reveal="fade">{label}</span>
  </span>;
}
