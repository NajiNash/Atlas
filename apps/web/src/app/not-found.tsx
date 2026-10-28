import Link from "next/link";
import { Brand } from "@/components/brand";
export default function NotFound() {
  return (
    <main id="main" className="not-found">
      <Brand />
      <span className="eyebrow">404 / UNCHARTED TERRITORY</span>
      <h1>
        This part of the map
        <br />
        <i>is still unwritten.</i>
      </h1>
      <Link className="button button-accent" href="/">
        Return to Atlas ↗
      </Link>
    </main>
  );
}
