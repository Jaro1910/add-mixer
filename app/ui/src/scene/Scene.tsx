// The scene renderer: (document, page, size) -> HTML. The editor preview and the export use this same
// function, so the exported file is what the preview showed (SPEC 3).
import type { CSSProperties, ReactNode } from "react";
import { Effect } from "./Effects";

export interface Box { x: number; y: number; w: number; h: number; rotation: number; fontSize?: number; hidden?: boolean }
export interface LayerStyle {
  opacity?: number; fontFamily?: string; fontWeight?: number; italic?: boolean; underline?: boolean; color?: string;
  align?: "left" | "center" | "right"; valign?: "top" | "middle" | "bottom"; lineHeight?: number; letterSpacing?: number;
  stroke?: { color: string; width: number }; glow?: { color: string; blur: number };
  fill?: string; radius?: number; borderColor?: string; borderWidth?: number;
  // The look a theme gives to a text (SPEC 13). Lengths are in em of the headline, so they follow its size.
  uppercase?: boolean; shadow?: string;                    // shadow: a CSS text-shadow
  sub?: TextLook | null;                                   // the lines after the first one, as a subline
  mark?: { color?: string; fill?: string; underline?: string } | null;   // the look of a *marked* word
  plate?: { fill?: string; radius?: number; pad?: [number, number]; blur?: number; border?: string; shadow?: string; full?: boolean; bleed?: boolean } | null;
  rule?: { side: "top" | "bottom" | "left"; color: string; size: number; length?: number } | null;
  // The picture shaded behind the text only: from the text to the edge of the page it stands at, across the page.
  shade?: { color: string; side: "top" | "middle" | "bottom" } | null;
}
export interface TextLook {
  fontFamily?: string; fontWeight?: number; italic?: boolean; color?: string; letterSpacing?: number; lineHeight?: number;
  uppercase?: boolean; size?: number; gap?: number;
}
export interface Layer {
  id: string; type: "image" | "text" | "shape"; name: string; text?: string; src?: string;
  srcBySize?: Record<string, string>; fit?: "cover" | "contain" | "fill"; shape?: "rect" | "ellipse";
  mask?: { src: string } | null; watermark?: boolean; style: LayerStyle; box: Record<string, Box>;
}
export interface Page {
  id: string; name: string; background: string; layers: Layer[];
  kind?: string | null; motion?: string; effect?: string | null; duration?: number;
  ownClip?: string | null;   // the user's own recording as this scene's picture
}
export interface SceneDoc { format: number; sizes: string[]; pages: Page[]; subtitleStyle?: "line" | "highlight" | "word"; transition?: string }
const TRANSITION_SECONDS = 0.35
export interface SubtitleLine { start: number; end: number; text: string; words?: { word: string; start: number; end: number }[] }
/** Where a frame is in time: seconds into the scene, the scene's length, the ad's clock. */
export interface Moment { time: number; duration: number; clock: number; fps?: number }

/** Movement of a still picture over the length of its scene (SPEC 13: zoom, camera move). */
export function motionTransform(motion: string | undefined, progress: number): string | undefined {
  if (motion === "zoom") return `scale(${1 + 0.12 * progress})`;
  if (motion === "camera") return `scale(1.14) translate(${(0.5 - progress) * 6}%, ${(progress - 0.5) * 1.5}%)`;
  return undefined;
}

function Subtitles({ line, style, w, h, clock }: { line: SubtitleLine; style: SceneDoc["subtitleStyle"]; w: number; h: number; clock: number }) {
  const size = Math.max(12, Math.round(Math.min(w, h) * (w / h >= 3 ? 0.22 : 0.052)));
  const words = line.words ?? [];
  const now = words.findIndex((x) => clock >= x.start && clock < x.end);
  let body: ReactNode = line.text;
  if (style === "highlight" && words.length) body = words.map((x, i) => <span key={i} style={{ color: i === now ? "#ffd400" : "#ffffff" }}>{x.word}{i < words.length - 1 ? " " : ""}</span>);
  if (style === "word" && words.length) body = words[Math.max(0, now)]?.word ?? "";
  return (
    <div className="subtitles" style={{ position: "absolute", left: "5%", right: "5%", bottom: `${w / h >= 3 ? 4 : 7}%`, textAlign: "center", pointerEvents: "none" }}>
      <span style={{ fontFamily: "sans-serif", fontWeight: 700, fontSize: size, lineHeight: 1.25, color: "#ffffff", WebkitTextStroke: `${(size * 0.14).toFixed(1)}px #000000`, paintOrder: "stroke fill", whiteSpace: "pre-wrap" }}>{body}</span>
    </div>
  );
}

export function sizeOf(id: string): { w: number; h: number } {
  const [w, h] = id.split("x").map(Number);
  return { w, h };
}

