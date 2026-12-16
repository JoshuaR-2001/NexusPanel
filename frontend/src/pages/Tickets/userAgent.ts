/**
 * User-Agent-Strings für die Anzeige eindampfen.
 *
 * In den technischen Details eines Tickets stand bisher der rohe
 * `navigator.userAgent` — rund 120 Zeichen, in denen die eigentliche Aussage
 * ("Chrome 150 auf Windows") zwischen historischem Ballast versteckt ist:
 *
 *   Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36
 *   (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36
 *
 * "Mozilla/5.0", "AppleWebKit/537.36", "KHTML, like Gecko" und "Safari/537.36"
 * stehen in praktisch jedem UA-String und sagen nichts über den tatsächlichen
 * Browser aus — sie sind Altlasten aus dem Browserkrieg der 90er.
 *
 * Der Rohwert wird bewusst NICHT ersetzt, sondern bleibt gespeichert und in
 * der Oberfläche ausklappbar: für die Fehlersuche zählt manchmal die exakte
 * Build-Nummer oder das Gerätemodell.
 *
 * Bewusst keine Bibliothek: die drei Handvoll Muster hier sind überschaubar,
 * und ein UA-Parser als Abhängigkeit wäre für eine Zeile Anzeigetext zu viel.
 */

interface Pattern {
  name: string;
  /** Muss die Version in Gruppe 1 liefern. */
  re: RegExp;
}

// Reihenfolge ist entscheidend: Edge und Opera tragen BEIDE zusätzlich
// "Chrome/..." im String. Wer zuerst auf Chrome prüft, meldet bei diesen
// Nutzern den falschen Browser.
const BROWSERS: Pattern[] = [
  { name: 'Edge', re: /\bEdgi?A?\/(\d+)/ },      // Edg/, EdgiOS/, EdgA/ (Android)
  { name: 'Edge', re: /\bEdge\/(\d+)/ },          // Legacy-Edge
  { name: 'Opera', re: /\bOPR\/(\d+)/ },
  { name: 'Opera', re: /\bOpera\/(\d+)/ },
  { name: 'Samsung Internet', re: /\bSamsungBrowser\/(\d+)/ },
  { name: 'Firefox', re: /\bFirefox\/(\d+)/ },
  { name: 'Chrome', re: /\bChrome\/(\d+)/ },
  // Safari zuletzt: "Version/x" trägt die echte Browserversion, die Zahl
  // hinter "Safari/" ist die WebKit-Build-Nummer (537.36 seit Ewigkeiten).
  { name: 'Safari', re: /\bVersion\/(\d+)[\d.]*\s+(?:Mobile\/\S+\s+)?Safari\// },
];

// Auch hier zählt die Reihenfolge: Android-Strings enthalten "Linux", und
// iOS-Strings enthalten "like Mac OS X".
const SYSTEMS: { name: string; re: RegExp }[] = [
  { name: 'Android', re: /\bAndroid\b/ },
  { name: 'iOS', re: /\b(?:iPhone|iPad|iPod)\b/ },
  { name: 'Windows', re: /\bWindows NT\b/ },
  { name: 'macOS', re: /\bMac OS X\b/ },
  { name: 'Linux', re: /\bLinux\b|\bX11\b/ },
];

/**
 * Macht aus einem User-Agent eine kurze, lesbare Angabe wie
 * `Chrome 150 · Windows`.
 *
 * Lässt den Wert unverändert, wenn kein bekannter Browser erkannt wird —
 * dann ist es entweder ein exotischer Client (curl, ein Bot) oder ein von
 * Hand ins Formular getippter Text wie "Chrome 120". Beides soll sichtbar
 * bleiben; eine falsche oder leere Angabe wäre schlechter als der Rohwert.
 */
export function formatUserAgent(ua: string | null | undefined): string {
  if (!ua) return '';

  let browser: string | null = null;
  for (const { name, re } of BROWSERS) {
    const m = ua.match(re);
    if (m) {
      browser = `${name} ${m[1]}`;
      break;
    }
  }
  if (!browser) return ua;

  const system = SYSTEMS.find(({ re }) => re.test(ua))?.name;
  return system ? `${browser} · ${system}` : browser;
}

/** Ob sich das Eindampfen überhaupt gelohnt hat (sonst kein Aufklapper nötig). */
export function isUserAgentShortened(ua: string | null | undefined): boolean {
  return !!ua && formatUserAgent(ua) !== ua;
}
