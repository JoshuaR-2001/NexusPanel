import { useState } from 'react';
import { Check, Copy } from 'lucide-react';

interface Props {
  children: string;
  /** Sprachkennzeichnung oben rechts, z. B. "template.yaml" oder "sh". */
  label?: string;
}

/**
 * Codeblock mit Kopieren-Knopf.
 *
 * Bewusst ohne Syntax-Highlighting-Bibliothek: die Doku ist Teil des
 * Panels, und eine weitere Abhaengigkeit im Bundle waere fuer ein paar
 * YAML-Schnipsel nicht angemessen.
 */
export default function CodeBlock({ children, label }: Props) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(children);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      /* Zwischenablage nicht verfuegbar (kein HTTPS / verweigert) */
    }
  }

  return (
    <div className="doc-code">
      <div className="doc-code-head">
        <span>{label || 'yaml'}</span>
        <button type="button" onClick={copy} title="In die Zwischenablage kopieren">
          {copied ? <Check size={13} /> : <Copy size={13} />}
          {copied ? 'Kopiert' : 'Kopieren'}
        </button>
      </div>
      <pre>
        <code>{children}</code>
      </pre>
    </div>
  );
}
