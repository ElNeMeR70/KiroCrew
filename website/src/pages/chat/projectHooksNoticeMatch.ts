import type { ChatMessage } from '../../types'

/**
 * The tags of the KAS project-hooks notice, mirroring `PROJECT_HOOKS_NOTICE_*` in
 * `src/kiro_crew/dashboard/chat_turn/turn_spec_hooks.py`. `off` offers Turn on;
 * `on` (the owner turned them on in Crew) and `kiro_cli` (they run because kiro-cli
 * trusts the folder) offer Turn off. Kept apart from the component so the renderer
 * table can match the row without loading the component (it is lazy-loaded).
 */
const SPEC_HOOKS_KIND = 'spec_hooks'
const STATES = new Set(['off', 'on', 'kiro_cli'])

export type ProjectHooksMeta = {
  kind?: unknown
  project_hooks?: unknown
  project_hooks_folder?: unknown
  project_hooks_commands?: unknown
  /** The gateway's own notice text for the state a successful click leads to. */
  project_hooks_saved_text?: unknown
  /** `claude` on the row for a folder's own Claude Code settings files; absent on
   *  the KAS folder-agent hooks row. The card reads back that tier's state. */
  project_hooks_tier?: unknown
  /** On the Claude row: the settings digests it showed, sent back with Turn on. */
  project_hooks_claude_prints?: unknown
}

/** The tier a row's card reads back: `claude` only when the row says so. */
export function projectHooksTier(meta: ProjectHooksMeta): 'kas' | 'claude' {
  return meta.project_hooks_tier === 'claude' ? 'claude' : 'kas'
}

/** The digests a Claude row showed; `{}` for a row drawn without them, which the
 *  gateway then refuses unless the folder has no settings file at all. */
export function projectHooksClaudePrints(meta: ProjectHooksMeta): Record<string, string> {
  const raw = meta.project_hooks_claude_prints
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
  return Object.fromEntries(
    Object.entries(raw as Record<string, unknown>).filter(
      (e): e is [string, string] => typeof e[1] === 'string',
    ),
  )
}

/** The project-hooks notice row, matched on its tags and never on its words. */
export function isProjectHooksNotice(m: ChatMessage): boolean {
  if (m.role !== 'notice') return false
  const meta = m.meta as ProjectHooksMeta | undefined
  return (
    meta?.kind === SPEC_HOOKS_KIND &&
    typeof meta.project_hooks === 'string' &&
    STATES.has(meta.project_hooks) &&
    typeof meta.project_hooks_folder === 'string' &&
    meta.project_hooks_folder.length > 0
  )
}

/** The row's hooks: each event in plain words (`when`, the gateway's) and its
 *  command, keeping only well-formed entries. */
export function projectHookCommands(meta: ProjectHooksMeta): { when: string; command: string }[] {
  const raw = meta.project_hooks_commands
  if (!Array.isArray(raw)) return []
  return raw.flatMap((h) =>
    h && typeof h === 'object' && typeof h.command === 'string'
      ? [{ when: typeof h.when === 'string' ? h.when : String(h.event ?? ''), command: h.command }]
      : [],
  )
}
