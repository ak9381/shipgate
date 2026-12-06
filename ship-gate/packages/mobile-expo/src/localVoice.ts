// Legacy: used only by legacy/ScriptedPrototype.tsx, not by the app. The app is the web-view shell in App.tsx.
/** Speak gate text on this device when the browser offers it. No network call. */

export function speakGateText(text: string): void {
  const host = globalThis as {
    speechSynthesis?: { cancel: () => void; speak: (utterance: unknown) => void };
    SpeechSynthesisUtterance?: new (line: string) => unknown;
  };
  if (!host.speechSynthesis || !host.SpeechSynthesisUtterance) return;
  try {
    host.speechSynthesis.cancel();
    host.speechSynthesis.speak(new host.SpeechSynthesisUtterance(text));
  } catch {
    // This environment has no audio device. The words still show on screen.
  }
}
