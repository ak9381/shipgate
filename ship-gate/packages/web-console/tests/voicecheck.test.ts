/* Run: npm test. The voice check card's five stats and waveform shape. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { type VoiceCheck, voiceCells, waveShape } from "../src/voicecheck.ts";

const check: VoiceCheck = {
  label: "Hedging",
  why: "'I think' and 'maybe' are hedge words.",
  tone: "Calm",
  stats: { pitch_hz: 140, loudness_dbfs: -24, pace_wpm: 150, inflection: "Rising", hedge_count: 2, hedges: ["i think", "maybe"], speech_s: 5 },
  series: [[0, -30, 140], [40, -20, null], [80, -24, 150]],
  marks: [{ word: "i think", at_ms: 400 }],
  outcome: "asked",
  triggers: ["2 hedge words (I think, maybe)"],
  question: "You sounded unsure. What exactly did you check?",
};

test("five stats in card order, hedge count with the first hedge", () => {
  assert.deepEqual(voiceCells(check), [
    ["Pitch", "140 Hz"], ["Loudness", "-24 dBFS"], ["Pace", "150 wpm"], ["Inflection", "Rising"], ["Hedge words", "2 · I think"],
  ]);
});

test("missing numbers read not measured", () => {
  const none = { ...check, stats: { ...check.stats, pitch_hz: null, loudness_dbfs: null, pace_wpm: null, inflection: null, hedge_count: 0, hedges: [] } };
  assert.deepEqual(voiceCells(none).map(([, v]) => v), ["not measured", "not measured", "not measured", "not measured", "0"]);
});

test("waveform: a bar per point, pitch breaks on unvoiced points, ticks every 2 s", () => {
  const w = waveShape(check);
  assert.equal(w.bars.length, 3);
  assert.equal((w.path.match(/M/g) ?? []).length, 2);
  assert.deepEqual(w.ticks.map((t) => t.text), ["00:00", "00:02", "00:04"]);
  assert.equal(w.marks[0].word, "I think");
});
