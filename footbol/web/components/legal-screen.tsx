"use client";

import Link from "next/link";
import { motion, useReducedMotion } from "framer-motion";
import { useEffect, useState } from "react";
import { SiteFooter } from "@/components/site-footer";

type Theme = "dark" | "light";
type LegalPage = "terms" | "privacy" | "responsible-use";

const pages: Record<LegalPage, { eyebrow: string; title: string; intro: string; sections: Array<{ heading: string; text: string }> }> = {
  terms: {
    eyebrow: "Terms",
    title: "Use the site with care.",
    intro: "These terms explain what ZEN does and what it does not do.",
    sections: [
      { heading: "What this site provides", text: "The site shows football data, prediction scores, and rollover records. It does not take bets or place bets." },
      { heading: "No promise of profit", text: "A score, price, or past result is not a promise that a result will happen. You make your own choices and accept the risk." },
      { heading: "Your responsibility", text: "Follow the laws and age rules where you live. Do not use this site if betting is illegal for you or causes harm." },
      { heading: "Data and access", text: "Data can be late, incomplete, or wrong. The site may change, pause, or become unavailable without notice." },
      { heading: "Contact", text: "For questions about these terms, use the contact details shown on the Contact page." },
    ],
  },
  privacy: {
    eyebrow: "Privacy",
    title: "Small data footprint.",
    intro: "ZEN does not require an account or collect a form submission on the site.",
    sections: [
      { heading: "What the site stores", text: "Your selected light or dark theme is saved only in your browser. It helps the site remember your display choice." },
      { heading: "Contact", text: "The contact form opens your own email app. Your message is sent through your email provider, not stored by this website form." },
      { heading: "Technical data", text: "The hosting provider may process normal technical data, such as IP address and request logs, to run and protect the site. Its own privacy rules apply." },
      { heading: "Data sources", text: "Football and odds data can come from third-party providers. Their services have their own rules and privacy notices." },
      { heading: "Questions", text: "For privacy questions, use the contact details shown on the Contact page." },
    ],
  },
  "responsible-use": {
    eyebrow: "Responsible use",
    title: "Treat it as information.",
    intro: "Football predictions can be wrong. Use this site calmly and never as a guarantee.",
    sections: [
      { heading: "For adults only", text: "Use betting-related information only if you meet the legal age in your location." },
      { heading: "No chasing losses", text: "Do not try to recover money by increasing a stake after a loss. Set a limit before you spend money, and stop at that limit." },
      { heading: "Rollover is a record", text: "The balance, equity line, and slips record the configured strategy. ZEN does not hold your money or place a bet for you." },
      { heading: "Take a break", text: "If betting stops feeling safe or fun, stop using betting services and seek support from a trusted person or local support service." },
      { heading: "Keep control", text: "Never use money needed for food, housing, bills, school, or care. A prediction is not financial advice." },
    ],
  },
};

export function LegalScreen({ page }: { page: LegalPage }) {
  const reduced = useReducedMotion();
  const [theme, setTheme] = useState<Theme>("dark");
  const content = pages[page];

  useEffect(() => {
    const saved = window.localStorage.getItem("zen-theme") ?? window.localStorage.getItem("goal-rollover-theme");
    if (saved === "light" || saved === "dark") setTheme(saved);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    window.localStorage.setItem("zen-theme", theme);
  }, [theme]);

  return (
    <main className="site-shell legal-shell">
      <div className="ambient-orb ambient-orb-one" aria-hidden="true" />
      <div className="ambient-orb ambient-orb-two" aria-hidden="true" />
      <header className="topbar">
        <Link className="brand" href="/" aria-label="ZEN home"><img className="brand-logo" src="/brand/logo.svg" alt="" /><span>ZEN</span></Link>
        <nav aria-label="Main navigation">
          <Link href="/how"><span>How this works</span></Link>
          <Link className="active" href="/"><span>Today</span><motion.span layoutId="legal-nav-pill" className="nav-pill" /></Link>
          <Link href="/history"><span>History</span></Link>
          <Link href="/contact"><span>Contact</span></Link>
        </nav>
        <motion.button type="button" className="theme-toggle" aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`} title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`} onClick={() => setTheme((value) => value === "dark" ? "light" : "dark")} whileHover={reduced ? undefined : { y: -2 }} whileTap={reduced ? undefined : { scale: 0.98 }}><span className="toggle-track" aria-hidden="true"><span className={`toggle-thumb ${theme === "light" ? "is-light" : ""}`} /></span></motion.button>
      </header>
      <motion.section className="page-wrap legal-wrap" initial={reduced ? { opacity: 0 } : { opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: reduced ? 0.2 : 0.5, ease: "easeOut" }}>
        <article className="legal-card">
          <span className="eyebrow">{content.eyebrow}</span>
          <h1>{content.title}</h1>
          <p className="legal-intro">{content.intro}</p>
          <div className="legal-sections">
            {content.sections.map((section) => <section key={section.heading}><h2>{section.heading}</h2><p>{section.text}</p></section>)}
          </div>
          <p className="legal-updated">Last updated: 1 December 2026</p>
        </article>
      </motion.section>
      <SiteFooter />
    </main>
  );
}
