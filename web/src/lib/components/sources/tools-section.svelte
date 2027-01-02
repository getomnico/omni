<script lang="ts">
    import type { Snippet } from 'svelte'
    import { Section, SettingRow, SettingRows } from '$lib/components/app'
    import OAuthAppPrompt from '$lib/components/oauth-integrations/oauth-app-prompt.svelte'
    import ToolRows from '$lib/components/sources/tool-rows.svelte'
    import { Button } from '$lib/components/ui/button'
    import type { OAuthAppStatus } from '$lib/types/oauth-app'
    import type { SourceTools } from '$lib/types/source-tools'

    interface Props {
        tools: SourceTools
        oauthApp: OAuthAppStatus | null
        /** True when this source has its own OAuth app, which no other page lists. */
        ownOAuthApp: boolean
        /** The "Allow write tools" row, when the source has tools that write. */
        writeSetting?: Snippet
    }

    let { tools, oauthApp, ownOAuthApp, writeSetting }: Props = $props()

    const appReady = $derived(oauthApp === null || oauthApp.state === 'ready')
    const hasTools = $derived(tools.read.length > 0 || tools.write.length > 0)
    const description = $derived(
        `Omni can use ${tools.appName} for your users.` +
            (tools.signIn ? ' Each user signs in with their own account.' : ''),
    )
</script>

<Section title="Tools" {description}>
    <div class="space-y-4">
        {#if tools.signIn && !appReady}
            <OAuthAppPrompt status={oauthApp} isAdmin />
        {/if}

        <SettingRows>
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
                    {tools.signIn
                        ? 'The tools show after a user signs in.'
                        : 'Omni has not loaded the tools yet.'}
                </p>
            {/if}
        </SettingRows>
    </div>
</Section>
