import { describe, expect, it, vi } from 'vitest'
import { createRawSnippet } from 'svelte'
import { render } from 'svelte/server'
import OAuthAppPrompt from './oauth-app-prompt.svelte'
import type { OAuthAppStatus } from '$lib/types/oauth-app'

vi.mock('$app/navigation', () => ({ invalidateAll: vi.fn() }))

const signIn = createRawSnippet(() => ({ render: () => '<a>Sign in to Acme</a>' }))

function body(status: OAuthAppStatus | null, isAdmin: boolean): string {
    return render(OAuthAppPrompt, {
        props: { status, isAdmin, children: signIn },
    }).body
}

const settingsHref = '/admin/settings/integrations?tab=oauth&provider=acme'
const missing: OAuthAppStatus = { state: 'missing', displayName: 'Acme', settingsHref }

describe('OAuthAppPrompt', () => {
    it('shows only the sign-in when people can sign in', () => {
        for (const status of [{ state: 'ready', settingsHref } as const, null]) {
            const html = body(status, true)
            expect(html).toContain('Sign in to Acme')
            expect(html).not.toContain('OAuth app')
        }
    })

    it('asks an admin to add the app and hides the sign-in', () => {
        const html = body(missing, true)
        expect(html).toContain('Add the Acme OAuth app')
        expect(html).toContain('People cannot sign in to Acme until you add the app.')
        expect(html).toContain('data-tone="warning"')
        expect(html).toContain('/admin/settings/integrations?tab=oauth&amp;provider=acme')
        expect(html).not.toContain('Sign in to Acme')
    })

    it('tells other people to ask an admin', () => {
        const html = body(missing, false)
        expect(html).toContain('Ask an admin to add the Acme OAuth app.')
        expect(html).not.toContain('href=')
        expect(html).not.toContain('Sign in to Acme')
    })

    it('offers a retry when the check fails', () => {
        const html = body({ state: 'check_failed' }, true)
        expect(html).toContain('Try again')
        expect(html).toContain('data-tone="warning"')
        expect(html).not.toContain('Add the Acme OAuth app')
        expect(html).not.toContain('Sign in to Acme')
    })
})
