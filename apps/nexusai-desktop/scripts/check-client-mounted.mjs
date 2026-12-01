/**
 * Is the plugin's browser half actually mounted in the running app?
 *
 * The acceptance gates used to answer this by asserting that the sign-in dialog
 * had appeared — that only worked while the launcher opened it on its own. Sign-in
 * is user-driven now, so the evidence is a stable marker the launcher carries
 * (`data-nexusai="launcher"`), which is independent of copy, locale and state.
 *
 * One DevTools evaluate is not enough. The page target can be listed before its
 * execution context exists, and that call returns no value. v0.1.29 failed twice
 * that way, both times in under a second, and the gate reported the client as
 * missing. This script keeps reading until the marker is present or the budget
 * runs out.
 *
 * Usage: node scripts/check-client-mounted.mjs <port> [waitMs]
 */
const port = process.argv[2] ?? '9224'
const waitMs = Number(process.argv[3] ?? '15000')
const deadline = Date.now() + waitMs

const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms))

async function asText(data) {
  if (typeof data === 'string') return data
  if (data instanceof ArrayBuffer) return Buffer.from(data).toString('utf8')
  if (ArrayBuffer.isView(data)) return Buffer.from(data.buffer, data.byteOffset, data.byteLength).toString('utf8')
  if (data && typeof data.text === 'function') return data.text()
  return String(data)
}

function pickPage(targets) {
  const pages = targets.filter(target => target.type === 'page' && target.webSocketDebuggerUrl)
  return pages.find(target => /127\.0\.0\.1:3080|localhost:3080/.test(target.url ?? ''))
    ?? pages.find(target => (target.url ?? '').includes('127.0.0.1'))
}

async function listPage() {
  try {
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()
    return pickPage(targets)
  } catch {
    return undefined
  }
}

const expression = `JSON.stringify({
  launcher: document.querySelectorAll('[data-nexusai="launcher"]').length,
  signInDialog: document.querySelectorAll('.nexusai-dialog').length,
  lang: document.documentElement.lang,
  href: location.href
})`

let socket
let socketUrl = ''
let lastError = `no renderer page on ${port}`
let lastReading = ''

async function connect(page) {
  if (socket && socketUrl === page.webSocketDebuggerUrl && socket.readyState === WebSocket.OPEN) return
  if (socket) socket.close()
  socketUrl = page.webSocketDebuggerUrl
  socket = new WebSocket(socketUrl)
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('devtools socket timed out')), 3000)
    socket.addEventListener('open', () => { clearTimeout(timer); resolve() }, { once: true })
    socket.addEventListener('error', () => {
      clearTimeout(timer)
      reject(new Error('devtools socket failed'))
    }, { once: true })
  })
}

function evaluate() {
  return new Promise(resolve => {
    const id = Math.floor(Math.random() * 1e9)
    const timer = setTimeout(() => {
      socket.removeEventListener('message', onMessage)
      resolve({ error: 'evaluate timed out' })
    }, 4000)
    const onMessage = async (event) => {
      let message
      try {
        message = JSON.parse(await asText(event.data))
      } catch {
        return
      }
      if (message.id !== id) return
      clearTimeout(timer)
      socket.removeEventListener('message', onMessage)
      if (message.error) resolve({ error: message.error.message ?? JSON.stringify(message.error) })
      else if (message.result?.exceptionDetails) {
        const details = message.result.exceptionDetails
        resolve({ error: details.exception?.description ?? details.text ?? 'evaluate threw' })
      } else resolve({ value: message.result?.result?.value })
    }
    socket.addEventListener('message', onMessage)
    socket.send(JSON.stringify({
      id,
      method: 'Runtime.evaluate',
      params: { expression, returnByValue: true },
    }))
  })
}

while (Date.now() < deadline) {
  const page = await listPage()
  if (page === undefined) {
    lastError = `no renderer page on ${port}`
    await sleep(500)
    continue
  }
  try {
    await connect(page)
    const outcome = await evaluate()
    if (typeof outcome.value === 'string') {
      let parsed
      try {
        parsed = JSON.parse(outcome.value)
      } catch {
        parsed = undefined
      }
      if (parsed && typeof parsed.launcher === 'number') {
        lastReading = outcome.value
        if (parsed.launcher > 0) {
          console.log(outcome.value)
          socket.close()
          process.exit(0)
        }
        lastError = 'launcher marker not in the page yet'
      } else {
        lastError = `unexpected evaluate result: ${outcome.value}`
      }
    } else {
      lastError = outcome.error ?? 'evaluate returned no value'
    }
  } catch (error) {
    lastError = error instanceof Error ? error.message : String(error)
    if (socket) socket.close()
    socket = undefined
    socketUrl = ''
  }
  await sleep(500)
}

console.error(lastError)
console.log(lastReading || JSON.stringify({ launcher: 0, error: lastError }))
if (socket) socket.close()
process.exit(1)