export function layerStyle(layer: Layer, box: Box, url: (path: string) => string): CSSProperties {
  const s: CSSProperties = {
    position: "absolute", left: box.x, top: box.y, width: box.w, height: box.h, boxSizing: "border-box",
    transform: box.rotation ? `rotate(${box.rotation}deg)` : undefined, opacity: layer.style.opacity ?? 1,
  };
  if (layer.mask?.src) {
    const m = `url("${url(layer.mask.src)}")`;
    Object.assign(s, { WebkitMaskImage: m, maskImage: m, WebkitMaskSize: "100% 100%", maskSize: "100% 100%",
      WebkitMaskRepeat: "no-repeat", maskRepeat: "no-repeat", maskMode: "alpha" });
  }
  return s;
}

function content(layer: Layer, box: Box, size: string, url: (path: string) => string, move?: string): ReactNode {
  const st = layer.style;
  if (layer.type === "image") {
    const src = layer.srcBySize?.[size] ?? layer.src;
    if (!src) return null;
    return (
      <div style={{ width: "100%", height: "100%", overflow: "hidden" }}>
        <img src={url(src)} alt="" draggable={false} style={{ width: "100%", height: "100%", display: "block", objectFit: layer.fit ?? "cover", transform: move, transformOrigin: "50% 50%" }} />
      </div>
    );
  }
  if (layer.type === "shape") {
    return <div style={{ width: "100%", height: "100%", boxSizing: "border-box", background: st.fill ?? "#ffffff",
      borderRadius: layer.shape === "ellipse" ? "50%" : (st.radius ?? 0),
      border: st.borderWidth ? `${st.borderWidth}px solid ${st.borderColor ?? "#000000"}` : undefined }} />;
  }
  const fontSize = box.fontSize ?? 48;
  const stroke = st.stroke && st.stroke.width > 0 ? st.stroke : null;
  const glow = st.glow && st.glow.blur > 0 ? st.glow : null;
  const align = st.align ?? "center";
  const flex = { left: "flex-start", center: "center", right: "flex-end", top: "flex-start", middle: "center", bottom: "flex-end" };
  const lines = (layer.text ?? "").split("\n");
  const head = st.sub ? lines[0] : layer.text ?? "";
  const rest = st.sub ? lines.slice(1).join("\n") : "";
  const mark = st.mark ?? {};
  // *word* is the marked word of the text; the theme says how it stands out
  const marked = (text: string) => text.split(/\*([^*\n]+)\*/).map((part, i) => (i % 2 === 0 ? part : (
    <span key={i} style={{ color: mark.color, background: mark.fill, padding: mark.fill ? "0 0.18em" : undefined, borderRadius: mark.fill ? "0.12em" : undefined,
      boxDecorationBreak: "clone", WebkitBoxDecorationBreak: "clone", WebkitTextStroke: mark.fill ? "0" : undefined,
      textDecoration: mark.underline ? `underline ${mark.underline}` : undefined, textDecorationThickness: "0.09em", textUnderlineOffset: "0.14em" }}>{part}</span>
  )));
  const face = (look: TextLook): CSSProperties => ({
    fontFamily: `"${look.fontFamily ?? "sans-serif"}", sans-serif`, fontWeight: look.fontWeight ?? 400, fontStyle: look.italic ? "italic" : "normal",
    color: look.color ?? "#ffffff", lineHeight: look.lineHeight ?? 1.15, letterSpacing: `${look.letterSpacing ?? 0}em`,
    textTransform: look.uppercase ? "uppercase" : undefined, whiteSpace: "pre-wrap", overflowWrap: "break-word",
  });
  const plate = st.plate, rule = st.rule;
  const [padX, padY] = plate?.pad ?? [0, 0];
  const bar = rule && rule.side !== "left" && (
    <div style={{ width: `${rule.length ?? 2}em`, height: `${rule.size}em`, background: rule.color, flex: "none",
      alignSelf: flex[align], margin: rule.side === "top" ? "0 0 0.35em" : "0.35em 0 0" }} />
  );
  return (
    <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", justifyContent: flex[st.valign ?? "middle"], alignItems: flex[align], overflow: "visible", fontSize }}>
      <div style={{
        position: "relative", zIndex: 0,
        display: "flex", flexDirection: "column", maxWidth: "100%", boxSizing: "border-box", textAlign: align, width: plate?.full || plate?.bleed ? "100%" : undefined,
        padding: plate ? `${padY}em ${padX}em` : undefined, background: plate?.fill, borderRadius: plate ? `${plate.radius ?? 0}em` : undefined,
        border: plate?.border, backdropFilter: plate?.blur ? `blur(${plate.blur}em)` : undefined,
        // a band across the whole page: the plate's colour is carried sideways past the text box
        boxShadow: plate?.bleed ? `0 0 0 4000px ${plate.fill}` : plate?.shadow, clipPath: plate?.bleed ? "inset(0 -4000px)" : undefined,
        // only when there is such a line: an empty borderLeft would take the left side off the plate's own border
        ...(rule?.side === "left" ? { borderLeft: `${rule.size}em solid ${rule.color}`, paddingLeft: "0.45em" } : {}),
      }}>
        {st.shade && (() => {
          // Nothing of the shade above the text: it starts from nothing at the edge of the text (its accent line)
          // and grows softly towards the edge of the page the text stands at.
          const { color, side } = st.shade;
          // It never becomes solid, and it grows over a long way: what the picture shows stays visible through it.
          const part = (n: number) => `color-mix(in srgb, ${color} ${n}%, transparent)`;
          const ramp = `transparent 0, ${part(55)} 1.5em, ${part(82)} 5em`;
          return <div style={{
            position: "absolute", zIndex: -1, left: -4000, right: -4000,
            top: side === "top" ? -4000 : 0, bottom: side === "bottom" ? -4000 : 0,
            background: side === "middle"
              ? `linear-gradient(to bottom, transparent 0, ${part(62)} 1.6em, ${part(62)} calc(100% - 1.6em), transparent 100%)`
              : `linear-gradient(to ${side === "bottom" ? "bottom" : "top"}, ${ramp})`,
          }} />;
        })()}
        {rule?.side === "top" && bar}
        <div style={{
          ...face(st), textDecoration: st.underline ? "underline" : "none",
          // The outline is drawn under the letters (paint-order), so it does not eat into them.
          WebkitTextStroke: stroke ? `${(stroke.width * fontSize * 2).toFixed(2)}px ${stroke.color}` : undefined,
          paintOrder: "stroke fill", strokeLinejoin: "round",
          textShadow: glow ? `0 0 ${glow.blur}px ${glow.color}, 0 0 ${glow.blur}px ${glow.color}` : st.shadow,
        }}>{marked(head)}</div>
        {rest && <div style={{ ...face(st.sub!), fontSize: `${st.sub!.size ?? 0.45}em`, marginTop: `${st.sub!.gap ?? 0.5}em`, textShadow: st.shadow }}>{marked(rest)}</div>}
        {rule?.side === "bottom" && bar}
      </div>
    </div>
  );
}

