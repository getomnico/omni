import { describe, expect, it } from 'vitest'
import { buildAdminNav, navPreloadData, toAdminMenu } from './admin-nav'
import type { AdminNavItem, OmniExtension } from './types'

const icon = (() => {}) as any

const core: AdminNavItem[] = [
    { id: 'a', href: '/a', label: 'A', icon },
    { id: 'b', href: '/b', label: 'B', icon },
]

describe('buildAdminNav', () => {
    it('returns core items unchanged when there are no extensions', () => {
        expect(buildAdminNav(core, [])).toEqual(core)
    })

    it('appends extension items sorted by order, with unordered items last', () => {
        const extensions: OmniExtension[] = [
            {
                id: 'x',
                adminNav: [
                    { id: 'late', href: '/late', label: 'Late', icon, order: 20 },
                    { id: 'none', href: '/none', label: 'None', icon },
                ],
            },
            {
                id: 'y',
                adminNav: [{ id: 'early', href: '/early', label: 'Early', icon, order: 5 }],
            },
        ]
        const nav = buildAdminNav(core, extensions)
        expect(nav.map((i) => i.id)).toEqual(['a', 'b', 'early', 'late', 'none'])
    })

    it('replaces a core item in place when an extension item has the same id', () => {
        const extensions: OmniExtension[] = [
            { id: 'x', adminNav: [{ id: 'a', href: '/a-new', label: 'A new', icon }] },
        ]
        const nav = buildAdminNav(core, extensions)
        expect(nav.map((i) => i.id)).toEqual(['a', 'b'])
        expect(nav[0].href).toBe('/a-new')
    })
})

describe('navPreloadData', () => {
    it('turns preloading off for extension items only, including ones that replace core items', () => {
        const extensions: OmniExtension[] = [
            {
                id: 'x',
                adminNav: [
                    { id: 'a', href: '/a-new', label: 'A new', icon },
                    { id: 'c', href: '/c', label: 'C', icon },
                ],
            },
        ]
        const nav = buildAdminNav(core, extensions)
        expect(nav.map((item) => navPreloadData(item, extensions))).toEqual([
            'off',
            undefined,
            'off',
        ])
    })
})

describe('toAdminMenu', () => {
    it('shows child items as tabs of their parent instead of menu entries', () => {
        const menu = toAdminMenu([...core, { id: 'c', href: '/c', label: 'C', icon, parent: 'a' }])
        expect(menu.map((entry) => entry.item.id)).toEqual(['a', 'b'])
        expect(menu[0].tabs.map((tab) => tab.id)).toEqual(['a', 'c'])
        expect(menu[1].tabs).toEqual([])
    })
})
