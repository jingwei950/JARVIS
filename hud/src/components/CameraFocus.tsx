// Objects JARVIS has picked out in the live camera ("highlight the pumpkin", "focus on the keyboard and
// the mug"): a red glowing box on each with its name on a tag at the top left, and, when asked, a zoom
// that brings the chosen objects up to fill the screen. The boxes come from the camera_focus tool
// (lviii/actions/camera_focus.py) in 0..1 of the camera frame; the frame is shown "cover" on the
// 1440x900 stage (and mirrored for the MacBook camera), so they are mapped the same way here.
import type { CSSProperties } from 'react';
import type { FocusBox } from '../store';

export const FOCUS_RED = '#ff2d3f';
const STAGE_W = 1440;
const STAGE_H = 900;
const MAX_ZOOM = 4;
const EDGE = 6;            // boxes stop this far inside the screen's edge
const EASE = 'cubic-bezier(0.22, 0.61, 0.36, 1)';
export const FOCUS_MOVE = `0.9s ${EASE}`;

export interface Frame { w: number; h: number }
export interface View { s: number; tx: number; ty: number }
type Rect = [number, number, number, number];
export const NO_ZOOM: View = { s: 1, tx: 0, ty: 0 };

/** A box in 0..1 of the camera frame -> stage pixels, as the frame is drawn (cover, maybe mirrored). */
export function toStage(box: Rect, frame: Frame, mirror: boolean): Rect {
  const k = Math.max(STAGE_W / frame.w, STAGE_H / frame.h);
  const dw = frame.w * k;
  const dh = frame.h * k;
  const ox = (STAGE_W - dw) / 2;
  const oy = (STAGE_H - dh) / 2;
  const [x0, y0, x1, y1] = mirror ? [1 - box[2], box[1], 1 - box[0], box[3]] : box;
  return [ox + x0 * dw, oy + y0 * dh, ox + x1 * dw, oy + y1 * dh];
}

/** The scale and shift (origin top left) that bring a stage rectangle up to fill the screen,
 * with some room round it, never past MAX_ZOOM and never showing past the picture's edge. */
export function zoomTo(r: Rect | null): View {
  if (!r) return NO_ZOOM;
  const padX = (r[2] - r[0]) * 0.18 + 40;
  const padY = (r[3] - r[1]) * 0.18 + 40;
  const w = r[2] - r[0] + 2 * padX;
  const h = r[3] - r[1] + 2 * padY;
  const s = Math.min(MAX_ZOOM, Math.max(1, Math.min(STAGE_W / w, STAGE_H / h)));
  const cx = (r[0] + r[2]) / 2;
  const cy = (r[1] + r[3]) / 2;
  const clamp = (v: number, lo: number) => Math.min(0, Math.max(lo, v));
  return { s, tx: clamp(STAGE_W / 2 - s * cx, STAGE_W - STAGE_W * s), ty: clamp(STAGE_H / 2 - s * cy, STAGE_H - STAGE_H * s) };
}

export function viewTransform(v: View): string {
  return `translate(${v.tx}px, ${v.ty}px) scale(${v.s})`;
}

/** The boxes, over the (zoomed) picture. Not inside the zoom itself, so lines and labels stay crisp
 * at any zoom: each box is placed where the zoom puts it, moving on the same curve as the picture. */
export function FocusBoxes({ boxes, frame, mirror, view }: { boxes: FocusBox[]; frame: Frame; mirror: boolean; view: View }) {
  if (!boxes.length) return null;
  return (
    <div aria-hidden="true" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
      {boxes.map((b, i) => {
        const r = toStage(b.box, frame, mirror);
        // Where the zoom puts it, kept on screen (a box cut by the picture's edge still shows its tag).
        const x = Math.max(EDGE, view.s * r[0] + view.tx);
        const y = Math.max(EDGE + 16, view.s * r[1] + view.ty);
        const w = Math.min(STAGE_W - EDGE, view.s * r[2] + view.tx) - x;
        const h = Math.min(STAGE_H - EDGE, view.s * r[3] + view.ty) - y;
        if (w < 8 || h < 8) return null;
        return <Box key={`${b.label}-${i}`} label={b.label} x={x} y={y} w={w} h={h} delay={i * 0.08} />;
      })}
    </div>
  );
}

function Box({ label, x, y, w, h, delay }: { label: string; x: number; y: number; w: number; h: number; delay: number }) {
  const move = `left ${FOCUS_MOVE}, top ${FOCUS_MOVE}, width ${FOCUS_MOVE}, height ${FOCUS_MOVE}`;
  const frameStyle: CSSProperties = {
    position: 'absolute', left: x, top: y, width: w, height: h, boxSizing: 'border-box',
    border: `2px solid ${FOCUS_RED}`,
    background: 'rgba(255,45,63,0.14)',
    boxShadow: `0 0 10px 1px rgba(255,45,63,0.85), 0 0 26px rgba(255,45,63,0.45), inset 0 0 18px rgba(255,45,63,0.35)`,
    transition: move,
    animation: `fade 0.35s ${delay}s ease-out both`,
  };
  return (
    <div style={frameStyle}>
      <span style={{
        position: 'absolute', left: -2, bottom: '100%', maxWidth: Math.max(w + 4, 64), overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        padding: '2px 6px 1px', background: FOCUS_RED, color: '#fff', boxShadow: '0 0 10px rgba(255,45,63,0.8)',
        fontFamily: 'var(--font-mono)', fontSize: 10, lineHeight: '13px', fontWeight: 600, letterSpacing: '0.1em', textTransform: 'uppercase',
      }}>{label}</span>
    </div>
  );
}
