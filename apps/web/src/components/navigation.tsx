"use client";
import { useState } from "react";
import Link from "next/link";
import { ArrowUpRight, Menu, X } from "lucide-react";
import { Brand } from "./brand";
export function Navigation() {
  const [open, setOpen] = useState(false);
  return (
    <header className="site-header">
      <div className="header-inner">
        <Brand />
        <nav className="desktop-nav" aria-label="Main navigation">
          <a href="#approach">The approach</a>
          <a href="#possibilities">Possibilities</a>
          <span className="nav-divider" />
          <span className="mono nav-edition">MILESTONE 01</span>
        </nav>
        <Link className="button button-small desktop-cta" href="/workspace">
          Explore workspace <ArrowUpRight size={15} />
        </Link>
        <button
          className="menu-button"
          aria-label={open ? "Close navigation" : "Open navigation"}
          aria-expanded={open}
          aria-controls="mobile-navigation"
          onClick={() => setOpen(!open)}
        >
          {open ? <X /> : <Menu />}
        </button>
      </div>
      {open && (
        <nav
          id="mobile-navigation"
          className="mobile-nav"
          aria-label="Mobile navigation"
        >
          <a href="#approach" onClick={() => setOpen(false)}>
            The approach
          </a>
          <a href="#possibilities" onClick={() => setOpen(false)}>
            Possibilities
          </a>
          <Link href="/workspace">Explore workspace ↗</Link>
        </nav>
      )}
    </header>
  );
}
