// Native Node coverage preserves the TypeScript source lines. Resolve the
// extensionless relative imports that the harness normally bundles with tsx.
import { registerHooks } from 'node:module'
import { extname } from 'node:path'

registerHooks({
  resolve(specifier, context, nextResolve) {
    const relative = specifier.startsWith('./') || specifier.startsWith('../')
    return nextResolve(relative && !extname(specifier) ? specifier + '.ts' : specifier, context)
  },
})
