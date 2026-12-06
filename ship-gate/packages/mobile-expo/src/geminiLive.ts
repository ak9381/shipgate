// Legacy: used only by legacy/ScriptedPrototype.tsx, not by the app. The app is the web-view shell in App.tsx.
export function liveStatus(): { active: boolean; label: string } {
  return {
    active: false,
    label:
      "The phone holds no Google credential. Audio would go to the backend relay, which is off. This is not a live Gemini session and not a phone microphone test.",
  };
}

export async function connectGeminiLive(): Promise<string> {
  throw new Error(liveStatus().label);
}
