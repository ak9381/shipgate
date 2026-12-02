/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Optional API origin, for example https://example.run.app. Empty means same origin. */
  readonly VITE_SHIPGATE_API?: string;
  /** Optional demo video link for the first screen. Empty hides the link. */
  readonly VITE_SHIPGATE_VIDEO_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
