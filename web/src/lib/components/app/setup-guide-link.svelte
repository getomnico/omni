<script lang="ts">
    /** The connector's page in the docs, such as "slack". */
    let { page }: { page: string } = $props()
</script>

<!-- eslint-disable svelte/no-navigation-without-resolve -- external URL -->
<a
    href={`https://docs.getomni.co/connectors/${page}`}
    target="_blank"
    rel="noopener noreferrer"
    class="text-link block w-fit text-sm hover:underline">Setup guide</a>
