import Link from "next/link";
export function AtlasMark({ className = "" }: { className?: string }) {
  return (
    <svg
      className={className}
      width="32"
      height="32"
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
    >
      <path d="M4 33 20 5l16 28H4Z" stroke="currentColor" strokeWidth="1.5" />
      <path
        d="m12 33 8-14 8 14M10 23h20M20 5v28"
        stroke="currentColor"
        strokeWidth="1.2"
      />
    </svg>
  );
}
export function Brand() {
  return (
    <Link className="brand" href="/" aria-label="Atlas home">
      <AtlasMark />
      <span>
        atlas<span className="brand-period">.</span>
      </span>
    </Link>
  );
}
