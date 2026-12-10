<script lang="ts">
    let { data }: { data: { userEmail: string } } = $props()

    const viteMarker: string = import.meta.env.VITE_CONTRACT_EXTENSION_MARKER
</script>

<h1 class="text-2xl font-semibold">Contract Extension</h1>
<p>Signed in as {data.userEmail}</p>
<p>{viteMarker}</p>
