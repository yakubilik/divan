/** Which Thinking orb (https://libraries.dev/orbs) stands for what an agent is
 *  doing, on the phone. The same rules as the panel's `web/src/lib/orb.ts`, so
 *  a turn that is searching the web shows the same animation on both.
 *
 *  No React in here: `scripts/test-orb.cjs` checks it without a phone.
 */
import type { OrbState } from 'thinking-orbs/engine';

export type { OrbState };

/** Every state the library ships. */
export const ORB_STATES: readonly OrbState[] = [
  'working', 'searching', 'solving', 'listening', 'connecting', 'weaving', 'composing', 'breathing', 'shaping',
];

/** The panel's kinds of work (`web/src/lib/steps.ts`) that are not plain
 *  `working`: searching the code or the web, and a document or a design. */
const SEARCHING = new Set(['Grep', 'Glob', 'ToolSearch', 'LS', 'WebSearch', 'WebFetch']);
const HELPERS = new Set(['Agent', 'Task', 'Workflow']);
const SHAPING = new Set(['DesignSync']);
/** An MCP server, by what it reaches, in the panel's order: a browser or mail
 *  server whose name also says "docs" is still a browser. */
const NOT_DOCS = /screenshot|chrome|playwright|browser|puppeteer|firecrawl|gmail|mail|calendar/;
const DOCS = /docs|drive|notion/;

/** A tool call as an orb. */
export function orbOfTool(tool: string): OrbState {
  if (SEARCHING.has(tool)) return 'searching';
  if (HELPERS.has(tool)) return 'weaving';
  if (SHAPING.has(tool)) return 'shaping';
  if (tool.startsWith('mcp__')) {
    const name = tool.toLowerCase();
    if (!NOT_DOCS.test(name) && DOCS.test(name)) return 'shaping';
  }
  return 'working';
}

/** A turn with no text yet: a tool running (by which tool), or else the model
 *  thinking — which is also what a turn that has only just started is doing. */
export function orbOfTurn(tool: string | null): OrbState {
  return tool ? orbOfTool(tool) : 'solving';
}

/** How many agents are at work at once: one is `working`, several `weaving`. */
export const orbOfCount = (n: number): OrbState => (n > 1 ? 'weaving' : 'working');

/** A call's phase (`modules/talk`) as an orb, for the phases that are the
 *  computer doing something. `ended` has none. */
const TALK: Record<string, OrbState> = {
  connecting: 'connecting', reconnecting: 'connecting',
  preparing: 'breathing', listening: 'breathing',
  hearing: 'listening', thinking: 'solving', speaking: 'composing',
};
export const orbOfTalk = (phase: string): OrbState | null => TALK[phase] ?? null;

/** The answer being written. */
export const ORB_WRITING: OrbState = 'composing';
/** A message waiting its turn, a chat waiting to start. */
export const ORB_QUEUED: OrbState = 'breathing';
/** The phone getting its connection to the computer back. */
export const ORB_CONNECTING: OrbState = 'connecting';
