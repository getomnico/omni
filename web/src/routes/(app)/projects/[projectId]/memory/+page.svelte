<script lang="ts">
    import { resolve } from '$app/paths'
    import { PageContainer, PageHeader } from '$lib/components/app'
    import MemoryManager from '$lib/components/memory/memory-manager.svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()
</script>

<svelte:head><title>Memory - {data.project.name} - Omni</title></svelte:head>

<PageContainer width="narrow">
    <PageHeader
        title="Project memory"
        description="What Omni remembers in this project's chats."
        backHref={resolve(`/projects/${data.project.id}`)}
        backLabel={data.project.name} />

    <MemoryManager
        data={data.memory}
        projects={[data.project]}
        projectId={data.project.id}
        timezone={data.timezone} />
</PageContainer>
