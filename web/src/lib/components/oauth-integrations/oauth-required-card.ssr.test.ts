import { expect, it, vi } from 'vitest'
import { render } from 'svelte/server'
import OAuthRequiredCard from './oauth-required-card.svelte'

vi.mock('$app/navigation', () => ({ invalidateAll: vi.fn() }))

it('shows no sign-in button before it knows that the OAuth app is there', () => {
    const { body } = render(OAuthRequiredCard, {
        props: {
            oauthRequired: {
                approvalId: 'approval-1',
                chatId: 'chat-1',
                sourceId: 'source-1',
                sourceType: 'github',
                sourceDisplayName: 'GitHub',
                provider: 'github',
                oauthStartUrl: '/api/oauth/start?source_id=source-1',
                status: 'pending',
            },
            toolName: 'github__create_issue',
            isAdmin: false,
            onComplete: () => {},
        },
    })
    expect(body).toContain('Connect GitHub to continue')
    expect(body).not.toContain('<button')
})
