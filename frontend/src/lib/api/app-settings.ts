import { request } from "@/lib/api/client";

/** One setting in settings.toml (backend: qstudio_config/app_settings.py). */
export type SettingField = {
  key: string;
  type: "boolean" | "string" | "integer" | "enum" | "url";
  default: unknown;
  title: string;
  description: string;
  owner: string;
  choices?: string[];
  minimum?: number;
  maximum?: number;
};

export type SettingsState = {
  path: string;
  fields: SettingField[];
  values: Record<string, unknown>;
  /** A value in the file a field does not accept (the default is used): why. */
  problems: Record<string, string>;
  /** The file cannot be read at all. */
  file_error: string | null;
};

export type About = {
  product: string;
  version: string;
  python: string;
  os: string;
  components: Record<string, string>;
  settings_file: string;
  data_folder: string;
  licence: string | null;
  notice: string | null;
};

export const appSettings = {
  read: () => request<SettingsState>("/v1/app-settings"),
  /** All or nothing; `null` resets a field to its default. */
  change: (values: Record<string, unknown>) =>
    request<SettingsState>("/v1/app-settings", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ values }),
    }),
  about: () => request<About>("/v1/about"),
};

/** The desktop shell's bridge (desktop/preload.js); absent in a browser. */
export type DesktopBridge = {
  info: () => Promise<{
    version: string;
    platform: string;
    arch: string;
    safeMode: boolean;
  }>;
  /** Quit and start again; `safeMode` starts with every extension off (or leaves Safe Mode). */
  restart: (options?: { safeMode?: boolean }) => Promise<void>;
};

export function desktop(): DesktopBridge | null {
  const b = (window as unknown as { qauliumDesktop?: DesktopBridge })
    .qauliumDesktop;
  return b ?? null;
}
