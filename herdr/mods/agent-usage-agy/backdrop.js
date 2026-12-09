// Castlevania: Symphony of the Night animated pixel-art backgrounds for Herdr.
// Source GIFs live in herdr/assets/; pre-extracted crisp PNG frames live in
// mods/agent-metrics/backgrounds/<scene>/<idx>.png (shared by all mods).
import { div, image } from "gpui-kit";

export const SCENES = {
  waterfall: { dir: "waterfall", frames: 16, ms: 90, w: 268, h: 1072 },
  cavernGothic: { dir: "cavern-gothic", frames: 16, ms: 110, w: 368, h: 1104 },
  cavernLake: { dir: "cavern-lake", frames: 12, ms: 125, w: 960, h: 720 },
};

// Wall-clock synchronized frame index so sibling blocks (Spaces + Agents) animate in exact lockstep.
export function frameIndex(scene) {
  return Math.floor(Date.now() / scene.ms) % scene.frames;
}

// Cover-fitted animated backdrop layer (no click capture, clipped to parent).
// For multi-block spanning (Spaces over Agents), pass the combined `totalH` and this block's `offsetY`.
export function backdrop(scene, boxW, boxH, opts = {}) {
  const { opacity = 0.44, scrim = "#070b1478", offsetY = 0, totalH = null, frame: explicitFrame = null } = opts;
  const w = Math.max(1, boxW || scene.w);
  const h = Math.max(1, totalH || boxH || scene.h);
  const scale = Math.max(w / scene.w, h / scene.h);
  const dw = Math.ceil(scene.w * scale);
  const dh = Math.ceil(scene.h * scale);
  const dx = Math.floor((w - dw) / 2);
  const dy = Math.round(Math.floor((h - dh) / 2) - offsetY);
  const frame = explicitFrame != null ? ((explicitFrame % scene.frames) + scene.frames) % scene.frames : frameIndex(scene);
  return div()
    .absolute()
    .inset_0()
    .overflow_hidden()
    .child(
      image(`mods/agent-metrics/backgrounds/${scene.dir}/${frame}.png`)
        .absolute()
        .left(dx)
        .top(dy)
        .w(dw)
        .h(dh)
        .opacity(opacity),
    )
    .when(Boolean(scrim), (el) => el.child(div().absolute().inset_0().bg(scrim)));
}
