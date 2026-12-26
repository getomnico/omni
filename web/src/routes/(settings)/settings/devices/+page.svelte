<script lang="ts">
    import { deserialize } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import { Laptop } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import {
        ConfirmDialog,
        EmptyState,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        StatusBadge,
    } from '$lib/components/app'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    type Device = (typeof data.devices)[number]

    let revokeTarget = $state<Device | null>(null)
    let revokeOpen = $state(false)

    function askToRevoke(device: Device) {
        revokeTarget = device
        revokeOpen = true
    }

    async function revoke() {
        if (!revokeTarget) return
        const body = new FormData()
        body.set('deviceId', revokeTarget.id)
        const response = await fetch('?/revoke', {
            method: 'POST',
            body,
            headers: { 'x-sveltekit-action': 'true' },
        })
        const result = deserialize(await response.text())
        if (result.type === 'error') throw new Error(result.error?.message ?? 'Request failed')
        if (result.type === 'failure')
            throw new Error(String(result.data?.error ?? 'Request failed'))
        await invalidateAll()
    }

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

    function meta(device: Device): string {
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
                            <Button
                                variant="outline"
                                size="sm"
                                onclick={() => askToRevoke(device)}
                                class="cursor-pointer">
                                Revoke
                            </Button>
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        {/if}
    </Section>
</PageContainer>

<ConfirmDialog
    bind:open={revokeOpen}
    title={revokeTarget?.id === data.currentDeviceId
        ? 'Revoke this computer?'
        : `Revoke "${revokeTarget?.name}"?`}
    description={revokeTarget?.id === data.currentDeviceId
        ? 'Omni for desktop signs out here right away. To use it again, sign in from the app.'
        : 'Omni for desktop signs out on that computer right away. To use it there again, sign in from the app.'}
    confirmLabel="Revoke device"
    destructive
    errorTitle="Couldn't revoke the device"
    onConfirm={revoke} />
