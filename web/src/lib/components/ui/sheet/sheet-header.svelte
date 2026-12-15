<script lang="ts">
	import type { HTMLAttributes } from "svelte/elements";
	import { cn, type WithElementRef } from "$lib/utils.js";

	let {
		ref = $bindable(null),
		class: className,
		children,
		...restProps
	}: WithElementRef<HTMLAttributes<HTMLDivElement>> = $props();
</script>

<div
	bind:this={ref}
	data-slot="sheet-header"
	class={cn("flex min-h-14 shrink-0 flex-col justify-center gap-1 border-b py-3 pr-14 pl-6", className)}
	{...restProps}
>
	{@render children?.()}
</div>
