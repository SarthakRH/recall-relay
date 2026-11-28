import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactElement, ReactNode } from 'react'
import type { ImportInspection, ImportPreview } from '../api/types'

// Render the page function with persistent hook slots. This drives its real event handlers and
// request continuations without adding a DOM package; the polling effect is outside this test.
const hooks = vi.hoisted(() => ({ slots: [] as unknown[], index: 0 }))
const api = vi.hoisted(() => ({ request: vi.fn(), newIdempotencyKey: vi.fn(() => 'test-key-123') }))
vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  useState: (initial: unknown) => {
    const index = hooks.index++
    if (!(index in hooks.slots)) hooks.slots[index] = initial
    return [
      hooks.slots[index],
      (next: unknown) => {
        hooks.slots[index] = typeof next === 'function' ? (next as (value: unknown) => unknown)(hooks.slots[index]) : next
      },
    ]
  },
  useRef: (initial: unknown) => {
    const index = hooks.index++
    if (!(index in hooks.slots)) hooks.slots[index] = { current: initial }
    return hooks.slots[index]
  },
  useEffect: () => undefined,
}))
vi.mock('../api/client', () => api)
vi.mock('../lib/focus', () => ({ usePageHeading: () => ({ current: null }) }))

import { ImportPage } from './ImportPage'

type Pending = { method: string; path: string; resolve: (value: unknown) => void; reject: (error: Error) => void }
let pending: Pending[]

function render(): ReactNode {
  hooks.index = 0
  return ImportPage({ canOperate: true })
}

function elements(node: ReactNode): ReactElement<{ children?: ReactNode; [key: string]: unknown }>[] {
  if (Array.isArray(node)) return node.flatMap(elements)
  if (!node || typeof node !== 'object' || !('props' in node)) return []
  const element = node as ReactElement<{ children?: ReactNode; [key: string]: unknown }>
  return [element, ...elements(element.props.children)]
}

function control(tree: ReactNode, predicate: (element: ReactElement<{ [key: string]: unknown }>) => boolean) {
  const found = elements(tree).find(predicate)
  if (!found) throw new Error('Page control not found')
  return found.props
}

function pageText(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(pageText).join(' ')
  if (node && typeof node === 'object' && 'props' in node) return pageText((node as ReactElement<{ children?: ReactNode }>).props.children)
  return ''
}

function deferred(method: string, path: string) {
  const found = pending.find((item) => item.method === method && item.path === path)
  if (!found) throw new Error(`No pending ${method} ${path}`)
  pending.splice(pending.indexOf(found), 1)
  return found
}

async function settle() {
  await Promise.resolve()
  await Promise.resolve()
}

const inspection = (column: string): ImportInspection => ({
  header: [column],
  target_fields: ['external_id'],
  required_fields: [],
  suggested_mapping: {},
  file_errors: [],
}) as ImportInspection

const preview = (id: string, fileName: string): ImportPreview => ({
  id,
  file_name: fileName,
  file_size: 1,
  file_sha256: '0'.repeat(64),
  mapping: {},
  mapping_sha256: '0'.repeat(64),
  status: 'previewed',
  rows: [],
  row_count: 1,
  valid_row_count: 1,
  error_row_count: 0,
  file_errors: [],
  commit_summary: null,
  committed_at: null,
  created_at: '2026-10-04T00:00:00Z',
  commit_job: null,
  screening_job: null,
})

function choose(file: File) {
  const props = control(render(), (element) => element.type === 'input' && element.props.id === 'csv-file')
  ;(props.onChange as (event: unknown) => void)({ target: { files: [file] } })
}

async function readyToCommit(file: File, id: string) {
  choose(file)
  deferred('POST', '/inventory/imports/inspect').resolve(inspection('stock_id'))
  await settle()
  const stage = control(render(), (element) => element.type === 'form')
  ;(stage.onSubmit as (event: unknown) => void)({ preventDefault() {} })
  deferred('POST', '/inventory/imports').resolve(preview(id, file.name))
  await settle()
  const commit = control(render(), (element) => element.type === 'button' && /Commit\s+1/.test(pageText(element.props.children as ReactNode)))
  ;(commit.onClick as () => void)()
}

beforeEach(() => {
  hooks.slots = []
  hooks.index = 0
  pending = []
  api.request.mockReset().mockImplementation((method: string, path: string) => new Promise((resolve, reject) => {
    pending.push({ method, path, resolve, reject })
  }))
})

describe('ImportPage delayed responses after switching files', () => {
  it.each(['success', 'failure'])('ignores an old commit %s, including its cleanup', async (outcome) => {
    const a = new File(['a'], 'a.csv')
    const b = new File(['b'], 'b.csv')
    await readyToCommit(a, 'import-a')
    const oldCommit = deferred('POST', '/inventory/imports/import-a/commit')
    choose(b)
    if (outcome === 'success') oldCommit.resolve({ import: preview('import-a', 'a.csv'), job: null })
    else oldCommit.reject(new Error('old commit failed'))
    await settle()
    const tree = render()
    expect(pageText(tree)).not.toContain('a.csv')
    expect(elements(tree).some((element) => element.props.title === 'Commit was not confirmed')).toBe(false)
    expect(elements(tree).some((element) => element.props.label === 'Reading the header…')).toBe(true)
    expect(pending.map((item) => item.path)).toEqual(['/inventory/imports/inspect'])
  })

  it.each(['success', 'failure'])('ignores an old inspect %s while the new file is being inspected', async (outcome) => {
    choose(new File(['a'], 'a.csv'))
    const oldInspect = deferred('POST', '/inventory/imports/inspect')
    choose(new File(['b'], 'b.csv'))
    const newInspect = deferred('POST', '/inventory/imports/inspect')
    if (outcome === 'success') oldInspect.resolve(inspection('old_column'))
    else oldInspect.reject(new Error('old inspect failed'))
    await settle()
    expect(pageText(render())).not.toContain('old_column')
    expect(elements(render()).some((element) => element.props.title === 'Could not read the file')).toBe(false)
    expect(elements(render()).some((element) => element.props.label === 'Reading the header…')).toBe(true)
    newInspect.resolve(inspection('new_column'))
    await settle()
    expect(pageText(render())).toContain('new_column')
  })

  it.each(['success', 'failure'])('ignores an old stage %s and keeps the new file inspection busy', async (outcome) => {
    choose(new File(['a'], 'a.csv'))
    deferred('POST', '/inventory/imports/inspect').resolve(inspection('old_column'))
    await settle()
    const stage = control(render(), (element) => element.type === 'form')
    ;(stage.onSubmit as (event: unknown) => void)({ preventDefault() {} })
    const oldStage = deferred('POST', '/inventory/imports')
    choose(new File(['b'], 'b.csv'))
    if (outcome === 'success') oldStage.resolve(preview('import-a', 'a.csv'))
    else oldStage.reject(new Error('old stage failed'))
    await settle()
    expect(pageText(render())).not.toContain('a.csv')
    expect(elements(render()).some((element) => element.props.title === 'Preview failed')).toBe(false)
    expect(elements(render()).some((element) => element.props.label === 'Reading the header…')).toBe(true)
  })
})
