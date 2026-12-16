/// <reference types="vite/client" />

// Eigene Build-Zeit-Variablen (siehe Dockerfile + docker-compose build.args).
interface ImportMetaEnv {
  /** Basis-Domain für Game-Server-Subdomains, zur Build-Zeit injiziert. */
  readonly VITE_BASE_DOMAIN?: string
}