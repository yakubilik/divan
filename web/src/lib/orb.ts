/** Which Thinking orb (https://libraries.dev/orbs) stands for what an agent is
 *  doing. One table, so every place in the panel that shows an agent at work
 *  picks the same animation for the same work, and the phone agrees
 *  (`app/src/orb.ts` holds the same rules).
 *
 *  No React in here: `scripts/test-orb.mjs` checks it without a browser.
 */
import type { OrbState } from 'thinking-orbs';
import { workOf, type Step, type Work } from './steps';

export type { OrbState };

/** Every state the library ships. */
export const ORB_STATES: readonly OrbState[] = [
  'working', 'searching', 'solving', 'listening', 'connecting', 'weaving', 'composing', 'breathing', 'shaping',
];

/** A kind of work (`lib/steps.ts`) as an orb. Anything not named here is the
 *  agent running a tool, which is `working`. */
const BY_WORK: Partial<Record<Work, OrbState>> = {
  think: 'solving',
  search: 'searching', websearch: 'searching', webread: 'searching',
  design: 'shaping', docs: 'shaping',
  agent: 'weaving',
};

export const orbOfWork = (work: Work): OrbState => BY_WORK[work] ?? 'working';

export const orbOfStep = (step: Step): OrbState => orbOfWork(workOf(step));

/** The step a live run is on: the tool still running, or else the last one.
 *  The same step `tell` names in the row's words. */
export function liveStep(steps: Step[]): Step {
  return [...steps].reverse().find((s) => s.kind === 'tool' && s.running) ?? steps[steps.length - 1];
}

/** How many agents are at work at once: one is `working`, several `weaving`. */
export const orbOfCount = (n: number): OrbState => (n > 1 ? 'weaving' : 'working');

/** The turn is under way with nothing to show yet (`solving`), or its answer is
 *  being written (`composing`). */
export const orbOfWaiting = (writing: boolean): OrbState => (writing ? 'composing' : 'solving');

/** A message waiting its turn, a chat waiting to start. */
export const ORB_QUEUED: OrbState = 'breathing';

/** The panel getting its connection to a computer back. */
export const ORB_CONNECTING: OrbState = 'connecting';

/** A call's phase (`lib/call.ts`) as an orb, by the phone's table
 *  (`app/src/orb.ts`, `orbOfTalk`): hearing you is `listening`, thinking
 *  `solving`, speaking `composing`, getting the line back `connecting`.
 *  `ended` has none. */
const TALK: Record<string, OrbState> = {
  connecting: 'connecting', reconnecting: 'connecting',
  preparing: 'breathing', listening: 'breathing',
  hearing: 'listening', thinking: 'solving', speaking: 'composing',
};
export const orbOfTalk = (phase: string): OrbState | null => TALK[phase] ?? null;
