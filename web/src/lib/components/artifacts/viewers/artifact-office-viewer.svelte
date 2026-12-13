<script lang="ts">
    import { onMount } from 'svelte'
    import type { ArtifactData } from '$lib/utils/artifacts'
    import { pdfPreviewUrl } from '$lib/utils/artifacts'
    import ArtifactDocxViewer from './artifact-docx-viewer.svelte'
    import ArtifactXlsxViewer from './artifact-xlsx-viewer.svelte'
    import ArtifactGenericViewer from './artifact-generic-viewer.svelte'
    import ArtifactViewerFeedback from '../artifact-viewer-feedback.svelte'
    import PdfViewer from '../pdf/pdf-viewer.svelte'

    type Props = {
        artifact: ArtifactData
        kind: 'docx' | 'xlsx' | 'pptx'
    }

    let { artifact, kind }: Props = $props()

    type Rendition = { state: 'loading' } | { state: 'pdf'; data: Uint8Array } | { state: 'failed' }
    let rendition = $state<Rendition>({ state: 'loading' })

    // The sandbox converts the file to PDF with LibreOffice. When that is not
    // available the in-browser converters take over (docx, xlsx).
    onMount(async () => {
        try {
            const response = await fetch(pdfPreviewUrl(artifact.url))
            if (!response.ok) throw new Error(`HTTP ${response.status}`)
            rendition = { state: 'pdf', data: new Uint8Array(await response.arrayBuffer()) }
        } catch {
            rendition = { state: 'failed' }
        }
    })
</script>

{#if rendition.state === 'pdf'}
    <PdfViewer {artifact} source={rendition.data} />
{:else if rendition.state === 'loading'}
    <ArtifactViewerFeedback state="loading" message="Preparing preview…" />
{:else if kind === 'docx'}
    <ArtifactDocxViewer {artifact} />
{:else if kind === 'xlsx'}
    <ArtifactXlsxViewer {artifact} />
{:else}
    <ArtifactGenericViewer {artifact} />
{/if}
