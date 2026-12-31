<script lang="ts">
    import { onMount } from 'svelte'
    import type { PDFPageProxy, RenderTask } from 'pdfjs-dist'

    type Props = {
        page: PDFPageProxy
        // CSS pixel width the page is displayed at.
        width: number
    }

    let { page, width }: Props = $props()

    let host = $state<HTMLDivElement | null>(null)
    let canvas = $state<HTMLCanvasElement | null>(null)
    let visible = $state(false)

    let baseViewport = $derived(page.getViewport({ scale: 1 }))
    let height = $derived(Math.round((width * baseViewport.height) / baseViewport.width))

    onMount(() => {
        if (!host) return
        const observer = new IntersectionObserver(([entry]) => (visible = entry.isIntersecting), {
            rootMargin: '600px 0px',
        })
        observer.observe(host)
        return () => observer.disconnect()
    })

    $effect(() => {
        if (!visible || !canvas) return
        const ratio = window.devicePixelRatio || 1
        const viewport = page.getViewport({ scale: (width / baseViewport.width) * ratio })
        canvas.width = Math.floor(viewport.width)
        canvas.height = Math.floor(viewport.height)
        const task: RenderTask = page.render({ canvas, viewport })
        task.promise.catch((err: unknown) => {
            if (err instanceof Error && err.name === 'RenderingCancelledException') return
            console.error('PDF page render failed', err)
        })
        return () => task.cancel()
    })
</script>

<div
    bind:this={host}
    class="mx-auto shrink-0 overflow-hidden rounded-sm bg-white shadow-md"
    style:width={`${width}px`}
    style:height={`${height}px`}>
    {#if visible}
        <canvas bind:this={canvas} class="block h-full w-full"></canvas>
    {/if}
</div>
