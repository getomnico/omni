<script lang="ts">
    import { enhance } from '$app/forms'
    import { Laptop } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import {
        EmptyState,
        InlineAlert,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        StatusBadge,
    } from '$lib/components/app'
    import type { PageProps } from './$types'

    let { data, form }: PageProps = $props()

    let revokingId = $state<string | null>(null)

    const platformLabels: Record<string, string> = {
        macos: 'macOS',
        windows: 'Windows',
        linux: 'Linux',
    }

    const relativeTime = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })

    function lastSeen(date: Date): string {
        const minutes = Math.round((date.getTime() - Date.now()) / 60_000)
        if (minutes > -60) return relativeTime.format(minutes, 'minute')
        const hours = Math.round(minutes / 60)
        if (hours > -24) return relativeTime.format(hours, 'hour')
        return relativeTime.format(Math.round(hours / 24), 'day')
    }

    function meta(device: (typeof data.devices)[number]): string {
        const seen = device.online ? null : `Last seen ${lastSeen(device.lastSeenAt)}`
        const signedIn = `Signed in ${device.createdAt.toLocaleDateString()}`
        return [platformLabels[device.platform], seen, signedIn].filter(Boolean).join(' · ')
    }
</script>

<svelte:head>
    <title>Desktop devices - Settings - Omni</title>
</svelte:head>

<PageContainer>
    <PageHeader
        title="Desktop devices"
        description="Computers where Omni for desktop is signed in to your account." />

    <Section
        title="Signed-in devices"
        description="Revoking a device signs it out right away. To use Omni there again, sign in from the app.">
        {#if form?.error}
            <InlineAlert tone="danger" title={form.error} class="mb-4" />
        {/if}

        {#if data.devices.length === 0}
            <EmptyState
                size="inline"
                icon={Laptop}
                title="No desktop devices"
                description="Sign in from Omni for desktop to work with folders on your computer." />
        {:else}
            <List>
                {#each data.devices as device (device.id)}
                    <ListRow
                        title={device.id === data.currentDeviceId
                            ? `${device.name} (this computer)`
                            : device.name}
                        meta={meta(device)}>
                        {#snippet icon()}
                            <Laptop class="text-muted-foreground size-5" />
                        {/snippet}
                        {#snippet status()}
                            {#if device.online}
                                <StatusBadge tone="info" label="Online" />
                            {/if}
                        {/snippet}
                        {#snippet trailing()}
                            <form
                                method="POST"
                                action="?/revoke"
                                use:enhance={() => {
                                    revokingId = device.id
                                    return async ({ update }) => {
                                        await update()
                                        revokingId = null
                                    }
                                }}>
                                <input type="hidden" name="deviceId" value={device.id} />
                                <Button
                                    type="submit"
                                    variant="outline"
                                    size="sm"
                                    disabled={revokingId === device.id}
                                    class="cursor-pointer">
                                    {revokingId === device.id ? 'Revoking…' : 'Revoke'}
                                </Button>
                            </form>
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        {/if}
    </Section>
</PageContainer>
