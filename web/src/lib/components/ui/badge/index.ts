import { tv } from 'tailwind-variants'
import Root from './badge.svelte'

const badgeVariants = tv({
    base: 'inline-flex h-5 shrink-0 items-center gap-1 rounded-sm border border-border px-1.5 text-xs font-medium whitespace-nowrap text-muted-foreground',
})

export {
    Root,
    //
    Root as Badge,
    badgeVariants,
}
