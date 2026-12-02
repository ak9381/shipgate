/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Optional API origin, for example https://example.run.app. Empty means same origin. */
  readonly VITE_SHIPGATE_API?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
