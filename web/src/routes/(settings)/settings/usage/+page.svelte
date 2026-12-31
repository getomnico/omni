<script lang="ts">
    import UsageReport from '$lib/components/usage/usage-report.svelte'
    import { PageContainer, PageHeader } from '$lib/components/app'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()
</script>

<svelte:head>
    <title>Usage - Settings - Omni</title>
</svelte:head>

<PageContainer>
    <PageHeader
        title="Usage"
        description="Tokens used by your chats and agent runs. Only you can see these numbers." />

    <UsageReport summary={data.summary} days={data.days} />
</PageContainer>
