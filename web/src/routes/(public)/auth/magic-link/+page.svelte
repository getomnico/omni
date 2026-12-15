<script>
    import { onMount } from 'svelte'

    let status = 'processing'
    let message = 'Processing your magic link...'

    onMount(() => {
        // This page should redirect automatically via the server load function
        // If we get here, there might be an error
        setTimeout(() => {
            if (status === 'processing') {
                status = 'error'
                message = 'Something went wrong. Please try again.'
            }
        }, 5000)
    })
</script>

<div>
    <div class="w-full space-y-8">
        <div class="text-center">
            <h2 class="text-foreground mt-6 text-3xl font-bold">
                {#if status === 'processing'}
                    Signing you in...
                {:else}
                    Authentication Error
                {/if}
            </h2>
            <p class="text-muted-foreground mt-2 text-sm">
                {message}
            </p>
        </div>

        {#if status === 'processing'}
            <div class="flex justify-center">
                <div class="h-8 w-8 animate-spin rounded-full border-b-2 border-blue-600"></div>
            </div>
        {:else}
            <div class="text-center">
                <a
                    href="/login"
                    class="text-sm text-blue-600 hover:text-blue-500 dark:text-blue-400 dark:hover:text-blue-300">
                    Return to login
                </a>
            </div>
        {/if}
    </div>
</div>
