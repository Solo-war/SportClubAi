import { execFileSync } from 'node:child_process'

export function ownedLiveProject() {
  if (!process.env.TEST_COMPOSE_PROJECT?.startsWith('sportclubai-audit-test-') || !process.env.AUDIT_TEST_MARKER) return false
  try {
    execFileSync('python3', ['scripts/isolated_stack.py', '--verify'], { stdio: 'ignore' })
    return true
  } catch {
    return false
  }
}
