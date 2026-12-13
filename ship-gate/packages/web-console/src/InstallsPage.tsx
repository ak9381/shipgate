/* Installs and security: the install gates in the console's gate list (the newest 20), newest first, and one in detail.
   Package names and finding text come from npm and OSV: untrusted, so they are only ever text nodes. */

import { clock, type Gate } from "./derive";
import { Hash } from "./Receipt";
import { VoiceCheckCard } from "./VoiceCheckCard";
import { CopyLine } from "./Setup";
import { allFindings, findingGroups, laptopLine, packageLabel, sourceLabel, spokenRisks, statusWord, timeline, TONE_WORD, toneOf, toolsLine, verdictLine, type Laptop, type Tone } from "./installs";

function Chip({ tone, children }: { tone: Tone; children: string }) {
  return <span className={`sev sev-${tone}`}>{children}</span>;
}

function Empty() {
  return (
    <section className="ins-empty glass" aria-labelledby="ins-empty-h">
      <h2 id="ins-empty-h">No installs checked yet</h2>
      <p>Ask the gate before an install. It checks the package and every dependency npm would add. When a person should look, it calls the phone.</p>
      <CopyLine text="shipgate install left-pad@1.3.0" label="Ask before one install" />
      <p className="ins-fine">
        Or put the install guard first on your PATH. Then a plain <span className="mono">npm install</span> asks the gate first and installs only on an allow.
      </p>
    </section>
  );
}

