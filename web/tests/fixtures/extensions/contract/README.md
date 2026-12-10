# Contract test extension

This extension uses every extension point core offers. CI copies it into a scratch copy of `web/` and type-checks and builds it there (see `web/scripts/check-extension-contract.sh`), so a change to an extension type that would break a downstream extension fails CI.

It is never copied into `web/src/`, so it is not part of the normal build or the published image.

- `extension/` goes to `src/extensions/contract/`
- `routes/` is merged into `src/routes/`
- `vite.extensions.ts` goes to `web/vite.extensions.ts`

When you add an extension point, use it here too.
