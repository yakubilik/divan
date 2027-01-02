import { C, R } from '../lib/theme';
import { mono } from '../ui/kit';
import { TOOL_NAMES, type AgentMark, type ProjectMark, type Provider } from '../lib/protocol';
import claudeIcon from '../assets/provider-claude.png';
import codexIcon from '../assets/provider-codex.png';
import geminiIcon from '../assets/provider-gemini.png';

/** The tools' own app icons — the same files the phone draws its rows with
 *  (`app/assets/`), so a chat says at a glance which tool it talks to. (Their
 *  trademarks; used to identify them.) A tool with no file here wears its
 *  first two letters instead. */
const PROVIDER_ICONS: Record<string, string> = { claude: claudeIcon, codex: codexIcon, gemini: geminiIcon };

export function ProviderMark({ provider, dim, size = 30, agent, project }: {
  provider: string; dim?: boolean; size?: number;
  /** A chat that runs as an agent wears the agent's mark, not the tool's icon. */
  agent?: AgentMark | null;
  /** A chat filed under a product with a picture wears that picture, over its
   *  agent's mark: nearly every chat runs as Hermes, so the agent tells rows apart
   *  less than the product does. */
  project?: ProjectMark | null;
}) {
  if (project) {
    return (
      <img
        src={project.image} alt={project.label} title={project.label} draggable={false} data-project-mark
        style={{ width: size, height: size, borderRadius: R.btn, flexShrink: 0, display: 'block', objectFit: 'cover' }}
      />
    );
  }
  if (agent?.image) {
    return (
      <img
        src={agent.image} alt={agent.label} title={agent.label} draggable={false} data-agent-mark
        style={{ width: size, height: size, borderRadius: R.btn, flexShrink: 0, display: 'block', objectFit: 'cover' }}
      />
    );
  }
  if (agent) {
    return (
      <div title={agent.label} data-agent-mark style={{
        width: size, height: size, borderRadius: R.btn, flexShrink: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: agent.color, fontSize: size * 0.58, lineHeight: 1,
      }}>
        {agent.glyph}
      </div>
    );
  }
  // `dim` is "this one is not there": an account not signed in, a tool not
  // installed. The icon loses its colour and some contrast rather than fading
  // toward the page: Codex's has no colour to lose, and a fade is what put
  // the old letter mark at 2.2:1 on a light page. Its ends stay at 20% and
  // 80% grey, so the mark still reads in both themes.
  const live = !dim;
  const icon = PROVIDER_ICONS[provider];
  if (icon) {
    return (
      <img
        src={icon} alt={TOOL_NAMES[provider as Provider] ?? provider} draggable={false}
        data-provider-icon={provider}
        style={{
          width: size, height: size, borderRadius: R.btn, flexShrink: 0, display: 'block',
          boxSizing: 'border-box', border: `1px solid ${C.border}`, objectFit: 'cover',
          filter: live ? undefined : 'grayscale(1) contrast(0.6)',
        }}
      />
    );
  }
  return (
    <div style={{
      width: size, height: size, borderRadius: R.btn, flexShrink: 0,
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      background: C.surface2, border: `1px solid ${C.border}`, color: C.mute,
      fontSize: 11, fontWeight: 600, ...mono,
    }}>
      {provider.slice(0, 2).toUpperCase()}
    </div>
  );
}
