<script lang="ts">
    import { enhance } from '$app/forms'
    import { page } from '$app/state'
    import { connectorOAuthLinkClick } from '$lib/oauth/connect'
    import OAuthAppPrompt from '$lib/components/oauth-integrations/oauth-app-prompt.svelte'
    import { Button } from '$lib/components/ui/button'
    import { SaveBar, Section, SettingRows, UnsavedChangesGuard } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    let enabled = $state(data.source.isActive)

    let isSubmitting = $state(false)
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let originalEnabled = data.source.isActive

    const authorizeUrl = $derived(
        `/api/oauth/start?source_id=${data.source.id}&flow=user_write&return_to=${encodeURIComponent(page.url.pathname)}`,
    )

    $effect(() => {
        hasUnsavedChanges = enabled !== originalEnabled
    })
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head>
    <title>{data.source.name} - Sources - Omni</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={() => {
        isSubmitting = true
        return async ({ result, update }) => {
            if (result.type === 'redirect') {
                skipUnsavedCheck = true
                hasUnsavedChanges = false
            }

            await update()
            isSubmitting = false
        }
    }}>
    <Section title="Sync">
        <SettingRows>
            <SourcePauseRow bind:enabled />
        </SettingRows>
        <p class="text-muted-foreground mt-3 text-sm">
            All accessible CRM records will be indexed, including contacts, companies, deals,
            tickets, and activities.
        </p>
    </Section>

    <Section title="HubSpot tools">
        <OAuthAppPrompt displayName="HubSpot" status={data.oauthApp} isAdmin={data.isAdmin}>
            <p class="text-muted-foreground mb-3 text-sm">
                {#if !data.signedIn}
                    Sign in to use HubSpot tools in chat.
                {:else if data.authorizedAccount}
                    You are signed in as {data.authorizedAccount}.
                {:else}
                    You are signed in.
                {/if}
            </p>
            <Button
                class="cursor-pointer"
                href={authorizeUrl}
                onclick={(e: MouseEvent) => connectorOAuthLinkClick(e, authorizeUrl)}>
                {data.signedIn ? 'Sign in again' : 'Sign in to HubSpot'}
            </Button>
        </OAuthAppPrompt>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
        }} />
</form>
