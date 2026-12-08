// How the Flow tab marks an active agent: the Castlevania SotN MP-refill blue aura and avatar.
//   "A": native. The sapphire/cyan aura strips rise and shimmer with .loop.
//   "B": stepped. Facets step one per tick alongside the sprite frames.
import { div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { avatar } from "./avatar.js";

export const MODE = "A";
export const needsTick = true;

const MANA = ["#0e2466", "#1842b0", "#286cf0", "#46a6ff", "#84e2ff", "#dcfbff", "#84e2ff", "#46a6ff", "#286cf0", "#1842b0"];
const EDGE = 3;
const facet = (i) => MANA[((i % MANA.length) + MANA.length) % MANA.length];

export function agentAvatar(address, px, status, tick) {
  return avatar(address, px, status, tick);
}

// Overlay for a w x h box: no size change, takes no clicks. Last child of a relative box.
export function activeEdge(w, h, tick) {
  return MODE === "A" ? slidingAura(w, h) : steppingAura(tick);
}

// A: SotN MP-refill aura strips rising upward along both sides and shimmering across top/bottom.
const F = 10, SHIFT = F * MANA.length, PERIOD = 1400;
function slidingAura(w, h) {
  const strip = (len, vertical, reverse) => {
    const count = Math.ceil((len + SHIFT) / F) + 1;
    const facets = Array.from({ length: count }, (_, i) => (vertical ? div().flex_none().w_full().h(F) : div().flex_none().h_full().w(F)).bg(facet(i)));
    const motion = { from: reverse ? -SHIFT : 0, to: reverse ? 0 : -SHIFT, period: PERIOD, easing: "linear" };
    return vertical
      ? v_flex().absolute().left(0).top(0).w(EDGE).h(count * F).children(facets).loop("top", motion)
      : h_flex().absolute().left(0).top(0).h(EDGE).w(count * F).children(facets).loop("left", motion);
  };
  const across = (el) => el.left(0).right(0).h(EDGE).overflow_hidden();
  const along = (el) => el.top(0).bottom(0).w(EDGE).overflow_hidden();
  // Both left and right strips rise upward (0 -> -SHIFT); subtle translucent blue wash pulses over the card.
  return div().absolute().inset_0()
    .child(div().absolute().inset_0().bg("#2474ff1c").loop("opacity", { from: 0.35, to: 1, period: 1100 }))
    .child(div().absolute().inset(EDGE).border(1).border_color("#68d4ff44"))
    .child(across(div().absolute().top(0)).child(strip(w + 8, false, false)))
    .child(along(div().absolute().right(0)).child(strip(h + 8, true, false)))
    .child(across(div().absolute().bottom(0)).child(strip(w + 8, false, true)))
    .child(along(div().absolute().left(0)).child(strip(h + 8, true, false)));
}

// B: stepped MP-refill aura matching Metrics/Agents.
const FX = 14, FY = 6;
function steppingAura(tick) {
  const mid = Math.floor(FX / 2);
  const hsegs = (count, pos) => Array.from({ length: count }, (_, i) => div().flex_1().h_full().bg(facet(pos(i))));
  const vsegs = (count, pos) => Array.from({ length: count }, (_, i) => div().flex_1().w_full().bg(facet(pos(i))));
  return div().absolute().inset_0().overflow_hidden()
    .child(div().absolute().inset_0().bg("#2474ff1c").loop("opacity", { from: 0.35, to: 1, period: 1100 }))
    .child(div().absolute().inset(EDGE).border(1).border_color("#68d4ff44"))
    .child(v_flex().absolute().inset_0().child(h_flex().w_full().h(EDGE).children(hsegs(FX, (i) => Math.abs(i - mid) + 4 - tick))))
    .child(h_flex().absolute().inset_0().justify_end().child(v_flex().h_full().w(EDGE).children(vsegs(FY, (i) => i + tick))))
    .child(v_flex().absolute().inset_0().justify_end().child(h_flex().w_full().h(EDGE).children(hsegs(FX, (i) => Math.abs(i - mid) - tick))))
    .child(h_flex().absolute().inset_0().child(v_flex().h_full().w(EDGE).children(vsegs(FY, (i) => i + tick))));
}
