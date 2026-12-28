/**
 * The sidebar's top-left brand: our own contributions to the shell's
 * `sidebar.brand.mark` / `sidebar.brand.name` slots (single, root-scope), so
 * the mark and the name come from the NexusAI server instead of dsh's local
 * build label — the official seam for exactly this, no source changes.
 *
 * Layout parity: the shell owns the surrounding row (`.brandIdentity`, 24px
 * tall, 8px gap; `.brandName` 18px/600). Our markup mirrors the fallback's
 * inner structure one-to-one — a 24px mark, then either a single name span
 * (17px, nowrap) or, when a dsh build string is known, the two-line
 * name-over-version badge the local-build fallback uses (12px title over a
 * 10px-tall badge in the code font).
 */
import { useEffect, useState, type ReactNode } from 'react'
import type { BrandingFace, NexusaiAuthOps } from './face'

/** Copy shown when the server provides no brand at all. */
const DEFAULT_NAME = 'NexusAI DSH'

/** One shared fetch: both slots render from the same payload (and the whole
 * sidebar mounts once, so a module-level cache avoids a second round trip). */
let cached: BrandingFace | undefined
let inFlight: Promise<BrandingFace | undefined> | undefined
/** Mounted readers, so a server change can push a fresh payload into them. */
const reloads = new Set<() => void>()

/**
 * Drop the cached payload and make every mounted reader fetch again.
 *
 * The server address can change while the app runs — the sign-in dialog's
 * 「应用」 switches deployments — and the brand that identifies the app has to
 * follow it. Without this the sidebar keeps the previous deployment's
 * name/logo/version until the app restarts (the dialog refreshes its own copy,
 * so the mismatch reads as "the sidebar stopped updating").
 */
export function invalidateBranding(): void {
  cached = undefined
  inFlight = undefined
  for (const reload of reloads) reload()
}

/** Shared brand payload plus whether the first lookup has settled. */
export interface BrandingState {
  readonly branding: BrandingFace | undefined
  /** False only before the first fetch settles, so slots can avoid a placeholder flash. */
  readonly settled: boolean
}

export function useBrandingState(auth: NexusaiAuthOps | undefined): BrandingState {
  const [state, setState] = useState<BrandingState>(() => ({ branding: cached, settled: cached !== undefined }))
  useEffect(() => {
    if (auth === undefined) return undefined
    let live = true
    const load = (): void => {
      if (cached !== undefined) {
        if (live) setState({ branding: cached, settled: true })
        return
      }
      inFlight ??= auth.getBranding().then(info => {
        cached = info
        return info
      }, () => {
        cached = undefined
        return undefined
      }).finally(() => { inFlight = undefined })
      void inFlight.then(info => {
        if (!live) return
        setState(previous => ({ branding: info ?? previous.branding, settled: true }))
      })
    }
    load()
    reloads.add(load)
    return () => {
      live = false
      reloads.delete(load)
    }
  }, [auth])
  const settled = state.settled || auth === undefined || cached !== undefined
  return { branding: state.branding ?? cached, settled }
}

export function useBranding(auth: NexusaiAuthOps | undefined): BrandingFace | undefined {
  return useBrandingState(auth).branding
}

/** The 24px square mark: the server's square logo, else our own toolbox glyph. */
export function NexusaiBrandMark({ size = 24, auth }: { size?: number; auth?: NexusaiAuthOps }): ReactNode {
  const { branding, settled } = useBrandingState(auth)
  const markUrl = (branding?.markUrl ?? '').trim()
  const [broken, setBroken] = useState(false)
  // Keep the 24px slot while the first lookup is in flight instead of flashing
  // the generic mark before a branded build swaps in its own.
  if (!settled) return <span style={{ display: 'block', width: size, height: size }} aria-hidden="true" />
  if (markUrl !== '' && !broken) {
    return (
      <img
        src={markUrl}
        alt=""
        width={size}
        height={size}
        style={{ width: size, height: size, borderRadius: Math.max(4, Math.round(size / 5)), objectFit: 'cover', display: 'block' }}
        onError={() => { setBroken(true) }}
      />
    )
  }
  return <NexusaiDefaultMark size={size} />
}

