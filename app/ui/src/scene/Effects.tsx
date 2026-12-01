// Overlaid effects (SPEC 13): animations drawn as a pure function of time, so the preview and every exported
// frame show exactly the same thing. No timers and no Math.random(): positions come from the element's number.
import type { CSSProperties, ReactNode } from "react";

/** A number in 0..1 that depends only on its arguments. */
function rnd(i: number, salt: number): number {
  const x = Math.sin(i * 127.1 + salt * 311.7) * 43758.5453;
  return x - Math.floor(x);
}
const frac = (x: number) => x - Math.floor(x);

interface Particle { count: number; dir: "down" | "up"; speed: [number, number]; size: [number, number]; sway: number; shape: (i: number, s: number) => CSSProperties; spin?: number }
const dot = (color: string, blur = 0, opacity = 0.9) => (_i: number, s: number): CSSProperties => ({ width: s, height: s, borderRadius: "50%", background: color, filter: blur ? `blur(${blur}px)` : undefined, opacity });
const LEAF = ["#c8641e", "#d98a1f", "#a8421c", "#8a9a2a"];
const CONFETTI = ["#ff3b5c", "#ffc93b", "#3bb5ff", "#5ce06b", "#b05cff"];

const PARTICLES: Record<string, Particle> = {
  snow: { count: 90, dir: "down", speed: [0.05, 0.14], size: [0.004, 0.012], sway: 0.03, shape: dot("#ffffff", 1) },
  rain: { count: 140, dir: "down", speed: [0.9, 1.5], size: [0.002, 0.003], sway: 0, shape: (_i, s) => ({ width: s, height: s * 22, background: "linear-gradient(transparent, rgba(210,225,255,.75))", transform: "rotate(8deg)" }) },
  falling_leaves: { count: 26, dir: "down", speed: [0.06, 0.13], size: [0.018, 0.034], sway: 0.08, spin: 1, shape: (i, s) => ({ width: s, height: s * 0.6, borderRadius: "0 70% 0 70%", background: LEAF[i % LEAF.length] }) },
  petals: { count: 34, dir: "down", speed: [0.05, 0.11], size: [0.012, 0.022], sway: 0.07, spin: 1, shape: (i, s) => ({ width: s, height: s * 0.7, borderRadius: "70% 0 70% 0", background: i % 2 ? "#ffd1dc" : "#ff9fb8", opacity: 0.9 }) },
  confetti: { count: 70, dir: "down", speed: [0.15, 0.32], size: [0.008, 0.016], sway: 0.05, spin: 3, shape: (i, s) => ({ width: s, height: s * 0.45, background: CONFETTI[i % CONFETTI.length] }) },
  bubbles: { count: 36, dir: "up", speed: [0.05, 0.13], size: [0.012, 0.045], sway: 0.03, shape: (_i, s) => ({ width: s, height: s, borderRadius: "50%", border: `${Math.max(1, s * 0.06)}px solid rgba(255,255,255,.75)`, background: "radial-gradient(circle at 30% 30%, rgba(255,255,255,.55), rgba(255,255,255,.04) 60%)" }) },
  embers: { count: 46, dir: "up", speed: [0.06, 0.16], size: [0.004, 0.009], sway: 0.05, shape: (i, s) => ({ width: s, height: s, borderRadius: "50%", background: i % 3 ? "#ffb347" : "#ff6a1f", boxShadow: `0 0 ${s * 2}px #ff7a1f` }) },
  sparks: { count: 60, dir: "up", speed: [0.3, 0.7], size: [0.002, 0.004], sway: 0.1, shape: (_i, s) => ({ width: s, height: s * 6, background: "linear-gradient(#fff6c8, #ff9a1f)", boxShadow: `0 0 ${s * 3}px #ffb347` }) },
  dust: { count: 70, dir: "up", speed: [0.008, 0.03], size: [0.002, 0.006], sway: 0.06, shape: dot("rgba(255,245,220,.8)", 1, 0.7) },
  floating_hearts: { count: 22, dir: "up", speed: [0.07, 0.15], size: [0.02, 0.04], sway: 0.04, shape: (_i, s) => ({ fontSize: s, lineHeight: 1, color: "#ff3b6b" }) },
  steam: { count: 16, dir: "up", speed: [0.03, 0.07], size: [0.12, 0.26], sway: 0.05, shape: dot("rgba(255,255,255,.22)", 30, 1) },
  smoke: { count: 16, dir: "up", speed: [0.02, 0.05], size: [0.2, 0.42], sway: 0.08, shape: dot("rgba(120,120,125,.3)", 40, 1) },
};

