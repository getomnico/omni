<script lang="ts">
    import { onMount } from 'svelte'
    import { Minus, Plus } from '@lucide/svelte'
    import type { PDFDocumentLoadingTask, PDFDocumentProxy, PDFPageProxy } from 'pdfjs-dist'
    import ArtifactViewerFeedback from '../artifact-viewer-feedback.svelte'
    import type { ArtifactData } from '$lib/utils/artifacts'
    import PdfPage from './pdf-page.svelte'

    type Props = {
        artifact: ArtifactData
        source: string | Uint8Array
        loadingMessage?: string
    }

    let { artifact, source, loadingMessage }: Props = $props()

    const MIN_ZOOM = 0.5
    const MAX_ZOOM = 3
    const ZOOM_STEP = 0.25
    const PAGE_PADDING = 32

    let pdf = $state<PDFDocumentProxy | null>(null)
    let pages = $state<PDFPageProxy[]>([])
    let error = $state<string | null>(null)
    let zoom = $state(1)
    let scroller = $state<HTMLDivElement | null>(null)
    let containerWidth = $state(0)
    let currentPage = $state(1)

    let pageWidth = $derived(Math.max(120, (containerWidth - PAGE_PADDING) * zoom))

    onMount(() => {
        let destroyed = false
        let task: PDFDocumentLoadingTask | null = null
        void (async () => {
            try {
                const pdfjs = await import('pdfjs-dist')
                const workerUrl = (await import('pdfjs-dist/build/pdf.worker.min.mjs?url')).default
                pdfjs.GlobalWorkerOptions.workerSrc = workerUrl
                const loadingTask = pdfjs.getDocument(
                    typeof source === 'string' ? { url: source } : { data: source },
                )
                task = loadingTask
                const doc = await loadingTask.promise
                if (destroyed) {
                    return
                }
                const loadedPages = await Promise.all(
                    Array.from({ length: doc.numPages }, (_, index) => doc.getPage(index + 1)),
                )
                if (destroyed) return
                pdf = doc
                pages = loadedPages
            } catch (err) {
                error = err instanceof Error ? err.message : 'Could not load the document.'
            }
        })()
        return () => {
            destroyed = true
            void task?.destroy()
        }
    })

    function updateCurrentPage() {
        if (!scroller) return
        const middle = scroller.scrollTop + scroller.clientHeight / 2
        const children = Array.from(scroller.querySelectorAll<HTMLElement>('[data-page]'))
        let index = 0
        for (const [i, child] of children.entries()) {
            if (child.offsetTop <= middle) index = i
        }
        currentPage = index + 1
    }

    function changeZoom(delta: number) {
        zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round((zoom + delta) * 100) / 100))
    }
</script>

{#if error}
    <ArtifactViewerFeedback state="error" message={error} {artifact} />
{:else if !pdf}
    <ArtifactViewerFeedback state="loading" message={loadingMessage ?? 'Loading document…'} />
{:else}
    <div class="relative flex h-full flex-col">
        <div
            bind:this={scroller}
            bind:clientWidth={containerWidth}
            onscroll={updateCurrentPage}
            class="bg-muted/60 flex min-h-0 flex-1 flex-col gap-3 overflow-auto py-4">
            {#each pages as page, index (index)}
                <div data-page class="mx-auto">
                    <PdfPage {page} width={pageWidth} />
                </div>
            {/each}
        </div>
        <div
            class="bg-background/90 absolute bottom-4 left-1/2 flex -translate-x-1/2 items-center gap-1 rounded-full border px-2 py-1 text-xs shadow-md backdrop-blur">
            <span class="text-muted-foreground px-2 tabular-nums">
                {currentPage} / {pdf.numPages}
            </span>
            <span class="bg-border h-4 w-px"></span>
            <button
                type="button"
                aria-label="Zoom out"
                disabled={zoom <= MIN_ZOOM}
                class="hover:bg-muted cursor-pointer rounded-full p-1.5 disabled:opacity-40"
                onclick={() => changeZoom(-ZOOM_STEP)}>
                <Minus class="h-3.5 w-3.5" />
            </button>
            <button
                type="button"
                aria-label="Reset zoom"
                class="hover:bg-muted cursor-pointer rounded-full px-2 py-1 tabular-nums"
                onclick={() => (zoom = 1)}>
                {Math.round(zoom * 100)}%
            </button>
            <button
                type="button"
                aria-label="Zoom in"
                disabled={zoom >= MAX_ZOOM}
                class="hover:bg-muted cursor-pointer rounded-full p-1.5 disabled:opacity-40"
                onclick={() => changeZoom(ZOOM_STEP)}>
                <Plus class="h-3.5 w-3.5" />
            </button>
        </div>
    </div>
{/if}
