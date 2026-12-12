import { describe, expect, it } from 'vitest'
import { isLocalEditTool, localEditPreview } from './local-edit'

describe('localEditPreview', () => {
    it('shows an edit as removed lines followed by added lines', () => {
        const preview = localEditPreview('local_edit_file', {
            path: 'src/app.ts',
            old_text: 'a\nb',
            new_text: 'c',
        })
        expect(preview).toEqual({
            path: 'src/app.ts',
            isWrite: false,
            lines: [
                { kind: 'removed', text: 'a' },
                { kind: 'removed', text: 'b' },
                { kind: 'added', text: 'c' },
            ],
        })
    })

    it('shows a write as added lines', () => {
        const preview = localEditPreview('local_write_file', { path: 'a.md', content: 'hi' })
        expect(preview?.isWrite).toBe(true)
        expect(preview?.lines).toEqual([{ kind: 'added', text: 'hi' }])
    })

    it('returns null for input of the wrong shape', () => {
        expect(localEditPreview('local_edit_file', { path: 'a.md' })).toBeNull()
        expect(localEditPreview('local_read_file', { path: 'a.md' })).toBeNull()
    })

    it('knows which tools change files', () => {
        expect(isLocalEditTool('local_write_file')).toBe(true)
        expect(isLocalEditTool('local_grep')).toBe(false)
    })
})
