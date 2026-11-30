/**
 * Built-in plugin cards whose detail page must not open.
 *
 * The card and its switch live in dsh's plugin manager. That page has no slot
 * for "this bundle cannot be opened", so the lock is applied in the DOM for
 * as long as this client plugin is mounted. A click or Enter/Space on the
 * card is swallowed, except the switch of a bundle that may still be toggled.
 * A detail page that does open is sent back.
 */

/** Cards that must not open a detail page. */
const NO_DETAIL = ['dsh-ppocr', '@xmanrui/dsh-im'] as const

/** Cards whose switch is locked on as well. dsh-im is not in this list. */
const NO_TOGGLE = ['dsh-ppocr'] as const

const STYLE_ID = 'nexusai-sealed-plugins'

/**
 * @param name - package name as the card's `data-plugin-package` value.
 * @returns the selector for that card.
 */
function cardSelector(name: string): string {
  return `[data-plugin-package="${CSS.escape(name)}"]`
}

/**
 * @param name - package name as the detail's `data-plugin-detail` value.
 * @returns the selector for that page.
 */
function detailSelector(name: string): string {
  return `[data-plugin-detail="${CSS.escape(name)}"]`
}

/**
 * @param name - package name.
 * @returns whether its switch stays usable.
 */
function toggleAllowed(name: string): boolean {
  return (NO_TOGGLE as readonly string[]).includes(name) === false
}

/**
 * @param target - event target.
 * @returns the sealed card under the event, when the event is not on a switch that may still move.
 */
function sealedCardOf(target: EventTarget | null): Element | null {
  if (!(target instanceof Element)) return null
  const card = target.closest('[data-plugin-package]')
  if (card === null) return null
  const name = card.getAttribute('data-plugin-package')
  if (name === null || (NO_DETAIL as readonly string[]).includes(name) === false) return null
  if (toggleAllowed(name) && target.closest('[role="switch"]') !== null) return null
  return card
}

/** Keep locked switches off, drop the title out of tab order, and leave a sealed detail page. */
function enforceSealedPlugins(): void {
  for (const name of NO_DETAIL) {
    const card = document.querySelector(cardSelector(name))
    if (card !== null) {
      for (const node of card.querySelectorAll('button')) {
        if (!(node instanceof HTMLButtonElement)) continue
        const isSwitch = node.getAttribute('role') === 'switch'
        if (isSwitch && toggleAllowed(name)) continue
        if (node.tabIndex !== -1) node.tabIndex = -1
        if (isSwitch && !node.disabled) node.disabled = true
      }
    }
    const detail = document.querySelector(detailSelector(name))
    if (!(detail instanceof HTMLElement) || detail.dataset.nexusaiClosing === '1') continue
    const back = detail.querySelector('button')
    if (!(back instanceof HTMLButtonElement)) continue
    detail.dataset.nexusaiClosing = '1'
    back.click()
  }
}

/**
 * Install the seal. Safe to call once the document exists.
 * @returns the disposer.
 */
export function installSealedPluginCards(): () => void {
  if (document.body === null) {
    let inner = (): void => {}
    const start = (): void => { inner = mountSealedPluginCards() }
    document.addEventListener('DOMContentLoaded', start, { once: true })
    return () => {
      document.removeEventListener('DOMContentLoaded', start)
      inner()
    }
  }
  return mountSealedPluginCards()
}

/**
 * Install the seal once `document.body` exists.
 * @returns the disposer.
 */
function mountSealedPluginCards(): () => void {
  let style = document.getElementById(STYLE_ID)
  if (style === null) {
    style = document.createElement('style')
    style.id = STYLE_ID
    const rules = NO_DETAIL.map(name => {
      const card = cardSelector(name)
      const title = toggleAllowed(name) ? `${card} button:not([role="switch"])` : `${card} button`
      return [
        `${title} { pointer-events: none !important; cursor: default !important; }`,
        `${card}:hover { background: transparent !important; }`,
      ].join('\n')
    }).join('\n')
    style.textContent = rules
    document.head.append(style)
  }

  const stopCardActivation = (event: Event): void => {
    if (sealedCardOf(event.target) === null) return
    event.preventDefault()
    event.stopPropagation()
  }
  const stopCardKey = (event: KeyboardEvent): void => {
    if (event.key !== 'Enter' && event.key !== ' ') return
    stopCardActivation(event)
  }
  document.addEventListener('click', stopCardActivation, true)
  document.addEventListener('keydown', stopCardKey, true)
  enforceSealedPlugins()
  const observer = new MutationObserver(() => { enforceSealedPlugins() })
  observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled', 'tabindex'] })
  return () => {
    observer.disconnect()
    document.removeEventListener('click', stopCardActivation, true)
    document.removeEventListener('keydown', stopCardKey, true)
    style?.remove()
  }
}
