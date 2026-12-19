// Fails the build if a sticker print template can spill onto a second page.
//
// Every sticker print opens a new window with its own <style> block that has an
// @page rule. Two things have caused blank extra pages/labels on the shop-floor
// tablets (Android print to the PM4x label printer):
//   1. html/body sized to the window (height:100% / min-height:100vh). Android
//      measures vh from the tablet screen, not the label, so the page grows to
//      2+ labels. min-height also beats max-height, so a 75mm cap doesn't help.
//   2. A copy of an old template without the print-guard line.
// This check runs before `vite build` so neither can ship again.
//
// Run by hand: node scripts/check-sticker-print.mjs
import fs from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src')
const GUARD = /html,\s*body\s*\{\s*height:\s*auto\s*!important;\s*min-height:\s*0\s*!important;?\s*\}/
const BAD = [
  [/\b100vh\b/, 'uses 100vh (Android measures vh from the screen, not the label)'],
  [/html\s*,\s*body\s*\{[^}]*\bheight\s*:\s*100%/, 'sizes html/body to height:100%'],
  [/(^|[\s;{])body\s*\{[^}]*\bmin-height\s*:\s*100%/, 'sizes body to min-height:100%'],
]

function walk(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) walk(p, out)
    else if (/\.(vue|js|ts)$/.test(e.name)) out.push(p)
  }
  return out
}

const problems = []
let checked = 0
for (const file of walk(root)) {
  const src = fs.readFileSync(file, 'utf8')
  // Only <style> blocks that live inside JS strings and define a printed page.
  for (const m of src.matchAll(/<style>([\s\S]*?)<\/style>/g)) {
    const css = m[1].replace(/\/\*[\s\S]*?\*\//g, '')  // ignore CSS comments
    if (!css.includes('@page')) continue
    checked++
    const line = src.slice(0, m.index).split('\n').length
    const where = `${path.relative(path.dirname(root), file)}:${line}`
    for (const [re, why] of BAD) if (re.test(css)) problems.push(`${where}  ${why}`)
    const printBlock = css.slice(css.indexOf('@media print'))
    if (!css.includes('@media print') || !GUARD.test(printBlock)) {
      problems.push(`${where}  missing print-guard inside @media print:\n      html, body { height:auto !important; min-height:0 !important; }`)
    }
  }
}

if (problems.length) {
  console.error(`\n✗ Sticker print check failed. These can print a blank extra page/label:\n`)
  for (const p of problems) console.error('  ' + p)
  console.error(`\nCopy the sticker <style> from src/pages/rolls/RollsPage.vue (stickerWindowHtml) instead.\n`)
  process.exit(1)
}
console.log(`✓ Sticker print check: ${checked} print template(s) OK`)
