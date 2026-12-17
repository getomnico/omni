<script lang="ts">
    import { page } from '$app/state'
    import { ErrorPage } from '$lib/components/app'
</script>

<svelte:head>
    <title>{page.status === 404 ? 'Page not found' : 'Error'} - Omni</title>
</svelte:head>

<div class="bg-background grid min-h-svh place-items-center p-6">
    <ErrorPage status={page.status} />
</div>
