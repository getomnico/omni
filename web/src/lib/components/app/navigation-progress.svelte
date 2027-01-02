<script lang="ts">
    import NProgress from 'nprogress'
    import { navigating } from '$app/state'

    // Fast pages load before this, so the bar does not flash for them.
    const DELAY_MS = 150

    NProgress.configure({
        showSpinner: false,
        // The default of one small step every 800ms looks stuck.
        trickleSpeed: 200,
        // SvelteKit already announces the new page to screen readers.
        template: '<div class="bar" aria-hidden="true"></div>',
        barSelector: '.bar',
    })

    // A boolean, so that a click during a slow navigation does not restart the bar.
    let isNavigating = $derived(navigating.to !== null)

    $effect(() => {
        if (!isNavigating) return
        const timer = setTimeout(() => NProgress.start(), DELAY_MS)
        return () => {
            clearTimeout(timer)
            NProgress.done()
        }
    })
</script>

<style>
    /* NProgress adds these elements to the body, outside this component. */
    :global(#nprogress) {
        pointer-events: none;
    }

    :global(#nprogress .bar) {
        position: fixed;
        inset: 0 0 auto;
        z-index: 100;
        height: 0.1875rem;
        background: var(--primary);
    }
</style>
