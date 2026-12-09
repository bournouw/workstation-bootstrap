# Local notes on this Herdr setup

## agent-metrics mod: Antigravity CLI (agy) support (added 2026-11-30)

- `mods/agent-metrics/collect.py` also reads agy: `~/.gemini/antigravity-cli/cache/last_conversations.json`
  (folder -> current conversation), `conversation_summaries.db` (title, parent, last prompt step) and
  `conversations/<id>.db` table `gen_metadata` (one protobuf record per model request).
- The protobuf layout was reverse-engineered (no published schema): generation = field 1; usage = 1.4
  (2 uncached input, 3 output = 9 thinking + 10 text, 5 cached input); context = 1.9.10 (1 now, 4 window);
  1.20 key/values hold `last_step_index`; 1.21 the model display name. If agy changes it, agy cards show
  zeros rather than failing.
- Sub-agent conversations (parent_conversation_id) are folded into their parent's numbers.
- agy has no price table, so its COST shows "—". Terminals with app "antigravity" pair by agy's own
  foreground folder (`hc get` -> foreground.cwd), and an agy card is titled by its conversation title.
- Codex/agy homes are deduplicated by real path (they were being read twice before).
- Backups of the pre-change files: `collect.py.bak-agy`, `main.js.bak-agy`, `model.js.bak-agy`.

## Power Tools and agent-usage-agy (added 2026-12-08)

- Herdr Power Tools (stefanoginella/herdr-powertools) is installed from upstream; the layout
  `herdr-powertools` is its. Its sync replaces that layout and its 18 mods, so local edits to
  them don't last: `~/Documents/workstation-bootstrap/herdr/install.py` re-applies the changes below.
- `mods/agent-usage-agy` (mine): a copy of Power Tools' `agent-usage` (mod.clone) with
  Antigravity CLI (agy) added. Every change is marked `agent-usage-agy` in the code:
  - `collect.mjs`: `readAgy()` reads `~/.gemini/antigravity-cli/conversations/*.db` with
    `node:sqlite` (Node 22.5+). gen_metadata protobuf: usage 1.4 (2 in, 3 out, 5 cache read),
    `last_step_index` in 1.20, model 1.21/1.19; a record is dated by its step
    (`steps.metadata` 1.1 = seconds). Project, title and parent come from
    `conversation_summaries.db`. Rows are agent "agy", cost null, added after history() (never
    saved there). Per-file cache: `~/.local/state/herdr-usage/agy-cache.json`.
    `--agy` prints the last 7 days for the sidebar.
  - `reduce.js`: `agentKind()` gives agy its own group (upstream treated any non-Codex agent as
    Claude); agy's models are never "other". `main.js`: an "Antigravity" Models group.
    `glance.js`: an agy line (7 daily bars, week's tokens incl. cache reads, no %).
  - agy keeps no quota on disk (it calls Google's `retrieveUserQuotaSummary`), so no weekly
    limit chart. Layout block `usage-side` points at it, 80 px; alt-shift-u opens it.
  - Upstream updates to agent-usage don't reach this copy: re-clone and re-apply if wanted.
- herdr-nvim and agenttrail were tried and removed (backups in `~/.config/herdr-app-backups/remove-*-2026-12-08`).
- Claude's quota for Power Tools' widget comes from `~/.claude/statusline/limits.mjs` (statusLine).
- Save this config into the bootstrap repo with `py -3 herdr\save.py` there.
- agent-usage-agy also has agy's limits (`agy usage --json`, cached 5 min in
  `~/.local/state/herdr-usage/agy-quota.json`; readings per week in `agy-limits.json`): the
  sidebar line is a % like Claude's, and the dashboard has Antigravity's headline, week and
  5-hour bars, week chart, Burning now and Earlier weeks (`limits.agy`, Codex's shape).
- Layout `brutal-powertools` (mine): brutal-metrics (coldtatooine/brutal-metrics) plus the
  `usage-side` block (agent-usage-agy), Power Tools' Git (`changes`, git-panel) and Search
  (`search` + the 0 px `search-keys` block) in `panel-body`.
  `mods/tabs-metrics` shows Search/Git buttons only when `panel-body` has those children, and
  handles `toggle-git`, `toggle-files`, `toggle-metrics`, `toggle-flow`, `toggle-search`, and
  `toggle-editor` commands (`alt-g` and `alt-e` work in `brutal-powertools`).
  Not Power Tools': its sync leaves it alone.

## Castlevania: Symphony of the Night agent avatars

- `mods/{agent-metrics,agents-metrics,agent-flow}/avatar.js` assign each agent a persistent random
  SotN sprite from `sprites.js`, animating when active (`working`/`blocked`/`waiting`) and freezing
  dimmed on frame 0 when idle.
- Source animated `.gif` files live in `mods/agent-metrics/sprites/gifs/`, and pre-cropped square
  PNG frames live in `mods/agent-metrics/sprites/frames/<name>/<idx>.png` (shared by all 3 mods).
- To add, swap, or remove sprites: drop `.gif` files in `sprites/gifs/` and run
  `uv run --with pillow python herdr/mods/agent-metrics/sprites/build.py`.
- Working agents use a rising SotN MP-refill blue aura (`agentAura` / `auraSparks` in
  `agent-metrics`, `agents-metrics`, and `agent-flow`); completed (`done`) or input-blocked
  (`blocked`) agents switch to a crimson SotN Dark Metamorphosis aura; parents with active
  subagents (`subagents`) switch to a golden-yellow SotN `solar` aura while their live
  in-process (`agy` / Claude Code) and terminal subagents appear connected under them on the
  right panel (`Metrics` and `Flow`).
- Animated Underground Caverns pixel-art backgrounds (`herdr/assets/underground-caverns-*.gif`
  and full-res RGB frames in `mods/agent-metrics/backgrounds/{waterfall,cavern-gothic,cavern-lake}/`)
  span the left sidebar seamlessly across `spaces-metrics` + `agents-metrics` (synchronized via
  `shared("bg.waterfall")`), the right panel (`files-metrics`, `agent-metrics`, `agent-flow`),
  and the Usage dashboard (`agent-usage-agy`).
