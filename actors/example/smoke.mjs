// Optional execution check for the CleverLang direct WebAssembly backend.
import { readFileSync } from 'node:fs'

const module = new WebAssembly.Module(readFileSync(process.argv[2]))
const env = new Proxy({}, {
  get: (_, name) => () => { throw new Error(`unexpected host call ${name}`) }
})
const { exports } = new WebAssembly.Instance(module, { env })
if (exports.exchange() !== 1) throw new Error('actor exchange failed')
console.log('Actor exchange passed without host calls')
