<script lang="ts">
    import UsageReport from '$lib/components/usage/usage-report.svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()
</script>

<svelte:head>
    <title>My Usage - Settings</title>
</svelte:head>

<div class="h-full overflow-y-auto p-6 py-8 pb-24">
    <div class="mx-auto max-w-screen-lg space-y-8">
        <div>
            <h1 class="text-3xl font-bold tracking-tight">My Usage</h1>
            <p class="text-muted-foreground mt-2">
                Tokens used by your chats and agent runs. Only you can see these numbers.
            </p>
        </div>

        <UsageReport summary={data.summary} days={data.days} />
    </div>
</div>