/* Each team laptop the viewer may see: the owner's, or only this trial's. Labels are text nodes only. */
function Laptops({ rows }: { rows: Laptop[] }) {
  return (
    <section className="ins-laptops glass" aria-labelledby="ins-laptops-h">
      <h2 id="ins-laptops-h">Laptops</h2>
      {rows.length ? (
        <ul>
          {rows.map((row) => (
            <li key={`${row.team ?? ""}|${row.laptop}`}>
              <span className="mono">{laptopLine(row)}</span>
              <span className="ins-fine">{`last seen ${clock(row.last_seen)}`}</span>
              {row.last_decision?.gate_id ? (
                <a className="link" href={`#/installs/${encodeURIComponent(row.last_decision.gate_id)}`}>
                  See the install
                </a>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="ins-fine">
          No laptop has checked in yet. Run <span className="mono">shipgate guard status</span> or <span className="mono">shipgate registry on</span> on a laptop.
        </p>
      )}
    </section>
  );
}

function Detail({ gate }: { gate: Gate }) {
  const tone = toneOf(gate);
  const spoken = spokenRisks(gate);
  const groups = findingGroups(gate);
  const all = allFindings(gate);
  const { steps, final } = timeline(gate);
  const liveRan = gate.live?.succeeded === true;
  const installed = gate.installed ?? {};
  const snapshot = Object.entries(installed.snapshot ?? {});
  return (
    <article className="ins-detail" aria-labelledby="ins-verdict">
      <header className={`ins-verdict glass tone-${tone}`}>
        <p className="ins-pkg mono">{packageLabel(gate)}</p>
        <h2 id="ins-verdict" tabIndex={-1}>
          {verdictLine(gate)}
        </h2>
        <p className="ins-meta">
          <Chip tone={tone}>{TONE_WORD[tone]}</Chip>
          <span>{statusWord(gate)}</span>
          <span className="mono">{gate.kind === "preinstall" ? "pre-install check" : "install check"}</span>
          <span className="ins-src">{sourceLabel(gate)}</span>
          {gate.laptop ? <span className="mono">{gate.laptop}</span> : null}
          <span className="mono">{clock(gate.created_at)}</span>
          <a className="link" href={`?gate=${encodeURIComponent(gate.id)}#/`}>
            See it on the Gate canvas
          </a>
        </p>
      </header>

      <section className="ins-sec glass" aria-labelledby="ins-said">
        <h3 id="ins-said">What the call is given</h3>
        {spoken.lines.length ? (
          <>
            <ol className="ins-said">
              {spoken.lines.map((line, index) => (
                <li key={index}>{line}</li>
              ))}
            </ol>
            {spoken.more ? <p className="ins-fine">{`${spoken.more} more on the phone screen.`}</p> : null}
            <p className="ins-fine">The call is given these reasons, most serious first. Gemini Live puts them in its own words.</p>
            {liveRan ? <p className="ins-fine">A Gemini Live call ran on this install.</p> : null}
            {toolsLine(gate) ? <p className="ins-fine">{toolsLine(gate)}</p> : null}
          </>
        ) : (
          <p className="ins-fine">Nothing to say. No check held this install.</p>
        )}
      </section>

      {gate.reviewer?.voice_check ? <VoiceCheckCard check={gate.reviewer.voice_check} asker={liveRan ? "Gemini" : "the gate"} /> : null}

      {groups.length ? (
        <section className="ins-sec glass" aria-labelledby="ins-groups">
          <h3 id="ins-groups">Findings by group</h3>
          {groups.map((group) => (
            <div className="ins-group" key={group.kind}>
              <p className="ins-group-h">
                <Chip tone={group.tone}>{TONE_WORD[group.tone]}</Chip>
                <b>{group.title}</b>
                <span className="mono">{group.rows.length}</span>
              </p>
              <ul>
                {group.rows.map((row, index) => (
                  <li key={index}>
                    <span>{row.text}</span>
                    {row.url ? (
                      <a className="link mono" href={row.url} target="_blank" rel="noopener noreferrer">
                        {row.id} on OSV.dev
                      </a>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      ) : null}

      <section className="ins-sec glass" aria-labelledby="ins-time">
        <h3 id="ins-time">Timeline</h3>
        <ol className="ins-steps">
          {steps.map((step) => (
            <li key={step.label} className={step.done ? "is-done" : ""}>
              <i aria-hidden="true" />
              <span>{step.label}</span>
              <span className="mono">{step.done ? (step.at ? clock(step.at) : "done") : final ? "not reached" : "not yet"}</span>
            </li>
          ))}
        </ol>
      </section>

      <section className="ins-sec glass" aria-labelledby="ins-recheck">
        <h3 id="ins-recheck">Re-check</h3>
        {installed.lockfile_sha256 ? (
          <dl className="ins-kv">
            <div>
              <dt>Lockfile</dt>
              <dd>
                <Hash hex={installed.lockfile_sha256} none="none" groups={4} />
              </dd>
            </div>
            {snapshot.map(([file, hex]) => (
              <div key={file}>
                <dt className="mono">{file}</dt>
                <dd>
                  <Hash hex={hex} none="none" groups={4} />
                </dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className="ins-fine">No lockfile hash yet. The gate records one after npm installs an allowed package.</p>
        )}
        <p className="ins-fine">
          If a rollback is refused on the laptop, run: <span className="mono">shipgate recheck --resolved {gate.id}</span>
        </p>
      </section>

      {all.length ? (
        <details className="ins-sec glass ins-all">
          <summary>{`All findings (${all.length})`}</summary>
          <ul>
            {all.map((line, index) => (
              <li key={index}>{line}</li>
            ))}
          </ul>
        </details>
      ) : null}
    </article>
  );
}

export function InstallsView({ gates, selected, laptops }: { gates: Gate[]; selected: string | null; laptops: { laptops: Laptop[]; scoped: boolean } }) {
  const shown = gates.find((gate) => gate.id === selected) ?? null;
  return (
    <div className="ins">
      <header className="ins-head">
        <h1>Installs and security</h1>
        <p>
          Every package install the gate checked. A malicious dependency blocks the install and the phone is told why. Known advisories and new packages hold it until you answer on the phone.
        </p>
      </header>
      {laptops.scoped ? <Laptops rows={laptops.laptops} /> : null}
      {gates.length ? (
        <div className="ins-cols">
          <nav className="ins-list glass" aria-label="Installs, newest first">
            <ul>
              {gates.map((gate) => {
                const tone = toneOf(gate);
                return (
                  <li key={gate.id}>
                    <a href={`#/installs/${gate.id}`} aria-current={gate.id === selected ? "page" : undefined}>
                      <span className="ins-row-pkg mono">{packageLabel(gate)}</span>
                      <span className="ins-row-meta">
                        <Chip tone={tone}>{TONE_WORD[tone]}</Chip>
                        <span>{statusWord(gate)}</span>
                        <span className="mono">{clock(gate.created_at)}</span>
                      </span>
                      <span className="ins-row-meta">
                        <span className="ins-src">{sourceLabel(gate)}</span>
                        {gate.laptop ? <span className="mono">{gate.laptop}</span> : null}
                      </span>
                    </a>
                    <a className="link ins-row-canvas" href={`?page=releases&gate=${encodeURIComponent(gate.id)}`}>
                      Open on the Gate canvas
                    </a>
                  </li>
                );
              })}
            </ul>
          </nav>
          {shown ? (
            <Detail key={shown.id} gate={shown} />
          ) : selected ? (
            <p className="ins-pick glass">That install is not on this server any more. The server may have restarted.</p>
          ) : (
            <p className="ins-pick glass">Pick an install to see what was found and what the phone says.</p>
          )}
        </div>
      ) : (
        <Empty />
      )}
    </div>
  );
}
