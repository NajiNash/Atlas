# Dependency decisions

Runtime targets: Node 22 LTS and Python 3.13. Avoid using the machine's Python 3.15 default; the supported API range is Python 3.12–3.14.

- Next.js 16.4.3 / React 19.3: App Router, strict TypeScript, stable framework line. ESLint runs separately because `next build` does not lint. Official release reference: https://nextjs.org/blog/next-16-2
- Tailwind CSS 4: PostCSS plugin plus custom CSS tokens and composition. No component-library theme.
- Motion 12: `motion/react` provides scroll MotionValues and reduced-motion support. Official reference: https://motion.dev/docs/react-use-scroll
- Lucide React: consistent small interface glyphs; the Atlas mark and map are custom SVG.
- Vitest 5 + Vite 8 + Testing Library + jsdom: browser component contracts. Playwright: rendered interaction and responsive/motion checks.
- FastAPI (current stable compatible range), Pydantic 2 and pydantic-settings: typed HTTP contracts and environment validation. Official reference: https://fastapi.tiangolo.com/
- SQLAlchemy 2.0, psycopg 3, Alembic 1: one synchronous PostgreSQL integration without redundant async drivers. Official reference: https://docs.sqlalchemy.org/en/20/
- PostgreSQL 17: M04 builds pgvector 0.8.2 on the same Alpine base used by the existing database.

`package-lock.json` records the exact frontend dependency graph; `requirements.lock` records the resolved Python environment. Python's direct compatibility ranges live in `pyproject.toml`. Container and CI install the committed lockfiles. Updates must regenerate locks and rerun checks. Docker image major tags receive maintenance patches; pin image digests in a deployment milestone if bit-for-bit image reproducibility is required.

M02 adds argon2-cffi 25.1 (Argon2id password hashing) and email-validator 2.3 (syntax/normalization without DNS checks), plus their locked transitive requirements. No frontend runtime library was added. A 2026-11-02 npm audit found zero production vulnerabilities, but the full development graph reported 16 moderate findings involving minimatch/ESLint and dependent lint tooling. The suggested automatic fix downgrades major framework/lint packages and was not applied. These findings remain a documented development-tool limitation; the earlier zero-vulnerability result is historical.

## M03 ingestion dependencies

Python 3.13 uses pypdf for bounded text-only extraction, Beautiful Soup with
Python's HTML parser for static text, and PycURL for IP pinning and hard transfer
timeouts with TLS hostname verification. dnspython and certifi were already in
the lockfile and are now direct dependencies. python-multipart enables Starlette's
bounded, spooled upload parser. Redis and RQ deliver JSON-serialized attempts.
The pinned Python lock includes transitive dependencies. The frontend uses
existing React and Next.js APIs, so the Node lockfile has no M03 additions.

The M03 version-specific PyPI queries returned no advisories for the nine new
locked packages. The repeated npm audit reported zero production findings and
the same 16 moderate development-tool findings documented for M02. The Python
and Node 22 Docker builds exercised the chosen locks on Linux. The local
Python 3.13 virtual environment also exercised the extraction primitives on
Windows. Native libcurl and parser maintenance remain part of dependency review.

## M04 inference dependencies

The API uses the pgvector SQLAlchemy type and promotes HTTPX to a runtime
dependency for the private model call. PyTorch and Sentence Transformers are
installed only in the inference image. `infra/embedding-requirements.lock`
pins the CPU dependency graph. The model files are pinned separately by
revision and cached outside Git. No frontend dependency changed.

## M05 optional inference

No new npm or Python runtime dependency is required. The provider adapter reuses httpx. Compose pins Ollama 0.40.15 by image digest; the official Qwen3.5-4B Q4_K_M artifact is pinned by manifest digest and uses Apache 2.0. Atlas sends text only and registers no model tools. The optional service caches weights on a dedicated persistent volume and exposes no host port. See [model identity and controls](m05-rag-chat.md#model-choice-and-configuration), including rejected alternatives and measured memory.

## M06 local reranking

The reranker adds a model artifact, not a new library dependency:
`cross-encoder/ms-marco-MiniLM-L6-v2`, revision
`233902d25c440f23af6f7d6e94d2946bac0bee0a`, Apache-2.0
([model card](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2)). It reuses
the existing inference lock's PyTorch 2.15.0+cpu, Transformers 5.22.1 and Sentence
Transformers 6.2.0. Weights use safetensors, local CPU execution and no remote code.
Model cache persistence reuses the existing volume; the BGE profile and dependency
lockfiles are unchanged. PostgreSQL FTS/GIN are built-in, so no search database,
lexical-search package, hosted service or paid reranking API is introduced.
