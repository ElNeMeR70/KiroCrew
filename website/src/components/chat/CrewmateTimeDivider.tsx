/**
 * The time line in a Bot's chat. The chat draws no time under each message;
 * instead a centred time sits between two messages when the later one comes
 * a while after the one above it (or on another day), so a run of quick
 * replies shows its time once.
 *
 * Settings -> Chat -> Show Timestamps still decides: off, no line is drawn.
 */
import { cloneElement, Fragment, type ReactElement, type ReactNode } from 'react'
import { useChatSetting } from '../../hooks/useChatSetting'
import type { ChatMessage } from '../../types'
import type { MessageRenderContext } from '../../app-sdk/messageRenderers'
import { fmtMessageTime, fmtMessageTimeFull } from '../../pages/chat/messageTime'

/** Two messages closer than this share the time line drawn above the first. */
export const TIME_BREAK_MS = 5 * 60 * 1000

function msOf(ts: unknown): number | null {
  if (typeof ts !== 'string' && typeof ts !== 'number') return null
  const ms = new Date(ts).getTime()
  return Number.isFinite(ms) ? ms : null
}

function sameDay(a: number, b: number): boolean {
  const x = new Date(a)
  const y = new Date(b)
  return x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate()
}

/** Whether the row at `index` opens a new time group: it has a time, and the
 *  nearest earlier timed row is missing, on another day, or at least
 *  `TIME_BREAK_MS` before it. */
export function opensTimeGroup(messages: readonly ChatMessage[], index: number): boolean {
  const at = msOf(messages[index]?.ts)
  if (at === null) return false
  for (let i = index - 1; i >= 0; i--) {
    const before = msOf(messages[i]?.ts)
    if (before === null) continue
    return at - before >= TIME_BREAK_MS || !sameDay(at, before)
  }
  return true
}

export default function CrewmateTimeDivider({ ts }: { ts: string }) {
  const showTimestamps = useChatSetting('showTimestamps')
  if (!showTimestamps) return null
  const full = fmtMessageTimeFull(ts)
  return (
    <div
      role="separator"
      aria-label={full}
      title={full}
      data-testid="crewmate-time-divider"
      className="pt-3 pb-1 text-center text-[11.5px] leading-4 text-muted tabular-nums select-none"
    >
      {fmtMessageTime(ts)}
    </div>
  )
}

/** `node` with the time line above it when its row opens a time group. The
 *  line is its own row (same padding as the message), keyed apart from it. */
export function withTimeBreak(m: ChatMessage, ctx: MessageRenderContext, node: ReactNode): ReactNode {
  if (node == null || !m.ts || !opensTimeGroup(ctx.messages, ctx.index)) return node
  const line = ctx.row(<CrewmateTimeDivider ts={m.ts} />, true) as ReactElement
  return (
    <Fragment key={ctx.key}>
      {cloneElement(line, { key: `${ctx.key}:time` })}
      {node}
    </Fragment>
  )
}
