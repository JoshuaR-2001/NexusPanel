import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
// Selbst gehostete Schriften — die CSP erlaubt kein externes font-src.
// Inter und Space Grotesk als Variable Fonts, weil Deep Console
// Zwischengewichte nutzt (Inter 450), die die statischen Pakete nicht führen.
import '@fontsource-variable/space-grotesk';
import '@fontsource-variable/inter';
import '@fontsource/jetbrains-mono/400.css';
import '@fontsource/jetbrains-mono/500.css';
import './index.css';
import './components/ui/ui.css';
import App from './App';
import { ErrorLogger } from './services/ErrorLogger';

// Error Logger initialisieren VOR dem Rendern
ErrorLogger.init().catch((err) => {
  console.error('[ErrorLogger] Initialisierung fehlgeschlagen:', err);
});

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
