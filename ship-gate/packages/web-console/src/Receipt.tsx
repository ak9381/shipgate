/* The receipt: what the yes was bound to, and what the release call hashed. Used on the Re-hash card,
   in the dock at an outcome, and on the Re-hash page. A changed group is underlined and filled, never colour alone. */

import type { Gate } from "./derive";
import { hexGroups, receiptOf, type Compare } from "./digest";
import { Icon } from "./icons";

export function Hash({ hex, against, none, groups = 3 }: { hex: string; against?: string; none: string; groups?: number }) {
  const list = hexGroups(hex, groups);
  if (!list.length) {
    return (
      <span className="hash">
        <i className="none">{none}</i>
      </span>
    );
  }
  const other = against ? hexGroups(against, groups) : null;
  return (
    <span className="hash">
      {list.map((group, index) =>
        other && other[index] !== group ? (
          <mark key={index} aria-label={`${group}, changed`}>
            {group}
          </mark>
        ) : (
          <i key={index}>{group}</i>
        ),
      )}
    </span>
  );
}

export function CompareMark({ compare, size = 16 }: { compare: Compare; size?: number }) {
  const label = compare === "ne" ? "does not match" : compare === "eq" ? "matches" : "nothing to compare yet";
  return (
    <span className={`cmp cmp-${compare}`} role="img" aria-label={label}>
      <Icon name={compare === "ne" ? "ne" : compare === "eq" ? "eq" : "wait"} size={size} />
    </span>
  );
}

/* Two lines: Said yes to / Build now, with the compare mark. */
export function Digest({ gate, groups = 3, className = "" }: { gate: Gate; groups?: number; className?: string }) {
  const r = receiptOf(gate);
  return (
    <div className={`digest ${className}`}>
      <div className="digest-row">
        <span className="lab">Said yes to</span>
        <Hash hex={r.said} none="no yes yet" groups={groups} />
      </div>
      <div className="digest-row">
        <span className="lab">Build now</span>
        <Hash hex={r.now} against={r.compare === "ne" ? r.said : undefined} none={r.said ? "not hashed yet" : "none yet"} groups={groups} />
        <CompareMark compare={r.compare} size={13} />
      </div>
    </div>
  );
}
