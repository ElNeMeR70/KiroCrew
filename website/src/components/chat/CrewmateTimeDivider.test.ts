import { describe, expect, it } from 'vitest'
import type { ChatMessage } from '../../types'
import { opensTimeGroup, TIME_BREAK_MS } from './CrewmateTimeDivider'

const at = (iso: string | undefined, role: ChatMessage['role'] = 'assistant'): ChatMessage =>
  ({ role, content: 'x', ts: iso } as ChatMessage)

const plus = (iso: string, ms: number) => new Date(new Date(iso).getTime() + ms).toISOString()

describe('opensTimeGroup', () => {
  const t0 = '2026-12-05T16:20:00.000Z'

  it('opens a group on the first timed message', () => {
    expect(opensTimeGroup([at(t0)], 0)).toBe(true)
  })

  it('shares the line with a message less than the break after the one above', () => {
    const rows = [at(t0, 'user'), at(plus(t0, TIME_BREAK_MS - 1))]
    expect(opensTimeGroup(rows, 1)).toBe(false)
  })

  it('opens a new group at exactly the break', () => {
    const rows = [at(t0, 'user'), at(plus(t0, TIME_BREAK_MS))]
    expect(opensTimeGroup(rows, 1)).toBe(true)
  })

  it('opens a new group on another day, even when close in time', () => {
    const late = new Date(2026, 11, 5, 23, 59, 0).toISOString()
    const early = new Date(2026, 11, 6, 0, 1, 0).toISOString()
    expect(opensTimeGroup([at(late), at(early)], 1)).toBe(true)
  })

  it('skips rows with no time when looking back', () => {
    const rows = [at(t0), at(undefined), at(plus(t0, 60_000))]
    expect(opensTimeGroup(rows, 2)).toBe(false)
  })

  it('never opens a group on a row with no time', () => {
    expect(opensTimeGroup([at(t0), at(undefined)], 1)).toBe(false)
  })
})
