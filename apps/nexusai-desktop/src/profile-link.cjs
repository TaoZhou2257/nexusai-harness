/**
 * Materialize the user profile against a bundled dsh installation.
 *
 * The installation (the prepared profile tree shipped in the app) stays where
 * it was built. The home receives the small manifests plus links to the
 * packages the profile itself resolves: the NexusAI plugin, the IM bundle, and
 * the OCR bundle (selected profile dependencies, so dsh looks them up from the
 * home, not from the CLI). Core packages still resolve from the installation
 * the CLI is launched from.
 * A previous build linked the whole `node_modules` tree; that link is removed
 * without following it.
 */
const {
  cpSync, existsSync, lstatSync, mkdirSync, readFileSync, readlinkSync, rmSync, rmdirSync, symlinkSync, writeFileSync,
} = require('node:fs')
const { dirname, join, resolve } = require('node:path')
const { refreshProfilePatch } = require('./profile-patch.cjs')
const { refreshProfileManifest } = require('./profile-manifest.cjs')

const LAYOUT = 'plugin-link'
const PLUGIN_SCOPE = '@toby'
const PLUGIN_NAME = 'dsh-plugin-nexusai'
/**
 * Profile dependencies dsh resolves from the home, not from the CLI install.
 * Each entry is the path under `node_modules`, so an unscoped package is one
 * segment and a scoped package is two.
 */
const LINKED_PACKAGES = [
  [PLUGIN_SCOPE, PLUGIN_NAME],
  ['@xmanrui', 'dsh-im'],
  ['dsh-ppocr'],
]

/**
 * Remove a link without ever touching what it points at.
 *
 * `unlink` works for POSIX directory symlinks. `rmdir` detaches a Windows
 * junction. A recursive remove is never used on a link: on Windows it can
 * walk into the target and delete the app's own runtime.
 * @param {string} path
 * @param {(line: string) => void} log
 */
function removeLink(path, log) {
  const entry = lstatSync(path, { throwIfNoEntry: false })
  if (entry === undefined) return
  if (!entry.isSymbolicLink()) {
    rmSync(path, { recursive: true, force: true })
    return
  }
  try {
    rmSync(path, { force: true })
    return
  } catch (error) {
    log(`link remove: unlink failed (${error && error.message ? error.message : String(error)}); trying rmdir`)
  }
  rmdirSync(path)
}

/**
 * @param {string} path
 * @returns {string | undefined}
 */
function readTextIfExists(path) {
  try {
    return readFileSync(path, 'utf8').trim()
  } catch {
    return undefined
  }
}

/**
 * @param {string} path
 * @returns {string[]}
 */
function readDependencyNames(path) {
  try {
    const dependencies = JSON.parse(readFileSync(path, 'utf8')).dependencies
    if (typeof dependencies !== 'object' || dependencies === null || Array.isArray(dependencies)) return []
    return Object.keys(dependencies)
  } catch {
    return []
  }
}

/**
 * @param {object} options
 * @param {string} options.home
 * @param {string} options.profileName
 * @param {string} options.sourceProfile bundled installation profile
 * @param {string} options.appVersion
 * @param {string} options.runtimeVersion
 * @param {(line: string) => void} [options.log]
 * @returns {{ profileDir: string, cli: string }}
 */
