/* The workflow canvas: every card of the gate, joined by curved edges, in one pannable world.
   Hand rolled: absolutely placed cards plus one SVG of cubic paths. No graph library.
   Cards are links to their pages (#/node/<id>), never buttons. */

import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { Icon } from "./icons";
import { BUS_DROPS, BUS_Y, GROUPS, INSTALL_CY, LAYOUT, PLACE, WORLD_H, WORLD_W, type Cam, type Place } from "./camera";
import type { EdgeDef, EState, Journey, NodeId, NState, NView } from "./flow";
import { INSTALL_CHECK_IDS, INSTALL_IDS, INSTALL_OUTCOME_IDS, laneDim, type Lane } from "./lanes";

const INSTALL_CARDS = new Set<string>([...INSTALL_IDS, ...INSTALL_OUTCOME_IDS]);
const INSTALL_CHECKS = new Set<string>(INSTALL_CHECK_IDS);
const INSTALL_OUTCOMES = new Set<string>(INSTALL_OUTCOME_IDS);
const LIT = new Set<EState>(["done", "act", "no"]);
/* The install checks merge here, then run under the release lane into the bottom of Call. */
const MERGE_X = 720;
const MERGE_Y = INSTALL_CY + 136;
/* Go's install outcomes hang off one trunk between Go and Re-hash. */
const TRUNK_X = 2375;

