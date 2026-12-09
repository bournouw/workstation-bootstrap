// Castlevania: Symphony of the Night animated pixel-art backgrounds for Herdr.
// Source GIFs live in herdr/assets/; fast-decoding 4:4:4 JPEG frames live in
// mods/agent-metrics/backgrounds/<scene>/<idx>.jpg (shared by all mods).
import { View, div, image } from "gpui-kit";
import { checking, settings } from "herdr";

export const SCENES = {
  waterfall: { dir: "waterfall", frames: 16, ms: 90, w: 268, h: 1072, ext: "jpg" },
  cavernGothic: { dir: "cavern-gothic", frames: 16, ms: 110, w: 368, h: 1104, ext: "jpg" },
  cavernLake: { dir: "cavern-lake", frames: 12, ms: 125, w: 960, h: 720, ext: "jpg" },
};

// Wall-clock synchronized frame index so sibling blocks (Spaces + Agents) animate in exact lockstep.
export function frameIndex(scene) {
  return Math.floor(Date.now() / scene.ms) % scene.frames;
}

// Cover-fitted animated backdrop layer (no click capture, clipped to parent).
// Mounts all frames simultaneously with stable IDs so textures decode once and stay resident in GPU cache.
// Only the active frame gets `opacity` (never stacking two visible frames, since GPUI multiplies opacity per child).
// For multi-block spanning (Spaces over Agents), pass the combined `totalH` and this block's `offsetY`.
export function backdrop(scene, boxW, boxH, opts = {}) {
  const { opacity = 0.56, scrim = "#03050a52", offsetY = 0, totalH = null, frame: explicitFrame = null } = opts;
  const w = Math.max(1, boxW || scene.w);
  const h = Math.max(1, totalH || boxH || scene.h);
  const scale = Math.max(w / scene.w, h / scene.h);
  const dw = Math.ceil(scene.w * scale);
  const dh = Math.ceil(scene.h * scale);
  const dx = Math.floor((w - dw) / 2);
  const dy = Math.round(Math.floor((h - dh) / 2) - offsetY);
  const frame = explicitFrame != null ? ((explicitFrame % scene.frames) + scene.frames) % scene.frames : frameIndex(scene);
  const ext = scene.ext ?? "jpg";

  const layer = div().absolute().inset_0().overflow_hidden();
  for (let i = 0; i < scene.frames; i++) {
    layer.child(
      image(`mods/agent-metrics/backgrounds/${scene.dir}/${i}.${ext}`)
        .id(`bg-${scene.dir}-${i}`)
        .absolute()
        .left(dx)
        .top(dy)
        .w(dw)
        .h(dh)
        .opacity(i === frame ? opacity : 0),
    );
  }
  if (scrim) layer.child(div().absolute().inset_0().bg(scrim));
  return layer;
}

// Isolated retained child view for animated backgrounds (`cx.new(BackdropView, { scene, opacity, scrim })`).
// Runs its own frame timer so heavy parent views (Usage dashboard, Metrics, Flow, Files) NEVER re-render on ticks.
// Holds frame 0 briefly (`warmupMs`) so all pre-mounted frames finish decoding and initial modal layout settles first.
export class BackdropView extends View {
  init(p, cx) {
    this.cfg = p ?? {};
    const scene = this.cfg.scene ?? SCENES.cavernGothic;
    this.box = { width: scene.w, height: scene.h };
    this.ready = !(this.cfg.warmupMs > 0);
    if (checking()) return;
    if (this.cfg.warmupMs > 0) {
      cx.timer.after(this.cfg.warmupMs, (cx) => {
        this.ready = true;
        cx.notify();
        cx.timer.every(scene.ms, (cx) => cx.notify());
      });
    } else {
      cx.timer.every(scene.ms, (cx) => cx.notify());
    }
  }

  update(p) {
    if (p) this.cfg = p;
  }

  render() {
    const scene = this.cfg.scene ?? SCENES.cavernGothic;
    return div()
      .size_full()
      .relative()
      .overflow_hidden()
      .on_size_change((size, cx) => {
        const z = settings()?.zoom || 1;
        const w = Math.round(size.width / z), h = Math.round(size.height / z);
        if (Math.abs(w - this.box.width) > 1 || Math.abs(h - this.box.height) > 1) {
          this.box = { width: w, height: h };
          cx.notify();
        }
      })
      .child(backdrop(scene, this.box.width, this.box.height, {
        opacity: this.cfg.opacity,
        scrim: this.cfg.scrim,
        frame: this.ready ? null : 0,
      }));
  }
}
