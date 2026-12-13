// Legacy: used only by legacy/ScriptedPrototype.tsx and checks/deviceVoice.check.ts, not by the app. The app is the web-view shell in App.tsx.
/** Device microphone path for an EAS dev build. No Google credential is read here. */

const AUDIO_MODULE = "expo-audio";
const DEFAULT_API = process.env.EXPO_PUBLIC_SHIPGATE_API ?? "http://127.0.0.1:8741";

export function relaySocketUrl(apiBase: string, sessionId: string): string {
  const base = apiBase.replace(/^http/, "ws");
  return `${base}/ws/live/${sessionId}`;
}

export function bargeIn(state: { playing: boolean; cancelled: boolean }): { playing: boolean; cancelled: boolean } {
  return { playing: false, cancelled: true };
}

export function loadMicrophone(host: { require?: (name: string) => unknown } = {}): { ready: boolean; note: string } {
  const req = host.require;
  if (!req) {
    return {
      ready: false,
      note: "expo-audio is not loaded. An EAS dev build is required. No microphone was captured. This is not a live Gemini session.",
    };
  }
  try {
    const loaded = req(AUDIO_MODULE);
    if (!loaded) {
      return { ready: false, note: "expo-audio returned nothing. No microphone was captured." };
    }
    return {
      ready: true,
      note: "Microphone permission can be requested in a dev build. Audio goes to the backend relay. This process did not open Gemini Live.",
    };
  } catch {
    return { ready: false, note: "expo-audio failed to load. No microphone was captured." };
  }
}

export function startDeviceRelay(sessionId: string, apiBase = DEFAULT_API): { stop: () => void; note: string; url: string } {
  const url = relaySocketUrl(apiBase, sessionId);
  const loaded = loadMicrophone();
  return {
    url,
    note: loaded.note,
    stop() {},
  };
}
