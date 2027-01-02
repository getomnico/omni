<script lang="ts">
    import { InlineAlert } from '$lib/components/app'
    import type { AtlassianReaders } from '$lib/server/db/sources'

    let { readers }: { readers: AtlassianReaders | null } = $props()

    const fix = $derived(
        readers?.organization_key_refused
            ? 'Atlassian no longer accepts the organization API key. Remove the Confluence and Jira sources, then add Atlassian again with a new key.'
            : "They can't find some content. Remove the Confluence and Jira sources, then add Atlassian again with an organization API key.",
    )
</script>

{#if readers && readers.hidden_emails > 0}
    <InlineAlert
        tone="warning"
        title="{readers.hidden_emails} of {readers.total} users can't be matched because Atlassian hides their email"
        description={fix} />
{:else if readers?.organization_key_refused}
    <InlineAlert
        tone="warning"
        title="Atlassian no longer accepts the organization API key"
        description="Users who hide their email can't find some content. Remove the Confluence and Jira sources, then add Atlassian again with a new key." />
{/if}
