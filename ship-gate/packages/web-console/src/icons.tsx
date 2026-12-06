/* One stroke icon set on a 16 px grid, 1.6 px stroke. Decorative: every icon sits beside a word. */

const ICON: Record<string, string> = {
  check: "M3 8.5l3.2 3.2L13 4.8",
  cross: "M4 4l8 8M12 4l-8 8",
  stop: "M5.5 3.5h5a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-5a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2z",
  pause: "M5.5 3.5v9M10.5 3.5v9",
  chev: "M4.5 6.5L8 10l3.5-3.5",
  right: "M6 3.5L10.5 8 6 12.5",
  back: "M13 8H3.5M7.5 4L3.5 8l4 4",
  phone: "M6.5 1.5h3a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2zM7.2 12h1.6",
  eq: "M4 6h8M4 10h8",
  ne: "M4 6h8M4 10h8M10.5 3l-5 10",
  wait: "M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM8 5v3.2l2 1.3",
  branch: "M5 2.5v11M5 10.5a3 3 0 0 0 3-3h1.5a2 2 0 0 0 2-2M11.5 3.5a1.5 1.5 0 1 1 0 .01M5 13.5",
  box: "M8 1.8l5.5 3v6.4L8 14.2l-5.5-3V4.8zM2.5 4.8L8 7.8l5.5-3M8 7.8v6.4",
  shield: "M8 1.8l5 2v4c0 3-2.2 5.2-5 6.4-2.8-1.2-5-3.4-5-6.4v-4z",
  term: "M2.5 3h11v10h-11zM5 6.5l2 1.5-2 1.5M8.5 10H11",
  tag: "M2.5 2.5h5.2l5.8 5.8-5.2 5.2-5.8-5.8zM5.3 5.3h.01",
  flask: "M6 1.8h4M6.6 1.8v4.4L2.8 12.6a1 1 0 0 0 .9 1.6h8.6a1 1 0 0 0 .9-1.6L9.4 6.2V1.8M4.6 9.6h6.8",
  chat: "M2.5 3h11v7.5H7l-3 2.7v-2.7H2.5z",
  mic: "M8 1.8a2 2 0 0 1 2 2v4a2 2 0 0 1-4 0v-4a2 2 0 0 1 2-2zM3.8 7.6a4.2 4.2 0 0 0 8.4 0M8 11.8v2.4",
  hash: "M6 2l-1.4 12M11.4 2L10 14M2.8 5.6h11M2.2 10.4h11",
  rocket: "M8 1.8c2.6 1.6 3.6 4.4 3 7.6l-1.6 1.6H6.6L5 9.4C4.4 6.2 5.4 3.4 8 1.8zM6.6 11v2.6M9.4 11v2.6M8 6.2h.01",
  ring: "M3 11a5.5 5.5 0 0 1 10 0M8 11l2.2-3",
  list: "M5.5 4h8M5.5 8h8M5.5 12h8M2.5 4h.01M2.5 8h.01M2.5 12h.01",
  cloud: "M4.6 12.5h7a2.6 2.6 0 0 0 .3-5.2 4 4 0 0 0-7.7-.9 3 3 0 0 0 .4 6.1z",
  gauge: "M2.6 11.5a5.6 5.6 0 1 1 10.8 0M8 9.8l2.4-3",
  coin: "M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM9.8 6.2C9.4 5.6 8.8 5.3 8 5.3c-1 0-1.8.5-1.8 1.3 0 1.9 3.6.9 3.6 2.8 0 .8-.8 1.3-1.8 1.3-.8 0-1.5-.3-1.9-1M8 4.2v1.1M8 10.7v1.1",
  users: "M6 7.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4zM2 13.5c.3-2.4 1.9-3.8 4-3.8s3.7 1.4 4 3.8M10.6 2.9a2.2 2.2 0 0 1 0 4.2M12 9.9c1.2.5 1.9 1.7 2 3.6",
  scale: "M8 2v12M4.5 14h7M3 4.5h10M3 4.5L1.5 9h3zM13 4.5L11.5 9h3zM1.5 9a1.5 1.5 0 0 0 3 0M11.5 9a1.5 1.5 0 0 0 3 0",
  target: "M8 2.8a5.2 5.2 0 1 0 0 10.4 5.2 5.2 0 0 0 0-10.4zM8 1v2M8 13v2M1 8h2M13 8h2M8 7.2a.8.8 0 1 0 0 1.6.8.8 0 0 0 0-1.6z",
  fit: "M2.5 5.5v-3h3M10.5 2.5h3v3M13.5 10.5v3h-3M5.5 13.5h-3v-3",
  play: "M5 3.2v9.6L12.5 8z",
  keys: "M2 4.5h12v7H2zM4.5 7h.01M7 7h.01M9.5 7h.01M12 7h.01M5 9.5h6",
  out: "M9 2.5h4.5V7M13.5 2.5L7.5 8.5M11.5 9.5v3.5h-9v-9H6",
  held: "M6 3.5v9M10 3.5v9",
  block: "M4 4h8v8H4z",
  repo: "M3.5 12.5v-9A1.5 1.5 0 0 1 5 2h7.5v9H5a1.5 1.5 0 0 0 0 3h7.5M6.5 5H10",
  pipe: "M2 8a1.5 1.5 0 1 0 3 0 1.5 1.5 0 0 0-3 0zM5 8h2.5M7.5 8a1.5 1.5 0 1 0 3 0 1.5 1.5 0 0 0-3 0zM10.5 8H14M12.2 6.2L14 8l-1.8 1.8",
  lock: "M4 7.5h8v6H4zM5.8 7.5V5.2a2.2 2.2 0 0 1 4.4 0v2.3",
};

export function Icon({ name, size = 16, width = 1.6 }: { name: string; size?: number; width?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICON[name] ?? ""} />
    </svg>
  );
}
