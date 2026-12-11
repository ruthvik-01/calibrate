"use client";

import { useEffect, useRef, useState } from "react";

type FlowStepItem = {
  index: string;
  legend: string;
  title: string;
  body: string;
};

const FLOW_STEPS: FlowStepItem[] = [
  {
    index: "01",
    legend: "Resume",
    title: "Upload your resume",
    body: "Drop in your PDF once. Turio extracts your skills, roles, and experience locally—unknown fields stay blank and nothing is fabricated.",
  },
  {
    index: "02",
    legend: "Matching",
    title: "Match against live roles",
    body: "Compare your profile against the full job inventory using SBERT semantic signals, TF-IDF, or keyword scoring with transparent skill evidence.",
  },
  {
    index: "03",
    legend: "Review",
    title: "Prepare & review fields",
    body: "Reuse your saved answers across single or bulk applications. Every required field is surfaced for you to inspect and edit.",
  },
  {
    index: "04",
    legend: "Submit",
    title: "Approve before submission",
    body: "Preparation never submits on its own. Confirm the unchanged review snapshot, then track interviews and outcomes in one place.",
  },
];

let activeScrollRaf = 0;

function smoothScrollToTarget(targetEl: HTMLElement | null, offsetPx = 88) {
  if (!targetEl || typeof window === "undefined") return;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    targetEl.scrollIntoView({ behavior: "auto", block: "start" });
    return;
  }
  if (activeScrollRaf) {
    cancelAnimationFrame(activeScrollRaf);
    activeScrollRaf = 0;
  }

  const startY = window.scrollY;
  const targetY = Math.max(0, targetEl.getBoundingClientRect().top + startY - offsetPx);
  const delta = targetY - startY;
  if (Math.abs(delta) < 2) return;

  const duration = 1150;
  const startTime = performance.now();
  let cancelled = false;

  const cancel = () => {
    cancelled = true;
    if (activeScrollRaf) {
      cancelAnimationFrame(activeScrollRaf);
      activeScrollRaf = 0;
    }
    cleanup();
  };

  const cleanup = () => {
    window.removeEventListener("wheel", cancel);
    window.removeEventListener("touchstart", cancel);
    window.removeEventListener("keydown", cancel);
  };

  window.addEventListener("wheel", cancel, { passive: true, once: true });
  window.addEventListener("touchstart", cancel, { passive: true, once: true });
  window.addEventListener("keydown", cancel, { passive: true, once: true });

  const easeExpoOut = (t: number) => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * t));

  const tick = (now: number) => {
    if (cancelled) return;
    const elapsed = now - startTime;
    const progress = Math.min(1, elapsed / duration);
    const eased = easeExpoOut(progress);
    window.scrollTo(0, startY + delta * eased);
    if (progress < 1) {
      activeScrollRaf = requestAnimationFrame(tick);
    } else {
      activeScrollRaf = 0;
      cleanup();
    }
  };

  activeScrollRaf = requestAnimationFrame(tick);
}

export function scrollToHowItWorks() {
  const el = document.getElementById("how-it-works");
  smoothScrollToTarget(el, 88);
}

// --- Procedural Dot-Matrix Canvas Helpers ---

type Palette = {
  bg: string;
  dotOff: string;
  primary: string;
  muted: string;
  accent: string;
  success: string;
};

type DotCell = {
  col: number;
  row: number;
  color: string;
  alpha: number;
  angle: number;
  dist: number;
};

function readPalette(sectionEl: HTMLElement): Palette {
  const styles = getComputedStyle(sectionEl);
  const val = (name: string, fallback: string) => styles.getPropertyValue(name).trim() || fallback;
  return {
    bg: val("--flow-surface", "#0d0c0b"),
    dotOff: val("--flow-dot-off", "rgba(245, 241, 236, 0.16)"),
    primary: val("--flow-text", "#f5f1ec"),
    muted: val("--flow-muted", "rgba(245, 241, 236, 0.68)"),
    accent: val("--flow-accent", "#e0533c"),
    success: val("--flow-success", "#52b788"),
  };
}

function sdfRoundedRect(px: number, py: number, cx: number, cy: number, hw: number, hh: number, r: number): number {
  const dx = Math.abs(px - cx) - hw + r;
  const dy = Math.abs(py - cy) - hh + r;
  return Math.hypot(Math.max(dx, 0), Math.max(dy, 0)) + Math.min(Math.max(dx, dy), 0) - r;
}

