import { useEffect, useRef } from "react";

// Small interface glyphs share one stroke weight at navigation and metric sizes.
const paths = {
  overview: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  recovery: "M3 12h4l3-8 4 16 3-8h4",
  registry: "m12 3 9 5-9 5-9-5z M3 12l9 5 9-5 M3 16l9 5 9-5",
  llm: "M4 4h16v12H9l-5 4z M8 8h8 M8 12h5",
  audit: "M5 3h14v18H5z M8.5 8h7 M8.5 12h7 M8.5 16h4",
  refresh: "M20 10a8 8 0 0 0-14-4L3 9 M3 4v5h5 M4 14a8 8 0 0 0 14 4l3-3 M21 20v-5h-5",
  latency: "M12 3v3 M9 3h6 M18 7l2-2 M12 9v5l3 2 M20 14a8 8 0 1 1-16 0 8 8 0 0 1 16 0",
  errors: "m12 3 9 16H3z M12 9v4 M12 16v.5",
  accuracy: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0 M12 12h.01",
  arrow: "M5 12h14 M14 7l5 5-5 5",
  menu: "M3 6h18 M3 12h18 M3 18h18",
  close: "m6 6 12 12 M18 6 6 18",
  signal: "M3 15h4l2-8 4 12 3-14 2 10h3",
  link: "M9 15l6-6 M8 11l-2 2a4 4 0 0 0 5 6l3-3 M16 13l2-2a4 4 0 0 0-5-6l-3 3",
  shield: "m12 2 8 3v6c0 5-3 8-8 11-5-3-8-6-8-11V5z M8 12h2l1-4 2 8 1-4h2",
} as const;
export type GlyphName = keyof typeof paths;
export function Glyph({ name, size = 18 }: { name: GlyphName; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinejoin="round"
      strokeLinecap="round"
    >
      <path d={paths[name]} />
    </svg>
  );
}

// Decorative contour lines are separate from the measured signals below the banner.
export function Contours() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    function draw() {
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const w = canvas.clientWidth,
        h = canvas.clientHeight,
        d = Math.min(window.devicePixelRatio, 2);
      canvas.width = Math.round(w * d);
      canvas.height = Math.round(h * d);
      ctx.scale(d, d);
      for (let i = 0; i < 46; i++) {
        ctx.beginPath();
        for (let x = 0; x <= w + 2; x += 2) {
          const t = x / w,
            f = i / 45;
          const y =
            h *
            (0.77 +
              0.58 * f -
              0.34 * Math.sin(t * 7.4 - 2.7 + f * 1.7) -
              0.49 * t -
              0.17 * Math.sin(t * 12 + f * 1.6));
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = `rgba(${184 + Math.round((44 * i) / 45)},${159 + Math.round((35 * i) / 45)},255,${0.45 + (0.2 * i) / 45})`;
        ctx.lineWidth = 0.85;
        ctx.stroke();
      }
    }
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    draw();
    return () => observer.disconnect();
  }, []);
  return <canvas className="contours" ref={ref} aria-hidden="true" />;
}
