<script lang="ts">
    import { Button } from '$lib/components/ui/button'

    let { data } = $props()
</script>

<main class="flex min-h-screen items-center justify-center p-8">
    <div class="w-full max-w-sm space-y-4 text-center">
        <h1 class="text-lg font-semibold">Connect an account to Omni</h1>
        <p class="text-muted-foreground text-sm">
            You're about to connect an account to the Omni account of
            <span class="text-foreground font-medium">{data.email}</span>. Continue only if that's
            you.
        </p>
        <form method="POST">
            <Button type="submit" class="w-full cursor-pointer">Continue</Button>
        </form>
    </div>
</main>
