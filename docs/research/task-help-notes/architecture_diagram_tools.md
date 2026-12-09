# AI tools that sketch architecture / system diagrams from conversation, speech or code (survey, late Nov 2026)

Scope note: research done 2026-11-28. Vendor pages are marked **[vendor claim]**. Comparison blogs written by a competing vendor are marked **[competitor blog]**. Reddit threads could not be fetched (both Firecrawl and WebFetch were blocked), so Reddit material is **search-snippet only**. Older items are dated.

## 1. How the main tools work: input, output format, refinement, export

### Takeaway
The tools that hold up best have the LLM emit a **semantic graph with no coordinates** (nodes, groups, labelled edges, sometimes file paths) and then use a **deterministic layout engine** to draw it. Examples are GitDiagram's current pipeline, draw.io's `create_semantic_diagram`, OpenDiagram (ELK) and Eraser's DSL with auto-layout. They then offer three ways to refine: chat prompts, editing the text source, and direct manipulation. Export almost always includes PNG/SVG plus a text format, usually Mermaid. Pure "pretty picture" tools such as Napkin are a different, presentation-oriented category.

### Cited Findings
**Eraser (DiagramGPT / Eraser AI)**
- DiagramGPT is Eraser's free generator. Its diagrams "can be edited using Eraser's diagram-as-code syntax" — [Eraser DiagramGPT](https://www.eraser.io/diagramgpt)
- Eraser AI "can create new diagrams, edit existing diagrams, and generate document outlines". AI diagrams can be edited three ways: "Using AI prompts, editing the underlying diagram-as-code, or using Eraser's graphical interface". Input can be a description or pasted code. The FAQ names OpenAI as the LLM provider — [Eraser AI](https://www.eraser.io/ai) [vendor claim]
- An AI-diagram API is available to paid users — [Eraser AI diagrams](https://www.eraser.io/product/ai-diagrams) [vendor claim]
- Eraser now markets itself as an "AI-native architecture platform: models, maps, diagrams... grounded in your cloud, code, network, CMDB and docs". "Eraserbot" is said to produce self-updating codebase diagrams; no technical details are given — [Eraser home](https://www.eraser.io/); [Eraser AI](https://www.eraser.io/ai) [vendor claim]
- Diagram-as-code types: flowchart, ERD, cloud architecture, sequence, BPMN. Layout is automatic ("default layout and formatting automatically outputs beautiful diagrams") — [Eraser DaC docs](https://docs.eraser.io/docs/diagram-as-code) [vendor claim]
- Eraser architecture DSL (a useful model for a tag language):
  - Nodes: `name [icon: aws-ec2, color: blue, label: "..."]`, and names must be unique.
  - Groups: `Name { ... }`, which can nest.
  - Connections: `>`, `<`, `<>`, `-`, `--`, `-->`, with a label after a colon (`Storage > Server: Cache Hit`) and one-to-many (`Server > Worker1, Worker2`).
  - Diagram setting: `direction down|up|right|left`.
  - Pitfall: a name used in a connection before it is defined creates a blank node outside its intended group.
  - [Eraser architecture syntax](https://docs.eraser.io/docs/architecture-diagram-syntax)
- A competitor says DiagramGPT is "Eraser's free demo" and that serious editing moves you to plans with metered AI calls — [datadef.io](https://datadef.io/alternatives/diagramgpt) [competitor blog]

**Excalidraw (text-to-diagram, Mermaid-to-Excalidraw)**
- Excalidraw+ AI: "Generate a diagram from a sentence, paste Mermaid, or let an agent do it", with MCP, Text-to-diagram and Mermaid listed — [Excalidraw+ AI](https://plus.excalidraw.com/ai) [vendor claim]
- Text to diagram sits under "More tools" and makes simple Mermaid diagrams and code from prompts — [Excalidraw+ Mermaid use case](https://plus.excalidraw.com/use-cases/mermaid-diagrams)
- The open-sourced text-to-diagram works as prompt → Mermaid → Excalidraw diagram — [Medium, zhangthinkin](https://medium.com/@venn5708/excalidraw-open-sources-its-text-to-diagram-feature-3810169df601) (date not shown; likely 2024, older)
- `mermaid-to-excalidraw` turns Mermaid into editable Excalidraw shapes, bound arrows and text.
  - Natively supported: flowchart (including `swimlane-beta`), sequence, class, ER, state, Gantt, quadrant, timeline. "Other types are inserted as an image."
  - It now avoids the Mermaid runtime and uses Pele for parsing and layout.
  - Optional elbow arrows; `classDef`/`style` colours and `click` links carry over.
  - Needs DOM APIs (`DOMParser`).
  - [GitHub: excalidraw/mermaid-to-excalidraw](https://github.com/excalidraw/mermaid-to-excalidraw)

**tldraw (Make Real, tldraw computer, Agent starter kit)**
- Agent starter kit: what the model receives
  - The user message, selection, viewport, recent actions, a **screenshot** of the agent's view, and **simplified shape formats**: `BlurryShape` (viewport overview), `FocusedShape` (detailed, and also the output format for new shapes) and `PeripheralShapeCluster` (off-screen groups).
  - Lints flag shape issues.
- Agent starter kit: actions
  - Create/update/delete shapes, pen strokes, rotate/resize/align/distribute/stack/reorder, think/message, todo list, move viewport.
  - Actions are pluggable `AgentActionUtil` classes with schemas.
  - "Shapes get created, updated, and deleted incrementally as each action finishes streaming."
- Agent starter kit: coordinates and models
  - Positions are offset relative to the chat's start position, and numbers are rounded before they are sent.
  - "We recommend Anthropic for best results."
  - [tldraw Agent starter kit](https://tldraw.dev/starter-kits/agent); [GitHub tldraw/agent-template](https://github.com/tldraw/agent-template)
- "Agent Draw", built on the Agent starter kit, "lets an AI agent draw on an infinite canvas while you speak" — [daily.dev](https://daily.dev/posts/agent-draw-an-agent-draws-while-you-talk-built-on-tldraw-czix0pd0a)
- Make Real (Nov 2023, older) sends a base64 PNG screenshot of the drawn UI to a vision model, which returns working HTML — [Slashdot, quoting Simon Willison](https://tech.slashdot.org/story/23/11/16/2335234/make-it-real-ai-prototype-turns-drawings-into-working-software)
- tldraw computer (circa Dec 2024, older): "Create visual programs on an infinite canvas... use AI to power your creations" — [computer.tldraw.com](https://computer.tldraw.com/static-assets/index-BUtTkc4X.js:26:6166); [r/hackernews](https://www.reddit.com/r/hackernews/comments/1hij9q8/tldraw_computer/)

**draw.io (Generate tool, MCP, semantic mode)**
- The Generate tool creates and changes diagrams from a text description using OpenAI, Claude or Gemini — [Nimbalyst blog, Apr 2026](https://nimbalyst.com/blog/best-ai-diagram-tools-2026/) [competitor blog]; [draw.io blog](https://www.drawio.com/blog/updated-generate/)
- MCP fast mode `create_semantic_diagram`: what the model sends
  - `nodes {id,label,kind,group,sub,row,col}`, `edges {from,to,label}` and `groups {id,label}`, with "No coordinates, sizes or styles". `row`/`col` are only a relative grid.
- MCP fast mode `create_semantic_diagram`: what the server does
  - It "sizes and places every shape, routes the edges and styles the diagram".
  - For changes, the model copies the previous result's `layout` text back, so existing row/column positions are kept where possible. The server is stateless.
  - Flowcharts without lanes are limited to **24 nodes**.
  - [draw.io diagram-generation reference](https://www.drawio.com/docs/reference/diagram-generation/)
- `create_diagram` accepts XML, Mermaid (28 types), PlantUML or CSV.
- Layout and generation rules
  - Layouts such as `elkLayered` can run on open, and "Nested containers are laid out from the inside out, so an outer container sees the final size of the containers it contains."
  - Key AI rules: unique IDs, no XML comments ("waste tokens and can cause parse errors"), and children of containers use coordinates relative to the parent.
  - Source: same page.

**Whimsical, Miro, Lucid, Napkin**
- Whimsical "Bring your own agent": Claude, ChatGPT or Cursor can "create and edit flowcharts, wireframes, mind maps, sequence diagrams... turn a conversation, a codebase, or a document into a diagram" — [Whimsical AI](https://whimsical.com/ai) [vendor claim]
- Whimsical export: PNG 1x/2x, PDF via print, **Copy as SVG** and **Copy as Mermaid**. The free plan has 50 board objects a month — [Awesomic, checked Nov 13 2026](https://www.awesomic.com/blog/napkin-ai-alternatives) [competitor blog]
- Lucidchart: text-to-diagram with every shape editable. Exports SVG, PDF, PNG and JPEG (Visio export is premium). Imports Visio, CSV, JSON and BPMN — [Awesomic](https://www.awesomic.com/blog/napkin-ai-alternatives). The free plan allows 3 editable docs of up to 75 shapes. One reviewer finds its AI "isn't as sharp as Eraser's for pure architecture work" — [Dupple, updated Oct 2026](https://dupple.com/learn/best-ai-diagram-tools)
- Miro AI: generates diagrams and mind maps on a collaborative board and "reads the whole board as context". The free plan has 10 AI credits a month — [Dupple](https://dupple.com/learn/best-ai-diagram-tools). It exports JPG/PDF/SVG/CSV, with vector export on paid plans only, and the `.rtb` backup re-imports only into Miro — [Awesomic](https://www.awesomic.com/blog/napkin-ai-alternatives). Another writer says Miro AI "mostly produces stickies-and-shapes layouts, not precise architecture diagrams" — [Nimbalyst](https://nimbalyst.com/blog/best-ai-diagram-tools-2026/) [competitor blog]
- Napkin AI turns pasted prose into several visual options (infographics, flowcharts, mind maps). PNG/PDF export is free; SVG/PPT export is paid — [Napkin](https://www.napkin.ai/) [vendor claim]. A reviewer calls it "a presentation and storytelling tool, not a precision diagramming one", and says layouts "sometimes need manual nudging" — [Dupple](https://dupple.com/learn/best-ai-diagram-tools)
- Conflict on lock-in: Nimbalyst says "Napkin, Miro, Whimsical, and Lucid lock you into proprietary formats" ([Nimbalyst](https://nimbalyst.com/blog/best-ai-diagram-tools-2026/)), but Whimsical offers Copy as Mermaid/SVG ([Awesomic](https://www.awesomic.com/blog/napkin-ai-alternatives)).

**Mermaid Chart / Mermaid AI**
- Six ways to create and edit: "chat with AI, prompt inline right on the canvas, **speak your edits with voice**, start from a template, write Mermaid syntax, or drag and click in the visual editor" — [mermaid.ai](https://mermaid.ai/) [vendor claim]
- Chat edits show **a diff before applying**: "Mermaid AI never changes a diagram without showing you first". Chat is recommended for changes to the type, direction or whole structure, and an inline "vibe diagramming" prompt for local changes. A "Fix a broken diagram" feature proposes a fix as a diff — [Mermaid AI docs](https://mermaid.ai/docs/build-and-edit/add-and-edit-with-ai)
- A Claude MCP app tool `validate_and_render_mermaid_diagram` returns `renderedSVG` if the diagram is valid — [Mermaid MCP app](https://mermaid.ai/docs/ai/mcp-apps-server)

**Claude / ChatGPT artifacts**
- Claude artifacts render HTML, React, **SVG and Mermaid** in a preview pane beside the chat — [Shareduo 2026 comparison](https://www.shareduo.com/blog/claude-artifacts-vs-chatgpt-canvas); [AI-Toolbox 2026](https://www.ai-toolbox.co/claude-management-and-productivity/how-to-use-claude-artifacts-guide-2026) (third-party)
- ChatGPT has no feature called "artifacts". Its code blocks (formerly canvas) render HTML, React, SVG and Mermaid — [Instapods](https://instapods.com/blog/claude-artifacts-vs-chatgpt-canvas/) (third-party)

**Code-to-diagram tools**
- GitDiagram, Show HN (Dec 27 2024, older): used Claude 3.5 Sonnet on the **file tree + README** to produce Mermaid. Clicking a component opens its file or directory. Repos over about 200k tokens were rejected — [HN 42521769](https://news.ycombinator.com/item?id=42521769)
- GitDiagram today (2026):
  - Exports "PNG or copy the Mermaid source". It has an MCP server returning Mermaid and a `gitdiagram.com/owner/repo.md` Markdown view, and supports private repos with a token — [GitHub README](https://github.com/ahmedkhaleel2004/gitdiagram)
  - Inputs: the recursive tree, README and "bounded, integrity-checked excerpts" of source that favour "substantive runtime modules".
  - The default path is **one OpenAI request** (named in the doc as "GPT-6 Luna", low reasoning). It returns "a strict graph of groups, nodes, edges, shapes, labels, and repository paths".
  - The server checks identifiers, connectivity, limits and every linked path against the real repo, and retries invalid output "with focused feedback".
  - A **deterministic compiler** emits Mermaid with GitHub-only `click` links. The full Mermaid parser runs only in tests.
  - Results are cached per repo.
  - [GitDiagram docs/architecture.md](https://github.com/ahmedkhaleel2004/gitdiagram/blob/main/docs/architecture.md)
- Structurizr is the C4 reference tool. A workspace written in its DSL generates landscape, context, container, component, dynamic and deployment views from **one model**. "It does not read your code, and that is the point" — [Repowise 2026](https://repowise.dev/blog/comparisons/best-codebase-visualization-tools) [competitor blog]. The DSL is Apache-licensed open source — [Catio](https://www.catio.tech/blog/software-architecture-tools)
- Repowise (vendor) says it parses code across 28 languages and can `export --format structurizr`. Sourcegraph is search/navigation from about $16K a year — [Repowise](https://repowise.dev/blog/comparisons/best-codebase-visualization-tools) [vendor claim]
- Swimm generates dependency diagrams mapping "programs, jobs, and data flows" — [The CTO Club](https://thectoclub.com/tools/best-code-visualization-tools/) (snippet only)
- A Reddit user built a tool that generates architecture diagrams "based on the control flow graph of a codebase" — [r/softwarearchitecture](https://www.reddit.com/r/softwarearchitecture/comments/1x00yxk/arch_diagram_generation_automation/) (snippet only)

**Open-source "semantic spec + layout" example**
- OpenDiagram (AGPL-3.0, on Excalidraw):
  - The LLM outputs a typed spec "with no coordinates, colors, or fonts" (label, sublabel, category, groups).
  - **ELK** places nodes and groups, and a custom router draws edges around boxes and places labels.
  - Output is native Excalidraw elements.
  - You refine through chat, e.g. asking for "a cache between two services".
  - [dev.to, Rupam Golui](https://dev.to/agasta/i-got-tired-of-ai-diagram-slop-so-i-built-an-open-source-ai-diagram-generator-on-excalidraw-32c4) (Sep 26; year not shown)

### Inferences
- The industry has converged on **"LLM writes semantics, code does geometry"**. GitDiagram moved from the LLM writing Mermaid directly (2024) to the LLM writing a strict graph that a deterministic compiler turns into Mermaid (2026). draw.io built a separate coordinate-free fast mode. This supports Clicky keeping auto-layout and never asking the model for coordinates.
- Stable IDs plus "send back the previous layout" (draw.io) is the simplest proven way to keep positions stable across edits. tldraw does the same by sending existing shapes with IDs and accepting incremental actions.
- Mermaid is the de facto interchange/export format. Whimsical, GitDiagram, Excalidraw, draw.io and Mermaid Chart all import or export it. Emitting Mermaid gives Clicky users a one-paste route into draw.io or Excalidraw for further editing.

### Gaps
- Lucid AI and Miro AI official docs were not fetched; their details come from third-party reviews.
- Eraser's export formats were not confirmed from its own docs. Eraserbot's code-grounding method is undocumented publicly.
- What happened to CodeSee is not covered by any fetched source. Sourcegraph's and Swimm's diagram features were not examined in depth.
- tldraw computer's current status (late 2026) is unverified.

## 2. What users say makes AI architecture diagrams good or bad

### Takeaway
The recurring complaints:
- wrong or missing relationships (hallucinated or missed edges)
- messy layout (overlaps, crossing arrows, colliding labels)
- one diagram crammed with too many boxes
- output that is too high-level to be useful
- Mermaid that fails to parse
- no way to edit or iterate
- diagrams that go stale
Praised features:
- quick orientation in an unfamiliar codebase
- clickable boxes that jump to code
- grouping that shows intent
- small, split diagrams

### Cited Findings
- "LLMs are actually pretty good at understanding software architecture. What they're not very good at is generating a complete draw.io diagram." — [r/softwarearchitecture, "The problem with AI-generated architecture diagrams isn't prompting"](https://www.reddit.com/r/softwarearchitecture/comments/1uxc4ky/the_problem_with_aigenerated_architecture/) (snippet only)
- "visuals generated without proper, verified model are worthless" — [r/softwarearchitecture, "Are you drawing more architecture diagrams now..."](https://www.reddit.com/r/softwarearchitecture/comments/1xqxyag/are_you_drawing_more_architecture_diagrams_now/) (snippet only)
- "almost every AI generated architecture diagram I've seen is terrible" — [r/softwarearchitecture, "Are architecture diagrams dead?"](https://www.reddit.com/r/softwarearchitecture/comments/1r8cw3s/are_architecture_diagrams_dead/) (snippet only)
- GitDiagram HN feedback (Dec 2024, older): source for all of the following is [HN 42521769](https://news.ycombinator.com/item?id=42521769)
  - Praised: learning unfamiliar codebases, click-to-file links, and inferring structure from module names rather than "a noisy call graph". Several users found output accurate (Ghostty, Vault, IronCalc).
  - Complaints: too high-level, a non-existent dependency drawn while a real import was missing, "erroneous and missed connections limit their usefulness", odd layout, wrong legend colours, failure on large repos (Linux, LLVM), and fake progress messages.
  - Requested: zoom, **drill-down into subsystems**, editing/customising output.
- OpenDiagram author's list of "AI diagram slop": the source for all of the following is [dev.to](https://dev.to/agasta/i-got-tired-of-ai-diagram-slop-so-i-built-an-open-source-ai-diagram-generator-on-excalidraw-32c4)
  - "Two out of five didn't even parse" (a `{shortCode}` edge label read as a Mermaid diamond).
  - Crossing arrows and colliding labels.
  - No drag-editing of Mermaid output.
  - A roughly 30-component prompt became unreadable, so the agent planned **four separate diagrams** instead.
  - Root cause in the author's view: the model is asked both to design the system and to lay it out, and it is weak at layout.
- "Plenty of tools generate a decent first diagram from a prompt. Fewer are editable as real structure. Fewer still can be reviewed in a pull request." — [Nimbalyst](https://nimbalyst.com/blog/best-ai-diagram-tools-2026/) [competitor blog]
- Static diagrams "become outdated the moment they are drawn" — [Microsoft Tech Community](https://techcommunity.microsoft.com/blog/educatordeveloperblog/stop-drawing-architecture-diagrams-manually-meet-the-open-source-ai-architecture/4496271)
- "Most of these tools are good at exactly one job and mediocre at the rest" — [Dupple](https://dupple.com/learn/best-ai-diagram-tools)
- SAGE case study: complex prompts produced overlapping labels/regions. Repeated image-based edits caused "visual degradation, layout drift" — [arXiv 2607.01102](https://arxiv.org/html/2607.01102)
- Voice-plus-canvas deployment (VoCa, n=18) — [arXiv 2610.04706](https://arxiv.org/html/2610.04706)
  - 7 of 18 sometimes struggled to follow speech and canvas at once, with the canvas lagging or running ahead and text too small.
  - 6 of 18 found the canvas unclear as content grew, and some saw it stop updating after a turn or two.
  - "It understands what you want to change, but the result might not match what you have in mind." (P16)
- Older result (2023): GPT-4 and Claude 2 "tend to generate more simplistic figures" than humans in TikZ — [AutomaTikZ, arXiv 2310.00367](https://arxiv.org/abs/2310.00367)

### Inferences
- For Clicky, the two biggest quality risks are **wrong edges** and **overcrowding**. Grounding (reading real files and checking paths, as GitDiagram does) addresses the first. A hard per-view node cap plus drill-down "zoom levels" addresses the second.
- Users want to keep working on a diagram, not get one-shot output. Persistence across turns, editing and export are the gaps users name most often.

### Gaps
- Full Reddit threads (top comments, vote counts) could not be fetched. Only search snippets are available.
- No systematic user survey on AI architecture diagram quality was found.

## 3. Which text formats LLMs generate most reliably, and what the benchmarks show

### Takeaway
No head-to-head benchmark of Mermaid vs D2 vs PlantUML for architecture diagrams was found. The evidence is indirect:
- Mermaid scored best overall as an LLM target in a process-modelling comparison.
- JSON graph representations beat code and natural-language forms for LLM graph understanding.
- Modern LLMs reach a very high syntax-valid rate for PlantUML/Mermaid, but semantic accuracy (the right nodes and edges) remains the weak point.
- Production tools increasingly have the LLM emit a strict JSON graph and compile it to Mermaid or draw.io deterministically, which removes syntax failures.

### Cited Findings
- **Process-model representations** (55 descriptions, 9 formats): "Mermaid achieves the highest overall score across six PMo criteria, whereas BPMN text delivers the best PMG results in terms of process element similarity" — [Brissard et al., arXiv 2507.11356](https://arxiv.org/abs/2507.11356)
- **Graph representation for LLMs**: "JSON format for graph representation consistently outperforms natural language and code formats across various LLMs and graph types" (graph-understanding tasks) — [Zhu et al., arXiv 2408.05457](https://arxiv.org/abs/2408.05457)
- Across 15 serialization formats and 9 frontier LLM setups, knowledge extraction is "relatively insensitive" to format, but the best format for structural reasoning "depends on model, query, and task" — [arXiv 2610.22734 (Oct 2026)](https://arxiv.org/abs/2610.22734)
- **Syntax vs semantics** (SysML in PlantUML, local 7B model): retrieval raised the zero-retry syntax pass rate from **92.37% to 99.28%**, while semantic F1 stayed around **51–53%** — [An et al., Sensors 2026](https://doi.org/10.3390/s26165133)
- All 9 tested LLMs produced valid PlantUML when adding methods to a 21-class UML diagram, but annotations and signatures were inconsistent — [arXiv 2506.00788](https://arxiv.org/abs/2506.00788)
- GPT-5, Claude Sonnet 4.0, Gemini 2.5 Flash Thinking and Llama-3.1-8B generated PlantUML class diagrams that were "structurally coherent and semantically meaningful", judged by LLM judges and checked against experts — [arXiv 2603.09100](https://arxiv.org/abs/2603.09100)
- **MermaidSeqBench**: 132 NL→Mermaid sequence-diagram samples, LLM-as-judge. It found "significant capability gaps across models" — [arXiv 2511.14967](https://arxiv.org/abs/2511.14967)
- **DiagramGenBenchmark / DiagramAgent**: 8 diagram categories, including model-architecture diagrams. Plan/Code/Check/Diagram-to-Code agents cover both **generation and editing** — [arXiv 2411.11916](https://arxiv.org/abs/2411.11916)
- **Text2Arch**: generates architecture diagrams through **DOT** code. Fine-tuned small LMs beat DiagramAgent and matched GPT-4o with in-context learning — [arXiv 2604.14941](https://arxiv.org/abs/2604.14941)
- **StructEval**: across 18 formats, o1-mini averaged 75.58. "Generation tasks more challenging than conversion tasks", and correct visual content is harder than text-only structures — [arXiv 2505.20139](https://arxiv.org/abs/2505.20139)
- **DiagramEval**: scores diagrams as graphs (text elements = nodes, connections = directed edges) with node-alignment and path-alignment metrics — [arXiv 2510.25761](https://arxiv.org/abs/2510.25761)
- **Diagram-MMU**: diagram-to-code parsing and **editing** are harder than diagram QA. Agentic settings improve editing — [arXiv 2608.12262](https://arxiv.org/abs/2608.12262)
- Spec format barely mattered for the strongest models when coding agents consumed architecture specs (Mermaid, C4/Structurizr DSL, OpenAPI and others). It mattered a lot for weaker models — [Canedo, arXiv 2608.21747](https://arxiv.org/abs/2608.21747)
- Older planner-auditor work (2023): LLMs iteratively refine a "diagram plan" before rendering — [DiagrammerGPT, arXiv 2310.12128](https://arxiv.org/abs/2310.12128). Feynman (2026) turns ideas into declarative programs rendered by Penrose's optimisation-based layout — [arXiv 2603.12597](https://arxiv.org/abs/2603.12597)
- Practical format tests (Nov 2026): source for all of the following is [Simplify Software](https://simplify-software.org/blog/mermaid-vs-plantuml)
  - Errors on bad syntax: D2 and nomnoml give the most useful errors (line and column). Mermaid points at the right place but buries it under token names. **PlantUML silently "closed the `if` for us and drew a diagram that is not what we wrote"**.
  - Groups: Mermaid `subgraph`, PlantUML blocks and D2 containers all group cleanly. Graphviz needs the `cluster_` prefix or the boundary silently disappears.
  - Runtimes: Mermaid needs JS, PlantUML has a JS (TeaVM) build, and D2 is WASM at 5.85 MB gzipped.
- A vendor blog states Mermaid AI output is "more reliable" than PlantUML's (snippet truncated) — [mermandraw.com](https://mermandraw.com/blog/mermaid-vs-plantuml/) [vendor claim]
- Mermaid pitfall: braces in edge labels (`{shortCode}`) break parsing — [OpenDiagram dev.to](https://dev.to/agasta/i-got-tired-of-ai-diagram-slop-so-i-built-an-open-source-ai-diagram-generator-on-excalidraw-32c4)
- Production pattern: GitDiagram has the LLM return a strict graph (groups, nodes, edges, labels, paths), validates it, retries with feedback, then compiles Mermaid deterministically — [GitDiagram architecture.md](https://github.com/ahmedkhaleel2004/gitdiagram/blob/main/docs/architecture.md). draw.io's semantic mode takes JSON-like nodes, edges and groups — [draw.io reference](https://www.drawio.com/docs/reference/diagram-generation/)

### Inferences
- For Clicky, the most reliable format is probably a **tiny, line-based, coordinate-free DSL or JSON graph** that Clicky parses itself, similar to its existing `[DIAGRAM:A -> B -> C]` tags or Eraser's syntax. Clicky can then validate it (unique IDs, known endpoints, caps) and *export* Mermaid, rather than asking the model to write Mermaid directly.
- Syntax validity is largely solved for frontier models. The remaining risk is semantic (missing or invented edges), so grounding and a validation/retry loop matter more than which format is chosen.

### Gaps
- No benchmark directly compares Mermaid, D2, PlantUML and JSON for LLM generation of **architecture** diagrams.
- No study measures how well LLMs make **incremental edits** to Mermaid versus regenerating it. DiagramGenBenchmark covers editing, but its per-format numbers were not retrieved.

## 4. What the C4 model recommends for sketching at different zoom levels, and how tools apply it

### Takeaway
C4 gives four zoom levels: system context, containers, components and code. It says context and container diagrams "are sufficient for most software development teams". Its rules for readability:
- use only the levels that add value
- split large diagrams into several focused ones
- give every diagram a title and legend
- label every element with its type, description and technology
- make every arrow one-directional with a specific label (and protocol between containers)
Structurizr applies it by keeping one model and rendering many small views from it.

### Cited Findings
- C4 consists of abstractions (software systems, containers, components, code) and a diagram for each level, plus supplementary system landscape, dynamic and deployment diagrams. It is notation- and tooling-independent — [c4model.com](https://c4model.com/)
- Use "only those that add value". "System context and container diagrams are sufficient for most software development teams" — [C4 diagrams](https://c4model.com/diagrams)
- **System context** — [C4 system context](https://c4model.com/diagrams/system-context)
  - Scope: one software system, shown as the central box with the people and external systems directly connected to it.
  - Audience: "everyone, technical and non-technical".
  - "Detail isn't important here". Focus on people and systems, not technologies or protocols.
- **Container** — [C4 container](https://c4model.com/diagrams/container)
  - Scope: zooms into the system boundary. A container is "an application or a data store" (web app, SPA, mobile app, database schema, S3 bucket).
  - Shows high-level technology choices and how containers communicate.
  - Audience: technical people inside and outside the team.
  - Deployment details (clustering, load balancers) belong in deployment diagrams.
- Notation checklist — [C4 notation](https://c4model.com/diagrams/notation)
  - "Every diagram should have a title describing the diagram type and scope"
  - "Every diagram should have a key/legend"
  - State the element type and a short responsibility description
  - "Every container and component should have a technology explicitly specified"
  - "Every line should represent a unidirectional relationship"
  - Label every line specifically (avoid a vague "Uses"), and add the protocol between containers
  - Keep colour coding consistent
- Large diagrams: "the cognitive load is too high". "Don't be afraid to split that single complex diagram into a larger number of simpler diagrams", each focused on one area so that each tells "a different part of the same overall story". Keeping consistency across split diagrams is "difficult to do with a diagramming tool, but trivial with a modelling tool". Treat the model as "a data structure that you can visualise in different ways" — [C4 FAQ](https://c4model.com/faq)
- Structurizr: one DSL model renders landscape, context, container, component, dynamic and deployment views — [Repowise](https://repowise.dev/blog/comparisons/best-codebase-visualization-tools); [Catio](https://www.catio.tech/blog/software-architecture-tools)
- Related tool behaviour: OpenDiagram split a roughly 30-component system into four diagrams ([dev.to](https://dev.to/agasta/i-got-tired-of-ai-diagram-slop-so-i-built-an-open-source-ai-diagram-generator-on-excalidraw-32c4)). draw.io's semantic mode refuses flowcharts over 24 nodes without lanes ([draw.io](https://www.drawio.com/docs/reference/diagram-generation/)). GitDiagram users asked for drill-down into subsystems ([HN](https://news.ycombinator.com/item?id=42521769)).

### Inferences
- C4's "one model, many views" fits a voice assistant well. Clicky could keep one project model (systems, containers, components, with parent links) and show one level at a time on the lesson card. "Zoom into the API" would render that container's components.
- The C4 notation rules translate directly into prompt rules and validators:
  - every arrow has a verb label
  - every box has a type and, optionally, a technology
  - each diagram gets a title
  - groups mark system boundaries

### Gaps
- None of the fetched C4 pages gives a numeric element limit per diagram.
- The component and code-level pages were not fetched, so whether C4 calls the code level optional or auto-generated is unconfirmed here.

## 5. Voice-driven diagramming and the interaction patterns that work (incremental edits vs full rewrite)

### Takeaway
Voice-driven diagramming exists both commercially (Mermaid AI's "speak your edits", Agent Draw on tldraw) and in recent research (VoCa 2026, Orality 2026, DrawDash 2025). The systems that work give the model the **current canvas as text with stable IDs** and have it emit **structured operations**, so revisions build on existing content rather than regenerating it. Examples are tldraw's streamed actions, VoCa's beats, SAGE's edit intents and VisTalk's editing actions. They also add review or undo: Mermaid's diff before apply and SAGE's version pointer. Spoken instructions are structurally different from typed ones, being more varied and more complex.

### Cited Findings
- **VoCa (Oct 2026)**, a voice agent that coordinates speech with a canvas. Source for all of the following is [arXiv 2610.04706](https://arxiv.org/html/2610.04706)
  - Agent actions: create notes, diagrams and frames; annotate existing content; guide attention by panning or zooming and showing a temporary focus cue.
  - New objects are placed "incrementally... without rearranging existing objects".
  - The planner receives the canvas "as text describing each object's ID, summary, relations, annotations, and referable parts".
  - It emits a spoken preface and then "beats" (speech spans with attached canvas actions). Each beat is validated before execution. This is "not a full canvas regeneration", and revisions are added as annotations or new content rather than overwriting.
  - The user's selection and viewport are passed in, so "that box" can be resolved.
  - Deployment (n=18, 5 days, 251 sessions): SUS 76.9.
  - Design implications: match spoken references to visual focus cues, give users pacing control (pause, step through), make the choice of visual form predictable, keep revisions traceable through versions, and let users shape the canvas through speech and selection.
- **Orality (2026)** extracts key information from speech into a node-link diagram. Users "manipulate clusters of nodes and give verbal instructions to re-extract and organize the content". It supported clarifying thoughts better than ChatGPT voice in a 12-person lab study — [arXiv 2603.02544](https://arxiv.org/abs/2603.02544)
- **DrawDash (2025)** is a whiteboard assistant that "listens to spoken explanations, detects intent, and dynamically suggests refinements that can be accepted with a single keystroke" (TAB-completion model) — [arXiv 2512.01234](https://arxiv.org/abs/2512.01234)
- **Spoken vs typed instructions** (chart authoring): voice descriptions have "a variety of command formats, element characteristics, and complex linguistic features" — [arXiv 2404.05103](https://arxiv.org/abs/2404.05103). Systems trained on spoken imagined-chart data outperform those trained on typed data, for both voice and text input — [arXiv 2601.14707 (2026)](https://arxiv.org/abs/2601.14707)
- **Editing-action intermediate layer** (VisTalk): NL utterances become executable "editing actions" that "decouple natural language interpretation and visualization applications" — [arXiv 2208.10947](https://arxiv.org/abs/2208.10947) (2022, older)
- **DynaVis**: after each NL edit it synthesises a persistent widget for further tweaks. 24 participants preferred it to NL-only, "citing ease of further edits and editing confidence due to immediate visual feedback" — [arXiv 2401.10880](https://arxiv.org/abs/2401.10880)
- **SAGE (Jul 2026)**: NL requests become a `ParsedEditIntent` (operation type, target selector, replacement content, insertion constraints, layout constraints), with examples such as rename and **insert-between**. Steps include label update, node insertion, edge creation and reconnection, grouping and layout adjustment. Every successful edit is stored as a version, and revert moves a pointer. Its evaluation is only a single Kubernetes case study (3 edits, all passed preservation and topology checks) — [arXiv 2607.01102](https://arxiv.org/html/2607.01102)
- **tldraw agent**: incremental streamed create/update/delete actions on shapes with IDs. `ensureShapeIdExists()` checks that a referenced shape is real — [tldraw docs](https://tldraw.dev/starter-kits/agent)
- **Mermaid AI**: voice edits, with a diff shown before applying — [mermaid.ai](https://mermaid.ai/) [vendor claim]; [Mermaid docs](https://mermaid.ai/docs/build-and-edit/add-and-edit-with-ai)
- **draw.io semantic mode**: the model copies the previous `layout` text back on changes so positions persist, and the server stays stateless — [draw.io reference](https://www.drawio.com/docs/reference/diagram-generation/)
- **Flowchart2Mermaid**: mixed-initiative refinement through inline text editing, drag-and-drop insertion and NL commands, keeping a textual source "synchronized with the rendered diagram" — [arXiv 2512.02170](https://arxiv.org/abs/2512.02170)
- **MermaidFlow** uses graph operators (crossover, mutation, **insertion, deletion**) on Mermaid to keep workflows statically verifiable — [arXiv 2505.22967](https://arxiv.org/abs/2505.22967)

### Inferences
- For Clicky, a hybrid fits best:
  - Each turn, send the current diagram to the model as compact text with stable short IDs (for example `api: API [container]`, `api -> db: reads/writes`).
  - Let the model reply with **edit tags** (`ADD`, `REMOVE`, `RENAME`, `CONNECT`, `DISCONNECT`, `GROUP`, `INSERT_BETWEEN`) for small changes, or with a full replacement spec for big restructures.
  - Mermaid AI routes whole-structure changes to full chat regeneration in the same way.
  - Validate the ops against the current model, keep a version stack for "undo that", and re-run layout while keeping existing nodes' layer/order where possible.
- "Insert-between" (SAGE's example, and the owner's own example "add a cache between the API and the database") should be a first-class operation. It rewires one edge into two.
- VoCa's findings fit Clicky's existing design: speak first and then draw, highlight what is being talked about, and keep visual form predictable. Users also need to pause and read the diagram as a summary after the speech ends.

### Gaps
- No controlled study comparing "rewrite the whole diagram each turn" with "emit edit operations" for accuracy, latency or user preference was found. SAGE does not include that comparison.
- No research specifically on **speech-driven software-architecture** diagramming was found; the closest are general speech-canvas, chart-authoring and whiteboard systems.

## 6. Practical: lightweight Python layout with groups, and SVG/PNG/Mermaid export for a PySide6 app

### Takeaway
**grandalf** is the realistic pure-Python option for layered (Sugiyama) layout. It is small and dependency-free and handles DAGs (cycles are handled by inverting feedback edges), but clusters/containers are not documented. Group support likely needs a simple custom approach: lay out each group's contents, then lay out groups as super-nodes, inside-out, as draw.io and networkx do. Rendering and SVG/PNG export are already available in PySide6 (`QSvgGenerator`, QPainter onto images). Mermaid export is just string emission. The strong layout engines (ELK, dagre, D2, Graphviz) are JS, WASM or native.

### Cited Findings
- grandalf: "written in pure python, and currently implements two layouts: the Sugiyama hierarchical layout and the force-driven or energy minimization approach. drawing the Sugiyama (dot) layout fits in less than 600 lines" — [GitHub bdcht/grandalf](https://github.com/bdcht/grandalf); [PyPI grandalf 0.8](https://pypi.org/project/grandalf/)
- grandalf's SugiyamaLayout — [GitHub bdcht/grandalf](https://github.com/bdcht/grandalf)
  - Needs each vertex to carry a `.view` with width/height and "works only for directed acyclic graphs", so a feedback edge set is inverted for ranking.
  - `init_all()` finds roots and feedback edges, and `draw(N)` runs N rounds of reordering to reduce crossings.
  - Long edges get dummy control points (`sug.ctrls`) for routing.
- grandalf is "pure-python which is awesome for portability, but is slow for medium/large graphs" — [PyPI fast-sugiyama](https://pypi.org/project/fast-sugiyama/)
- Netgraph's dot layout uses grandalf's Sugiyama implementation — [Netgraph docs](https://netgraph.readthedocs.io/en/latest/sphinx_gallery_output/plot_08_dot_layout.html)
- Cluster technique (networkx example): compute positions of clusters as nodes of a supergraph, then lay out each cluster's subgraph around its centre — [networkx plot_clusters.py](https://github.com/networkx/networkx/blob/c220ac4fa9ee3f42ef927b8bf13fc933924ae763/examples/drawing/plot_clusters.py)
- draw.io lays out nested containers "from the inside out, so an outer container sees the final size of the containers it contains", and offers `elkLayered` — [draw.io reference](https://www.drawio.com/docs/reference/diagram-generation/)
- ELK (via `elkjs`) is described as best for "hierarchical/compound graphs, ports", and dagre for "quick DAG layout". Both are JS packages — [Stately graph layout docs](https://stately.ai/docs/packages/graph/layout)
- Graphviz handles clusters only for subgraphs named with the `cluster` prefix, and needs the Graphviz binaries — [graphviz Python docs](https://graphviz.readthedocs.io/en/latest/subgraphs_and_clusters.html); [Simplify Software](https://simplify-software.org/blog/mermaid-vs-plantuml)
- Engine runtimes: Mermaid needs JS, Graphviz is WASM, D2 is WASM (5.85 MB gzipped), nomnoml is 26 KB of JS — [Simplify Software](https://simplify-software.org/blog/mermaid-vs-plantuml)
- `PySide6.QtSvg.QSvgGenerator` exists ([Qt for Python docs](https://doc.qt.io/qtforpython-6/PySide6/QtSvg/QSvgGenerator.html)). In Clicky's installed venv it is declared as `class QSvgGenerator(PySide6.QtGui.QPaintDevice)` with `setFileName`, `setOutputDevice` and `setViewBox` (local file `C:\Users\yoshi\Downloads\clicky-windows\.venv\Lib\site-packages\PySide6\QtSvg.pyi`, lines 26–52). A QPainter scene can therefore be written to SVG with no new dependency.
- Import targets for exported text:
  - draw.io opens Mermaid, CSV or XML via `#create` URLs or MCP — [draw.io reference](https://www.drawio.com/docs/reference/diagram-generation/)
  - Excalidraw converts Mermaid flowcharts into editable shapes — [mermaid-to-excalidraw](https://github.com/excalidraw/mermaid-to-excalidraw)
  - Mermaid renders natively on GitHub and GitLab — [Simplify Software](https://simplify-software.org/blog/mermaid-vs-plantuml)
- Current Clicky constraints (local code): `MAX_DIAGRAMS = 1` per reply (`C:\Users\yoshi\Downloads\clicky-windows\clicky\visuals.py`, line 16) and `MAX_DIAGRAM_BLOCK_HEIGHT = 340` px on the lesson card (`C:\Users\yoshi\Downloads\clicky-windows\clicky\lesson_card.py`, line 82).

### Inferences
- At Clicky's scale (about 8–20 boxes), speed is irrelevant. A hand-written rank-based layout may be simpler than adding grandalf. The usual steps:
  1. Break cycles with a DFS.
  2. Assign each node a layer by longest path.
  3. Add dummy nodes on long edges.
  4. Run a few barycenter sweeps to reduce crossings.
  5. Assign x and y positions.
  6. For groups: lay out each group's members, treat the group as one sized node in the parent layout, and draw the group's border around its members.
  grandalf (about 600 lines, pure Python, MIT-style permissive licence not verified) could serve as the reference implementation or be vendored.
- For stable re-layout across voice edits, carry over each existing node's previous layer and order as the starting order before the barycenter sweeps. This mirrors draw.io's copied-back row/col.
- Export options with no new dependencies:
  - Mermaid text to the clipboard (`flowchart LR`, `subgraph` for groups, `A -->|label| B`)
  - SVG via QSvgGenerator
  - PNG via `QImage`/`QPixmap.save` (standard Qt; not separately verified in this session)
  - a JSON save file of the model, so a project's diagram can be reloaded later
  Excalidraw and draw.io import Mermaid, so Clicky does not need to write their native formats.

### Gaps
- Whether grandalf supports compound or cluster nodes was not confirmed; its README excerpt mentions none. Its licence and maintenance status were not checked.
- No pure-Python port of ELK or dagre with compound-node support was found.
- PNG export via QImage was not verified against Clicky's code in this session.
