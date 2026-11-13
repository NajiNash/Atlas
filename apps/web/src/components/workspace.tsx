"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  ArrowUpRight,
  ArrowRight,
  LayoutGrid,
  Files,
  MessageSquare,
  Route,
  ChartNoAxesCombined,
  PanelLeftClose,
  PanelLeft,
  Compass,
  FilePlus2,
  Asterisk,
} from "lucide-react";
import { Brand } from "./brand";
import { ConnectionStatus } from "./connection-status";
import { WorkspaceManager } from "./workspace-manager";
import type { CurrentUser } from "./atlas-api";
export function Workspace({ user }: { user?: CurrentUser }) {
  const [open, setOpen] = useState(false);
  const sidebar = useRef<HTMLElement>(null);
  useEffect(() => {
    // Keep this query aligned with the sidebar's CSS breakpoint. Closing the
    // drawer also releases its scroll lock and keyboard trap on desktop.
    const mobile = window.matchMedia("(max-width: 760px)");
    function closeOnDesktop() {
      if (!mobile.matches) setOpen(false);
    }
    mobile.addEventListener("change", closeOnDesktop);
    return () => mobile.removeEventListener("change", closeOnDesktop);
  }, []);
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const elements = sidebar.current?.querySelectorAll<HTMLElement>(
      "a[href], button:not(:disabled)",
    );
    const first = elements?.[0];
    const last = elements?.[elements.length - 1];
    first?.focus();
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
      if (event.key !== "Tab") return;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("keydown", handleKey);
      document.body.style.overflow = previousOverflow;
      // The trigger can be hidden after a resize or detached during navigation.
      if (previous?.isConnected && previous.getClientRects().length > 0) {
        previous.focus();
      }
    };
  }, [open]);
  return (
    <div className="workspace flex min-h-svh">
      <aside
        ref={sidebar}
        aria-label="Workspace sidebar"
        className={`workspace-sidebar ${open ? "sidebar-open" : ""}`}
      >
        <div className="sidebar-brand">
          <Brand />
          <button
            className="menu-button"
            aria-label="Close workspace navigation"
            onClick={() => setOpen(false)}
          >
            <PanelLeftClose size={20} />
          </button>
        </div>
        <div className="workspace-label mono">
          PERSONAL WORKSPACES <span>05</span>
        </div>
        <nav aria-label="Workspace navigation">
          <Link
            className="sidebar-link active"
            href="/workspace"
            aria-current="page"
            onClick={() => setOpen(false)}
          >
            <LayoutGrid size={17} />
            Overview
            <span className="active-dot" />
          </Link>
          <a
            className="sidebar-link"
            href="#source-library"
            onClick={() => setOpen(false)}
          >
            <Files size={17} /> Source library
          </a>
          {user ? <a className="sidebar-link" href="#research-assistant"
            onClick={() => setOpen(false)}><MessageSquare size={17} />Ask Atlas</a>
            : <button className="sidebar-link" disabled><MessageSquare size={17} />
              Ask Atlas<span className="upcoming">SOON</span></button>}
          {user ? <a className="sidebar-link" href="#research-runs"
            onClick={() => setOpen(false)}><Route size={17} />Research Runs</a>
            : <button className="sidebar-link" disabled><Route size={17} />
              Research Runs<span className="upcoming">SOON</span></button>}
          <button className="sidebar-link" disabled>
            <ChartNoAxesCombined size={17} />Analytics<span className="upcoming">SOON</span>
          </button>
        </nav>
        <div className="sidebar-bottom">
          <div className="foundation-note">
            <Asterisk size={20} />
            <span className="mono">
              A FOUNDATION FOR
              <br />
              WHAT COMES NEXT.
            </span>
            <p>
              Collect PDFs and public webpages in your workspace.
            </p>
          </div>
          <Link className="sidebar-link" href="/">
            Back to Atlas <ArrowUpRight size={15} />
          </Link>
        </div>
      </aside>
      {open && (
        <button
          className="sidebar-scrim"
          aria-label="Close workspace navigation"
          onClick={() => setOpen(false)}
        />
      )}
      <div className="workspace-body">
        <header className="workspace-header">
          <div>
            <button
              className="mobile-sidebar-button"
              aria-label="Open workspace navigation"
              aria-expanded={open}
              onClick={() => setOpen(true)}
            >
              <PanelLeft size={20} />
            </button>
            <span className="muted">Workspace</span>
            <span className="breadcrumb-slash">/</span>
            <span>Overview</span>
          </div>
          <span className="version-badge mono">PASSAGES / V0.4</span>
        </header>
        <main id="main" className="workspace-main">
          <div className="workspace-page-heading">
            <div>
              <span className="eyebrow">YOUR FIELD OF DISCOVERY</span>
              <h1>
                A fresh perspective
                <br />
                starts here<span className="accent">.</span>
              </h1>
              <p>Make space for your next great question.</p>
            </div>
            <div className="workspace-compass" aria-hidden="true">
              <Compass size={64} strokeWidth={0.6} />
              <span className="mono">N / 001</span>
            </div>
          </div>
          {user ? (
            <WorkspaceManager user={user} emptyLibrary={<EmptyLibrary />} />
          ) : (
            <EmptyLibrary />
          )}
          <div className="workspace-lower grid">
            <section className="next-chapter">
              <span className="eyebrow">BUILT ONE CHAPTER AT A TIME</span>
              <h3>The map is just beginning.</h3>
              <p>
                Extract, search and discuss passages from your sources. Inspect
                the evidence behind each answer.
              </p>
              <Link className="text-link" href="/#approach">
                Discover the approach <ArrowRight size={15} />
              </Link>
            </section>
            <section className="system-panel">
              <span className="eyebrow">SYSTEM CONNECTION</span>
              <ConnectionStatus />
            </section>
          </div>
          <footer className="workspace-footer mono">
            <span>ATLAS / KNOWLEDGE IN CONTEXT</span>
            <span>RESEARCH DESK / 05</span>
          </footer>
        </main>
      </div>
    </div>
  );
}

function EmptyLibrary() {
  return (
    <>
      <div className="overview-toolbar">
        <h2>Workspace overview</h2>
        <span className="mono">
          <span className="status-dot" /> SOURCE INDEX
        </span>
      </div>
      <section
        id="source-library"
        className="empty-state"
        aria-labelledby="empty-title"
      >
        <div className="empty-map" aria-hidden="true">
          <div className="empty-cross cross-one" />
          <div className="empty-cross cross-two" />
          <div className="empty-circle">
            <FilePlus2 size={34} strokeWidth={1} />
          </div>
          <span className="empty-orbit" />
        </div>
        <span className="eyebrow">UNEXPLORED TERRITORY</span>
        <h2 id="empty-title">
          Every discovery starts
          <br />
          with a first source.
        </h2>
        <p>
          Create or select a workspace to start adding PDFs and public webpages.
        </p>
        <button className="button disabled-upload" disabled>
          <FilePlus2 size={16} /> Add your first source{" "}
          <span className="mono">SELECT WORKSPACE</span>
        </button>
        <span className="empty-note">
          Each workspace keeps its own source library.
        </span>
      </section>
    </>
  );
}
