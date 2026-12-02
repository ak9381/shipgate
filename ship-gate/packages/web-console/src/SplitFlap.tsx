import type { Flap, Tone } from "./derive";

const SLOTS = 7; // REFUSED is the longest word; every state uses the same seven tiles.

/* The signature move. Letters flip top-down in sequence when the word changes.
   The key carries the letter, so only tiles whose letter changed remount and flip.
   prefers-reduced-motion turns the flip off in CSS. */
export function SplitFlap({ word, tone, size = "row" }: { word: Flap; tone: Tone; size?: "row" | "compact" }) {
  const letters = word.padEnd(SLOTS, " ").split("");
  return (
    <span className={`flap flap-${tone} flap-${size}`} role="img" aria-label={word}>
      {letters.map((letter, index) => (
        <span
          className={letter === " " ? "tile tile-blank" : "tile"}
          key={`${index}-${letter}`}
          style={{ animationDelay: `${index * 40}ms` }}
          aria-hidden="true"
        >
          {letter}
        </span>
      ))}
    </span>
  );
}
