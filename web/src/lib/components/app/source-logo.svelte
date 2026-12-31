<script lang="ts">
    import { darkLogoVariant } from '$lib/utils/logo-variants'
    import { cn } from '$lib/utils'

    type LogoSize = 3 | 4 | 5 | 6

    interface Props {
        src: string
        /** Empty for a decorative logo next to the name it stands for. */
        alt?: string
        size?: LogoSize
        class?: string
    }

    let { src, alt = '', size = 5, class: className }: Props = $props()

    const sizeClasses: Record<LogoSize, string> = {
        3: 'size-3',
        4: 'size-4',
        5: 'size-5',
        6: 'size-6',
    }

    const darkSrc = $derived(darkLogoVariant(src))
</script>

{#if darkSrc}
    <img
        {src}
        {alt}
        class={cn('omni-logo-light shrink-0 object-contain', sizeClasses[size], className)} />
    <img
        src={darkSrc}
        {alt}
        class={cn('omni-logo-dark shrink-0 object-contain', sizeClasses[size], className)} />
{:else}
    <img {src} {alt} class={cn('shrink-0 object-contain', sizeClasses[size], className)} />
{/if}