function curve(x1: number, y1: number, x2: number, y2: number): string {
  const dx = (x2 - x1) / 2;
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

function edgePath(edge: EdgeDef): string {
  const a = PLACE[edge.from];
  const b = PLACE[edge.to];
  if (edge.kind === "lane") return `M ${a.x + a.w} ${a.cy} L ${b.x} ${b.cy}`;
  if (INSTALL_CHECKS.has(edge.from) && edge.to === "call") {
    const x = b.x + b.w / 2;
    return `${curve(a.x + a.w, a.cy, MERGE_X, MERGE_Y)} L ${x - 24} ${MERGE_Y} C ${x} ${MERGE_Y}, ${x} ${MERGE_Y}, ${x} ${MERGE_Y - 24} L ${x} ${b.cy}`;
  }
  if (edge.from === "bind" && INSTALL_OUTCOMES.has(edge.to) && edge.kind === "main") {
    return `M ${a.x + a.w} ${a.cy} L ${TRUNK_X - 24} ${a.cy} C ${TRUNK_X} ${a.cy}, ${TRUNK_X} ${a.cy}, ${TRUNK_X} ${a.cy + 24} L ${TRUNK_X} ${b.cy - 24} C ${TRUNK_X} ${b.cy}, ${TRUNK_X} ${b.cy}, ${TRUNK_X + 24} ${b.cy} L ${b.x} ${b.cy}`;
  }
  /* A blocked install jumps from its check to its ending under the install lane. */
  if (edge.kind === "taken" && INSTALL_OUTCOMES.has(edge.to)) {
    const x1 = a.x + a.w / 2;
    const yl = INSTALL_CY + 4 * 68 + 56;
    return `M ${x1} ${a.cy} L ${x1} ${yl - 24} C ${x1} ${yl}, ${x1} ${yl}, ${x1 + 24} ${yl} L ${b.x - 72} ${yl} C ${b.x - 30} ${yl}, ${b.x - 30} ${b.cy}, ${b.x} ${b.cy}`;
  }
  /* A jump to an ending far to the right runs under the main row, not through the cards. */
  if (edge.kind === "taken" && b.x - (a.x + a.w) > 500) {
    const x1 = a.x + a.w / 2;
    const yl = 474;
    return `M ${x1} ${a.cy} L ${x1} ${yl - 24} C ${x1} ${yl}, ${x1} ${yl}, ${x1 + 24} ${yl} L ${b.x - 72} ${yl} C ${b.x - 30} ${yl}, ${b.x - 30} ${b.cy}, ${b.x} ${b.cy}`;
  }
  return curve(a.x + a.w, a.cy, b.x, b.cy);
}

function midpoint(edge: EdgeDef): { x: number; y: number } {
  const a = PLACE[edge.from];
  const b = PLACE[edge.to];
  return { x: (a.x + a.w + b.x) / 2, y: (a.cy + b.cy) / 2 };
}

const MARK_ICON: Partial<Record<NState, string>> = { ok: "check", no: "cross" };

function StateMark({ state }: { state: NState }) {
  const icon = MARK_ICON[state];
  if (icon) return <Icon name={icon} size={12} width={2} />;
  if (state === "run") return <span className="dots3" aria-hidden="true" />;
  return <i className="nd-dot" aria-hidden="true" />;
}

function NodeCard({
  place,
  view,
  title,
  href,
  dim,
  onOpen,
  children,
}: {
  place: Place;
  view: NView;
  title: string;
  href: string;
  dim: boolean;
  onOpen: (id: NodeId) => void;
  children?: ReactNode;
}) {
  const lens = place.size === "lens";
  const label = lens ? `${title}, ${view.fact ?? ""}. Open its page.` : `${title}, ${view.word || "to come"}. Open its page.`;
  return (
    <a
      href={href}
      className={`nd nd-${place.size} st-${view.state}${view.active ? " is-active" : ""}${dim ? " is-lane-dim" : ""}`}
      style={{ left: place.x, top: place.cy, width: lens ? undefined : place.w, minWidth: lens ? place.w : undefined }}
      aria-label={label}
      data-node={place.id}
      onClick={() => onOpen(place.id)}
    >
      <span className="nd-head">
        {place.icon ? (
          <span className="nd-icon">
            <Icon name={place.icon} size={lens ? 14 : 15} />
          </span>
        ) : null}
        <span className="nd-title">{title}</span>
        {lens ? (
          <span className="nd-fact mono">{view.fact}</span>
        ) : (
          <span className="nd-state">
            <StateMark state={view.state} />
            <span className="nd-word">{view.word}</span>
          </span>
        )}
      </span>
      {lens ? null : (
        <>
          <span className="nd-line">{view.line}</span>
          {view.note ? <span className="nd-fact">{view.note}</span> : null}
          {view.fact && place.size === "main" ? <span className="nd-fact mono">{view.fact}</span> : null}
          {view.active && view.rows?.length ? (
            <span className="nd-rows">
              {view.rows.map((row, index) => (
                <span className={`nd-row${row.denied ? " is-denied" : ""}`} key={index}>
                  <span className="k">{row.k}</span>
                  <span className="v">
                    {row.denied ? <i className="sdot" aria-hidden="true" /> : null}
                    {row.denied ? <span className="vh">denied: </span> : null}
                    {row.v}
                    {row.m ? <span className="m mono">{row.m}</span> : null}
                  </span>
                </span>
              ))}
            </span>
          ) : null}
          {children}
        </>
      )}
    </a>
  );
}

type Pulse = { id: string; key: number; d: string; back?: boolean };

function EdgeLayer({ edges, states, reduced, dim }: { edges: EdgeDef[]; states: Record<string, EState>; reduced: boolean; dim: (id: NodeId) => boolean }) {
  const prev = useRef<Record<string, EState>>({});
  const [pulses, setPulses] = useState<Pulse[]>([]);

  /* A dot runs each edge that just turned done (600 ms); a bare go sends one dot to the cross and back. */
  useEffect(() => {
    const before = prev.current;
    prev.current = states;
    if (reduced || !Object.keys(before).length) return;
    const fresh: Pulse[] = [];
    let stagger = 0;
    for (const edge of edges) {
      const now = states[edge.id];
      const was = before[edge.id];
      if (now === was) continue;
      if (now === "done" && (was === "act" || was === "idle")) fresh.push({ id: edge.id, key: Date.now() + stagger++, d: edgePath(edge) });
      if (now === "no" && edge.id === "reason>bind") fresh.push({ id: edge.id, key: Date.now() + stagger++, d: edgePath(edge), back: true });
    }
    if (!fresh.length) return;
    const start = window.setTimeout(() => setPulses((list) => [...list, ...fresh]), 0);
    const stop = window.setTimeout(() => setPulses((list) => list.filter((pulse) => !fresh.some((item) => item.key === pulse.key))), 900);
    return () => {
      window.clearTimeout(start);
      window.clearTimeout(stop);
    };
  }, [edges, states, reduced]);

  const audit = PLACE.audit;
  const lanes: string[] = [`M ${audit.x + audit.w / 2} ${BUS_Y} L 2560 ${BUS_Y}`];
  for (const id of BUS_DROPS) {
    const place = PLACE[id];
    lanes.push(`M ${place.x + place.w / 2} ${place.cy + 30} L ${place.x + place.w / 2} ${BUS_Y}`);
  }
  lanes.push(`M ${audit.x + audit.w / 2} ${BUS_Y} L ${audit.x + audit.w / 2} ${audit.cy - 20}`);

  return (
    <svg className="edges" width={WORLD_W} height={WORLD_H} viewBox={`0 0 ${WORLD_W} ${WORLD_H}`} aria-hidden="true">
      <path className="bus" d={lanes.join(" ")} />
      {/* Lit edges draw last, so a shared trunk shows its lit state over a resting one. */}
      {[...edges].sort((a, b) => Number(LIT.has(states[a.id] ?? "idle")) - Number(LIT.has(states[b.id] ?? "idle"))).map((edge) => {
        const state = states[edge.id] ?? "idle";
        const d = edgePath(edge);
        return (
          <g key={edge.id} className={`e e-${state}${dim(edge.from) || dim(edge.to) ? " is-lane-dim" : ""}`}>
            {state === "done" ? <path className="halo" d={d} /> : null}
            <path className="line" d={d} />
            {state === "no" && edge.kind === "main" ? (
              <g className="xmark" transform={`translate(${midpoint(edge).x} ${midpoint(edge).y})`}>
                <circle r="9" />
                <path d="M -3.5 -3.5 L 3.5 3.5 M 3.5 -3.5 L -3.5 3.5" />
              </g>
            ) : null}
          </g>
        );
      })}
      {pulses.map((pulse) => (
        <circle key={pulse.key} className="pulse-dot" r="3">
          {pulse.back ? (
            <animateMotion dur="0.5s" repeatCount="1" fill="freeze" path={pulse.d} keyPoints="0;0.46;0" keyTimes="0;0.5;1" calcMode="linear" />
          ) : (
            <animateMotion dur="0.6s" repeatCount="1" fill="freeze" path={pulse.d} />
          )}
          <animate attributeName="opacity" values="1;1;0" keyTimes="0;0.85;1" dur={pulse.back ? "0.5s" : "0.6s"} fill="freeze" />
        </circle>
      ))}
    </svg>
  );
}

export function Canvas({
  view,
  edges,
  edgeState,
  journey,
  cam,
  far,
  reduced,
  moving,
  dimmed,
  panelLeft,
  hidden,
  onPan,
  onOpen,
  onFocusCard,
  rehash,
  lane,
  installHref,
}: {
  view: Record<NodeId, NView>;
  edges: EdgeDef[];
  edgeState: Record<string, EState>;
  journey: Journey;
  cam: Cam;
  far: boolean;
  reduced: boolean;
  moving: boolean;
  dimmed: boolean;
  panelLeft: number | null;
  hidden: boolean;
  onPan: (next: (cam: Cam) => Cam) => void;
  onOpen: (id: NodeId) => void;
  onFocusCard: (id: NodeId) => void;
  rehash: ReactNode;
  /* The selected gate's lane. Null with nothing selected: both lanes show at rest, none dimmed. */
  lane: Lane | null;
  installHref: string;
}) {
  const ref = useRef<HTMLElement>(null);
  const drag = useRef<{ x: number; y: number; id: number } | null>(null);
  const [dragging, setDragging] = useState(false);

  /* Wheel: pan by default; zoom only on a pinch (ctrlKey) or ctrl/cmd + wheel. Never scrolls the page. */
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      if (event.ctrlKey || event.metaKey) {
        const rect = el.getBoundingClientRect();
        const px = event.clientX - rect.left;
        const py = event.clientY - rect.top;
        onPan((current) => {
          const z = Math.min(1.6, Math.max(0.25, current.z * Math.exp(-event.deltaY * 0.004)));
          return { z, x: px - ((px - current.x) / current.z) * z, y: py - ((py - current.y) / current.z) * z };
        });
      } else {
        onPan((current) => ({ ...current, x: current.x - (event.shiftKey ? event.deltaY : event.deltaX), y: current.y - (event.shiftKey ? 0 : event.deltaY) }));
      }
    };
    /* Focus on an off screen card must not scroll the clipped viewport; the camera moves instead. */
    const onScroll = () => {
      if (el.scrollLeft || el.scrollTop) {
        el.scrollLeft = 0;
        el.scrollTop = 0;
      }
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    el.addEventListener("scroll", onScroll);
    return () => {
      el.removeEventListener("wheel", onWheel);
      el.removeEventListener("scroll", onScroll);
    };
  }, [onPan]);

  function down(event: ReactPointerEvent<HTMLElement>) {
    if ((event.target as HTMLElement).closest("a, button, input")) return;
    if (event.button !== 0) return;
    drag.current = { x: event.clientX, y: event.clientY, id: event.pointerId };
    setDragging(true);
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }
  function move(event: ReactPointerEvent<HTMLElement>) {
    const start = drag.current;
    if (!start || start.id !== event.pointerId) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    drag.current = { ...start, x: event.clientX, y: event.clientY };
    onPan((current) => ({ ...current, x: current.x + dx, y: current.y + dy }));
  }
  function up(event: ReactPointerEvent<HTMLElement>) {
    if (drag.current?.id === event.pointerId) {
      drag.current = null;
      setDragging(false);
    }
  }
  function key(event: ReactKeyboardEvent<HTMLElement>) {
    if (event.target !== event.currentTarget) return;
    const step = 80;
    const moves: Record<string, (cam: Cam) => Cam> = {
      ArrowLeft: (c) => ({ ...c, x: c.x + step }),
      ArrowRight: (c) => ({ ...c, x: c.x - step }),
      ArrowUp: (c) => ({ ...c, y: c.y + step }),
      ArrowDown: (c) => ({ ...c, y: c.y - step }),
    };
    const fn = moves[event.key];
    if (fn) {
      event.preventDefault();
      onPan(fn);
    }
  }

  const activeGroup = journey.outcome ? 7 : journey.step;
  const dim = (id: NodeId) => lane != null && laneDim(lane, id);
  return (
    <main
      ref={ref}
      className={`canvas${far ? " far" : ""}${dimmed ? " is-dim" : ""}${dragging ? " is-dragging" : ""}`}
      aria-label="Gate workflow"
      hidden={hidden}
      tabIndex={0}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
      onKeyDown={key}
      style={panelLeft != null ? ({ "--panel-left": `${panelLeft}px` } as CSSProperties) : undefined}
    >
      <p className="vh">Two lanes, release and install, share Call, Reason and Go. Each card is a link to its own page. Use Tab to move through the cards. Arrow keys pan the view when it has focus.</p>
      <div
        className={`world${moving && !reduced ? " is-moving" : ""}`}
        style={{ transform: `translate3d(${cam.x}px, ${cam.y}px, 0) scale(${cam.z})`, width: WORLD_W, height: WORLD_H }}
      >
        <div className="grid" aria-hidden="true" />
        <EdgeLayer edges={edges} states={edgeState} reduced={reduced} dim={dim} />
        {GROUPS.map((group) => {
          const done = group.n < 7 && journey.marks[group.n - 1] === "done";
          const current = group.n === activeGroup;
          return (
            <div className={`glabel${current ? " is-current" : ""}${done ? " is-done" : ""}`} key={group.n} style={{ left: group.x, width: group.w }} aria-hidden="true">
              {group.n < 7 ? <span className="ring">{group.n}</span> : null}
              <span>{group.n === 6 && lane === "install" ? "Allow" : group.name}</span>
            </div>
          );
        })}
        <p className="bus-note mono" aria-hidden="true" style={{ left: 1400, top: PLACE.audit.cy + 40 }}>
          record: every step writes one chained event
        </p>
        <p className={`lane-tag${lane === "install" ? " is-lane-dim" : ""}`} aria-hidden="true" style={{ left: PLACE.change.x, top: PLACE.change.cy - 90 }}>
          Release lane
        </p>
        <p className={`lane-tag${lane === "release" ? " is-lane-dim" : ""}`} aria-hidden="true" style={{ left: PLACE.package.x, top: PLACE.package.cy - 90 }}>
          Install lane
        </p>
        {LAYOUT.map((place) => (
          <div className="nd-slot" key={place.id} onFocusCapture={() => onFocusCard(place.id)}>
            <NodeCard
              place={place}
              view={view[place.id]}
              title={place.id === "bind" && lane === "install" ? "Allow" : place.title}
              href={INSTALL_CARDS.has(place.id) ? installHref : `#/node/${place.id}`}
              dim={dim(place.id)}
              onOpen={onOpen}
            >
              {place.id === "rehash" && view.rehash.receipt && view.rehash.active ? rehash : null}
            </NodeCard>
          </div>
        ))}
        {LAYOUT.filter((place) => place.group === 7 && view[place.id].active).map((place) => (
          <span key={`ring-${place.id}`} className="outcome-ring" aria-hidden="true" style={{ left: place.x, top: place.cy, width: place.w }} />
        ))}
      </div>
    </main>
  );
}
