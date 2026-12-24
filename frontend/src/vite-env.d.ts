/// <reference types="vite/client" />
/// <reference types="vitest/globals" />
/// <reference types="@testing-library/jest-dom" />

declare const __APP_VERSION__: string;

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_PROXY_TARGET?: string;
  readonly VITE_XF_APPID?: string;
  readonly VITE_XF_API_KEY?: string;
  readonly VITE_XF_API_SECRET?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
