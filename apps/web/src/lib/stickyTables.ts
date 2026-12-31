// Keeps table column headings visible while scrolling.
// A table that fits its width lets its heading stick to the top of the page.
// A table wider than its space scrolls inside its own box, with the heading stuck to the top of that box.

const WRAP = '.uat-table-wrap, .dash-table-wrap'

function fit(wrap: HTMLElement) {
  const table = wrap.querySelector('table')
  if (!table) return
  const style = getComputedStyle(wrap)
  const room = wrap.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
  wrap.classList.toggle('table-scrolls', table.scrollWidth > room + 1)
}

export function watchStickyTables() {
  const seen = new Set<HTMLElement>()
  const resize = new ResizeObserver(entries => {
    for (const entry of entries) {
      const target = entry.target as HTMLElement
      const wrap = target.matches(WRAP) ? target : target.closest<HTMLElement>(WRAP)
      if (wrap) fit(wrap)
    }
  })
  const scan = () => {
    for (const wrap of seen) {
      if (wrap.isConnected) continue
      seen.delete(wrap)
      resize.unobserve(wrap)
      const table = wrap.querySelector('table')
      if (table) resize.unobserve(table)
    }
    document.querySelectorAll<HTMLElement>(WRAP).forEach(wrap => {
      if (seen.has(wrap)) return
      seen.add(wrap)
      resize.observe(wrap)
      const table = wrap.querySelector('table')
      if (table) resize.observe(table)
      fit(wrap)
    })
  }
  new MutationObserver(scan).observe(document.body, { childList: true, subtree: true })
  scan()
}