function particles(id: string, w: number, h: number, t: number): ReactNode {
  const p = PARTICLES[id];
  const m = Math.min(w, h);
  return Array.from({ length: p.count }, (_, i) => {
    const speed = p.speed[0] + (p.speed[1] - p.speed[0]) * rnd(i, 1);
    const size = (p.size[0] + (p.size[1] - p.size[0]) * rnd(i, 2)) * m;
    const travel = frac(rnd(i, 3) + t * speed);                       // 0..1 along the way, repeating
    const y = (p.dir === "down" ? travel : 1 - travel) * (h + size * 4) - size * 2;
    const x = rnd(i, 4) * w + Math.sin(t * (0.6 + rnd(i, 5)) + i) * p.sway * w;
    const rot = p.spin ? `rotate(${(t * 90 * p.spin * (0.5 + rnd(i, 6)) + i * 40) % 360}deg)` : "";
    const fade = id === "steam" || id === "smoke" || id === "embers" || id === "sparks" ? Math.sin(travel * Math.PI) : 1;
    const style = p.shape(i, size);
    return (
      <div key={i} style={{ position: "absolute", left: x, top: y, ...style, opacity: (Number(style.opacity ?? 1)) * fade, transform: `${style.transform ?? ""} ${rot}` }}>
        {id === "floating_hearts" ? "♥" : null}
      </div>
    );
  });
}

function full(style: CSSProperties, key?: string | number): ReactNode {
  return <div key={key} style={{ position: "absolute", inset: 0, ...style }} />;
}

