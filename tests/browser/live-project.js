import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import path from 'node:path'

function pythonCandidates() {
  const candidates = []
  const winVenv = path.resolve('.venv/Scripts/python.exe')
  const posixVenv = path.resolve('.venv/bin/python')
  if (existsSync(winVenv)) candidates.push(winVenv)
  if (existsSync(posixVenv)) candidates.push(posixVenv)
  candidates.push('python3', 'python')
  return candidates
}

export function ownedLiveProject() {
  if (!process.env.TEST_COMPOSE_PROJECT?.startsWith('sportclubai-audit-test-') || !process.env.AUDIT_TEST_MARKER) return false
  for (const executable of pythonCandidates()) {
    try {
      execFileSync(executable, ['scripts/isolated_stack.py', '--verify'], { stdio: 'ignore' })
      return true
    } catch {
      // Try next Python candidate on Windows/POSIX hosts.
    }
  }
  return false
}
