<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import * as Card from '$lib/components/ui/card'
    import { Laptop } from '@lucide/svelte'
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
</script>

<svelte:head>
    <title>Desktop devices - Settings</title>
</svelte:head>

<div class="h-full overflow-y-auto p-6 py-8 pb-24">
    <div class="mx-auto max-w-screen-lg space-y-8">
        <div>
            <h1 class="text-3xl font-bold tracking-tight">Desktop devices</h1>
            <p class="text-muted-foreground mt-2">
                Computers where Omni for desktop is signed in to your account.
            </p>
        </div>

        <Card.Root>
            <Card.Header>
                <Card.Title>Signed-in devices</Card.Title>
                <Card.Description>
                    Revoking a device signs it out right away. To use Omni there again, sign in from
                    the app.
                </Card.Description>
            </Card.Header>
            <Card.Content>
                {#if form?.error}
                    <p class="mb-4 text-sm text-red-500">{form.error}</p>
                {/if}

                {#if data.devices.length === 0}
                    <p class="text-muted-foreground text-sm">No desktop devices are signed in.</p>
                {:else}
                    <ul class="divide-y rounded-md border">
                        {#each data.devices as device (device.id)}
                            <li class="flex items-center gap-4 p-4">
                                <Laptop class="text-muted-foreground h-5 w-5 shrink-0" />
                                <div class="min-w-0 flex-1">
                                    <p class="truncate text-sm font-medium">{device.name}</p>
                                    <p class="text-muted-foreground text-sm">
                                        {platformLabels[device.platform]} · Last seen {lastSeen(
                                            device.lastSeenAt,
                                        )} · Connected {device.createdAt.toLocaleDateString()}
                                    </p>
                                </div>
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
                                        {revokingId === device.id ? 'Revoking...' : 'Revoke'}
                                    </Button>
                                </form>
                            </li>
                        {/each}
                    </ul>
                {/if}
            </Card.Content>
        </Card.Root>
    </div>
</div>
