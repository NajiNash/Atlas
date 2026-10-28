"use client";
import { useReducedMotion } from "./use-reduced-motion";
import Link from "next/link";
import { motion, MotionConfig } from "motion/react";
import {
  ArrowDown,
  ArrowRight,
  ArrowUpRight,
  Asterisk,
  FileText,
  Fingerprint,
  Route,
} from "lucide-react";
import { Navigation } from "./navigation";
import { Brand } from "./brand";
import { KnowledgeMap } from "./knowledge-map";
import { ScrollStory } from "./scroll-story";
export function Landing() {
  const reduced = useReducedMotion();
  return (
    <MotionConfig reducedMotion="user">
      <Navigation />
      <main id="main">
        <section className="hero">
          <div className="hero-topline mono">
            <span>
              <span className="status-dot" /> AN INDEPENDENT EXPLORATION IN AI &
              KNOWLEDGE
            </span>
            <span>EST. 2026 / VOL. 001</span>
          </div>
          <div className="hero-copy">
            <div className="hero-title">
              <motion.h1
                initial={reduced ? false : { opacity: 0, y: 30 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.85, ease: [0.22, 1, 0.36, 1] }}
              >
                Knowledge.
                <br />
                <motion.span
                  className="serif"
                  initial={reduced ? false : { opacity: 0, y: 25 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 1, delay: 0.18 }}
                >
                  In a new light.
                </motion.span>
                <span className="hero-asterisk">
                  <Asterisk strokeWidth={1.3} />
                </span>
              </motion.h1>
            </div>
            <motion.div
              className="hero-aside"
              initial={reduced ? false : { opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.8, delay: 0.35 }}
            >
              <span className="eyebrow">YOUR NEXT PERSPECTIVE</span>
              <p>
                A clearer way to explore what you know. And discover what you
                don’t.
              </p>
              <Link href="/workspace" className="button button-accent">
                Enter Atlas <ArrowUpRight size={18} />
              </Link>
              <span className="hero-disclaimer">
                The foundation is here. The possibilities are unfolding.
              </span>
            </motion.div>
          </div>
          <div className="hero-map-wrap">
            <KnowledgeMap />
            <div className="map-side-label mono">
              EVERY SOURCE IS A STARTING POINT.
            </div>
          </div>
          <div className="hero-bottom">
            <a className="text-link mono" href="#approach">
              <ArrowDown size={14} /> EXPLORE THE THINKING
            </a>
            <span className="mono">
              AI KNOWLEDGE & RESEARCH PLATFORM{" "}
              <span className="muted">/ IN DEVELOPMENT</span>
            </span>
          </div>
        </section>
        <ScrollStory />
        <section className="features section-pad" id="possibilities">
          <div className="section-top flex items-center justify-between">
            <span className="eyebrow">02 / THE POSSIBILITIES</span>
            <span className="mono section-note">ON THE HORIZON</span>
          </div>
          <div className="features-intro">
            <h2>
              Make room for
              <br />
              <span className="serif">deeper thinking.</span>
            </h2>
            <p>
              Research is more than collecting things.
              <br />
              It’s seeing what they mean together.
              <br />
              <span className="muted">Here’s where Atlas is headed.</span>
            </p>
          </div>
          <div className="feature-list">
            {[
              {
                n: "01",
                title: "Sources with substance.",
                subtitle: "DOCUMENT INTELLIGENCE",
                text: "Give every paper, document, and reference a place in the bigger picture. Built for understanding, beyond storage.",
                icon: FileText,
              },
              {
                n: "02",
                title: "Evidence, always.",
                subtitle: "GROUNDED ANSWERS",
                text: "Confidence should come with a source. Trace future answers back to the material behind them.",
                icon: Fingerprint,
              },
              {
                n: "03",
                title: "Curiosity, with direction.",
                subtitle: "RESEARCH WORKFLOWS",
                text: "Follow a question further. A future home for focused investigations, connected ideas, and meaningful discoveries.",
                icon: Route,
              },
            ].map(({ n, title, subtitle, text, icon: Icon }) => (
              <article className="feature-row" key={n}>
                <span className="mono feature-number">{n}</span>
                <div className="feature-symbol">
                  <Icon strokeWidth={0.8} />
                </div>
                <div>
                  <span className="eyebrow">{subtitle}</span>
                  <h3>{title}</h3>
                </div>
                <div className="feature-description">
                  <p>{text}</p>
                  <span className="mono planned-tag">
                    IN DEVELOPMENT <ArrowUpRight size={12} />
                  </span>
                </div>
              </article>
            ))}
          </div>
        </section>
        <section className="closing section-pad">
          <div className="closing-top mono">
            <span>THE NEXT CHAPTER STARTS WITH A QUESTION.</span>
            <Asterisk size={36} strokeWidth={1} />
          </div>
          <h2>
            A world of knowledge.
            <br />
            <span className="serif">Your point of view.</span>
          </h2>
          <div className="closing-bottom flex justify-between">
            <p>
              Step inside the foundation of Atlas.
              <br />A new research practice is taking shape.
            </p>
            <Link className="button button-dark" href="/workspace">
              Explore the workspace <ArrowRight size={18} />
            </Link>
          </div>
        </section>
      </main>
      <footer className="site-footer">
        <Brand />
        <span className="mono">
          A LITTLE MORE CONNECTED. A LITTLE MORE CLEAR.
        </span>
        <a href="#main" className="text-link mono">
          BACK TO TOP ↑
        </a>
        <div className="footer-bottom mono">
          <span>© {new Date().getFullYear()} ATLAS / MILESTONE 01</span>
          <span>BUILT WITH INTENTION. STILL EXPLORING.</span>
        </div>
      </footer>
    </MotionConfig>
  );
}
