<script lang="ts">
    let { title, description }: { title: string; description: string } = $props()
</script>

<h1 class="text-2xl font-semibold tracking-tight">{title}</h1>
<p class="text-muted-foreground mt-2 text-base">{description}</p>
