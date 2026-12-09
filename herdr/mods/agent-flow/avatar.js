// Castlevania: Symphony of the Night animated sprite avatars for agents.
// Each agent is assigned a random SotN character on first sight (preferring ones not yet in use)
// and kept in shared state ("agent.avatars") so Sidebar, Metrics, and Flow show the same sprite.
// Source GIFs live in mods/agent-metrics/sprites/gifs/; run sprites/build.py after adding/swapping GIFs.
// Identical copies of this file live in agent-metrics/, agents-metrics/, and agent-flow/.
import { image } from "gpui-kit";
import { shared, setShared } from "herdr";
import { SPRITES } from "./sprites.js";

const KEY = "agent.avatars";
const BY_NAME = Object.fromEntries(SPRITES.map((s) => [s.name, s]));
const pending = {};
let flushing = false;

function flush() {
  if (flushing) return;
  flushing = true;
  Promise.resolve().then(() => {
    flushing = false;
    const cur = { ...(shared(KEY) ?? {}) };
    let changed = false;
    for (const [addr, v] of Object.entries(pending)) {
      if (!cur[addr]?.sprite || !BY_NAME[cur[addr].sprite]) {
        cur[addr] = v;
        changed = true;
      }
      delete pending[addr];
    }
    if (changed) setShared(KEY, cur);
  });
}

// Pick a sprite for a new agent, preferring sprites not currently assigned to other agents.
function pickSprite() {
  const used = new Set([
    ...Object.values(shared(KEY) ?? {}).map((v) => v?.sprite),
    ...Object.values(pending).map((v) => v?.sprite),
  ]);
  const pool = SPRITES.filter((s) => !used.has(s.name));
  const list = pool.length ? pool : SPRITES;
  return list[Math.floor(Math.random() * list.length)];
}

export function avatarOf(address) {
  const stored = (shared(KEY) ?? {})[address];
  if (stored?.sprite && BY_NAME[stored.sprite]) return BY_NAME[stored.sprite];
  if (!pending[address] || !BY_NAME[pending[address].sprite]) {
    pending[address] = { sprite: pickSprite().name };
    flush();
  }
  return BY_NAME[pending[address].sprite];
}

// Active agents animate their sprite; done stays full brightness inside the crimson aura; idle dims.
export const animated = (status) => status === "blocked" || status === "working" || status === "waiting" || status === "subagents";

const frameOf = (status, tick, count) => {
  if (count <= 1 || !animated(status)) return 0;
  if (status === "waiting" || status === "subagents") return Math.floor(tick / 2) % count;
  return tick % count;
};

// Square sprite sized to fit Sidebar (px=2 -> 22px), Flow compact (px=3 -> 27px),
// Metrics/Flow normal (px=4 -> 36px), and Metrics/Flow hero (px=5 -> 45px).
export function avatar(address, px = 3, status = "idle", tick = 0) {
  const spec = avatarOf(address);
  const frame = frameOf(status, tick, spec.frames);
  const size = px <= 2 ? 22 : px * 9;
  const el = image(`mods/agent-metrics/sprites/frames/${spec.name}/${frame}.png`).flex_none().w(size).h(size);
  return status === "idle" ? el.opacity(0.55) : el;
}
