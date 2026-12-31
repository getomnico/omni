# Omni interactive components

Use this skill for a custom component that `render_widget`'s built-in elements (metrics, charts, tables, forms and so on) can't express. Try the built-in elements first.

## Build workflow

1. Create `components/App.svelte` with `write_file` (use `edit_file` for revisions).
2. Use only the fixed SDK imports below. The compiler rejects other packages; do not create Vite config, package files, or install dependencies.
3. Call `render_widget(component_path="components/App.svelte", title="...", height=...)`. It compiles the component and shows it inline in the chat. If the build fails, fix the source and call it again.

The output is a single offline HTML file. Do not use fetch, external URLs, remote fonts, CDN scripts, or server-side code. Browser APIs and local component state are available. Keep components focused; for a large document or dashboard, write an HTML file and open it with `present_artifact` instead.

## SDK imports

```svelte
<script lang="ts">
  import { Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Input } from '@omni/ui'
  import { LineChart, AreaChart, BarChart } from '@omni/charts'
</script>
```

`@omni/ui` provides shadcn-style Button, Card, Input, Badge, Separator, and `cn`. Buttons must use the `cursor-pointer` class when adding custom classes. `@omni/charts` re-exports LayerChart primitives. Chart data is ordinary arrays; keep data local to the component.

## Chart example

```svelte
<script lang="ts">
  import { Card, CardContent, CardHeader, CardTitle } from '@omni/ui'
  import { LineChart } from '@omni/charts'

  type Point = { month: string; revenue: number }
  let points: Point[] = [
    { month: 'Jan', revenue: 120 },
    { month: 'Feb', revenue: 165 },
    { month: 'Mar', revenue: 210 },
    { month: 'Apr', revenue: 248 },
  ]
</script>

<Card class="mx-auto max-w-2xl">
  <CardHeader><CardTitle>Revenue trend</CardTitle></CardHeader>
  <CardContent>
    <div class="h-64">
      <LineChart
        data={points}
        series={[{ key: 'revenue', label: 'Revenue', value: (point) => point.revenue, color: 'var(--color-primary)' }]}
        x={(point) => point.month}
      />
    </div>
  </CardContent>
</Card>
```

## Calculator example

```svelte
<script lang="ts">
  import { Button, Card, CardContent, CardHeader, CardTitle, Input } from '@omni/ui'

  let units = $state(1000)
  let price = $state(25)
  let total = $derived(units * price)
</script>

<Card class="mx-auto max-w-md">
  <CardHeader><CardTitle>Revenue projection</CardTitle></CardHeader>
  <CardContent class="space-y-4">
    <label class="block space-y-1 text-sm">Units <Input type="number" bind:value={units} min="0" /></label>
    <label class="block space-y-1 text-sm">Price <Input type="number" bind:value={price} min="0" step="0.01" /></label>
    <p class="text-2xl font-semibold">${total.toLocaleString()}</p>
    <Button class="cursor-pointer" onclick={() => (units += 100)}>Add 100 units</Button>
  </CardContent>
</Card>
```
