import { DropdownMenu as DropdownMenuPrimitive } from 'bits-ui'
import Content from './dropdown-menu-content.svelte'
import Item from './dropdown-menu-item.svelte'
import Separator from './dropdown-menu-separator.svelte'
import Label from './dropdown-menu-label.svelte'
import Shortcut from './dropdown-menu-shortcut.svelte'

const Root = DropdownMenuPrimitive.Root
const Trigger = DropdownMenuPrimitive.Trigger
const Portal = DropdownMenuPrimitive.Portal

export {
    Root,
    Trigger,
    Portal,
    Content,
    Item,
    Separator,
    Label,
    Shortcut,
    //
    Root as DropdownMenu,
    Trigger as DropdownMenuTrigger,
    Portal as DropdownMenuPortal,
    Content as DropdownMenuContent,
    Item as DropdownMenuItem,
    Separator as DropdownMenuSeparator,
}
