// How the Flow tab marks active agents: Castlevania SotN auras and avatars.
//   - "mana":  MP-refill blue aura (working)
//   - "solar": Golden-yellow Summon/Familiar aura (subagents are working)
//   - "blood": Dark Metamorphosis crimson aura (completed task / needs your input)
//   "A": native sliding aura strips (.loop); "B": stepped facets.
import { div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { avatar } from "./avatar.js";

export const MODE = "A";
export const needsTick = true;

const AURA = {
  mana: {
    ramp: ["#0e2466", "#1842b0", "#286cf0", "#46a6ff", "#84e2ff", "#dcfbff", "#84e2ff", "#46a6ff", "#286cf0", "#1842b0"],
    wash: "#2474ff1c",
    rim: "#68d4ff44",
    slideMs: 1400,
    pulseMs: 1100,
  },
  solar: {
    ramp: ["#423004", "#7a5808", "#b8860b", "#e6b422", "#ffd93d", "#fff6b0", "#ffd93d", "#e6b422", "#b8860b", "#7a5808"],
    wash: "#f5c51822",
    rim: "#ffe0664c",
    slideMs: 1200,
    pulseMs: 950,
  },
  blood: {
    ramp: ["#300409", "#5e0913", "#9c101d", "#d91c2c", "#ff4757", "#ffc2c8", "#ff4757", "#d91c2c", "#9c101d", "#5e0913"],
    wash: "#c8142424",
    rim: "#ff546455",
    slideMs: 1100,
    pulseMs: 850,
  },
};
const EDGE = 3;
const facet = (ramp, i) => ramp[((i % ramp.length) + ramp.length) % ramp.length];

export function agentAvatar(address, px, status, tick) {
  return avatar(address, px, status, tick);
}

// Overlay for a w x h box: no size change, takes no clicks. Last child of a relative box.
export function activeEdge(w, h, tick, kind = "mana") {
  return MODE === "A" ? slidingAura(w, h, kind) : steppingAura(tick, kind);
}

// A: SotN aura strips rising upward along both sides and shimmering across top/bottom.
const F = 10;
function slidingAura(w, h, kind) {
  const pal = AURA[kind] ?? AURA.mana;
  const shift = F * pal.ramp.length;
  const strip = (len, vertical, reverse) => {
    const count = Math.ceil((len + shift) / F) + 1;
    const facets = Array.from({ length: count }, (_, i) => (vertical ? div().flex_none().w_full().h(F) : div().flex_none().h_full().w(F)).bg(facet(pal.ramp, i)));
    const motion = { from: reverse ? -shift : 0, to: reverse ? 0 : -shift, period: pal.slideMs, easing: "linear" };
    return vertical
      ? v_flex().absolute().left(0).top(0).w(EDGE).h(count * F).children(facets).loop("top", motion)
      : h_flex().absolute().left(0).top(0).h(EDGE).w(count * F).children(facets).loop("left", motion);
  };
  const across = (el) => el.left(0).right(0).h(EDGE).overflow_hidden();
  const along = (el) => el.top(0).bottom(0).w(EDGE).overflow_hidden();
  // Both left and right strips rise upward (0 -> -shift); translucent aura wash pulses over the card.
  return div().absolute().inset_0()
    .child(div().absolute().inset_0().bg(pal.wash).loop("opacity", { from: 0.35, to: 1, period: pal.pulseMs }))
    .child(div().absolute().inset(EDGE).border(1).border_color(pal.rim))
    .child(across(div().absolute().top(0)).child(strip(w + 8, false, false)))
    .child(along(div().absolute().right(0)).child(strip(h + 8, true, false)))
    .child(across(div().absolute().bottom(0)).child(strip(w + 8, false, true)))
    .child(along(div().absolute().left(0)).child(strip(h + 8, true, false)));
}

// B: stepped aura matching Metrics/Agents.
const FX = 14, FY = 6;
function steppingAura(tick, kind) {
  const pal = AURA[kind] ?? AURA.mana;
  const mid = Math.floor(FX / 2);
  const hsegs = (count, pos) => Array.from({ length: count }, (_, i) => div().flex_1().h_full().bg(facet(pal.ramp, pos(i))));
  const vsegs = (count, pos) => Array.from({ length: count }, (_, i) => div().flex_1().w_full().bg(facet(pal.ramp, pos(i))));
  return div().absolute().inset_0().overflow_hidden()
    .child(div().absolute().inset_0().bg(pal.wash).loop("opacity", { from: 0.35, to: 1, period: pal.pulseMs }))
    .child(div().absolute().inset(EDGE).border(1).border_color(pal.rim))
    .child(v_flex().absolute().inset_0().child(h_flex().w_full().h(EDGE).children(hsegs(FX, (i) => Math.abs(i - mid) + 4 - tick))))
    .child(h_flex().absolute().inset_0().justify_end().child(v_flex().h_full().w(EDGE).children(vsegs(FY, (i) => i + tick))))
    .child(v_flex().absolute().inset_0().justify_end().child(h_flex().w_full().h(EDGE).children(hsegs(FX, (i) => Math.abs(i - mid) - tick))))
    .child(h_flex().absolute().inset_0().child(v_flex().h_full().w(EDGE).children(vsegs(FY, (i) => i + tick))));
}