function materializeProfile(options) {
  const log = options.log ?? (() => {})
  const source = resolve(options.sourceProfile)
  const sourcePlugin = join(source, 'node_modules', PLUGIN_SCOPE, PLUGIN_NAME)
  const cli = join(source, 'node_modules', '@deepseek-ai', 'dsh', 'lib', 'bin.js')
  if (!existsSync(sourcePlugin)) {
    throw new Error(`bundled runtime is incomplete (missing ${sourcePlugin})`)
  }
  if (!existsSync(cli)) {
    throw new Error(`bundled runtime is incomplete (missing ${cli})`)
  }

  const target = join(options.home, 'profiles', options.profileName)
  const modules = join(target, 'node_modules')
  const pluginLink = join(modules, PLUGIN_SCOPE, PLUGIN_NAME)
  const marker = join(target, '.nexusai-desktop-runtime')
  const expected = `${options.appVersion}+${options.runtimeVersion}+${LAYOUT}`
  mkdirSync(target, { recursive: true })
  // Factory dependency specs win. Packages the user installed stay, and so do
  // their on/off switches. The lockfile is the other half of a pnpm install:
  // replacing it would drop those packages the next time pnpm runs, so it is
  // left alone while the home still depends on one.
  const manifest = join(source, 'package.json')
  const homeManifest = join(target, 'package.json')
  if (existsSync(manifest)) {
    const outcome = refreshProfileManifest({ source: manifest, target: homeManifest, log })
    if (outcome === 'merged' || outcome === 'replaced') log(`profile manifest ${outcome}`)
  }
  const workspace = join(source, 'pnpm-workspace.yaml')
  if (existsSync(workspace)) cpSync(workspace, join(target, 'pnpm-workspace.yaml'), { force: true })
  const lockFrom = join(source, 'pnpm-lock.yaml')
  const lockTo = join(target, 'pnpm-lock.yaml')
  if (existsSync(lockFrom)) {
    const factoryDeps = readDependencyNames(manifest)
    const homeDeps = readDependencyNames(homeManifest)
    const extras = homeDeps.filter(name => !factoryDeps.includes(name))
    if (extras.length === 0 || !existsSync(lockTo)) {
      cpSync(lockFrom, lockTo, { force: true })
    } else {
      log(`pnpm lock kept; user packages: ${extras.join(', ')}`)
    }
  }
  // The patch also holds what the user saved in settings, so it is merged, not copied.
  const patch = join(source, 'cordis.patch.yml')
  if (existsSync(patch)) {
    const outcome = refreshProfilePatch({ source: patch, target: join(target, 'cordis.patch.yml'), log })
    if (outcome !== 'kept') log(`profile patch ${outcome}`)
  }

  const installed = readTextIfExists(marker)
  const entry = lstatSync(modules, { throwIfNoEntry: false })
  if (entry?.isSymbolicLink() === true) {
    log(`runtime link needs rebuilding (whole node_modules link, marker ${installed ?? 'none'})`)
    removeLink(modules, log)
  } else if (entry !== undefined && !entry.isDirectory()) {
    throw new Error(`${modules} exists and is not a directory this app can use. Move it, then reopen.`)
  } else if (entry?.isDirectory() === true && (installed === undefined || !installed.endsWith(`+${LAYOUT}`))) {
    throw new Error(
      `cannot replace the runtime at ${modules}: it was not created by this app. Move that directory, then reopen.`,
    )
  }

  for (const segments of LINKED_PACKAGES) {
    const from = join(source, 'node_modules', ...segments)
    const to = join(modules, ...segments)
    if (!existsSync(from)) throw new Error(`bundled runtime is incomplete (missing ${from})`)
    mkdirSync(dirname(to), { recursive: true })
    const linkEntry = lstatSync(to, { throwIfNoEntry: false })
    const linkOk = linkEntry?.isSymbolicLink() === true && existsSync(to) && readlinkSync(to) === from
    if (installed !== expected || !linkOk) {
      if (linkEntry !== undefined) removeLink(to, log)
      symlinkSync(from, to, process.platform === 'win32' ? 'junction' : 'dir')
      log(`plugin link ${to} → ${from}`)
    }
    if (!existsSync(to)) throw new Error(`plugin link is broken: ${to} → ${from}. Delete that path and reopen.`)
  }
  writeFileSync(marker, `${expected}\n`, 'utf8')
  return { profileDir: target, cli }
}

module.exports = { materializeProfile, removeLink, LAYOUT }