function overlay(id: string, w: number, h: number, t: number, frame: number): ReactNode {
  const m = Math.min(w, h);
  switch (id) {
    case "fog":
      return [0, 1, 2].map((i) => full({ background: `radial-gradient(ellipse ${60 + i * 20}% 40% at ${frac(0.2 + i * 0.3 + t * (0.015 + i * 0.008)) * 140 - 20}% ${55 + i * 14}%, rgba(235,240,245,.42), transparent 70%)`, filter: `blur(${m * 0.03}px)` }, i));
    case "light_rays":
      return full({ background: `repeating-conic-gradient(from ${t * 4}deg at 15% -10%, rgba(255,245,210,.20) 0deg, transparent 7deg, transparent 16deg)`, mixBlendMode: "screen", opacity: 0.75 + 0.2 * Math.sin(t * 1.3) });
    case "light_flares":
      return [0, 1, 2].map((i) => { const s = m * (0.25 + 0.2 * rnd(i, 9)); const a = Math.max(0, Math.sin(t * (0.7 + i * 0.35) + i * 2)); return <div key={i} style={{ position: "absolute", left: rnd(i, 7) * w - s / 2, top: rnd(i, 8) * h - s / 2, width: s, height: s, borderRadius: "50%", background: "radial-gradient(circle, rgba(255,240,200,.85), rgba(255,200,120,.25) 40%, transparent 70%)", mixBlendMode: "screen", opacity: a }} />; });
    case "lens_flare": {
      const x = (0.15 + 0.7 * frac(t * 0.05)) * w;
      return [0.0, 0.35, 0.6, 0.85].map((k, i) => { const s = m * [0.5, 0.12, 0.2, 0.08][i]; return <div key={i} style={{ position: "absolute", left: x + (w / 2 - x) * k * 2 - s / 2, top: h * 0.18 + (h / 2 - h * 0.18) * k * 2 - s / 2, width: s, height: s, borderRadius: "50%", background: i === 0 ? "radial-gradient(circle, rgba(255,255,240,.9), rgba(255,220,160,.3) 35%, transparent 70%)" : "radial-gradient(circle, transparent 55%, rgba(160,210,255,.45) 62%, transparent 72%)", mixBlendMode: "screen" }} />; });
    }
    case "bokeh":
      return Array.from({ length: 16 }, (_, i) => { const s = m * (0.06 + 0.14 * rnd(i, 2)); return <div key={i} style={{ position: "absolute", left: rnd(i, 3) * w + Math.sin(t * 0.3 + i) * m * 0.03 - s / 2, top: rnd(i, 4) * h + Math.cos(t * 0.25 + i) * m * 0.03 - s / 2, width: s, height: s, borderRadius: "50%", background: ["rgba(255,220,160,.35)", "rgba(160,210,255,.3)", "rgba(255,170,200,.3)"][i % 3], filter: `blur(${s * 0.12}px)`, mixBlendMode: "screen", opacity: 0.5 + 0.5 * Math.sin(t * (0.5 + rnd(i, 5)) + i) }} />; });
    case "sparkles":
      return Array.from({ length: 26 }, (_, i) => { const a = Math.max(0, Math.sin(t * (2 + rnd(i, 1) * 3) + i * 1.7)); const s = m * (0.012 + 0.02 * rnd(i, 2)) * a; return <div key={i} style={{ position: "absolute", left: rnd(i, 3) * w, top: rnd(i, 4) * h, width: s, height: s, background: "#fff", clipPath: "polygon(50% 0, 60% 40%, 100% 50%, 60% 60%, 50% 100%, 40% 60%, 0 50%, 40% 40%)", filter: `drop-shadow(0 0 ${s}px #fff)` }} />; });
    case "light_sweep": {
      const x = frac(t * 0.28) * 180 - 40;
      return full({ background: `linear-gradient(105deg, transparent ${x - 12}%, rgba(255,255,255,.42) ${x}%, transparent ${x + 12}%)`, mixBlendMode: "screen" });
    }
    case "edge_flames":
      return [0, 1, 2, 3, 4, 5, 6, 7].map((i) => full({ background: `radial-gradient(ellipse ${12 + rnd(i, 1) * 10}% ${22 + 14 * Math.abs(Math.sin(t * (3 + rnd(i, 2) * 3) + i))}% at ${i * 14 + 2}% 104%, rgba(255,210,90,.85), rgba(255,95,20,.55) 45%, transparent 75%)`, mixBlendMode: "screen", filter: `blur(${m * 0.006}px)` }, i));
    case "window_drops":
      return Array.from({ length: 34 }, (_, i) => { const s = m * (0.012 + 0.03 * rnd(i, 2)); const slide = rnd(i, 6) > 0.7 ? frac(rnd(i, 3) + t * 0.05) * h : rnd(i, 3) * h; return <div key={i} style={{ position: "absolute", left: rnd(i, 4) * w, top: slide, width: s, height: s * 1.25, borderRadius: "50% 50% 50% 50% / 60% 60% 40% 40%", background: "radial-gradient(circle at 35% 30%, rgba(255,255,255,.75), rgba(255,255,255,.12) 55%, rgba(0,0,0,.12))", boxShadow: "0 1px 2px rgba(0,0,0,.35)" }} />; });
    case "heat_haze":
      return full({ backdropFilter: `blur(${1.2 + Math.sin(t * 6) * 0.8}px)`, WebkitMaskImage: `repeating-linear-gradient(${90 + Math.sin(t * 2) * 6}deg, #000 0 ${m * 0.02}px, transparent ${m * 0.02}px ${m * 0.05}px)`, maskImage: `repeating-linear-gradient(${90 + Math.sin(t * 2) * 6}deg, #000 0 ${m * 0.02}px, transparent ${m * 0.02}px ${m * 0.05}px)` });
    case "lightning": {
      const beat = frac(t / 2.6);
      const a = beat < 0.04 ? 0.85 : beat < 0.08 ? 0.2 : beat < 0.11 ? 0.6 : 0;
      return full({ background: "#eaf2ff", opacity: a, mixBlendMode: "screen" });
    }
    case "film_grain":
      return <svg key="g" width={w} height={h} style={{ position: "absolute", inset: 0, mixBlendMode: "overlay", opacity: 0.35 }}><filter id="fx-grain"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed={frame % 997} /><feColorMatrix type="saturate" values="0" /></filter><rect width="100%" height="100%" filter="url(#fx-grain)" /></svg>;
    case "pulsing_vignette":
      return full({ background: `radial-gradient(ellipse at center, transparent ${48 + 8 * Math.sin(t * 2)}%, rgba(0,0,0,.72) 105%)` });
    case "glitch": {
      const on = frac(t * 1.7) < 0.12;
      if (!on) return null;
      return [0, 1, 2].map((i) => full({ top: `${rnd(i + Math.floor(t * 20), 1) * 90}%`, bottom: "auto", height: `${3 + rnd(i, 2) * 6}%`, background: ["rgba(255,0,80,.35)", "rgba(0,255,255,.35)", "rgba(255,255,255,.2)"][i], transform: `translateX(${(rnd(i + Math.floor(t * 20), 3) - 0.5) * m * 0.08}px)`, mixBlendMode: "screen" }, i));
    }
    default:
      return null;
  }
}

/** One effect over a scene of w x h pixels at time t (seconds from the start of the scene). */
export function Effect({ id, w, h, time, fps = 30, url }: { id: string; w: number; h: number; time: number; fps?: number; url?: string | null }) {
  if (url) {
    // the user's own effect from a file: an animation with transparency over the whole scene
    return /\.(webm|mov|mp4)$/i.test(url)
      ? <video className="fx-own" src={url} muted playsInline data-loop style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", pointerEvents: "none" }} />
      : <img src={url} alt="" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", pointerEvents: "none" }} />;
  }
  const body = id in PARTICLES ? particles(id, w, h, time) : overlay(id, w, h, time, Math.round(time * fps));
  return <div className="fx" style={{ position: "absolute", inset: 0, overflow: "hidden", pointerEvents: "none" }}>{body}</div>;
}

export const BUILT_IN_EFFECTS = [...Object.keys(PARTICLES), "fog", "light_rays", "light_flares", "lens_flare", "bokeh", "sparkles", "light_sweep",
  "edge_flames", "window_drops", "heat_haze", "lightning", "film_grain", "pulsing_vignette", "glitch"];
