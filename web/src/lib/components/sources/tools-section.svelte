<script lang="ts">
    import type { Snippet } from 'svelte'
    import { InlineAlert, Section, SettingRow, SettingRows } from '$lib/components/app'
    import OAuthAppPrompt from '$lib/components/oauth-integrations/oauth-app-prompt.svelte'
    import ToolRows from '$lib/components/sources/tool-rows.svelte'
    import { Button } from '$lib/components/ui/button'
    import { connectorOAuthLinkClick } from '$lib/oauth/connect'
    import type { OAuthAppStatus } from '$lib/types/oauth-app'
    import type { SourceTools } from '$lib/types/source-tools'

    interface Props {
        tools: SourceTools
        oauthApp: OAuthAppStatus | null
        /** Where the sign-in returns to. */
        returnTo: string
        /** True when this source has its own OAuth app, which no other page lists. */
        ownOAuthApp: boolean
        /** The "Allow write tools" row, when the source has tools that write. */
        writeSetting?: Snippet
    }

    let { tools, oauthApp, returnTo, ownOAuthApp, writeSetting }: Props = $props()

    const signIn = $derived(tools.signIn)
    const appReady = $derived(oauthApp === null || oauthApp.state === 'ready')
    const hasTools = $derived(tools.read.length > 0 || tools.write.length > 0)
    const description = $derived(
        `Omni can use ${tools.appName} for you.` +
            (signIn ? ' Each user signs in with their own account.' : ''),
    )
</script>

{#snippet signInButton(label: string, startUrl: string)}
    {@const url = `${startUrl}&return_to=${encodeURIComponent(returnTo)}`}
    <Button
        variant="outline"
        size="sm"
        class="cursor-pointer"
        href={url}
        onclick={(event: MouseEvent) => connectorOAuthLinkClick(event, url)}>
        {label}
    </Button>
{/snippet}

<Section title="Tools" {description}>
    <div class="space-y-4">
        {#if signIn && !appReady}
            <OAuthAppPrompt status={oauthApp} isAdmin />
        {:else if signIn && !signIn.signedIn}
            {#snippet action()}
                {@render signInButton('Sign in', signIn.url)}
            {/snippet}
            <InlineAlert
                tone="warning"
                title={`Sign in to ${tools.appName}`}
                description={`Omni cannot use ${tools.appName} for you until you sign in.`}
                {action} />
        {/if}

        <SettingRows>
            {#if signIn?.signedIn}
                {@const account = signIn.account ?? 'Signed in'}
                <SettingRow
                    label="Your sign-in"
                    description={signIn.writeAccessUrl ? `${account} · Read access only` : account}>
                    {#if appReady}
                        {#if signIn.writeAccessUrl}
                            {@render signInButton('Allow write access', signIn.writeAccessUrl)}
                        {:else}
                            {@render signInButton('Sign in again', signIn.url)}
                        {/if}
                    {/if}
                </SettingRow>
            {/if}
            {#if ownOAuthApp && oauthApp?.state === 'ready'}
                <SettingRow label="OAuth app">
                    <Button
                        variant="outline"
                        size="sm"
                        class="cursor-pointer"
                        href={oauthApp.settingsHref}>Edit</Button>
                </SettingRow>
            {/if}
            {@render writeSetting?.()}
            {#if hasTools}
                <ToolRows
                    read={tools.read}
                    write={tools.write}
                    writesAllowed={tools.writesAllowed} />
            {:else}
                <p class="text-muted-foreground py-4 text-sm">
                    {signIn && !signIn.signedIn
                        ? 'Sign in to see the tools.'
                        : 'Omni has not loaded the tools yet.'}
                </p>
            {/if}
        </SettingRows>
    </div>
</Section>
