# Atlas visual system

## Direction
An editorial field journal for a future research practice. Oversized typography establishes the voice; fine rules, coordinates, indexing, and restrained node diagrams provide precision. Cartography is used to explain relationships. All map nodes are conceptual illustrations, explicitly labeled, not fabricated application data.

M04 adds a passage finder to the source library. A chartreuse rule marks the
search section, and ranked excerpts use the library's numbered rows and
provenance labels. PDF page and webpage references appear beside the passage
position and cosine similarity. The search form stacks at narrow widths, uses
the existing visible focus treatment, and announces progress and results in a
live status region.

## Tokens
| Role | Value |
| --- | --- |
| Ground | `#151714` |
| Quiet surface | `#1a1d18` |
| Main ink | `#f1f0e8` |
| Secondary text | `#a4aa9d` |
| Rules | `#34392f` |
| Accent | `#d5ef76` |

Warm near-white is used for primary text. Chartreuse is controlled: source connections, calls to action, tiny status marks, and one closing editorial block. Muted text retains readable contrast; decorative lower-contrast map lines are not content.

## Typography and composition
Arial/Helvetica gives a deliberately neutral modern grotesk with very tight large-heading tracking. Georgia italic supplies expressive editorial contrast. Cascadia Code/SF Mono/Consolas labels carry coordinates, section indices, and status. These system families avoid third-party requests, layout shifts from remote fonts, and network-dependent builds.

Desktop gutters are 4.5%; mobile gutters are 6%. Major sections use 70–90px vertical spacing; labels, rules, and details follow a 4/8px rhythm. Editorial features are horizontal rows, not a repetitive card grid. Containers stop at 1600px. The workspace uses smaller text, denser spacing, restrained surfaces, and a fixed 232px sidebar; at 760px it becomes a dismissible navigation drawer.

## Motion
Motion for React drives staggered hero text with 0.8–1 second transitions and a single easing curve `[.22,1,.36,1]`. The hero's SVG connections draw in, while bounded pointer motion uses spring-driven transforms. There is no continuous timer or particle loop.

The workflow occupies 360vh with a native sticky panel. `useScroll` measures section progress. Four overlapping panels use `useTransform` to map quarters of that progress into opacity and small vertical translations. A left-origin scale transform draws the progress rule. The diagram changes meaningfully from sources to extraction to connections to answers. Scroll does not trigger React state updates or hijack native scrolling.

Reduced motion disables entrance/pointer movement and presents all four story panels in normal flow. CSS also provides this behavior before hydration. Buttons have restrained border/background transitions and directional icon movement; no excessive bounce or glow. Meaningful interaction states use text as well as color.

## Accessible patterns
Semantic headings, native links/buttons, visible focus outlines, skip navigation, live connection status, mobile navigation names and expansion state, and native disabled upcoming actions. The workspace makes availability explicit; visitors can always navigate back to the conceptual roadmap. No fictional account, avatar, analytics, or generated answer is shown.

Panel opacity is derived through a callback MotionValue, which keeps inactive panels fully hidden across browser scroll-timeline implementations. Short phone viewports use tighter typography and diagrams; very short viewports present the narrative in normal flow so every stage remains readable.

Focus rings inherit a surface-specific color: chartreuse on dark surfaces and dark ink inside the chartreuse closing section. The map caption uses the existing muted-text token, providing 7.57:1 contrast against the base background. The workspace closes its mobile drawer when crossing the 760px breakpoint into desktop; closing or unmounting restores the prior inline overflow value and removes the focus trap. Focus returns to the trigger only while it remains connected and visible.

## M02 account and workspace surfaces

Login and registration continue the charcoal/chartreuse palette, Georgia italic editorial accents, system typography, thin rules and mono labels. The landing page and its map/scroll animations are preserved. Account identity and workspace controls sit above the existing empty-source state; no fake documents or analytics appear. The mobile drawer retains its resize/cleanup behavior. Native labeled inputs/selects receive visible focus outlines; deletion uses a native modal dialog with focus containment, Escape/cancel, and name confirmation. New forms introduce no animation, so M01 reduced-motion behavior remains intact.

## M03 source index

The library follows the existing workspace selector. Owners see two compact intake
forms, and members see the source list and plaintext excerpts. An indexed list
pairs type, title and metadata with a text status label. Excerpts preserve page
references and focus their heading on open. Deletion uses a native dialog. The
form grid stacks on narrow screens and long titles, URLs, and excerpts wrap.

## M05 research desk

The workspace adds an editorial research desk above the existing semantic search. Private inquiries form a narrow navigation column; source choices, questions, provisional output and inspectable references occupy the reading column. Charcoal surfaces, chartreuse accents, existing type and native scrolling preserve Atlas's visual language. Mobile navigation scrolls horizontally; the content remains a single reading column.

Provider identity and hosted-data disclosure are visible. Output stays plain text, with buttons only for server-backed citations. Progress and errors have accessible live regions, the composer has a persistent label, Stop generation remains visible during inference, and citation inspection restores focus through the existing source viewer. No new animation is needed.

## M07 Research Runs

The workspace panel uses the research desk's existing controls and excerpt
viewer. Run history sits beside the detail view on desktop and flows above it
on narrow screens. The timeline and individual search steps can be expanded
with native keyboard controls. The current stage is announced separately from
the report, and each citation restores focus to its own button after the
excerpt closes.

## M06 passage finding

The passage finder keeps its existing layout and Atlas typography. Results follow
the final relevance order and retain source/page/excerpt metadata. Raw cosine
values are no longer presented as if they determined that order. Each result's
Open passage button uses the existing source viewer and restores keyboard focus
on close. Citation and search buttons share one cancellable viewer lookup. The
latest selection owns the lookup, and the visible excerpt keeps its own focus
target until another excerpt opens. Editing a query cancels the old request, clears its results immediately,
and prevents late responses from replacing a newer result. Workspace changes
remount the search state. Existing loading/error/empty states and native mobile
scrolling remain; no new decorative motion or model internals enter the user flow.

## Observability dashboard

The local Grafana dashboard pairs queue and stage percentiles with outcome rates.
Chat response-start latency lives with the HTTP routes. First meaningful output
and terminal outcomes have their own panels. Missing samples remain visible as
empty series. See [M09 observability](m09-observability.md).