function sampleSceneCells(step: number, cols: number, rows: number, tSec: number, palette: Palette): DotCell[] {
  const cells: DotCell[] = [];
  const cx = (cols - 1) / 2;
  const cy = (rows - 1) / 2;
  const minDim = Math.min(cols, rows);

  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const nx = (c - cx) / (minDim * 0.5);
      const ny = (r - cy) / (minDim * 0.5);
      let color = "";
      let alpha = 0;

      if (step === 0) {
        // Scene 0: Resume — rounded document card with animated scanning/dropping text rows
        const cardDist = sdfRoundedRect(nx, ny, 0, 0.04, 0.56, 0.68, 0.14);
        const tabDist = sdfRoundedRect(nx, ny, -0.24, -0.68, 0.24, 0.09, 0.05);
        if (Math.abs(cardDist) < 0.075 || Math.abs(tabDist) < 0.065) {
          color = palette.primary;
          alpha = 0.85;
        } else if (cardDist < 0) {
          const dropPhase = (tSec * 0.55) % 1;
          const scanY = -0.45 + dropPhase * 0.92;
          const isLine1 = Math.abs(ny + 0.34) < 0.045 && nx > -0.36 && nx < 0.22;
          const isLine2 = Math.abs(ny + 0.12) < 0.045 && nx > -0.36 && nx < 0.36;
          const isLine3 = Math.abs(ny - 0.10) < 0.045 && nx > -0.36 && nx < 0.30;
          const isLine4 = Math.abs(ny - 0.32) < 0.045 && nx > -0.36 && nx < 0.16;
          const isScan = Math.abs(ny - scanY) < 0.055 && nx > -0.42 && nx < 0.42;
          if (isScan) {
            color = palette.accent;
            alpha = 0.95;
          } else if (isLine1 || isLine2 || isLine3 || isLine4) {
            color = palette.muted;
            alpha = 0.72;
          }
        }
      } else if (step === 1) {
        // Scene 1: Matching — central pulsing core with concentric expanding rings
        const d = Math.hypot(nx, ny);
        const beat = (tSec * 1.15) % 1;
        if (d < 0.14 + Math.sin(tSec * 4) * 0.02) {
          color = palette.accent;
          alpha = 0.96;
        } else {
          for (let ring = 0; ring < 3; ring++) {
            const radius = ((beat + ring / 3) % 1) * 0.98;
            if (Math.abs(d - radius) < 0.055) {
              const fade = 1 - radius / 1.05;
              color = ring === 0 ? palette.accent : palette.primary;
              alpha = Math.max(0.18, fade * 0.88);
              break;
            }
          }
        }
      } else if (step === 2) {
        // Scene 2: Review — 2x2 rounded field pads pulsing, active pad cycling
        const activeIdx = Math.floor(tSec * 0.9) % 4;
        const offsets: Array<[number, number]> = [
          [-0.36, -0.32],
          [0.36, -0.32],
          [-0.36, 0.32],
          [0.36, 0.32],
        ];
        for (let idx = 0; idx < 4; idx++) {
          const [ox, oy] = offsets[idx];
          const d = sdfRoundedRect(nx, ny, ox, oy, 0.25, 0.22, 0.08);
          if (d < 0.03) {
            const isActive = idx === activeIdx;
            const edge = Math.abs(d) < 0.055;
            if (isActive) {
              color = palette.accent;
              alpha = edge ? 0.95 : 0.45 + 0.2 * Math.sin(tSec * 5);
            } else {
              color = palette.primary;
              alpha = edge ? 0.72 : 0.18;
            }
            break;
          }
        }
      } else {
        // Scene 3: Submit — approval frame with ease-out filling progress bar & checkmark
        const frameDist = sdfRoundedRect(nx, ny, 0, 0, 0.68, 0.46, 0.12);
        if (Math.abs(frameDist) < 0.07) {
          color = palette.primary;
          alpha = 0.85;
        } else if (frameDist < 0) {
          const cycle = (tSec % 4.5) / 4.5;
          const fill = 1 - Math.pow(1 - Math.min(1, cycle * 1.25), 3);
          const barDist = sdfRoundedRect(nx, ny, 0, 0.18, 0.48, 0.08, 0.04);
          if (barDist < 0) {
            const fillX = -0.48 + fill * 0.96;
            if (nx <= fillX) {
              color = palette.accent;
              alpha = 0.95;
            } else {
              color = palette.muted;
              alpha = 0.25;
            }
          }
          // Checkmark motif above the bar
          const checkSeg1 = Math.abs((ny + 0.04) - (nx + 0.08) * 1.1) < 0.055 && nx >= -0.22 && nx <= -0.05;
          const checkSeg2 = Math.abs((ny + 0.04) + (nx + 0.08) * 0.85) < 0.055 && nx >= -0.06 && nx <= 0.22;
          if (checkSeg1 || checkSeg2) {
            color = fill > 0.88 ? palette.success : palette.primary;
            alpha = 0.92;
          }
        }
      }

      if (alpha > 0 && color) {
        cells.push({
          col: c,
          row: r,
          color,
          alpha,
          angle: Math.atan2(r - cy, c - cx),
          dist: Math.hypot(c - cx, r - cy),
        });
      }
    }
  }

  return cells;
}

