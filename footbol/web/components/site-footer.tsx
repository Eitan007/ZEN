import Link from "next/link";

export function SiteFooter() {
  return (
    <footer className="site-footer">
      <span>ZEN does not take or place bets.</span>
      <div>
        <Link href="/terms">Terms</Link>
        <Link href="/privacy">Privacy</Link>
        <Link href="/responsible-use">Responsible use</Link>
      </div>
    </footer>
  );
}
