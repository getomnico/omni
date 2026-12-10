import type { AdminNavItem, OmniExtension } from './types'

/**
 * Combines core nav items with extension items. Extension items are appended
 * in `order`; one whose id matches a core item replaces it in place.
 */
export function buildAdminNav<T extends AdminNavItem>(
    coreItems: T[],
    extensions: OmniExtension[],
): AdminNavItem[] {
    const result: AdminNavItem[] = [...coreItems]
    const added = extensions
        .flatMap((ext) => ext.adminNav ?? [])
        .map((item, index) => ({ item, index }))
        .sort(
            (a, b) =>
                (a.item.order ?? Number.MAX_SAFE_INTEGER) -
                    (b.item.order ?? Number.MAX_SAFE_INTEGER) || a.index - b.index,
        )
    for (const { item } of added) {
        const existing = result.findIndex((i) => i.id === item.id)
        if (existing >= 0) {
            result[existing] = item
        } else {
            result.push(item)
        }
    }
    return result
}

export interface AdminNavEntry {
    item: AdminNavItem
    /** The item's own page first, then its children. Empty when it has no children. */
    tabs: AdminNavItem[]
}

/** Turns the flat nav list into menu entries, with child items as tabs of their parent. */
export function toAdminMenu(items: AdminNavItem[]): AdminNavEntry[] {
    return items
        .filter((item) => !item.parent)
        .map((item) => {
            const children = items.filter((child) => child.parent === item.id)
            return { item, tabs: children.length ? [item, ...children] : [] }
        })
}

export function isWithin(pathname: string, item: AdminNavItem): boolean {
    return pathname === item.href || pathname.startsWith(`${item.href}/`)
}