/**
 * The default mark: an agent graph — two upper nodes feeding one lower node.
 * Three nodes stand for the workbench's three capability families (专家 ·
 * 技能 · 连接器); nodes are filled so they stay crisp at 24px, the spokes keep
 * dsh's stroke weight and colour.
 */
function NexusaiDefaultMark({ size }: { size: number }): ReactNode {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden focusable="false">
      <path d="M6.89 8.27 10.61 15.73" />
      <path d="M17.11 8.27 13.39 15.73" />
      <circle cx="5.5" cy="5.5" r="2.5" fill="currentColor" stroke="none" />
      <circle cx="18.5" cy="5.5" r="2.5" fill="currentColor" stroke="none" />
      <circle cx="12" cy="18.5" r="2.5" fill="currentColor" stroke="none" />
    </svg>
  )
}

/**
 * Let a brand's taller two-line lockup grow the shell's fixed 24px brand slot.
 * Scoped to the marker rendered only when a customer configures larger sizes,
 * so every other brand keeps the shell's default measurements.
 */
const EXPANDED_BRAND_CSS = `
[class*="_brandName"]:has(.nexusai-sidebar-brand-expanded) { height: auto; line-height: normal; }
[class*="_brandIdentity"]:has(.nexusai-sidebar-brand-expanded) { height: auto; }
`

/** The brand name beside the mark, with the version underneath: the platform's
 * `about.version` when the server answers, else dsh's own build string. */
export function NexusaiBrandName({ auth }: { auth?: NexusaiAuthOps }): ReactNode {
  const { branding, settled } = useBrandingState(auth)
  // First paint before the brand lookup settles: draw nothing rather than the
  // default "NexusAI DSH" placeholder, which otherwise flashes before the
  // packaged customer brand arrives.
  if (!settled) return null
  const name = (branding?.name ?? '').trim() || DEFAULT_NAME
  // The platform's own version first (the one the login dialog shows); dsh's
  // build string is the fallback when the server cannot be reached.
  const version = (branding?.version ?? '').trim() || (branding?.dshVersion ?? '').trim()
  const nameFontSize = branding?.sidebarNameFontSize
  const versionFontSize = branding?.sidebarVersionFontSize
  const lightBadge = branding?.sidebarVersionBadge === 'light'
  const expanded = nameFontSize !== undefined || versionFontSize !== undefined
  if (version === '') {
    return <span style={{ fontSize: nameFontSize === undefined ? 17 : Math.max(17, nameFontSize), letterSpacing: 0, whiteSpace: 'nowrap' }}>{name}</span>
  }
  const titleSize = nameFontSize ?? 12
  const titleLineHeight = nameFontSize === undefined ? 13 : Math.round(nameFontSize * 1.15)
  const badgeFontSize = versionFontSize ?? 6
  const badgeHeight = versionFontSize === undefined ? 10 : Math.max(14, Math.round(versionFontSize * 1.25))
  const badgePadding = versionFontSize === undefined ? '0 3px' : `0 ${Math.max(3, Math.round(versionFontSize * 0.3))}px`
  return (
    <>
      {expanded && <style>{EXPANDED_BRAND_CSS}</style>}
      <span
        className={expanded ? 'nexusai-sidebar-brand-expanded' : undefined}
        style={{ flex: 'none', display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-start', justifyContent: 'center', gap: expanded ? 2 : 1, height: expanded ? 'auto' : 24, whiteSpace: 'nowrap' }}
      >
        <span style={{ fontSize: titleSize, lineHeight: `${titleLineHeight}px`, letterSpacing: 0 }}>{name}</span>
        <span style={{
          flex: 'none',
          display: 'inline-flex',
          alignItems: 'center',
          height: badgeHeight,
          padding: badgePadding,
          borderRadius: 2,
          color: lightBadge ? '#000000' : 'var(--dsw-alias-label-primary-inverted)',
          background: lightBadge ? '#FFFFFF' : 'var(--dsw-alias-label-primary)',
          fontFamily: 'var(--ds-font-family-code)',
          fontSize: badgeFontSize,
          fontWeight: 500,
          lineHeight: `${badgeHeight}px`,
          whiteSpace: 'nowrap',
        }}>{version}</span>
      </span>
    </>
  )
}