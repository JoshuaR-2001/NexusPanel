import { Check, TriangleAlert, type LucideIcon } from 'lucide-react';
import { useAction } from '../../hooks/useAction';

interface Props {
  onAction: () => Promise<unknown>;
  icon: LucideIcon;
  label: string;
  /** Label der Erfolgsphase, z. B. „Aktuell" statt „Aktualisieren". */
  successLabel?: string;
  runningLabel?: string;
  variant?: 'default' | 'pri' | 'danger' | 'ok';
  disabled?: boolean;
  /** Nur das Symbol zeigen — für enge Werkzeugleisten. */
  iconOnly?: boolean;
  title?: string;
  className?: string;
}

/**
 * Knopf, der sich selbst bestätigt (Regel 1). Wer diesen Knopf benutzt,
 * kann keine Aktion mehr ohne sichtbare Rückmeldung auslösen.
 */
export default function ActionButton({
  onAction,
  icon: Icon,
  label,
  successLabel = 'Fertig',
  runningLabel = 'Lädt…',
  variant = 'default',
  disabled = false,
  iconOnly = false,
  title,
  className = '',
}: Props) {
  const { run, phase } = useAction(onAction);

  const text =
    phase === 'running' ? runningLabel
    : phase === 'success' ? successLabel
    : phase === 'error' ? 'Fehlgeschlagen'
    : label;

  return (
    <button
      type="button"
      className={`btn ${variant === 'default' ? '' : variant} act act--${phase} ${className}`}
      onClick={() => { void run(); }}
      disabled={disabled || phase === 'running'}
      aria-busy={phase === 'running'}
      aria-label={iconOnly ? label : undefined}
      title={title ?? (iconOnly ? label : undefined)}
    >
      <span className="act__icon">
        {phase === 'success' ? <Check size={14} />
          : phase === 'error' ? <TriangleAlert size={14} />
          : <Icon size={14} />}
      </span>
      {!iconOnly && <span>{text}</span>}
      {/* Der Phasenwechsel wird angesagt, nicht nur gezeigt (Regel 5). */}
      <span className="sr-only" aria-live="polite">
        {phase === 'running' ? runningLabel : phase === 'success' ? successLabel : ''}
      </span>
    </button>
  );
}
