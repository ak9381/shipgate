import type { Flap, Tone } from "./derive";

/* The state word. One word in ink; the state colour lives only in the small dot, the rail and the receipt.
   The key carries the word, so a change remounts the span and plays the one authored moment:
   opacity and a 6 px blur clearing over 320 ms, then the REFUSED rule drawing left to right.
   prefers-reduced-motion turns both off in CSS. */
export function SplitFlap({ word, tone, size = "row" }: { word: Flap; tone: Tone; size?: "row" | "compact" }) {
  return (
    <p className={`word word-${size} tone-${tone}`} role="status" aria-label={`Gate state ${word}`}>
      <i className="sdot" aria-hidden="true" />
      <span key={word} aria-hidden="true">
        {word}
      </span>
    </p>
  );
}