function sortCellsRadially(cells: DotCell[]): DotCell[] {
  const sectors = 48;
  return [...cells].sort((a, b) => {
    const sa = Math.floor(((a.angle + Math.PI) / (2 * Math.PI)) * sectors);
    const sb = Math.floor(((b.angle + Math.PI) / (2 * Math.PI)) * sectors);
    if (sa !== sb) return sa - sb;
    return a.dist - b.dist;
  });
}

export function HowItWorksFlow() {
  const [activeStep, setActiveStep] = useState(0);
  const sectionRef = useRef<HTMLElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const activeStepRef = useRef(0);
  const isVisibleRef = useRef(false);

  // Track which step is centered in viewport (Solea ScrollTrigger equivalent)
  useEffect(() => {
    const section = sectionRef.current;
    if (!section) return;

    const stepEls = Array.from(section.querySelectorAll<HTMLElement>("li[data-flow-step]"));
    if (stepEls.length === 0) return;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const idx = Number((entry.target as HTMLElement).dataset.flowStep);
            if (!Number.isNaN(idx)) {
              setActiveStep(idx);
            }
          }
        }
      },
      { rootMargin: "-40% 0px -40% 0px", threshold: 0 },
    );

    stepEls.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, []);

  // Dot-matrix procedural canvas + radial morphing on step transitions
  useEffect(() => {
    const canvas = canvasRef.current;
    const section = sectionRef.current;
    if (!canvas || !section) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let palette = readPalette(section);
    let cols = 0;
    let rows = 0;
    let pitch = 8;
    let dotSize = 4;
    let rafId = 0;
    let lastDraw = 0;
    let lastRenderedStep = activeStepRef.current;
    let morphStart = 0;
    let morphFrom: DotCell[] = [];
    let morphTo: DotCell[] = [];
    const MORPH_MS = 1100;
    const bgCanvas = document.createElement("canvas");
    const bgCtx = bgCanvas.getContext("2d");

    const rebuildBgGrid = () => {
      const w = canvas.width;
      const h = canvas.height;
      if (!w || !h || !cols || !rows || !bgCtx) return;
      bgCanvas.width = w;
      bgCanvas.height = h;
      const offsetX = Math.floor((w - cols * pitch) / 2) + Math.floor((pitch - dotSize) / 2);
      const offsetY = Math.floor((h - rows * pitch) / 2) + Math.floor((pitch - dotSize) / 2);
      bgCtx.clearRect(0, 0, w, h);
      bgCtx.fillStyle = palette.dotOff;
      bgCtx.globalAlpha = 0.55;
      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
          bgCtx.fillRect(offsetX + c * pitch, offsetY + r * pitch, dotSize, dotSize);
        }
      }
      bgCtx.globalAlpha = 1;
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      const w = Math.round(rect.width);
      const h = Math.round(rect.height);
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      pitch = window.innerWidth < 768 ? 7 : 8;
      dotSize = Math.max(3, Math.floor(pitch * 0.5));
      cols = Math.max(12, Math.floor(w / pitch));
      rows = Math.max(10, Math.floor(h / pitch));
      rebuildBgGrid();
    };

    const drawFrame = (now: number) => {
      if (cols === 0 || rows === 0) resize();
      const w = canvas.width;
      const h = canvas.height;
      if (!w || !h) return;

      const tSec = now * 0.001;
      const targetStep = activeStepRef.current;

      if (targetStep !== lastRenderedStep) {
        if (!reducedMotion && morphTo.length > 0) {
          morphFrom = sortCellsRadially(morphTo);
          morphTo = sortCellsRadially(sampleSceneCells(targetStep, cols, rows, tSec + 1.1, palette));
          morphStart = now;
        } else {
          morphStart = 0;
        }
        lastRenderedStep = targetStep;
      }

      ctx.clearRect(0, 0, w, h);

      const offsetX = Math.floor((w - cols * pitch) / 2) + Math.floor((pitch - dotSize) / 2);
      const offsetY = Math.floor((h - rows * pitch) / 2) + Math.floor((pitch - dotSize) / 2);

      // Blit cached static background dot grid
      if (bgCanvas.width === w && bgCanvas.height === h) {
        ctx.drawImage(bgCanvas, 0, 0);
      }

      const morphElapsed = morphStart > 0 ? now - morphStart : MORPH_MS + 1;
      if (morphStart > 0 && morphElapsed < MORPH_MS && morphFrom.length > 0 && morphTo.length > 0) {
        const raw = morphElapsed / MORPH_MS;
        const k = raw < 0.5 ? 4 * raw * raw * raw : 1 - Math.pow(-2 * raw + 2, 3) / 2;
        const arc = Math.sin(Math.PI * k) * 1.4;
        const count = Math.max(morphFrom.length, morphTo.length);

        for (let i = 0; i < count; i++) {
          const a = morphFrom[i % morphFrom.length];
          const b = morphTo[i % morphTo.length];
          const dx = b.col - a.col;
          const dy = b.row - a.row;
          const len = Math.hypot(dx, dy) || 1;
          const px = (-dy / len) * arc;
          const py = (dx / len) * arc;
          const col = Math.round(a.col + dx * k + px);
          const row = Math.round(a.row + dy * k + py);
          if (col < 0 || col >= cols || row < 0 || row >= rows) continue;
          ctx.fillStyle = k > 0.5 ? b.color : a.color;
          ctx.globalAlpha = a.alpha + (b.alpha - a.alpha) * k;
          ctx.fillRect(offsetX + col * pitch, offsetY + row * pitch, dotSize, dotSize);
        }
      } else {
        morphStart = 0;
        const cells = sampleSceneCells(targetStep, cols, rows, tSec, palette);
        morphTo = cells;
        for (const cell of cells) {
          ctx.fillStyle = cell.color;
          ctx.globalAlpha = cell.alpha;
          ctx.fillRect(offsetX + cell.col * pitch, offsetY + cell.row * pitch, dotSize, dotSize);
        }
      }
      ctx.globalAlpha = 1;
    };

    const loop = (now: number) => {
      if (!isVisibleRef.current || reducedMotion) {
        rafId = 0;
        return;
      }
      if (now - lastDraw >= 32) {
        lastDraw = now;
        drawFrame(now);
      }
      rafId = requestAnimationFrame(loop);
    };

    const startLoop = () => {
      if (reducedMotion) {
        drawFrame(performance.now());
        return;
      }
      if (!rafId && isVisibleRef.current) {
        rafId = requestAnimationFrame(loop);
      }
    };

    resize();
    drawFrame(performance.now());

    const ro = new ResizeObserver(() => {
      resize();
      drawFrame(performance.now());
    });
    ro.observe(canvas);

    const visObserver = new IntersectionObserver(
      ([entry]) => {
        isVisibleRef.current = !!entry?.isIntersecting;
        if (isVisibleRef.current) {
          startLoop();
        } else if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = 0;
        }
      },
      { threshold: 0.01 },
    );
    visObserver.observe(section);

    const themeObserver = new MutationObserver(() => {
      palette = readPalette(section);
      rebuildBgGrid();
      drawFrame(performance.now());
    });
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      ro.disconnect();
      visObserver.disconnect();
      themeObserver.disconnect();
    };
  }, []);

  useEffect(() => {
    activeStepRef.current = activeStep;
  }, [activeStep]);

  return (
    <section id="how-it-works" ref={sectionRef} className="flow-section" aria-labelledby="how-it-works-title">
      <div className="container">
        <div className="flow-header">
          <p className="flow-eyebrow">
            <span className="flow-eyebrow-mark" aria-hidden="true" />
            <span className="flow-eyebrow-index">01</span>
            <span>How it works</span>
          </p>
          <h2 id="how-it-works-title" className="flow-title">
            From your resume to submitted.
          </h2>
        </div>

        <div className="flow-body">
          <div className="flow-sticky-col">
            <div className="flow-sticky">
              <div className="flow-lane">
                <canvas ref={canvasRef} className="flow-canvas" aria-hidden="true" />
              </div>
              <ul className="flow-legend" aria-label="Workflow stages">
                {FLOW_STEPS.map((item, i) => (
                  <li key={item.index} className={`flow-legend-item${i <= activeStep ? " is-on" : ""}`}>
                    <button
                      type="button"
                      className="flow-legend-btn"
                      onClick={() => {
                        const stepEl = sectionRef.current?.querySelector<HTMLElement>(`li[data-flow-step="${i}"]`);
                        smoothScrollToTarget(stepEl ?? null, 140);
                      }}
                    >
                      <span className="flow-swatch" data-on={i === activeStep ? "true" : undefined} aria-hidden="true" />
                      <span>{item.legend}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          </div>

          <div className="flow-steps-col">
            <ol className="flow-steps">
              {FLOW_STEPS.map((item, i) => (
                <li
                  key={item.index}
                  data-flow-step={i}
                  className={`flow-step${i === activeStep ? " is-active" : ""}`}
                >
                  <span className="flow-step-index">{item.index}</span>
                  <h3>{item.title}</h3>
                  <p>{item.body}</p>
                </li>
              ))}
            </ol>
          </div>
        </div>
      </div>
    </section>
  );
}
