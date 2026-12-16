/**
 * Adapt electron-builder's NSIS templates to replace the application directory
 * as a unit, following the scheme DSH's own desktop package uses.
 *
 * Background: on an update electron-builder runs the old uninstaller with
 * `--updated`, which renames every file of the old installation into
 * `%TEMP%\nsXXXX.tmp\old-install`. The bundled profile has paths close to (or
 * beyond) MAX_PATH, so one of those renames fails, the uninstaller aborts, and
 * the new installer reports "Failed to uninstall old application files". The
 * stock uninstaller has the same problem for a manual uninstall because its
 * `RMDir /r` cannot remove long paths either.
 *
 * The patch is installed on NsisTarget.prototype before electron-builder
 * compiles the scripts. It rewrites the generated templates, not the installed
 * electron-builder package:
 *   - a same-directory update skips the old uninstaller entirely;
 *   - the payload is staged in `<INSTDIR>.new-<guid>` and promoted with
 *     MoveFileExW (top-level directory renames, never per-file renames);
 *   - old trees are deleted with the `\\?\` long-path prefix;
 *   - every Quit path cleans the staged directory and restores the old one.
 *
 * Template text is matched exactly so an electron-builder update fails loudly
 * instead of silently dropping the fix.
 */
const { copyFile, mkdir, readFile, writeFile } = require('node:fs/promises')
const { dirname, join } = require('node:path')

const PATCHED = Symbol.for('@toby/nexusai-desktop/directory-installer')

function replaceOnce(source, before, after) {
  if (source.split(before).length !== 2) {
    throw new Error(`electron-builder NSIS template changed; cannot apply the directory installer:\n${before}`)
  }
  return source.replace(before, after)
}

/**
 * Replace the payload install and old-uninstaller steps of installSection.nsh.
 * @param {string} source - electron-builder's installSection.nsh
 * @returns {string} Section that stages and promotes complete directories
 */
function directoryInstallSection(source) {
  let result = source.replaceAll('\r\n', '\n')
  result = replaceOnce(result, '!include installer.nsh', `!include installer.nsh
!macroundef extractUsing7za
!macro extractUsing7za FILE
  !insertmacro dshExtractPayload "\${FILE}"
!macroend
!macroundef uninstallOldVersion
!macro uninstallOldVersion ROOT_KEY
  !insertmacro readReg $R4 "\${ROOT_KEY}" "\${INSTALL_REGISTRY_KEY}" InstallLocation
  \${If} $R4 == $INSTDIR
    StrCpy $R0 0
    ClearErrors
  \${Else}
    Push "\${ROOT_KEY}"
    Call uninstallOldVersion
  \${EndIf}
!macroend`)
  result = replaceOnce(result, '!insertmacro setLinkVars', `!insertmacro setLinkVars
!insertmacro dshStageApplication`)
  result = replaceOnce(result, '!insertmacro installApplicationFiles', 'Call dshPromoteDirectories\nIfErrors 0 +3\n  SetErrorLevel 2\n  Quit')
  result = replaceOnce(result, '!ifdef UNINSTALLER_ICON\n  File /oname=uninstallerIcon.ico "${UNINSTALLER_ICON}"\n!endif\n', '')
  return result
}

/**
 * Make installer-only helper Quit paths clean the staged directory.
 * @param {string} source - electron-builder helper .nsh
 * @returns {string} Helper with cleanup before each top-level Quit
 */
function directoryInstallerExits(source) {
  return source.replaceAll(/^(\s*)Quit\s*$/gm, '$1!ifndef BUILD_UNINSTALLER\n$1Call dshCleanupDirectories\n$1!endif\n$1Quit')
}

/**
 * Keep registration and data removal, but make manual uninstall long-path safe.
 * @param {string} source - electron-builder's uninstaller.nsh
 * @returns {string} Uninstaller that removes $INSTDIR via the `\\?\` prefix
 */
function directoryUninstaller(source) {
  const normalized = source.replaceAll('\r\n', '\n')
  return replaceOnce(normalized, 'RMDir /r $INSTDIR', 'RMDir /r "\\\\?\\$INSTDIR"')
}

/** Install the build-only adaptation; safe to call more than once. */
function installWindowsDirectoryInstaller() {
  const electronBuilderDir = dirname(require.resolve('electron-builder/package.json'))
  // Load the package entry first: it initializes the platform classes that
  // NsisTarget depends on, and the published package does not hoist it.
  require(require.resolve('app-builder-lib', { paths: [electronBuilderDir] }))
  const { NsisTarget } = require(require.resolve('app-builder-lib/out/targets/nsis/NsisTarget.js', { paths: [electronBuilderDir] }))
  const { getPath7za } = require(require.resolve('app-builder-lib/out/toolsets/7zip.js', { paths: [electronBuilderDir] }))
  const templates = join(
    dirname(require.resolve('app-builder-lib/package.json', { paths: [electronBuilderDir] })),
    'templates', 'nsis',
  )
  const prototype = NsisTarget.prototype
  if (prototype[PATCHED]) return
  prototype[PATCHED] = true
  const compute = prototype.computeFinalScript
  prototype.computeFinalScript = async function computeWithDirectoryInstaller(source, ...args) {
    const normalized = source.replaceAll('\r\n', '\n')
    const directory = join(this.outDir, '.nsis-directory-installer')
    await mkdir(directory, { recursive: true })
    const section = join(directory, 'installSection.nsh')
    await writeFile(section, directoryInstallSection(await readFile(join(templates, 'installSection.nsh'), 'utf8')))
    const sourceTool = await getPath7za()
    const tool = join(directory, '7za.exe')
    await copyFile(sourceTool, tool)
    let adapted = replaceOnce(normalized, '!include "installSection.nsh"', `!include "${section}"`)
    for (const helper of ['allowOnlyOneInstallerInstance.nsh', 'installUtil.nsh']) {
      const path = join(directory, helper)
      await writeFile(path, directoryInstallerExits(await readFile(join(templates, 'include', helper), 'utf8')))
      adapted = replaceOnce(adapted, `!include "${helper}"`, `!include "${path}"`)
    }
    const uninstaller = join(directory, 'uninstaller.nsh')
    await writeFile(uninstaller, directoryUninstaller(await readFile(join(templates, 'uninstaller.nsh'), 'utf8')))
    adapted = replaceOnce(adapted, '!include "uninstaller.nsh"', `!include "${uninstaller}"`)
    return `!define DSH_SEVENZIP_PATH "${tool}"\n${await compute.call(this, adapted, ...args)}`
  }
}

module.exports = {
  installWindowsDirectoryInstaller,
  directoryInstallSection,
  directoryInstallerExits,
  directoryUninstaller,
}
