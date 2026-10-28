"use client";
import { useReducedMotion } from "./use-reduced-motion";
import { motion, useMotionValue, useSpring, useTransform } from "motion/react";
import type { PointerEvent } from "react";
const points = [
  [110, 262],
  [210, 120],
  [286, 310],
  [360, 205],
  [440, 94],
  [493, 354],
  [580, 228],
  [668, 130],
  [713, 320],
  [803, 214],
  [861, 389],
  [377, 452],
  [185, 434],
  [620, 470],
];
const edges = [
  [0, 1],
  [0, 2],
  [1, 3],
  [2, 3],
  [3, 4],
  [3, 5],
  [3, 6],
  [4, 7],
  [5, 6],
  [6, 7],
  [6, 8],
  [7, 9],
  [8, 9],
  [8, 10],
  [5, 11],
  [2, 12],
  [11, 13],
  [8, 13],
  [6, 9],
  [11, 12],
];
export function KnowledgeMap({ compact = false }: { compact?: boolean }) {
  const reduced = useReducedMotion();
  const x = useMotionValue(0);
  const y = useMotionValue(0);
  const sx = useSpring(x, { stiffness: 70, damping: 25 });
  const sy = useSpring(y, { stiffness: 70, damping: 25 });
  const rotateX = useTransform(sy, [-1, 1], [3, -3]);
  const rotateY = useTransform(sx, [-1, 1], [-3, 3]);
  function move(event: PointerEvent<HTMLDivElement>) {
    if (reduced || event.pointerType !== "mouse") return;
    const rect = event.currentTarget.getBoundingClientRect();
    x.set(((event.clientX - rect.left) / rect.width) * 2 - 1);
    y.set(((event.clientY - rect.top) / rect.height) * 2 - 1);
  }
  return (
    <div
      className={`knowledge-map ${compact ? "map-compact" : ""}`}
      onPointerMove={move}
      onPointerLeave={() => {
        x.set(0);
        y.set(0);
      }}
    >
      <motion.svg
        viewBox="0 0 960 560"
        role="img"
        aria-label="Conceptual map of knowledge: sources connected across a field of discovery"
        style={reduced ? undefined : { rotateX, rotateY }}
      >
        <defs>
          <pattern
            id={compact ? "grid-small" : "grid-hero"}
            width="40"
            height="40"
            patternUnits="userSpaceOnUse"
          >
            <path
              d="M40 0H0v40"
              fill="none"
              stroke="currentColor"
              strokeWidth=".5"
              opacity=".18"
            />
          </pattern>
        </defs>
        <rect
          width="960"
          height="560"
          fill={`url(#${compact ? "grid-small" : "grid-hero"})`}
        />
        <g
          className="map-contours"
          fill="none"
          stroke="currentColor"
          strokeWidth=".8"
        >
          {[0, 1, 2, 3, 4, 5, 6].map((i) => (
            <ellipse
              key={i}
              cx="489"
              cy="280"
              rx={100 + i * 46}
              ry={56 + i * 27}
              transform={`rotate(-27 489 280)`}
              opacity={0.28 - i * 0.025}
            />
          ))}
        </g>
        <path
          d="M0 280H960M480 0v560"
          stroke="currentColor"
          strokeDasharray="3 8"
          opacity=".2"
        />
        <g fill="none" stroke="currentColor" strokeWidth="1">
          {edges.map(([a, b], i) => (
            <motion.path
              key={i}
              d={`M${points[a][0]} ${points[a][1]}L${points[b][0]} ${points[b][1]}`}
              initial={reduced ? false : { pathLength: 0 }}
              animate={{ pathLength: 1 }}
              transition={{
                duration: 1.5,
                delay: reduced ? 0 : 0.5 + i * 0.025,
              }}
              opacity={i % 3 === 0 ? 0.65 : 0.25}
            />
          ))}
        </g>
        {points.map(([cx, cy], i) => (
          <g key={i}>
            <circle
              cx={cx}
              cy={cy}
              r={i === 6 ? 18 : 9}
              fill="var(--bg)"
              stroke="currentColor"
              strokeOpacity={i === 6 ? 1 : 0.45}
            />
            <circle cx={cx} cy={cy} r={i === 6 ? 5 : 2.5} fill="currentColor" />
            {[1, 4, 6, 10, 11].includes(i) && (
              <text
                x={cx + 17}
                y={cy - 16}
                fill="currentColor"
                fontSize="9"
                fontFamily="monospace"
                letterSpacing="1.2"
              >
                {
                  (
                    {
                      1: "SOURCE / 01",
                      4: "CONTEXT",
                      6: "CONNECTION",
                      10: "NEW PERSPECTIVE",
                      11: "EVIDENCE",
                    } as Record<number, string>
                  )[i]
                }
              </text>
            )}
          </g>
        ))}
        <g stroke="currentColor" opacity=".5">
          <path d="M22 35V15h20M918 15h20v20M22 525v20h20M918 545h20v-20" />
        </g>
        <text
          x="32"
          y="67"
          fill="currentColor"
          opacity=".45"
          fontSize="9"
          fontFamily="monospace"
        >
          ATLAS / KNOWLEDGE TOPOGRAPHY
        </text>
        <text
          x="32"
          y="524"
          fill="currentColor"
          opacity=".45"
          fontSize="9"
          fontFamily="monospace"
        >
          CONCEPTUAL VISUALIZATION — NOT LIVE DATA
        </text>
      </motion.svg>
      <div className="map-coordinate mono">
        35° 40′ N &nbsp; / &nbsp; 139° 41′ E
        <span>AN OPEN FIELD OF POSSIBILITY</span>
      </div>
    </div>
  );
}
