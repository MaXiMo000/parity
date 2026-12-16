/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Absolute backend origin for a split-origin deploy (docs/deploy.md).
   * Unset in local dev: api.ts uses relative `/api/...` paths, resolved by
   * vite.config.ts's dev-server proxy. */
  readonly VITE_API_BASE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
