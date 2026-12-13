import { type VoiceCheck, voiceCells, waveShape } from "./voicecheck";

function Face({ label }: { label: string }) {
  const mouth = label === "Confident" ? "M8.5 14.5q3.5 3 7 0" : label === "Unsure" || label === "Hedging" ? "M8.5 15.5q1.75-1.5 3.5 0t3.5 0" : "M8.5 15h7";
  return (
    <svg className="vc-face" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9.5" />
      <path d="M9 9.5v1M15 9.5v1" />
      <path d={mouth} />
    </svg>
  );
}

/* asker: "Gemini" only when Gemini Live carried the call. Never call the stub Gemini. */
export function VoiceCheckCard({ check, asker }: { check: VoiceCheck; asker: string }) {
  const w = waveShape(check);
  return (
    <section className="vc" data-label={check.label} aria-label="Voice check">
      <div className="vc-top">
        <Face label={check.label} />
        <div>
          <p className="vc-k">Answer certainty</p>
          <p className="vc-label">{check.label}</p>
          {check.tone ? <p className="vc-tone">Tone: {check.tone} ({check.tone_note || "estimated from pitch, loudness and pace"})</p> : null}
        </div>
      </div>
      <p className="vc-why">{check.why}</p>
      {w.bars.length ? (
        <>
          <svg className="vc-wave" viewBox={`0 0 ${w.W} ${w.H}`} role="img" aria-label="Pitch and volume over the answer">
            <g className="vc-bars">{w.bars.map((b, i) => <rect key={i} x={b.x} y={b.y} width={b.w} height={b.h} rx={0.5} />)}</g>
            {w.path ? <path className="vc-pitch" d={w.path} /> : null}
            {w.marks.map((m, i) => (
              <g className="vc-mark" key={i}>
                <path d={`M${m.x} ${w.top}V${w.base}`} />
                <text x={Math.min(w.W - 2, m.x + 3)} y={w.top + 9}>{m.word}</text>
              </g>
            ))}
            <g className="vc-axis">{w.ticks.map((t) => <text key={t.text} x={t.x} y={w.H - 2}>{t.text}</text>)}</g>
          </svg>
          <p className="vc-legend"><span className="vc-sw vc-sw-p" />Pitch<span className="vc-sw vc-sw-v" />Volume</p>
        </>
      ) : null}
      {check.outcome === "asked" ? (
        <div className="vc-asked">
          <p><b>Why {asker} asked again:</b> {(check.triggers ?? []).join(" · ")}</p>
          <p className="vc-q">{check.question}</p>
        </div>
      ) : null}
      <dl className="vc-stats">
        {voiceCells(check).map(([k, v]) => (
          <div key={k}><dt>{k}</dt><dd>{v}</dd></div>
        ))}
      </dl>
    </section>
  );
}
