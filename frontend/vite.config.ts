import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const backendUrl = env.VITE_BACKEND_URL || 'http://localhost:8000'

  return {
    plugins: [react()],
    build: {
      // Schriften NIEMALS als data:-URI einbetten.
      //
      // Vite bettet Assets unter 4 KB standardmäßig ein. Die Variable-Font-
      // Pakete liefern viele kleine Subset-Dateien (Griechisch, Kyrillisch,
      // Vietnamesisch), die unter diese Grenze fallen. Die CSP erlaubt aber
      // nur `font-src 'self'` — eingebettete Schriften werden vom Browser
      // verworfen ("Refused to load the font 'data:font/woff2;…'"), und die
      // Oberfläche fällt still auf System-Sans zurück.
      //
      // Verifiziert am 2026-07-26 im Browser: ohne diese Regel meldet die
      // Konsole sechs blockierte Schriften auf der Login-Seite.
      assetsInlineLimit: (filePath: string) => {
        if (/\.(woff2?|ttf|otf|eot)$/i.test(filePath)) return false;
        return undefined;
      },
    },
    server: {
      proxy: {
        '/api': {
          target: backendUrl,
          changeOrigin: true,
        },
        '/ws': {
          target: backendUrl,
          changeOrigin: true,
          ws: true,
        },
      },
    },
  }
})