/** The file of an effect the user added, by its id; built-in effects are drawn by the program. */
export function ownEffectUrl(id: string | null | undefined): string | null {
  return id && id.startsWith("user_") ? `/api/effects/${id}/file?token=${sessionStorage.getItem("addmixer-token") ?? ""}` : null;
}

export function Scene({ doc, pageId, size, url, wrap, moment, subtitle, hole, clipUrl, effectTime }: {
  doc: SceneDoc; pageId: string; size: string; url: (path: string) => string;
  wrap?: (layer: Layer, node: ReactNode) => ReactNode;
  moment?: Moment;                 // set when the scene is drawn in time (preview playback, video export)
  subtitle?: SubtitleLine | null;  // the subtitle line on screen at this moment
  hole?: boolean;                  // export: leave the picture of a video scene out, the clip shows through
  effectTime?: number;             // editing: the effect is shown moving while the page itself stands still
  clipUrl?: string | null;         // preview: the scene's clip (a light copy), shown instead of its still picture
}) {
  const page = doc.pages.find((p) => p.id === pageId) ?? doc.pages[0];
  const { w, h } = sizeOf(size);
  if (!page) return null;
  const video = (page.motion ?? "").startsWith("model") || Boolean(page.ownClip);
  const progress = moment ? Math.min(1, Math.max(0, moment.time / Math.max(0.001, moment.duration))) : 0;
  const move = moment ? motionTransform(page.motion, progress) : undefined;
  // Transition at the start and end of a scene (SPEC 13): fade through black, or a still scene sliding in.
  const edge = moment ? Math.min(moment.time, moment.duration - moment.time) : Infinity;
  const fade = moment && doc.transition === "fade" && edge < TRANSITION_SECONDS ? 1 - Math.max(0, edge) / TRANSITION_SECONDS : 0;
  const slide = moment && doc.transition === "slide" && !video && moment.time < TRANSITION_SECONDS
    ? `translateX(${(1 - moment.time / TRANSITION_SECONDS) ** 2 * 100}%)` : undefined;
  return (
    <div className="scene-root" style={{ position: "relative", width: w, height: h, overflow: "hidden", background: hole && video ? "transparent" : page.background }}>
      <div style={{ position: "absolute", inset: 0, transform: slide }}>
        {clipUrl && video && <video data-clip src={clipUrl} muted playsInline style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover" }} />}
        {page.layers.map((layer) => {
          const box = layer.box[size];
          if (!box || box.hidden) return null;
          if (video && layer.id === "background" && (hole || clipUrl)) return null;
          const node = <div key={layer.id} data-layer={layer.id} style={layerStyle(layer, box, url)}>{content(layer, box, size, url, layer.id === "background" ? move : undefined)}</div>;
          return wrap ? wrap(layer, node) : node;
        })}
        {page.effect && (moment || effectTime !== undefined) && <Effect id={page.effect} w={w} h={h} time={moment ? moment.time : effectTime!} fps={moment?.fps} url={ownEffectUrl(page.effect)} />}
        {moment && subtitle && <Subtitles line={subtitle} style={doc.subtitleStyle ?? "line"} w={w} h={h} clock={moment.clock} />}
      </div>
      {fade > 0 && <div style={{ position: "absolute", inset: 0, background: "#000", opacity: fade }} />}
    </div>
  );
}
