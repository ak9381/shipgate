/* Layout of the workflow world and the camera math. Pure: no React. */

import type { NodeId } from "./flow";

export const WORLD_W = 3070;
export const WORLD_H = 1010;
/* Vertical span the camera keeps in view: from the group labels to the bottom of the record lane. */
const SPAN_TOP = 70;
const SPAN_BOTTOM = 970;
/* Half the height the camera frames around a card when it follows one lane. */
const FRAME_HALF = 170;
/* Room at the top of a followed frame for the step pill that floats over the canvas. */
const FRAME_PAD = 48;

export type Size = "main" | "child" | "lens";
export type Place = { id: NodeId; group: number; x: number; cy: number; w: number; size: Size; title: string; icon: string };

const STAGE_TITLES = ["Resolve", "Vulnerabilities", "Install behaviour", "Build and tests", "React security"];
const INSTALL_TITLES = ["Registry", "OSV.dev", "Publish age", "Install scripts", "Look alike name"];
const INSTALL_OUTCOME_TITLES = ["Installed", "Re-checked", "Rolled back", "Install held", "Install blocked"];
const INSTALL_OUTCOME_ICONS = ["check", "list", "cross", "held", "block"];
/* The install lane's first row, and the record lane under both lanes. */
export const INSTALL_CY = 520;
const RECORD_CY = 930;

export const LAYOUT: Place[] = [
  { id: "change", group: 1, x: 60, cy: 300, w: 240, size: "main", title: "Change", icon: "branch" },
  /* npm registry, OSV.dev and Install code live on Installs and security. */
  { id: "kind", group: 2, x: 380, cy: 300, w: 230, size: "child", title: "Checks", icon: "tag" },
  { id: "sandbox", group: 3, x: 690, cy: 300, w: 300, size: "main", title: "Sandbox", icon: "flask" },
  ...(["resolve", "vulns", "behave", "build", "react"] as const).map((id, index) => ({
    id,
    group: 3,
    x: 1070,
    cy: 164 + index * 68,
    w: 256,
    size: "child" as Size,
    title: STAGE_TITLES[index],
    icon: "",
  })),
  { id: "call", group: 4, x: 1400, cy: 300, w: 240, size: "main", title: "Call", icon: "phone" },
  { id: "reason", group: 5, x: 1730, cy: 300, w: 270, size: "main", title: "Reason", icon: "chat" },
  { id: "bind", group: 6, x: 2090, cy: 300, w: 240, size: "main", title: "Go", icon: "mic" },
  { id: "rehash", group: 6, x: 2420, cy: 300, w: 280, size: "main", title: "Re-hash", icon: "hash" },
  { id: "released", group: 7, x: 2800, cy: 164, w: 236, size: "child", title: "Released", icon: "rocket" },
  { id: "canary", group: 7, x: 2800, cy: 232, w: 236, size: "child", title: "Canary", icon: "ring" },
  { id: "refused", group: 7, x: 2800, cy: 300, w: 236, size: "child", title: "Refused 409", icon: "cross" },
  { id: "held", group: 7, x: 2800, cy: 368, w: 236, size: "child", title: "Held", icon: "held" },
  { id: "blocked", group: 7, x: 2800, cy: 436, w: 236, size: "child", title: "Blocked", icon: "block" },
  /* The install lane, under the release lane. It joins the same Call, Reason and Go, then has its own outcomes. */
  { id: "package", group: 1, x: 40, cy: INSTALL_CY + 136, w: 250, size: "main", title: "Package", icon: "box" },
  ...(["pkg_registry", "pkg_osv", "pkg_age", "pkg_scripts", "pkg_typo"] as const).map((id, index) => ({
    id,
    group: 2,
    x: 380,
    cy: INSTALL_CY + index * 68,
    w: 256,
    size: "child" as Size,
    title: INSTALL_TITLES[index],
    icon: "",
  })),
  ...(["installed", "rechecked", "rolled_back_install", "held_install", "blocked_install"] as const).map((id, index) => ({
    id,
    group: 7,
    x: 2800,
    cy: INSTALL_CY + index * 68,
    w: 236,
    size: "child" as Size,
    title: INSTALL_OUTCOME_TITLES[index],
    icon: INSTALL_OUTCOME_ICONS[index],
  })),
  { id: "audit", group: 8, x: 1400, cy: RECORD_CY, w: 240, size: "lens", title: "Audit chain", icon: "list" },
  { id: "cloud", group: 8, x: 1730, cy: RECORD_CY, w: 270, size: "lens", title: "Cloud Logging", icon: "cloud" },
  { id: "latency", group: 8, x: 2090, cy: RECORD_CY, w: 180, size: "lens", title: "Latency", icon: "gauge" },
  { id: "cost", group: 8, x: 2300, cy: RECORD_CY, w: 160, size: "lens", title: "Cost", icon: "coin" },
  { id: "approvers", group: 8, x: 2490, cy: RECORD_CY, w: 190, size: "lens", title: "Approvers", icon: "users" },
];

