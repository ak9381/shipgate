/* Voice check: the server's certainty reading of the last spoken answer (shipgate/voice_check.py).
   The phone measured the delivery; the server named it by a fixed rule. Tone is an estimate shown only. */

export type VoiceCheck = {
  label: string;
  why: string;
  tone: string | null;
  tone_note?: string;
  stats: {
    pitch_hz: number | null;
    loudness_dbfs: number | null;
    pace_wpm: number | null;
    inflection: string | null;
    hedge_count: number;
    hedges: string[];
    speech_s: number | null;
  };
  series: [number, number, number | null][];
  marks: { word: string; at_ms: number }[];
  outcome?: string;
  triggers?: string[];
  question?: string;
};

const NM = "not measured";
export const sayWord = (phrase: string) => phrase.split(" ").map((w) => (w === "i" ? "I" : w)).join(" ");
export const mmss = (ms: number) => {
  const s = Math.round(ms / 1000);
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};

/* The five stats, in card order. */
export function voiceCells(check: VoiceCheck): [string, string][] {
  const s = check.stats;
  return [
    ["Pitch", s.pitch_hz != null ? `${s.pitch_hz} Hz` : NM],
    ["Loudness", s.loudness_dbfs != null ? `${s.loudness_dbfs} dBFS` : NM],
    ["Pace", s.pace_wpm != null ? `${s.pace_wpm} wpm` : NM],
    ["Inflection", s.inflection || NM],
    ["Hedge words", s.hedge_count ? `${s.hedge_count} · ${sayWord(s.hedges[0])}` : "0"],
  ];
}

/* Bars (volume), a pitch path and tick labels in a W x H box. Pure, so it is tested without a DOM. */
export function waveShape(check: VoiceCheck, W = 320, H = 96) {
  const pts = check.series ?? [];
  const top = 6;
  const base = 80;
  const dur = Math.max(1000, check.stats.speech_s ? check.stats.speech_s * 1000 : pts.length ? pts[pts.length - 1][0] : 0);
  const x = (t: number) => (Math.min(dur, t) / dur) * W;
  const bw = pts.length ? Math.max(1, (W / pts.length) * 0.6) : 1;
  const bars = pts.map(([t, db]) => {
    const h = Math.max(1, Math.min(1, (db + 60) / 60) * (base - top));
    return { x: x(t), y: (top + base) / 2 - h / 2, w: bw, h };
  });
  const hz = pts.map((p) => p[2]).filter((v): v is number => Boolean(v));
  let path = "";
  if (hz.length) {
    const lo = Math.min(...hz) * 0.9;
    const hi = Math.max(...hz) * 1.1;
    const y = (v: number) => base - ((Math.log(v) - Math.log(lo)) / (Math.log(hi) - Math.log(lo) || 1)) * (base - top);
    let gap = true;
    for (const [t, , v] of pts) {
      if (!v) { gap = true; continue; }
      path += `${gap ? "M" : "L"}${x(t).toFixed(1)} ${y(v).toFixed(1)}`;
      gap = false;
    }
  }
  const ticks: { x: number; text: string }[] = [];
  for (let t = 0; t <= dur; t += 2000) ticks.push({ x: Math.min(W - 26, x(t)), text: mmss(t) });
  const marks = (check.marks ?? []).map((m) => ({ x: x(m.at_ms), word: sayWord(m.word) }));
  return { W, H, top, base, bars, path, ticks, marks };
}
