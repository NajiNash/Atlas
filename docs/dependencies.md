# Dependency decisions

Runtime targets: Node 22 LTS and Python 3.13. Avoid using the machine's Python 3.15 default; the supported API range is Python 3.12–3.14.

- Next.js 16.4.3 / React 19.3: App Router, strict TypeScript, stable framework line. ESLint runs separately because `next build` does not lint. Official release reference: https://nextjs.org/blog/next-16-2
- Tailwind CSS 4: PostCSS plugin plus custom CSS tokens and composition. No component-library theme.
- Motion 12: `motion/react` provides scroll MotionValues and reduced-motion support. Official reference: https://motion.dev/docs/react-use-scroll
- Lucide React: consistent small interface glyphs; the Atlas mark and map are custom SVG.
- Vitest 5 + Vite 8 + Testing Library + jsdom: browser component contracts. Playwright: rendered interaction and responsive/motion checks.
- FastAPI (current stable compatible range), Pydantic 2 and pydantic-settings: typed HTTP contracts and environment validation. Official reference: https://fastapi.tiangolo.com/
- SQLAlchemy 2.0, psycopg 3, Alembic 1: one synchronous PostgreSQL integration without redundant async drivers. Official reference: https://docs.sqlalchemy.org/en/20/
- PostgreSQL 17: established maintained database release; no extension needed in this milestone.

`package-lock.json` records the exact frontend dependency graph; `requirements.lock` records the resolved Python environment. Python's direct compatibility ranges live in `pyproject.toml`. Container and CI install the committed lockfiles. Updates must regenerate locks and rerun checks. Docker image major tags receive maintenance patches; pin image digests in a deployment milestone if bit-for-bit image reproducibility is required.

M02 adds argon2-cffi 25.1 (Argon2id password hashing) and email-validator 2.3 (syntax/normalization without DNS checks), plus their locked transitive requirements. No frontend runtime library was added. A 2026-11-02 npm audit found zero production vulnerabilities, but the full development graph reported 16 moderate findings involving minimatch/ESLint and dependent lint tooling. The suggested automatic fix downgrades major framework/lint packages and was not applied. These findings remain a documented development-tool limitation; the earlier zero-vulnerability result is historical.
