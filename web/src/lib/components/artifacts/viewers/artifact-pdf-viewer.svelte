<script lang="ts">
    import type { ArtifactData } from '$lib/utils/artifacts'
    import PdfViewer from '../pdf/pdf-viewer.svelte'

    type Props = {
        artifact: ArtifactData
    }

    let { artifact }: Props = $props()
</script>

<PdfViewer {artifact} source={artifact.url} />
