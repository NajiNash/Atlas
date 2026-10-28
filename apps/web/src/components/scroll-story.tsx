"use client";
import { useReducedMotion } from "./use-reduced-motion";
import { useRef } from "react";
import {
  motion,
  useScroll,
  useTransform,
  type MotionValue,
} from "motion/react";
import { ArrowDown, FileText, Network, ScanLine, Sparkles } from "lucide-react";
const stages = [
  {
    title: "Start with the source.",
    label: "Documents",
    description:
      "A paper. A report. An idea worth keeping. Your research will begin with the material you trust.",
    icon: FileText,
    detail: "01 / COLLECT",
  },
  {
    title: "Find what matters.",
    label: "Knowledge extraction",
    description:
      "Bring structure to the unstructured. Surface the concepts and context hidden inside your sources.",
    icon: ScanLine,
    detail: "02 / UNDERSTAND",
  },
  {
    title: "Connect the dots.",
    label: "Semantic connections",
    description:
      "Move beyond matching words. Discover how ideas relate, even when they speak a different language.",
    icon: Network,
    detail: "03 / CONNECT",
  },
  {
    title: "Follow the evidence.",
    label: "AI answers",
    description:
      "Turn a good question into a grounded perspective, with a clear path back to the original source.",
    icon: Sparkles,
    detail: "04 / DISCOVER",
  },
];
function StoryPanel({
  index,
  progress,
  reduced,
}: {
  index: number;
  progress: MotionValue<number>;
  reduced: boolean;
}) {
  const stage = stages[index];
  const Icon = stage.icon;
  // Derive each fade from the same progress value. A callback also avoids
  // native scroll-timeline interpolation leaving the first panel visible.
  const opacity = useTransform(progress, (value) => {
    const clamp = (n: number) => Math.max(0, Math.min(1, n));
    const enter = index === 0 ? 1 : clamp((value - (index / 4 - 0.035)) / 0.07);
    const exit =
      index === 3 ? 1 : clamp(((index + 1) / 4 + 0.035 - value) / 0.07);
    return Math.min(enter, exit);
  });
  const y = useTransform(
    progress,
    [index / 4, index / 4 + 0.08, (index + 1) / 4],
    [24, 0, -16],
  );
  return (
    <motion.article
      className={`story-panel story-panel-${index}`}
      style={reduced ? undefined : { opacity, y }}
    >
      <div className="story-panel-copy">
        <span className="eyebrow">{stage.detail}</span>
        <h3>{stage.title}</h3>
        <p>{stage.description}</p>
        <span className="mono planned-tag">PLANNED CAPABILITY</span>
      </div>
      <div className={`story-diagram diagram-${index}`} aria-hidden="true">
        <div className="diagram-orbit orbit-one" />
        <div className="diagram-orbit orbit-two" />
        <div className="diagram-core">
          <Icon size={40} strokeWidth={1} />
        </div>
        <span className="diagram-label">{stage.label}</span>
        {[0, 1, 2, 3].map((n) => (
          <div key={n} className={`diagram-satellite satellite-${n}`}>
            <span>
              {index === 0 ? (
                <FileText size={18} />
              ) : index === 1 ? (
                ["Aa", "#", "↗", "{} "][n]
              ) : index === 2 ? (
                "✳"
              ) : (
                ["01", "02", "03", "↗"][n]
              )}
            </span>
          </div>
        ))}
        <span className="diagram-caption mono">
          {
            [
              "SOURCE MATERIAL",
              "STRUCTURED CONTEXT",
              "A NETWORK OF MEANING",
              "ANSWERS WITH ORIGINS",
            ][index]
          }
        </span>
      </div>
    </motion.article>
  );
}
export function ScrollStory() {
  const ref = useRef<HTMLDivElement>(null);
  const reduced = useReducedMotion();
  const { scrollYProgress } = useScroll({
    target: ref,
    offset: ["start start", "end end"],
  });
  const scaleX = useTransform(scrollYProgress, [0, 1], [0, 1]);
  return (
    <section
      id="approach"
      className={`story-section ${reduced ? "story-reduced" : ""}`}
      ref={ref}
      aria-labelledby="approach-title"
    >
      <div className="story-sticky">
        <div className="section-top">
          <span className="eyebrow">01 / THE APPROACH</span>
          <span className="mono section-note">
            A VISION TAKING SHAPE <span className="status-dot" />
          </span>
        </div>
        <div className="story-heading">
          <h2 id="approach-title">
            Less information overload.
            <br />
            <span className="serif">More understanding.</span>
          </h2>
          <p>
            One connected journey.
            <br />
            From a source to a new perspective.
          </p>
        </div>
        <ol className="story-steps">
          {stages.map((stage, i) => (
            <li key={stage.label}>
              <span className="mono">0{i + 1}</span>
              {stage.label}
            </li>
          ))}
        </ol>
        <div className="story-track">
          <motion.div style={{ scaleX: reduced ? 1 : scaleX }} />
        </div>
        <div className="story-panels">
          {stages.map((_, i) => (
            <StoryPanel
              key={i}
              index={i}
              progress={scrollYProgress}
              reduced={!!reduced}
            />
          ))}
        </div>
        <div className="story-foot mono">
          <span>WORKFLOW PREVIEW / IN DEVELOPMENT</span>
          <span className="scroll-hint">
            SCROLL TO EXPLORE <ArrowDown size={13} />
          </span>
        </div>
      </div>
    </section>
  );
}