export const PLACE: Record<string, Place> = Object.fromEntries(LAYOUT.map((place) => [place.id, place]));

export const GROUPS: { n: number; name: string; x: number; w: number }[] = [
  { n: 1, name: "Change", x: 60, w: 240 },
  { n: 2, name: "Checks", x: 380, w: 230 },
  { n: 3, name: "Sandbox", x: 690, w: 636 },
  { n: 4, name: "Call", x: 1400, w: 240 },
  { n: 5, name: "Reason", x: 1730, w: 270 },
  { n: 6, name: "Go", x: 2090, w: 610 },
  { n: 7, name: "Outcome", x: 2800, w: 236 },
];

/* The record bus runs under both lanes. Only the shared middle drops to it: the lanes' own cards would cross it. */
export const BUS_Y = 885;
export const BUS_DROPS: NodeId[] = ["reason", "bind"];

export type Cam = { x: number; y: number; z: number };
export type Area = { left: number; top: number; right: number; bottom: number };

export function fitCam(area: Area): Cam {
  const width = area.right - area.left;
  const height = area.bottom - area.top;
  const z = Math.max(0.2, Math.min((width - 64) / WORLD_W, (height - 24) / (SPAN_BOTTOM - SPAN_TOP)));
  /* Spare height goes mostly below the map, so it sits near the heading, not in the middle of an empty band. */
  const spare = Math.max(0, height - (SPAN_BOTTOM - SPAN_TOP) * z);
  return { z, x: area.left + (width - WORLD_W * z) / 2, y: area.top + Math.min(spare / 2, 64) - SPAN_TOP * z };
}

export function followZoom(area: Area): number {
  return Math.max(0.72, Math.min(1, (area.bottom - area.top - 16) / (SPAN_BOTTOM - SPAN_TOP)));
}

export function boxOf(ids: NodeId[]): { x1: number; x2: number; y1: number; y2: number } | null {
  const places = ids.map((id) => PLACE[id]).filter(Boolean);
  if (!places.length) return null;
  return {
    x1: Math.min(...places.map((place) => place.x)),
    x2: Math.max(...places.map((place) => place.x + place.w)),
    y1: Math.min(...places.map((place) => place.cy)) - FRAME_HALF,
    y2: Math.max(...places.map((place) => place.cy)) + FRAME_HALF,
  };
}

export function clampCam(cam: Cam, area: Area): Cam {
  const width = area.right - area.left;
  const worldW = WORLD_W * cam.z;
  let x = cam.x;
  if (worldW + 160 <= width) x = area.left + (width - worldW) / 2;
  else x = Math.min(area.left + 80, Math.max(area.right - 80 - worldW, x));
  const worldTop = SPAN_TOP * cam.z;
  const worldBottom = SPAN_BOTTOM * cam.z;
  const y = Math.min(area.bottom - 120 - worldTop, Math.max(area.top + 60 - worldBottom, cam.y));
  return { ...cam, x, y };
}

export function followCam(ids: NodeId[], area: Area, zoom?: number): Cam | null {
  const box = boxOf(ids);
  if (!box) return null;
  const width = area.right - area.left;
  /* A wide frame (a check and its outcome card far apart) zooms out until both fit. */
  const z = zoom ?? Math.max(0.2, Math.min(followZoom(area), (width - 64) / Math.max(1, box.x2 - box.x1)));
  const height = area.bottom - area.top;
  const cx = (box.x1 + box.x2) / 2;
  /* The whole span fits: centre it. Else centre the frame, so the lane being followed stays on screen. */
  /* A phone's strip of canvas is too short to spare the pad. */
  const pad = height > 320 ? FRAME_PAD : 0;
  const z2 = Math.min(z, (height - pad - 24) / Math.max(1, box.y2 - box.y1));
  const fits = (SPAN_BOTTOM - SPAN_TOP) * z2 <= height;
  const y = fits ? area.top + (height - (SPAN_BOTTOM - SPAN_TOP) * z2) / 2 - SPAN_TOP * z2 : area.top + pad + (height - pad) / 2 - ((box.y1 + box.y2) / 2) * z2;
  const cam = { z: z2, x: area.left + width / 2 - cx * z2, y };
  return clampCam(cam, area);
}

/* Is the box fully inside the free area at this camera? */
export function inView(ids: NodeId[], cam: Cam, area: Area): boolean {
  const box = boxOf(ids);
  if (!box) return true;
  const left = cam.x + box.x1 * cam.z;
  const right = cam.x + box.x2 * cam.z;
  return left >= area.left - 2 && right <= area.right + 2;
}

